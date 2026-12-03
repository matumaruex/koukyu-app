from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import unittest

from ortools.sat.python import cp_model
from solver.background_normal import rank
from solver.input_data import normalize
from solver.overtime_spacing import burden, polish, profile, low_count_totals, placement_cost, refine_placement
from solver.service import dispatch, initial_rank
from solver.tests.test_monthly_allocation import exchange_fixture


class OvertimeSpacingTests(unittest.TestCase):
    def test_events_count_once_per_shift_and_respect_window_edges(self):
        self.assertEqual(burden([3, 5]), 1)
        self.assertEqual(burden([2, 5, 8]), 1)
        self.assertEqual(burden([2, 5, 9]), 0)
        self.assertEqual(burden([2, 4, 6, 8]), 5)
        self.assertEqual(burden([]), 0)

    def test_polish_spreads_overtime_and_preserves_fixed_work(self):
        raw = {'year': 2026, 'month': 2, 'overtimeSpacing': True, 'overtimeDistribution': True,
               'overtimeCycleLimit': True, 'shiftRequests': {'a': {'1': 'overtime'}},
               'locked': {'b': {'24': 'overtime'}},
               'staff': [{'id': sid, 'type': 'full', 'canOvertime': True} for sid in ('a', 'b')]}
        p = normalize(raw)
        rows = {sid: dict.fromkeys(map(str, range(1, 29)), 'off') for sid in ('a', 'b')}
        for day in (1, 3, 5, 12, 18, 24):
            rows['a'][str(day)], rows['b'][str(day)] = (
                ('overtime', 'early') if day <= 5 else ('early', 'overtime'))
        prior = deepcopy(rows)
        result = polish(p, rows, 1)
        self.assertEqual(profile(p, rows), [3, 0])
        self.assertLess(profile(p, result), profile(p, rows))
        self.assertEqual(rows, prior)
        for sid in rows:
            self.assertEqual(Counter(result[sid].values()), Counter(rows[sid].values()))
        for day in rows['a']:
            self.assertEqual(sorted(row[day] for row in result.values()), sorted(row[day] for row in rows.values()))
        self.assertEqual(result['a']['1'], 'overtime')
        self.assertEqual(result['b']['24'], 'overtime')
        self.assertEqual(polish(p, result, 1), result)

    def test_two_to_four_shifts_compare_gap_cost_and_period_coverage(self):
        for days in range(28, 32):
            p = {'days': days, 'staff': [{'id': 'a', 'type': 'full', 'canOvertime': True}]}
            for count in range(7):
                clustered = list(range(1, count * 2 + 1, 2))
                spread = [1 + i * days // count for i in range(count)]
                costs = []
                for dates in (clustered, spread):
                    flags = [int(i in dates) for i in range(1, days + 1)]
                    rows = {'a': {str(i + 1): 'overtime' if flag else 'off' for i, flag in enumerate(flags)}}
                    span, crowding, empty, offset = low_count_totals(p, rows)
                    costs.append(crowding)
                    model = cp_model.CpModel()
                    shifts = {('a', i, 'overtime'): flag for i, flag in enumerate(flags)}
                    guide = placement_cost(model, days, shifts, {'a': model.new_constant(count)})
                    solver = cp_model.CpSolver()
                    solver.parameters.num_search_workers = 1
                    self.assertEqual(solver.solve(model), cp_model.OPTIMAL)
                    self.assertEqual(solver.value(guide), empty + offset)
                    if count not in (2, 3, 4):
                        self.assertEqual((span, crowding, empty, offset), (0, 0, 0, 0))
                if 2 <= count <= 4:
                    self.assertGreater(costs[0], costs[1])
                    self.assertEqual(empty, 0)

    def test_polish_moves_close_shifts_for_two_three_and_four_per_period(self):
        raw = {'year': 2026, 'month': 12, 'overtimeSpacing': True, 'overtimeDistribution': True,
               'staff': [{'id': sid, 'type': 'full', 'canOvertime': True} for sid in ('a', 'b')]}
        p = normalize(raw)
        for dates, move in [([14, 17], (14, 1)), ([8, 16, 24], (8, 5)),
                            ([1, 9, 21], (9, 12)), ([10, 18, 25], (25, 29)),
                            ([2, 7, 12, 18], (12, 26))]:
            with self.subTest(dates=dates):
                rows = {sid: dict.fromkeys(map(str, range(1, 32)), 'off') for sid in ('a', 'b')}
                for day in dates:
                    rows['a'][str(day)] = 'overtime'
                old, new = map(str, move)
                rows['a'][new], rows['b'][old], rows['b'][new] = 'early', 'early', 'overtime'
                improved = polish(p, rows, 1)
                self.assertLess(low_count_totals(p, improved)[:2], low_count_totals(p, rows)[:2])
                self.assertEqual(improved['a'][new], 'overtime')
                self.assertEqual(improved['b'][old], 'overtime')
                p['locked'] = {'a': {int(old): 'overtime'}}
                self.assertEqual(polish(p, rows, 1), rows)
                p['locked'] = {}

    def test_placement_can_exchange_workdays_to_break_a_seventeen_day_cluster(self):
        raw = {'year': 2026, 'month': 12, 'staff': [
            {'id': sid, 'type': 'full', 'canOvertime': True} for sid in ('a', 'b')]}
        p = normalize(raw)
        shifts = ('off', 'early', 'late', 'night', 'nightOff', 'part', 'overtime')
        model = cp_model.CpModel()
        x, rows = {}, {}
        for sid, dates in [('a', [8, 16, 24]), ('b', [3])]:
            rows[sid] = {}
            for i in range(31):
                for kind in shifts:
                    x[sid, i, kind] = model.new_bool_var('')
                    if kind not in ('off', 'overtime'):
                        model.add(x[sid, i, kind] == 0)
                model.add_exactly_one(x[sid, i, kind] for kind in shifts)
                rows[sid][str(i + 1)] = 'overtime' if i + 1 in dates else 'off'
        for day in (16, 24):
            model.add(x['a', day - 1, 'overtime'] == 1)
        def extract(solver):
            return {sid: {str(i + 1): 'overtime' if solver.value(x[sid, i, 'overtime']) else 'off'
                          for i in range(31)} for sid in rows}
        def new_solver(seconds):
            solver = cp_model.CpSolver()
            solver.parameters.max_time_in_seconds = seconds
            solver.parameters.num_search_workers = 1
            return solver
        improved = refine_placement(model, p, x, rows, new_solver, extract, 2)
        self.assertEqual([int(d) for d, v in improved['a'].items() if v == 'overtime'], [3, 16, 24])
        self.assertEqual([int(d) for d, v in improved['b'].items() if v == 'overtime'], [8])
        model.add(x['a', 7, 'overtime'] == 1)
        self.assertEqual(refine_placement(model, p, x, rows, new_solver, extract, 2), rows)

    def test_local_and_published_compare_worst_then_second_then_rolling_windows(self):
        def candidate(scores, rolling):
            return {'allocation': {'overtimeSpacingProfile': scores, 'overtimeDistributionPenalty': rolling}}
        results = [candidate([1, 1, 1], 9), candidate([2, 0, 0], 9),
                   candidate([2, 1, 0], 0), candidate([2, 1, 0], 1)]
        results.extend([candidate([3, 0, 0], 3), candidate([3, 0, 0], 3), candidate([3, 0, 0], 0)])
        for r, empty, short in zip(results[-3:], (0, 0, 1), (0, 2, 0)):
            r['allocation'].update(overtimeEmptyThirds=empty, overtimeShortGaps=short)
        # ほかの条件が同じなら、細部や移動窓で高得点でも、半月への集中が強い表を後にする。
        first, second = candidate([4, 0, 0], 8), candidate([4, 0, 0], 0)
        first['allocation'].update(overtimeSpanDeficit=0, overtimeCrowding=0, overtimeEmptySections=0, minor=20)
        second['allocation'].update(overtimeSpanDeficit=0, overtimeCrowding=8, overtimeEmptySections=0, minor=0)
        results.extend([first, second])
        ranks = [rank(r) for r in results]
        script = 'console.log(JSON.stringify(' + json.dumps(results) + '.map(require("./public/creation-workflow.js").rank)))'
        local = json.loads(subprocess.check_output(['node', '-e', script], cwd=Path(__file__).resolve().parents[2]))
        self.assertEqual(ranks, local)
        self.assertTrue(all(a < b for a, b in zip(ranks[:6], ranks[1:7])))
        self.assertLess(ranks[-2], ranks[-1])
        # 近接負担の順位だけが良くなり、月2〜4回が再び固まる表には戻さない。
        second['allocation'].update(overtimeSpacingProfile=[0, 0, 0], overtimeSpanDeficit=4)
        self.assertLess(rank(first), rank(second))
        script = 'console.log(JSON.stringify(' + json.dumps([first, second]) + '.map(require("./public/creation-workflow.js").rank)))'
        self.assertEqual(json.loads(subprocess.check_output(['node', '-e', script],
                                                          cwd=Path(__file__).resolve().parents[2])),
                         [rank(first), rank(second)])

    def test_new_policy_and_existing_table_use_same_score(self):
        raw, _ = exchange_fixture()
        raw.update(staffingTargetFirst=True, abDistribution=True, overtimeSpacing=True, overtimeDistribution=True)
        r = dispatch({'input': raw, 'seconds': 4, 'qualityFirst': True})
        self.assertEqual(r['status'], 'OPTIMAL')
        self.assertEqual(r['optimizationPolicy'], 'quality-first-27')
        self.assertEqual(rank(r), initial_rank(raw, normalize(raw), r['assignments']))
        self.assertEqual(r['allocation']['overtimeSpacingProfile'], [0])
        self.assertEqual(dispatch({'input': dict(raw, overtimeSpacing=1)})['status'], 'INVALID_INPUT')
