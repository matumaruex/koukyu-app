"""中間ルール（連勤上限・連勤＋1・日勤の種類）、作れないときの理由、段階の止め方と続きの計算を確認する。"""
import unittest
from threading import Event
from unittest.mock import patch
from ortools.sat.python import cp_model
from solver.service import dispatch
from solver.validator import validate
from solver.tests.test_night_fairness import six_staff
from solver.tests.rest_fixtures import day_worker
from solver.tests.test_overtime_fairness import overtime_fixture

SCREEN = {'qualityFirst': True, 'allowStaffingShortfall': True, 'allowRuleExceptions': True, 'seconds': 10}


class RuleExceptionTests(unittest.TestCase):
    def test_consecutive_limit_is_broken_only_as_much_as_wishes_require(self):
        raw = day_worker()
        raw['shiftRequests'] = {'s0': {str(d): 'early' for d in (3, 4, 5, 6)}}
        strict = dispatch(dict(SCREEN, input=raw, allowRuleExceptions=False))
        self.assertEqual(strict['status'], 'INFEASIBLE')
        r = dispatch(dict(SCREEN, input=raw))
        self.assertIn(r['status'], ('OPTIMAL', 'FEASIBLE'))
        self.assertEqual(r['exceptionCount'], 1)
        self.assertEqual([(e['code'], e['staff'], e['day'], e['actual'], e['limit']) for e in r['ruleExceptions']],
                         [('consecutive', 's0', 6, 4, 3)])
        self.assertEqual([e['code'] for e in validate(raw, r['assignments'])], ['consecutive'])

    def test_plus_one_allowance_is_used_before_counting_an_exception(self):
        raw = day_worker()
        raw['staff'][0]['allowConsecutivePlus1'] = True
        raw['shiftRequests'] = {'s0': {str(d): 'early' for d in (3, 4, 5, 6, 12, 13, 14, 15)}}
        r = dispatch(dict(SCREEN, input=raw))
        self.assertEqual(r['exceptionCount'], 1)
        self.assertEqual([e['code'] for e in r['ruleExceptions']], ['consecutive_plus_one'])

    def test_carried_extension_only_discounts_a_new_run_in_this_period(self):
        for first_shift in ('off', 'early'):
            for new_run in (False, True):
                with self.subTest(first_shift=first_shift, new_run=new_run):
                    raw = day_worker()
                    raw['maxConsecutiveOff'] = 3
                    raw['staff'][0]['allowConsecutivePlus1'] = True
                    raw['history']['s0'] = ['off'] + ['early'] * 4
                    locked = {str(d): 'early' if d % 2 else 'off' for d in range(1, 31)}
                    locked['1'] = first_shift
                    if new_run:
                        locked.update({str(d): 'early' for d in range(3, 7)})
                        locked['7'] = 'off'
                    raw['locked']['s0'] = locked
                    result = dispatch(dict(SCREEN, input=raw))
                    self.assertIn('assignments', result, result)
                    expected = [('consecutive', 1)] if first_shift == 'early' else []
                    errors = validate(raw, result['assignments'])
                    self.assertEqual([(e['code'], e.get('day')) for e in errors], expected)
                    self.assertEqual(result.get('exceptionCount', 0), len(expected))

    def test_opposite_day_shift_only_for_staff_who_allow_it(self):
        raw = six_staff()
        raw['staff'][1]['dayShiftType'] = 'early'
        raw['shiftRequests'] = {'s1': {'4': 'late'}}
        self.assertEqual(dispatch(dict(SCREEN, input=raw))['status'], 'INFEASIBLE')
        raw['staff'][1]['dayShiftFlexible'] = True
        r = dispatch(dict(SCREEN, input=raw))
        self.assertEqual([(e['code'], e['day']) for e in r['ruleExceptions']], [('day_shift_eligibility', 4)])
        # 許可していても、必要がなければ逆の日勤には入れない。
        raw['shiftRequests'] = {}
        r = dispatch(dict(SCREEN, input=raw))
        self.assertNotIn('ruleExceptions', r)
        self.assertNotIn('late', r['assignments']['s1'].values())
        for bad in (1, 'yes', None):
            raw['staff'][1]['dayShiftFlexible'] = bad
            self.assertEqual(dispatch(dict(SCREEN, input=raw))['status'], 'INVALID_INPUT')

    def test_exceptions_are_never_used_to_reduce_staffing_shortfall(self):
        raw = six_staff()
        raw['requiredStaff'] = [5, 5, 5]
        r = dispatch(dict(SCREEN, input=raw))
        self.assertEqual(r['status'], 'DRAFT')
        self.assertGreater(r['staffingShortfallTotal'], 0)
        self.assertNotIn('ruleExceptions', r)
        if 'shortfallLowerBound' in r:
            self.assertLessEqual(r['shortfallLowerBound'], r['staffingShortfallTotal'])

    def test_every_night_is_required_from_the_screen(self):
        raw = six_staff()
        for st in raw['staff']:
            st['nightShiftType'] = 'weekday'
        r = dispatch(dict(SCREEN, input=raw))
        self.assertEqual(r['status'], 'INFEASIBLE')
        self.assertNotIn('assignments', r)
        # 2026年9月期の3日目は9月18日（金）。金土日は月〜木のみの人では埋まらない。
        self.assertEqual(r['diagnosis']['missingNights'][:3], [3, 4, 5])
        self.assertEqual(r['diagnosis']['droppedWishes'], [])

    def test_minimum_night_shortage_does_not_fix_the_dates(self):
        raw = dict(year=2026, month=2, requiredStaff=[0, 0, 0], maxExtraOffSpread=1,
                   staff=[dict(id=f's{i}', type='full', nightShiftType='all', canOvertime=False,
                               monthlyDaysOff=11, fixedDaysOff=True, maxConsecutive=0) for i in range(3)],
                   history={f's{i}': ['off', 'early', 'off', 'early', 'off'] for i in range(3)},
                   maxConsecutiveOff=3, excludeNightFromConsecutive=True)
        def missing(data):
            r = dispatch(dict(SCREEN, input=data, seed=1))
            self.assertEqual(r['status'], 'INFEASIBLE')
            d = r['diagnosis']
            self.assertTrue(d['proven'])
            self.assertEqual(d['droppedWishes'], [])
            self.assertEqual(len(d['missingNights']), 3)
            return d['missingNights']

        day = missing(raw)[0]
        forced = dict(raw, adjustments={'s0': {str(day): 'night'}})
        self.assertNotIn(day, missing(forced))

    def test_impossible_wishes_report_the_fewest_to_remove(self):
        raw = six_staff()
        raw['shiftRequests'] = {'s0': {'5': 'night'}, 's1': {'5': 'night'}}
        raw['requests'] = {'s2': [7]}
        r = dispatch(dict(SCREEN, input=raw))
        self.assertEqual(r['status'], 'INFEASIBLE')
        d = r['diagnosis']
        self.assertEqual(d['status'], 'EXPLAINED')
        self.assertTrue(d['proven'])
        self.assertEqual(d['missingNights'], [])
        self.assertEqual(len(d['droppedWishes']), 1)
        self.assertEqual(d['droppedWishes'][0]['day'], 5)
        self.assertEqual(d['droppedWishes'][0]['shift'], 'night')
        # 人数不足を許さない従来の厳密な作成では、理由調べは行わない。
        self.assertNotIn('diagnosis', dispatch({'input': raw, 'seconds': 5}))


class StageProgressTests(unittest.TestCase):
    def test_stalled_stage_moves_on_and_reaches_placement(self):
        raw, initial = overtime_fixture()
        real_solve = cp_model.CpSolver.solve
        stopped = Event()

        def stop_after_checked_candidate(solver, model, *args, **kwargs):
            status = real_solve(solver, model, *args, **kwargs)
            if args and status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                # 実際の成立候補を使い、証明前に停滞監視が止めた場合を再現する。
                # ヒント補完の最適性は、この段階の証明には流用しない。
                self.assertTrue(stopped.wait(3), '停滞監視の停止通知が届きません')
                stopped.clear()
                return cp_model.FEASIBLE
            return status
        with patch.dict('solver.quality_search.IDLE_SECONDS', dict.fromkeys(('conditions', 'overtime', 'overtime_fairness', 'placement'), 0)), \
                patch.object(cp_model.CpSolver, 'stop_search', side_effect=stopped.set), \
                patch.object(cp_model.CpSolver, 'solve', stop_after_checked_candidate):
            r = dispatch(dict(SCREEN, input=raw, initialAssignments=initial, seconds=30))
        stages = r['search']['stages']
        self.assertEqual([s['stage'] for s in stages], ['conditions', 'overtime', 'overtime_fairness', 'placement'])
        self.assertTrue(all(s['stalled'] for s in stages))
        # 配置まで進んでも、偏りを未確認のまま完了とはしない。
        fair = r['overtimeFairness']
        if fair['minimumSpreadProven']:
            self.assertTrue(r['search']['done'])
            self.assertIsNone(r['search']['resume'])
        else:
            self.assertFalse(r['search']['done'])
            self.assertTrue(r['search']['continueRecommended'])
            self.assertEqual(r['search']['resume']['stage'], 'overtime_fairness')
            self.assertEqual(r['search']['resume']['idle'], 0)
            self.assertEqual(r['search']['reason'], 'overtime_fairness_unconfirmed')
        self.assertEqual([e for e in validate(raw, r['assignments']) if e['code'] not in ('coverage', 'sunday_limit')], [])

    def test_resume_continues_from_the_given_stage_without_worsening(self):
        # 配置の再開が目的。1日の必要人数だけを達成不能にして不足を残す。
        raw, _ = overtime_fixture()
        raw['dailyRequiredStaff']['1'] = [7, 7, 7]
        first = dispatch(dict(SCREEN, input=raw, seconds=3))
        self.assertIn('assignments', first)
        second = dispatch(dict(SCREEN, input=raw, seconds=3, initialAssignments=first['assignments'],
                               resume={'stage': 'placement', 'idle': 0, 'proven': {'conditions': True}}))
        self.assertEqual(second['search']['stages'][0]['stage'], 'placement')
        self.assertLessEqual(second.get('staffingShortfallTotal', 0), first.get('staffingShortfallTotal', 0))
        self.assertLessEqual(second['allocation']['overtimeTotal'], first['allocation']['overtimeTotal'])
        for bad in ({'stage': 'other'}, {'stage': 'overtime', 'idle': -1}, {'stage': 'overtime', 'x': 1},
                    {'stage': 'overtime', 'proven': {'overtime': 'yes'}}, 'overtime'):
            self.assertEqual(dispatch(dict(SCREEN, input=raw, resume=bad))['status'], 'INVALID_INPUT')
        self.assertEqual(dispatch({'input': raw, 'resume': {'stage': 'overtime'}})['status'], 'INVALID_INPUT')

    def test_timeout_inside_a_stage_returns_where_to_resume(self):
        # 端末の速度に依存せず、条件を確認した後の残業段階で未証明の状態を作る。
        raw, before = overtime_fixture()
        solve = cp_model.CpSolver.solve
        phases = []

        def interrupt(solver, model, *args, **kwargs):
            status = solve(solver, model, *args, **kwargs)
            if args:
                phases.append(status)
                if len(phases) == 2:
                    self.assertIn(status, (cp_model.OPTIMAL, cp_model.FEASIBLE))
                    return cp_model.FEASIBLE
            return status

        with patch.object(cp_model.CpSolver, 'solve', interrupt):
            r = dispatch(dict(SCREEN, input=raw, initialAssignments=before))
        self.assertFalse(r['search']['done'])
        self.assertTrue(r['search']['continueRecommended'])
        resume = r['search']['resume']
        order = ['conditions', 'overtime', 'overtime_fairness', 'placement']
        self.assertEqual(resume['stage'], 'overtime')
        self.assertFalse(resume['proven'].get(resume['stage'], False))
        for stage in order[:order.index(resume['stage'])]:
            self.assertTrue(resume['proven'][stage])
        self.assertEqual(r['search']['reason'], f"{resume['stage']}_unconfirmed")
        self.assertGreaterEqual(r['search']['resume']['idle'], 0)


if __name__ == '__main__':
    unittest.main()
