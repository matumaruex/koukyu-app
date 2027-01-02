"""夜勤の集中は柔らかく改善し、希望や上位品質は崩さない。すべて架空データ。"""
import unittest
from copy import deepcopy
from datetime import timedelta
from time import monotonic
from unittest.mock import Mock, patch
from ortools.sat.python import cp_model
from solver.engine import _polish_nights, solve
from solver.input_data import normalize
from solver.validator import validate
from solver.allocation import CHECKPOINTS, covers, metrics, weights
from solver.night_distribution import GAP_POLICY, POLICY, WEIGHT, build, polish, report, score_bound, windows
from solver.night_preferences import report as preference_report
from solver.quality_search import search
from solver.service import check_resume, dispatch
from solver.tests.test_overtime_fairness import overtime_fixture


def clustered_fixture():
    nights = [[2, 6, 10, 14, 26], [13, 16, 21, 24, 27, 30],
              [8, 19, 23, 28, 31], [5, 17, 22, 25, 29],
              [3, 9, 12, 15, 18], [1, 4, 7, 11, 20]]
    rows = {f's{i}': {str(d): 'off' for d in range(1, 32)} for i in range(6)}
    for i, days in enumerate(nights):
        for d in days:
            rows[f's{i}'][str(d)] = 'night'
            if d < 31:
                rows[f's{i}'][str(d + 1)] = 'nightOff'
    raw = {'year': 2026, 'month': 10, 'requiredStaff': [0, 0, 0],
           'maxReducedSundays': 0, 'nightDistribution': True,
           'staff': [{'id': f's{i}', 'type': 'full', 'nightShiftType': 'all',
                      'monthlyDaysOff': 0, 'maxConsecutive': 3,
                      'nightRemainderPriority': i == 1} for i in range(6)],
           'fairnessExcludedStaff': list(rows),
           'history': {sid: ['off'] * 7 for sid in rows}}
    return raw, rows


def gap_swap_fixture():
    staff_ids = 'ABCDEF'
    desired = {sid: {str(d): 'off' for d in range(1, 32)} for sid in staff_ids}
    for day in range(1, 32):
        sid = staff_ids[(day - 1) % len(staff_ids)]
        desired[sid][str(day)] = 'night'
        if day < 31:
            desired[sid][str(day + 1)] = 'nightOff'
    before = deepcopy(desired)
    open_days = {'1', '2', '3', '22', '23', '24'}
    for day in open_days:
        before['A'][day], before['D'][day] = before['D'][day], before['A'][day]
    raw = {'year': 2026, 'month': 10, 'requiredStaff': [0, 0, 0], 'maxReducedSundays': 0,
           'nightDistribution': True, 'nightGapSpacing': True,
           'staff': [{'id': sid, 'type': 'full', 'nightShiftType': 'all', 'monthlyDaysOff': 0,
                      'nightRemainderPriority': sid == 'A'} for sid in staff_ids],
           'fairnessExcludedStaff': list(staff_ids),
           'history': {sid: ['off'] * 7 for sid in staff_ids},
           'locked': {sid: {day: shift for day, shift in row.items() if sid not in 'AD' or day not in open_days}
                      for sid, row in before.items()}}
    return raw, before, desired


def night_row(n, nights):
    return {str(d): 'night' if d in nights else 'nightOff' if d - 1 in nights else 'off'
            for d in range(1, n + 1)}


class NightDistributionTests(unittest.TestCase):
    def test_first_half_concentration_is_improved_without_more_overtime_or_shortage(self):
        raw, before = clustered_fixture()
        self.assertEqual(validate(raw, before), [])
        initial = metrics(normalize(raw), before)
        self.assertGreater(initial['nightDistributionPenalty'], 0)
        r = solve(raw, seconds=8, quality_first=True, initial_assignments=before)
        self.assertIn(r['status'], ('OPTIMAL', 'FEASIBLE'), r)
        self.assertEqual(validate(raw, r['assignments']), [])
        m = r['allocation']
        for field in ('overtimeTotal', 'overtimeBalance', 'surplusTotal', 'nightSpread', 'extraOffSpread'):
            self.assertEqual(m[field], initial[field], field)
        self.assertEqual(m['nightDistributionPenalty'], 0)
        self.assertEqual(r['nightDistribution']['byStaff']['s0']['count'], 5)
        self.assertLessEqual(sum(d <= 15 for d in r['nightDistribution']['byStaff']['s0']['nights']), 3)
        self.assertEqual(r['nightFairness']['byStaff']['s1'], 6)
        self.assertEqual(r['nightDistribution'], report(normalize(raw), r['assignments']))

    def test_requested_cluster_remains_valid_and_is_not_relaxed(self):
        raw, before = clustered_fixture()
        days = [2, 6, 10, 14, 26]
        raw['shiftRequests'] = {'s0': {str(d): 'night' for d in days}}
        r = solve(raw, seconds=5, quality_first=True, initial_assignments=before)
        self.assertIn(r['status'], ('OPTIMAL', 'FEASIBLE'), r)
        self.assertEqual(validate(raw, r['assignments']), [])
        self.assertEqual(r['nightDistribution']['byStaff']['s0']['nights'], days)
        self.assertGreater(r['nightDistribution']['penalty'], 0)
        self.assertEqual(r['allocation']['overtimeTotal'], 0)

    def test_overtime_total_and_fairness_keep_their_priority(self):
        raw, before = overtime_fixture()
        raw['nightDistribution'] = True
        # 元の6・4・3回から4・4・5回への再配分に必要な日だけを可変にする。
        for sid in ('s0', 's1', 's2'):
            for day in ('1', '3', '5', '7', '13', '15', '17', '21', '23', '25'):
                raw['locked'][sid][day] = before[sid][day]
        r = solve(raw, seconds=5, initial_assignments=before)
        self.assertEqual(validate(raw, r['assignments']), [])
        self.assertEqual(r['allocation']['overtimeTotal'], 13)
        self.assertEqual(sorted(r['overtimeFairness']['byStaff'].values()), [4, 4, 5])
        self.assertTrue(r['overtimeFairness']['minimumSpreadProven'])

    def test_history_and_fixed_holidays_still_apply(self):
        raw, before = clustered_fixture()
        raw['history']['s1'][-1] = 'night'
        before['s1']['1'] = 'nightOff'
        raw['staff'][0].update(monthlyDaysOff=21, fixedDaysOff=True)
        self.assertEqual(validate(raw, before), [])
        r = solve(raw, seconds=5, quality_first=True, initial_assignments=before)
        self.assertEqual(validate(raw, r['assignments']), [])
        self.assertEqual(r['assignments']['s1']['1'], 'nightOff')
        self.assertEqual(r['assignments']['s1']['2'], 'off')
        self.assertEqual(list(r['assignments']['s0'].values()).count('off'), 21)

    def test_rolling_windows_find_a_cluster_across_the_middle(self):
        raw, rows = clustered_fixture()
        p = normalize(raw)
        for values in ([2, 6, 10, 14, 26], [10, 13, 16, 19, 30]):
            row = {str(d): 'night' if d in values else 'off' for d in range(1, 32)}
            rows['s0'] = row
            scored = report(p, rows)['byStaff']['s0']
            self.assertGreater(scored['windows']['15']['penalty'], 0)
            reversed_rows = deepcopy(rows)
            reversed_rows['s0'] = {str(32 - int(d)): v for d, v in row.items()}
            self.assertEqual(report(p, reversed_rows)['byStaff']['s0']['penalty'], scored['penalty'])
        rows['s0'] = {str(d): 'night' if d in [3, 9, 16, 22, 28] else 'off' for d in range(1, 32)}
        self.assertEqual(report(p, rows)['byStaff']['s0']['penalty'], 0)

    def test_model_and_independent_report_match_in_28_to_31_day_periods(self):
        for year, month in [(2026, 2), (2028, 2), (2026, 9), (2026, 10)]:
            p = normalize({'year': year, 'month': month, 'nightDistribution': True,
                           'staff': [{'id': 's0', 'type': 'full', 'nightShiftType': 'all'}]})
            n = p['days']
            for days in ([], [n], [1, 5, 9, 13, n], [2, 8, 14, 20, 26]):
                model = cp_model.CpModel()
                x = {('s0', d - 1, 'night'): model.new_constant(int(d in days)) for d in range(1, n + 1)}
                total = model.new_constant(len(days))
                expression = build(model, p, x, {'s0': total})
                solver = cp_model.CpSolver()
                self.assertEqual(solver.solve(model), cp_model.OPTIMAL)
                rows = {'s0': {str(d): 'night' if d in days else 'off' for d in range(1, n + 1)}}
                self.assertEqual(solver.value(expression), WEIGHT * report(p, rows)['penalty'])

    def test_old_resume_does_not_reuse_the_old_placement_proof(self):
        raw, before = clustered_fixture()
        old = {'stage': 'placement', 'idle': 600, 'proven': {'placement': True},
               'proofValues': {'placement': [0, 0, 0, 0]}, 'preservedCommonExtraDaysOff': 0}
        with patch('solver.engine.quality_search', wraps=search) as invoked:
            result = solve(raw, seconds=.001, quality_first=True, initial_assignments=before, resume=old)
        passed = invoked.call_args.kwargs['resume']
        self.assertEqual(passed['stage'], 'conditions')
        self.assertEqual(passed['idle'], 0)
        self.assertEqual(passed['proven'], {})
        self.assertEqual(passed['proofValues'], {})
        self.assertEqual(result['search']['resume']['nightDistributionPolicy'], POLICY)
        self.assertEqual(check_resume(result['search']['resume'], True)['nightDistributionPolicy'], POLICY)

    def test_validation_and_weight_bounds(self):
        raw, _ = clustered_fixture()
        for value in (None, 0, 1, 'yes', []):
            raw['nightDistribution'] = value
            with self.assertRaises(ValueError):
                normalize(raw)
        for leave in (0, 12, 18, 22, 30):
            raw = {'year': 2026, 'month': 10, 'nightDistribution': True,
                   'staff': [{'id': f's{i}', 'type': 'full', 'nightShiftType': 'all',
                              'canOvertime': True, 'monthlyDaysOff': 9, 'overtimePreference': i % 3}
                             for i in range(40)],
                   'requests': {f's{i}': list(range(1, leave + 1)) for i in range(0, 40, 2)}}
            self.assertLess(weights(normalize(raw))[1] * 16, 2 ** 63 - 1)

    def test_legacy_api_keeps_the_old_evaluation_without_the_new_flag(self):
        raw, rows = clustered_fixture()
        del raw['nightDistribution']
        p = normalize(raw)
        self.assertEqual(report(p, rows)['penalty'], 0)
        self.assertNotIn('nightDistributionPenalty', metrics(p, rows))


class NightGapTests(unittest.TestCase):
    def test_gap_and_window_examples_including_reflection_and_missing_observations(self):
        p = normalize({'year': 2026, 'month': 10, 'nightDistribution': True, 'nightGapSpacing': True,
                       'staff': [{'id': 'A', 'type': 'full', 'nightShiftType': 'weekday'}],
                       'fairnessExcludedStaff': ['A']})
        cases = (
            ([11, 16, 21, 27, 31], (10, 0, 6, 6), (0, 4, 4)),
            ([3, 10, 16, 23, 29], (2, 2, 7, 6), (0, 0, 0)),
            ([2, 7, 12, 24, 29], (1, 2, 12, 6), (0, 5, 5)),
            ([1, 31], (0, 0, 30, 15), (0, 14, 14)),
            ([], (None, None, None, None), (0, 0, 0)),
            ([1], (0, 30, None, None), (0, 0, 0)),
            ([16], (15, 15, None, None), (0, 0, 0)),
            ([31], (30, 0, None, None), (0, 0, 0)),
            ([1, 8, 15, 22, 29], (0, 2, 7, 6), (0, 0, 0)),
            ([1, 9, 15, 22, 29], (0, 2, 8, 6), (0, 1, 1)),
        )
        for nights, observations, penalty in cases:
            for reflected in (False, True):
                with self.subTest(nights=nights, reflected=reflected):
                    dates = [32 - day for day in nights] if reflected else nights
                    result = report(p, {'A': night_row(31, dates)})
                    self.assertEqual(result['policy'], GAP_POLICY)
                    self.assertEqual(tuple(result[key] for key in ('penalty', 'gapExcessTotal', 'gapExcessMax')), penalty)
                    self.assertEqual(result['combinedPenalty'], sum(penalty))
                    staff = result['byStaff']['A']
                    leading, trailing, distance, limit = observations
                    if reflected:
                        leading, trailing = trailing, leading
                    self.assertEqual(tuple(staff[key] for key in ('leadingBlank', 'trailingBlank', 'maxInteriorDistance',
                                                                  'blankLimit')), (leading, trailing, distance, limit))
                    self.assertEqual((staff['gapExcessTotal'], staff['gapExcessMax']), penalty[1:])

    def test_staff_limits_use_each_count_and_combined_penalty_adds_global_max_once(self):
        raw, before, _ = gap_swap_fixture()
        p = normalize(raw)
        report_gap = report(p, before)
        report_old = report(normalize(dict(raw, nightGapSpacing=False)), before)
        self.assertEqual(report_gap['byStaff']['A']['blankLimit'], 5)
        self.assertEqual(report_gap['byStaff']['D']['blankLimit'], 6)
        self.assertEqual((report_gap['penalty'], report_gap['gapExcessTotal'], report_gap['gapExcessMax']), (8, 6, 5))
        self.assertGreater(sum(row['gapExcessMax'] for row in report_gap['byStaff'].values()), report_gap['gapExcessMax'])
        self.assertEqual(report_gap['combinedPenalty'], 19)
        self.assertEqual(report_gap['penalty'], report_old['penalty'])
        self.assertNotIn('combinedPenalty', report_old)
        for sid in before:
            self.assertEqual(report_gap['byStaff'][sid]['windows'], report_old['byStaff'][sid]['windows'])
        old = metrics(normalize(dict(raw, nightGapSpacing=False)), before)
        new = metrics(p, before)
        self.assertEqual(new['minor'] - old['minor'], WEIGHT * (6 + 5))
        self.assertEqual(new['nightDistributionPenalty'], old['nightDistributionPenalty'])

    def test_cp_model_matches_row_and_multi_staff_scores_in_all_period_lengths(self):
        for year, month in ((2026, 2), (2028, 2), (2026, 9), (2026, 10)):
            raw = {'year': year, 'month': month, 'nightDistribution': True, 'nightGapSpacing': True,
                   'staff': [{'id': 'A', 'type': 'full', 'nightShiftType': 'all'},
                             {'id': 'B', 'type': 'full', 'nightShiftType': 'weekday'}],
                   'fairnessExcludedStaff': ['B']}
            p = normalize(raw)
            n = p['days']
            weekdays = [d for d in range(1, n + 1) if (p['start'] + timedelta(days=d - 1)).weekday() < 4]
            cases = ([], [1], [n], [1, n], [1, 4, 7, 10], [10, 13, 16, 19],
                     [n - 9, n - 6, n - 3, n], [2, 8, 14, 20, 26])
            for dates in cases:
                with self.subTest(days=n, nights=dates):
                    other_dates = [d for d in weekdays[::3] if d not in dates]
                    model = cp_model.CpModel()
                    x, totals = {}, {}
                    for sid, staff_dates in (('A', dates), ('B', other_dates)):
                        for day in range(1, n + 1):
                            x[sid, day - 1, 'night'] = model.new_constant(int(day in staff_dates))
                        totals[sid] = model.new_constant(len(staff_dates))
                    expression = build(model, p, x, totals)
                    self.assertEqual(model.validate(), '')
                    solver = cp_model.CpSolver()
                    solver.parameters.num_search_workers = 1
                    self.assertEqual(solver.solve(model), cp_model.OPTIMAL)
                    scored = report(p, {'A': night_row(n, dates), 'B': night_row(n, other_dates)})
                    self.assertEqual(solver.value(expression), WEIGHT * scored['combinedPenalty'])
                    self.assertLessEqual(scored['combinedPenalty'], score_bound(p))
            self.assertEqual(score_bound(p), {28: 574, 29: 610, 30: 646, 31: 682}[n])
            raw['staff'][0]['nightShiftType'] = 'none'
            raw['staff'][1].update(type='part', startTime='07:00', endTime='12:00')
            p = normalize(raw)
            rows = {'A': night_row(n, []), 'B': night_row(n, [])}
            self.assertEqual(build(cp_model.CpModel(), p, {}, {}), 0)
            self.assertEqual(report(p, rows), {'policy': GAP_POLICY, 'penalty': 0, 'byStaff': {},
                                               'gapExcessTotal': 0, 'gapExcessMax': 0, 'combinedPenalty': 0})

    def test_combined_score_bound_fits_the_old_window_bound(self):
        raw = {'year': 2026, 'month': 10, 'nightDistribution': True, 'nightGapSpacing': True,
               'staff': [{'id': 'A', 'type': 'full', 'nightShiftType': 'all'}]}
        p = normalize(raw)
        for n, expected in ((28, 509), (29, 549), (30, 591), (31, 618)):
            with self.subTest(days=n):
                window_upper = sum((n - length + 1) * (length * (n - length) // n)
                                   for length in windows(n))
                gap_upper = max(n * max(0, n - count - ((n + count - 1) // count - 1)) // count
                                for count in range(2, n + 1))
                self.assertEqual(window_upper + gap_upper + n, expected)
                self.assertLessEqual(expected, score_bound(dict(p, days=n)))

    def test_maximum_staff_model_and_weights_keep_64_bit_headroom(self):
        raw = {'year': 2026, 'month': 10, 'nightDistribution': True, 'nightGapSpacing': True,
               'overtimeDistribution': True, 'overtimeSpacing': True, 'staffingTargetFirst': True,
               'staff': [{'id': f'A{i}', 'type': 'full', 'nightShiftType': 'all', 'canOvertime': True,
                          'monthlyDaysOff': 9, 'overtimePreference': i % 5} for i in range(40)],
               'requests': {f'A{i}': list(range(1, 23)) for i in range(0, 40, 2)}}
        p = normalize(raw)
        self.assertLess(weights(p)[1] * 16, 2 ** 63 - 1)
        self.assertEqual(weights(p), weights(normalize(dict(raw, nightGapSpacing=False))))

        def check_model(model, _, *, objective, placement_addend, new_solver, **kwargs):
            self.assertEqual(model.validate(), '')
            self.assertFalse(any(var.name == 'night_distribution_penalty' for var in model.proto.variables))
            model.minimize(objective + placement_addend())
            self.assertEqual(model.validate(), '')
            self.assertEqual(sum(var.name == 'night_distribution_penalty' for var in model.proto.variables), 1)
            solver = new_solver(.000001)
            return {'solver': solver, 'status': cp_model.UNKNOWN, 'candidate': None, 'priorityProven': False,
                    'priorityValue': None, 'lowerBound': None, 'seconds': 0, 'info': {}}

        with patch('solver.engine.quality_search', side_effect=check_model) as search_placement:
            result = solve(raw, seconds=.001, quality_first=True, allow_staffing_shortfall=True)
        search_placement.assert_called_once()
        self.assertEqual(result['status'], 'UNKNOWN')

    def test_polish_reverses_the_swap_and_preserves_counts_and_staffing(self):
        raw, before, desired = gap_swap_fixture()
        p = normalize(raw)
        self.assertEqual(validate(raw, before), [])
        inspected = Mock(side_effect=lambda _, candidate: not validate(raw, candidate))
        after = polish(p, before, monotonic() + 1, inspected)
        inspected.assert_called_once()
        self.assertEqual(after, desired)
        self.assertNotEqual(before, desired)
        self.assertEqual(validate(raw, after), [])
        after_score = report(p, after)
        self.assertEqual(tuple(after_score[key] for key in ('penalty', 'gapExcessTotal', 'gapExcessMax')), (0, 0, 0))
        for sid in before:
            for shift in ('night', 'off', 'overtime'):
                self.assertEqual(list(after[sid].values()).count(shift), list(before[sid].values()).count(shift))
        for d in range(1, 32):
            for t in CHECKPOINTS:
                self.assertEqual(sum(covers(st, after[st['id']][str(d)], t) for st in p['staff']),
                                 sum(covers(st, before[st['id']][str(d)], t) for st in p['staff']))

    def test_polish_does_not_change_protected_cells(self):
        for protection in ('all', 'shiftRequests', 'adjustments', 'requests', 'fixed_early'):
            raw, before, _ = gap_swap_fixture()
            if protection == 'all':
                raw['locked'] = deepcopy(before)
            elif protection in ('shiftRequests', 'adjustments'):
                raw[protection] = {'D': {'1': 'night'}}
            elif protection == 'requests':
                raw['requests'] = {'A': [1]}
            else:
                before['A']['1'] = before['D']['22'] = 'early'
                raw['locked']['A']['1'] = 'early'
            with self.subTest(protection=protection):
                self.assertEqual(validate(raw, before), [])
                p = normalize(raw)
                accept = Mock(return_value=True)
                self.assertIs(polish(p, before, monotonic() + 1, accept), before)
                accept.assert_not_called()
                self.assertGreater(report(p, before)['combinedPenalty'], 0)

    def test_polish_respects_validation_and_returns_last_checked_table_on_timeout(self):
        raw, before, _ = gap_swap_fixture()
        p = normalize(raw)
        reject = Mock(return_value=False)
        self.assertIs(polish(p, before, monotonic() + 1, reject), before)
        reject.assert_called_once()
        clock = 0

        def complete_after_deadline(_, candidate):
            nonlocal clock
            self.assertEqual(validate(raw, candidate), [])
            clock = 1
            return True

        with patch('solver.night_distribution.monotonic', side_effect=lambda: clock):
            self.assertIs(polish(p, before, 1, complete_after_deadline), before)
        expired = Mock(return_value=True)
        self.assertIs(polish(p, before, monotonic(), expired), before)
        expired.assert_not_called()

    def test_validation_reports_gap_only_for_new_mode_and_with_valid_structure(self):
        raw, before, _ = gap_swap_fixture()
        result = dispatch({'action': 'validate', 'input': raw, 'assignments': before})
        self.assertEqual(result['status'], 'VALID')
        self.assertEqual(result['nightDistribution'], report(normalize(raw), before))
        for assignments, gap_enabled in (({}, True), (before, False)):
            result = dispatch({'action': 'validate', 'input': dict(raw, nightGapSpacing=gap_enabled),
                               'assignments': assignments})
            self.assertNotIn('nightDistribution', result)
        for value in (None, 0, 1, 'yes', []):
            self.assertEqual(dispatch({'input': dict(raw, nightGapSpacing=value)})['status'], 'INVALID_INPUT')
        self.assertEqual(dispatch({'input': dict(raw, nightDistribution=False)})['status'], 'INVALID_INPUT')


class NightPolishSafetyTests(unittest.TestCase):
    def attempt(self, raw, before, *, allow_shortfall=False):
        return _polish_nights(raw, normalize(raw), before, monotonic() + 1, allow_shortfall,
                              lambda error: error['code'] == 'coverage')

    def test_previous_period_recovery_is_preserved_and_unknown_history_does_not_affect_score(self):
        raw, before, desired = gap_swap_fixture()
        original_score = report(normalize(raw), desired)
        raw['history']['E'][-1] = 'night'
        raw['history']['C'][-2:] = ['night', 'nightOff']
        del raw['history']['F']
        before['E']['1'] = desired['E']['1'] = raw['locked']['E']['1'] = 'nightOff'
        p = normalize(raw)
        self.assertFalse(p['boundaryComplete'])
        self.assertEqual(validate(raw, before), [])
        after = self.attempt(raw, before)
        self.assertEqual(after, desired)
        self.assertEqual([after['E'][d] for d in ('1', '2')], ['nightOff', 'off'])
        self.assertEqual(after['C']['1'], 'off')
        self.assertEqual(report(p, after), original_score)

        raw['history']['A'][-2:] = ['night', 'nightOff']
        self.assertEqual(validate(raw, before), [])
        self.assertEqual([(error['code'], error['staff'], error['day']) for error in validate(raw, desired)],
                         [('night_rest', 'A', 1)])
        self.assertIs(self.attempt(raw, before), before)

    def test_short_last_day_block_preserves_counts_and_carries_final_owner(self):
        for day_shift in ('off', 'early'):
            with self.subTest(day_shift=day_shift):
                raw, _, desired = gap_swap_fixture()
                desired['A']['4'] = day_shift
                before = deepcopy(desired)
                days = ('4', '5', '6', '31')
                for d in days:
                    before['A'][d], before['D'][d] = desired['D'][d], desired['A'][d]
                raw['locked'] = {
                    sid: {d: shift for d, shift in row.items() if sid not in ('A', 'D') or d not in days}
                    for sid, row in before.items()
                }
                self.assertEqual(validate(raw, before), [])
                self.assertEqual(validate(raw, desired), [])
                p = normalize(raw)
                self.assertGreater(report(p, before)['combinedPenalty'], 0)
                self.assertEqual(report(p, desired)['combinedPenalty'], 0)
                if day_shift == 'off':
                    # 4日目と最終日を交換できても、各人の公休日数が変わる。
                    self.assertIs(self.attempt(raw, before), before)
                    continue
                # 元表を保持する経路から仕上げを行い、新しい担当者に明け・公休を繰り越す。
                with patch('solver.engine._solve_with_stop_rule',
                           return_value=(cp_model.UNKNOWN, False, None)), \
                        patch.object(cp_model.CpSolver, 'wall_time', new=0):
                    result = solve(raw, seconds=60, initial_assignments=before)
                self.assertEqual(result['assignments'], desired)
                self.assertNotIn('previousKept', result)
                self.assertEqual(result['carryForward']['A']['nextDays'], ['nightOff', 'off'])
                self.assertEqual(result['carryForward']['D']['nextDays'], [])
                self.assertEqual(result['carryForward']['F']['nextDays'], ['off'])

    def test_gap_improvement_cannot_move_a_night_away_from_requested_rest(self):
        raw, before, desired = gap_swap_fixture()
        raw['requests'] = {'D': [3]}
        p = normalize(raw)
        self.assertEqual(validate(raw, before), [])
        self.assertEqual(validate(raw, desired), [])
        self.assertEqual(preference_report(p, before)['unmet'], [])
        self.assertEqual([(item['staff'], item['day']) for item in preference_report(p, desired)['unmet']],
                         [('D', 3)])
        self.assertIs(self.attempt(raw, before), before)

    def test_swap_cannot_change_fixed_days_off(self):
        raw, before, desired = gap_swap_fixture()
        before['A']['1'] = desired['D']['1'] = 'early'
        raw['staff'][0].update(monthlyDaysOff=list(before['A'].values()).count('off'), fixedDaysOff=True)
        self.assertEqual(validate(raw, before), [])
        self.assertEqual([error['code'] for error in validate(raw, desired)], ['fixed_days_off'])
        self.assertIs(self.attempt(raw, before), before)

    def test_swap_cannot_make_overtime_concentration_worse(self):
        raw, before, desired = gap_swap_fixture()
        raw.update(overtimeSpacing=True, overtimeDistribution=True)
        for st in raw['staff']:
            if st['id'] in 'AD':
                st['canOvertime'] = True
        before['A']['1'] = before['D']['22'] = desired['D']['1'] = desired['A']['22'] = 'overtime'
        before['D']['7'] = desired['D']['7'] = raw['locked']['D']['7'] = 'overtime'
        self.assertEqual(validate(raw, before), [])
        self.assertEqual(validate(raw, desired), [])
        p = normalize(raw)
        original, proposed = metrics(p, before), metrics(p, desired)
        self.assertEqual(proposed['overtimeByStaff'], original['overtimeByStaff'])
        self.assertGreater(proposed['overtimeCrowding'], original['overtimeCrowding'])
        self.assertIs(self.attempt(raw, before), before)

    def test_independent_validation_rejects_a_weekend_night_for_weekday_staff(self):
        raw, _, _ = gap_swap_fixture()
        raw['staff'][0].update(nightShiftType='weekday', nightRemainderPriority=False)
        # 10月16日を初日とする架空の担当列。3日目は日曜、6日目は水曜。
        owners = 'CDEFBACFDBAEFDEBCAFBACDEADFECBE'
        before = {sid: night_row(31, [day for day, owner in enumerate(owners, 1) if owner == sid])
                  for sid in 'ABCDEF'}
        span = set(map(str, range(3, 9)))
        raw['locked'] = {sid: {day: shift for day, shift in row.items() if sid not in 'AE' or day not in span}
                         for sid, row in before.items()}
        proposed = deepcopy(before)
        for day in span:
            proposed['A'][day], proposed['E'][day] = before['E'][day], before['A'][day]
        self.assertEqual(validate(raw, before), [])
        self.assertEqual([(e['code'], e['staff'], e['day']) for e in validate(raw, proposed)],
                         [('night_eligibility', 'A', 3)])
        p = normalize(raw)
        self.assertLess(report(p, proposed)['combinedPenalty'], report(p, before)['combinedPenalty'])
        self.assertIs(self.attempt(raw, before), before)

    def test_part_time_and_ineligible_staff_do_not_enter_exchange_candidates(self):
        for settings in ({'nightShiftType': 'none'},
                         {'type': 'part', 'startTime': '07:00', 'endTime': '12:00'}):
            with self.subTest(settings=settings):
                raw, before, _ = gap_swap_fixture()
                raw['staff'][3].update(settings)
                accept = Mock(return_value=True)
                self.assertIs(polish(normalize(raw), before, monotonic() + 1, accept), before)
                accept.assert_not_called()

    def test_diagnosing_conflicting_wishes_neither_polishes_nor_returns_a_table(self):
        raw, _, _ = gap_swap_fixture()
        raw['requests'] = {'A': [31]}
        with patch('solver.engine._polish_nights') as polish_nights:
            result = solve(raw, seconds=5)
            diagnostic = solve(raw, seconds=5, relax_wishes=True)
        polish_nights.assert_not_called()
        self.assertEqual(result['status'], 'INFEASIBLE')
        self.assertNotIn('assignments', result)
        self.assertEqual(diagnostic['status'], 'EXPLAINED')
        self.assertNotIn('assignments', diagnostic)

    def test_draft_must_keep_the_full_multiset_of_validation_errors(self):
        raw, before, desired = gap_swap_fixture()
        raw['dailyRequiredStaff'] = {'5': [2, 0, 0], '6': [2, 0, 0]}
        errors = validate(raw, before)
        self.assertEqual([e['code'] for e in errors], ['coverage', 'coverage'])
        self.assertEqual(validate(raw, desired), errors)

        reordered = [dict(reversed(list(error.items()))) for error in reversed(errors)]
        worse = [{**errors[0], 'actual': errors[0]['actual'] - 1}, errors[1]]
        moved = [{**errors[0], 'day': 7}, errors[1]]
        for trial, expected in ((reordered, desired), (worse, before), (moved, before)):
            with patch('solver.engine.validate', side_effect=[trial, errors]):
                self.assertEqual(self.attempt(raw, before, allow_shortfall=True), expected)

    def test_expired_candidate_validation_does_not_start_another_validation(self):
        raw, before, desired = gap_swap_fixture()
        clock = 0

        def finish_at_deadline(raw, candidate):
            nonlocal clock
            clock = 1
            return validate(raw, candidate)

        with patch('solver.engine.time.monotonic', side_effect=lambda: clock), \
                patch('solver.night_distribution.monotonic', side_effect=lambda: clock), \
                patch('solver.engine.validate', side_effect=finish_at_deadline) as check:
            self.assertIs(_polish_nights(raw, normalize(raw), before, 1, False, lambda _: False), before)
        check.assert_called_once_with(raw, desired)

    def test_confirmed_placement_proof_survives_overtime_spacing_profile(self):
        raw, rows, _ = gap_swap_fixture()
        raw.update(overtimeSpacing=True, abDistribution=True)
        raw['staff'][0]['canOvertime'] = True
        for day in ('1', '3'):
            rows['A'][day] = 'overtime'
            raw['locked']['A'][day] = 'overtime'
        self.assertEqual(validate(raw, rows), [])
        self.assertTrue(metrics(normalize(raw), rows)['overtimeSpacingProfile'])

        def fake_search(model, p, **kw):
            return {'solver': cp_model.CpSolver(), 'status': cp_model.OPTIMAL,
                    'candidate': rows, 'priorityProven': True,
                    'priorityValue': kw['priority_of'](rows),
                    'overtimeProven': True, 'overtimeSpreadProven': True,
                    'lowerBound': None, 'priorityBound': 0, 'seconds': 0,
                    'info': {'done': True, 'continueRecommended': False,
                             'unconfirmedStages': [], 'reason': 'confirmed',
                             'resume': None, 'stages': []}}

        with patch('solver.engine.quality_search', side_effect=fake_search):
            result = solve(raw, seconds=5, quality_first=True,
                           initial_assignments=rows, allow_staffing_shortfall=True,
                           allow_rule_exceptions=True)
        self.assertNotIn('placement', result['search']['unconfirmedStages'])
        self.assertTrue(result['fairness']['provenOptimal'])


if __name__ == '__main__':
    unittest.main()
