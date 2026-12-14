import unittest
from unittest.mock import patch

from solver.allocation import metrics
from solver.input_data import normalize
from solver.overtime_spacing import polish
from solver.service import dispatch
from solver.validator import validate
from solver.tests.test_overtime_fairness import overtime_fixture


class OvertimeGapTests(unittest.TestCase):
    def fixture(self, dates, history=()):
        raw, rows = overtime_fixture()
        raw.update(overtimeGapTiers=True, overtimeSpacing=True, dailyRequiredStaff={})
        for sid in ('s0', 's1', 's2'):
            rows[sid] = {str(day): 'overtime' if sid == 's0' and day in dates else 'off'
                         for day in range(1, 32)}
        for day in history:
            raw['history']['s0'][day] = 'overtime'
        raw['locked'] = rows
        return raw, rows

    def test_validator_and_generator_agree(self):
        for dates, history, code in [
            ([1, 3], [], 'overtime_gap_pair'),
            ([1, 4, 8], [], None),
            ([1, 3, 11, 20], [], None),
            ([1, 3, 11, 20, 27], [], None),
            ([1, 3, 5, 13, 21, 29], [], 'overtime_gap_triple'),
            ([1, 10, 17, 24, 29], [-4, -2], 'overtime_gap_triple'),
            ([2, 12], [-1], 'overtime_gap_pair'),
        ]:
            with self.subTest(dates=dates, history=history):
                raw, rows = self.fixture(dates, history)
                errors = [e['code'] for e in validate(raw, rows) if e['code'].startswith('overtime_gap')]
                self.assertEqual(errors, [code] if code else [])
                for st in raw['staff'][:3]:
                    st['overtimeExact'] = len(dates) if st['id'] == 's0' else 0
                r = dispatch({'input': raw, 'seconds': 4, 'qualityFirst': True})
                if code:
                    self.assertEqual(r['status'], 'INFEASIBLE', r)
                    self.assertTrue(r['fixedGapConflicts'])
                else:
                    self.assertEqual(r.get('assignments'), rows, r.get('errors'))
                    self.assertEqual(r['allocation']['fourOvertimePairs'], int(len(dates) == 4))

    def test_plan_together_instead_of_adding_two_shifts(self):
        # 夜勤明けと夜勤に加えて、対象日ごとに通し1人が必要。6回を3人で分ける。
        raw, _ = overtime_fixture()
        dates = (1, 3, 7, 11, 15, 19)
        raw.update(overtimeGapTiers=True, overtimeSpacing=True, staffingTargetFirst=True,
                   shiftRequests={'s0': {'1': 'overtime', '3': 'overtime'}},
                   dailyRequiredStaff={str(d): [2, 1, 2] for d in dates})
        for sid in ('s0', 's1', 's2'):
            for day in range(1, 32):
                if day not in dates:
                    raw['locked'][sid][str(day)] = 'off'
        req = dict(input=raw, seconds=6, qualityFirst=True, allowStaffingShortfall=True,
                   allowRuleExceptions=True)
        r = dispatch(req)
        self.assertEqual(validate(raw, r['assignments']), [])
        self.assertEqual(r['allocation']['overtimeGapMinimumStaff'], ['s0'])
        self.assertEqual(r['allocation']['overtimeByStaff'], dict(s0=4, s1=1, s2=1))
        self.assertEqual(r['allocation']['overtimeTotal'], 6)
        self.assertFalse(r['overtimeFairness']['minimumSpreadProven'])
        self.assertEqual(r['overtimeFairness']['scope'], 'FIXED_OVERTIME_BY_STAFF')
        # 他の職員の確定数（0回を含む）は維持する。
        raw['staff'][1]['overtimeExact'] = 0
        raw['staff'][2]['overtimeExact'] = 2
        r = dispatch(req)
        self.assertEqual(validate(raw, r['assignments']), [])
        self.assertEqual(r['allocation']['overtimeByStaff'], dict(s0=4, s1=0, s2=2))

    def test_forced_gap_sources_and_period_boundary(self):
        for field in ('shiftRequests', 'locked', 'adjustments', 'history'):
            with self.subTest(field=field):
                raw, _ = self.fixture([])
                for day in (1, 3, 9, 15, 21):
                    del raw['locked']['s0'][str(day)]
                raw['shiftRequests'] = {'s0': {'1': 'overtime'}}
                if field == 'history':
                    raw['history']['s0'] = ['off', 'off', 'off', 'overtime', 'off']
                else:
                    raw.setdefault(field, {}).setdefault('s0', {})['3'] = 'overtime'
                r = dispatch(dict(input=raw, seconds=4, qualityFirst=True))
                self.assertEqual(validate(raw, r['assignments']), [])
                self.assertEqual(r['allocation']['overtimeByStaff']['s0'], 4)
                self.assertEqual(r['allocation']['overtimeGapMinimumStaff'], ['s0'])

    def test_unreachable_four_and_proportional_cap_are_not_relaxed(self):
        raw, _ = self.fixture([1, 3])
        req = dict(input=raw, seconds=4, qualityFirst=True)
        # ほかの全日が固定なので4回にはできない。
        r = dispatch(req)
        self.assertEqual(r['status'], 'INFEASIBLE')
        self.assertNotIn('assignments', r)
        self.assertEqual(r['overtimeGapMinimumStaff'], ['s0'])
        for day in (9, 15, 21):
            del raw['locked']['s0'][str(day)]
        raw['requests'] = {'s0': list(range(2, 31, 2)) + [31]}
        r = dispatch(req)
        self.assertEqual(r['status'], 'INFEASIBLE')
        self.assertLessEqual(r['fixedGapConflicts'][0]['count'], 3)
        # 希望休による上限がなくても確定数を増やさない。
        raw['requests'] = {}
        raw['staff'][0]['overtimeExact'] = 2
        self.assertEqual(dispatch(req)['status'], 'INFEASIBLE')

    def test_unchanged_plan_when_no_current_pair_or_continuing(self):
        raw, rows = self.fixture([1, 3])
        req = dict(input=raw, qualityFirst=True, seconds=4)
        with patch('solver.service.solve', return_value={'status': 'UNKNOWN'}) as step:
            dispatch(dict(req, improvementPass=True, initialAssignments=rows))
            self.assertEqual(step.call_count, 1)
            self.assertEqual(step.call_args.args[0]['plannedOvertime']['s0'], 2)
            self.assertNotIn('_minimum_four', step.call_args.kwargs)
        for dates, prior in [([5], [-3, -1]), ([1, 5], []), ([1, 3, 5], [])]:
            raw, _ = self.fixture(dates, prior)
            with patch('solver.service.solve', return_value={'status': 'UNKNOWN'}) as step:
                dispatch(dict(req, input=raw))
                self.assertEqual(step.call_args.kwargs['_minimum_four'], [])

    def test_four_pair_is_removed_by_same_day_swaps(self):
        raw, rows = self.fixture([1, 3, 12, 22])
        rows['s0']['6'] = 'early'
        rows['s1']['3'] = 'early'
        for d in (6, 10, 16, 24, 29):
            rows['s1'][str(d)] = 'overtime'
        raw['locked'] = {sid: {d: shift for d, shift in row.items()
                               if sid not in ('s0', 's1') or d not in ('3', '6')}
                         for sid, row in rows.items()}
        p = normalize(raw)
        improved = polish(p, rows, 2)
        self.assertEqual(metrics(p, rows)['fourOvertimePairs'], 1)
        self.assertEqual(metrics(p, improved)['fourOvertimePairs'], 0)
        self.assertEqual(validate(raw, improved), [])
        for sid in rows:
            self.assertEqual(sorted(rows[sid].values()), sorted(improved[sid].values()))

    def test_actual_combined_distribution_policy_can_resume(self):
        from solver.service import check_resume
        from solver.overtime_distribution import POLICY
        policy = POLICY + '+gaps-2+tiers-1'
        resume = check_resume({'stage': 'placement', 'overtimeDistributionPolicy': policy}, True)
        self.assertEqual(resume['overtimeDistributionPolicy'], policy)

    def test_first_distribution_is_retained_during_retry(self):
        raw, rows = self.fixture([1, 3, 9])
        with patch('solver.service.solve', side_effect=[{'assignments': rows}, {'status': 'UNKNOWN'}]) as solve:
            r = dispatch({'input': raw, 'qualityFirst': True})
        expected = {'s0': 3, 's1': 0, 's2': 0}
        self.assertEqual(solve.call_args.args[0]['plannedOvertime'], expected)
        self.assertIsNone(solve.call_args.kwargs['initial_assignments'])
        with patch('solver.service.solve', return_value={'status': 'UNKNOWN'}) as solve:
            dispatch({'input': raw, 'qualityFirst': True, 'resume': r['search']['resume']})
        self.assertEqual(solve.call_count, 1)
        self.assertEqual(solve.call_args.args[0]['plannedOvertime'], expected)
