"""予備判定と仕上げを、画面へ返す累計計算時間に含める。"""
import asyncio
import unittest
from unittest.mock import patch
from ortools.sat.python import cp_model
from solver.engine import solve
from solver.service import dispatch
from solver.background_normal import normal
from solver.tests.test_overtime_fairness import overtime_fixture
from solver.quality_search import search
from solver.tests.test_night_distribution import gap_swap_fixture
from solver.tests.test_no_consecutive_rest import setting
from solver.tests.test_night_remainder import priority


class TimingAccountingTests(unittest.TestCase):
    def test_planning_exit_uses_whole_elapsed_time_and_original_budget(self):
        raw, _ = overtime_fixture()
        raw.update(overtimeGapTiers=True, overtimeSpacing=True)
        for status in ('UNKNOWN', 'INFEASIBLE', 'VALIDATION_FAILED'):
            with self.subTest(status=status), patch('solver.service.time') as clock, patch('solver.service.solve') as solve_step:
                clock.monotonic.return_value = 50
                clock.perf_counter.side_effect = [100, 100.375]
                solve_step.return_value = dict(status=status, seconds=.004, timing={'maxSeconds': .1},
                                               search={'reason': 'rest_streak_unconfirmed'})
                result = dispatch(dict(input=raw, seconds=.2, qualityFirst=True))
                self.assertEqual(solve_step.call_count, 1)
                self.assertEqual(solve_step.call_args.kwargs['seconds'], .1)
                self.assertEqual(result['seconds'], .375)
                self.assertEqual(result['timing']['maxSeconds'], .2)
                self.assertEqual(result['status'], status)
                self.assertEqual(result['search'], {'reason': 'rest_streak_unconfirmed'})

    def test_submillisecond_planning_is_not_charged_as_a_full_request(self):
        raw, _ = overtime_fixture()
        raw.update(overtimeGapTiers=True, overtimeSpacing=True)
        with patch('solver.service.time') as clock, patch('solver.service.solve', return_value={'status': 'UNKNOWN'}):
            clock.monotonic.return_value = 50
            clock.perf_counter.side_effect = [100, 100.0001]
            self.assertEqual(dispatch(dict(input=raw, seconds=60))['seconds'], .001)

    def test_planning_and_placement_are_counted_once(self):
        raw, rows = overtime_fixture()
        raw.update(overtimeGapTiers=True, overtimeSpacing=True)
        with patch('solver.service.time') as clock, patch('solver.service.solve') as solve_step:
            clock.monotonic.side_effect = [50, 50.25]
            clock.perf_counter.side_effect = [100, 100.875]
            solve_step.side_effect = [dict(assignments=rows, seconds=.1),
                                      dict(status='UNKNOWN', seconds=.3, timing={'maxSeconds': .75})]
            result = dispatch(dict(input=raw, seconds=1, qualityFirst=True))
            self.assertEqual(solve_step.call_args.kwargs['seconds'], .75)
            self.assertEqual(result['seconds'], .875)
            self.assertEqual(result['timing']['maxSeconds'], 1)
            self.assertIn('plannedOvertime', result['search']['resume'])

    def test_unconfirmed_planning_charges_remaining_budget(self):
        raw, _ = overtime_fixture()
        raw.update(overtimeGapTiers=True, overtimeSpacing=True)

        async def request(payload):
            return dispatch(payload)

        with patch('solver.service.time') as clock, patch('solver.service.solve') as solve_step:
            clock.monotonic.return_value = 50
            clock.perf_counter.side_effect = [100, 100.75, 101, 101.25]
            solve_step.return_value = dict(status='UNKNOWN', seconds=.004)
            run = asyncio.run(normal(raw, None, request, max_seconds=1, base_seconds=1))
            self.assertEqual([c.kwargs['seconds'] for c in solve_step.call_args_list], [.5, .125])
            self.assertEqual([r['seconds'] for r in run['rounds']], [.75, .25])
            self.assertEqual(run['seconds'], 1)
            self.assertTrue(run['rounds'][-1]['timeLimitReached'])
            self.assertFalse(run['done'])

    def test_proof_calculations_are_included_and_original_budget_is_reported(self):
        combined = priority('s1')
        combined['staff'][0]['noConsecutiveRest'] = True
        for raw in (setting(), priority('s1'), combined):
            with self.subTest(rest=raw['staff'][0].get('noConsecutiveRest'),
                              night=raw['staff'][1].get('nightRemainderPriority')):
                phase = []

                def calculation(*args, **kwargs):
                    result = search(*args, **kwargs)
                    phase.append(result['seconds'])
                    return result

                # 実際にCP-SATを実行する。予備判定を0.4秒長く数え、
                # 丸め誤差では説明できない集計漏れを安定して検査する。
                wall_time = cp_model.CpSolver.wall_time.fget
                with patch.object(cp_model.CpSolver, 'wall_time',
                                  property(lambda solver: wall_time(solver) + .4)), \
                        patch('solver.engine.quality_search', calculation):
                    result = solve(raw, seconds=8, quality_first=True,
                                   allow_staffing_shortfall=True, allow_rule_exceptions=True)
                self.assertIn('assignments', result)
                proof_seconds = sum(result.get(name, {}).get('seconds', 0)
                                    for name in ('noConsecutiveRest', 'nightRemainder'))
                self.assertGreater(proof_seconds, .4)
                self.assertAlmostEqual(result['seconds'], phase[0] + proof_seconds, delta=.002)
                self.assertEqual(result['timing']['maxSeconds'], 8)

    def test_night_polish_reserves_time_and_only_charges_its_actual_elapsed_time(self):
        raw, before, _ = gap_swap_fixture()
        raw.update(overtimeSpacing=True, abDistribution=True)
        clock = 100.0
        elapsed = {'search': 23.312, 'overtime': .473, 'ab': .827, 'night': .518}
        phases = []

        def finish(name, rows, budget):
            nonlocal clock
            phases.append((name, budget))
            clock += elapsed[name]
            return rows

        def conditions(*args, **kwargs):
            rows = finish('search', kwargs['initial_assignments'], kwargs['seconds'])
            return {'solver': cp_model.CpSolver(), 'status': cp_model.FEASIBLE,
                    'candidate': rows, 'seconds': elapsed['search'], 'lowerBound': None,
                    'priorityProven': False, 'priorityValue': kwargs['priority_of'](rows),
                    'overtimeProven': False, 'overtimeSpreadProven': False,
                    'info': {'reason': 'conditions_unconfirmed'}}

        with patch('solver.engine.time.monotonic', side_effect=lambda: clock), \
                patch('solver.engine.quality_search', side_effect=conditions), \
                patch('solver.engine.overtime_spacing.polish',
                      side_effect=lambda p, rows, budget: finish('overtime', rows, budget)), \
                patch('solver.engine.ab_distribution.polish',
                      side_effect=lambda p, rows, budget: finish('ab', rows, budget)), \
                patch('solver.engine._polish_nights',
                      side_effect=lambda raw, p, rows, deadline, *_: finish('night', rows, deadline - clock)):
            result = solve(raw, seconds=60, quality_first=True, initial_assignments=before)

        self.assertEqual(phases, [('search', 56.5), ('overtime', 1.5), ('ab', 1.0), ('night', 1.0)])
        self.assertEqual(result['timing']['maxSeconds'], 60)
        self.assertEqual(result['search']['reason'], 'conditions_unconfirmed')
        self.assertEqual(result['assignments'], before)
        self.assertAlmostEqual(result['seconds'], sum(elapsed.values()), delta=.002)

    def test_night_polish_skips_expired_deadline_and_missing_candidate(self):
        raw, before, _ = gap_swap_fixture()
        with patch('solver.engine.time.monotonic', return_value=100.0), \
                patch('solver.engine._polish_nights') as polish:
            expired = solve(raw, seconds=60, quality_first=True, initial_assignments=before, _deadline=99.99)
            missing = solve(raw, seconds=.001, quality_first=True)
        polish.assert_not_called()
        self.assertEqual(expired['assignments'], before)
        self.assertTrue(expired['previousKept'])
        self.assertEqual(expired['timing']['maxSeconds'], 60)
        self.assertEqual(missing['status'], 'UNKNOWN')
        self.assertNotIn('assignments', missing)

    def test_millisecond_budget_preserves_checked_table(self):
        raw, before, _ = gap_swap_fixture()
        with patch('solver.engine.time.monotonic', return_value=100.0), \
                patch('solver.engine._polish_nights', side_effect=lambda raw, p, rows, *_: rows) as polish:
            result = solve(raw, seconds=.001, quality_first=True, initial_assignments=before)
        self.assertEqual(result['assignments'], before)
        self.assertTrue(result['previousKept'])
        self.assertEqual(result['timing']['maxSeconds'], .001)
        polish.assert_called_once()
        self.assertAlmostEqual(polish.call_args.args[3] - 100.0, .00002)


if __name__ == '__main__':
    unittest.main()
