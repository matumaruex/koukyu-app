"""「最低時間を過ぎ、最初の表から一定時間たったら止める」計算の止め方を確認する。"""
import unittest
from unittest.mock import patch
from solver.benchmark import cases
from solver.engine import solve
from solver.service import dispatch
from solver.validator import validate
from solver.sample_roster import fixture

OK = ('OPTIMAL', 'FEASIBLE')


class StopRuleTests(unittest.TestCase):
    def test_stops_after_minimum_instead_of_running_to_cap(self):
        # 停止規則を検証する。3月の解発見が60秒以内に終わるかには依存せず、
        # APIの停止規則と同じ成立例で、解発見後の停止時刻を確認する。
        p = next(cases())[1]
        r = solve(p, seconds=60, min_seconds=3, after_first=1)
        self.assertIn(r['status'], OK)
        self.assertEqual(validate(p, r['assignments']), [])
        self.assertLess(r['seconds'], 60)
        rule = r['stopRule']
        self.assertIsNotNone(rule['firstSolutionSeconds'])
        if r['status'] == 'FEASIBLE':
            self.assertTrue(rule['stoppedEarly'])
            self.assertGreaterEqual(r['seconds'], 3 - 0.3)
            self.assertGreaterEqual(r['seconds'], rule['firstSolutionSeconds'] + 1 - 0.3)
            # 最初の表が出るまでの時間はPCの速さで変わるため、絶対秒数ではなく
            # 「最低時間かつ最初の表から1秒」で止まったかを、余裕2秒で確認する。
            self.assertLessEqual(r['seconds'], max(3, rule['firstSolutionSeconds'] + 1) + 2)

    def test_impossible_conditions_are_still_proven(self):
        p = fixture()
        p['requests'] = {s['id']: [5] for s in p['staff']}
        r = solve(p, seconds=60, min_seconds=15, after_first=10)
        self.assertEqual(r['status'], 'INFEASIBLE')
        self.assertNotIn('assignments', r)
        self.assertFalse(r['stopRule']['stoppedEarly'])

    def test_no_table_until_cap_is_unknown_not_impossible(self):
        r = solve(fixture(3), seconds=0.000001, min_seconds=0, after_first=0)
        self.assertEqual(r['status'], 'UNKNOWN')
        self.assertNotIn('assignments', r)

    def test_invalid_stop_rule_is_rejected(self):
        p = fixture()
        for kwargs in ({'min_seconds': 5}, {'after_first': 5}, {'min_seconds': -1, 'after_first': 1},
                       {'min_seconds': 5, 'after_first': float('nan')}, {'min_seconds': 70, 'after_first': 1}):
            self.assertEqual(solve(p, seconds=60, **kwargs)['status'], 'INVALID_INPUT', kwargs)

    def test_api_options_are_type_checked(self):
        raw = next(cases())[1]
        for bad in ({'adaptive': 'yes'}, {'adaptive': 1}, {'seed': 0}, {'seed': 1001}, {'seed': True}, {'seed': '2'}, {'seed': 1.5}):
            self.assertEqual(dispatch({'input': raw, 'seconds': 60, **bad})['status'], 'INVALID_INPUT', bad)

    def test_api_adaptive_uses_the_stop_rule(self):
        # 実際の停止は上の成立例で検査する。ここではAPIが渡す値を確認する。
        raw = next(cases())[1]
        for draft in (False, True):
            with self.subTest(draft=draft), patch('solver.service.solve', return_value={'status': 'UNKNOWN'}) as calculation:
                dispatch({'input': raw, 'seconds': 60, 'adaptive': True, 'seed': 2,
                          'allowStaffingShortfall': draft})
                options = calculation.call_args.kwargs
                self.assertEqual(options['seconds'], 60)
                self.assertEqual(options['seed'], 2)
                self.assertEqual(options['allow_staffing_shortfall'], draft)
                self.assertEqual(options['min_seconds'], 15)
                self.assertEqual(options['after_first'], 10)

    def test_extended_draft_keeps_the_full_time_budget(self):
        raw = next(cases())[1]
        with patch('solver.service.solve', return_value={'status': 'UNKNOWN'}) as calculation:
            dispatch({'input': raw, 'seconds': 60, 'adaptive': False,
                      'allowStaffingShortfall': True, 'allowNightShortfall': True})
        self.assertEqual(calculation.call_args.kwargs['seconds'], 60)
        self.assertTrue(calculation.call_args.kwargs['allow_night_shortfall'])
        self.assertNotIn('min_seconds', calculation.call_args.kwargs)
        self.assertNotIn('after_first', calculation.call_args.kwargs)


if __name__ == '__main__':
    unittest.main()
