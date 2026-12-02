from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import unittest

from solver.background_normal import rank
from solver.input_data import normalize
from solver.overtime_spacing import burden, polish, profile, three_shift_totals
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

    def test_monthly_thirds_and_spacing_only_apply_to_exactly_three_shifts(self):
        for days in range(28, 32):
            p = {'days': days, 'staff': [{'id': 'a', 'type': 'full', 'canOvertime': True}]}
            def score(dates):
                return three_shift_totals(p, {'a': {str(d): 'overtime' if d in dates else 'off'
                                                     for d in range(1, days + 1)}})
            first_end, second_end = days // 3, 2 * days // 3
            self.assertEqual(score([first_end, second_end, days]), (0, 0))
            self.assertEqual(score([first_end - 1, first_end, second_end])[0], 1)
            self.assertEqual(score([2, 4, 6])[0], 2)
            self.assertEqual(score([2, 4]), (0, 0))
            self.assertEqual(score([2, 4, 6, 8]), (0, 0))

    def test_polish_fills_empty_thirds_and_breaks_ties_on_spacing(self):
        raw = {'year': 2026, 'month': 12, 'overtimeSpacing': True, 'overtimeDistribution': True,
               'staff': [{'id': sid, 'type': 'full', 'canOvertime': True} for sid in ('a', 'b')]}
        p = normalize(raw)
        for dates, move, expected in [([1, 9, 21], (9, 12), (0, 1)),
                                      ([10, 18, 25], (25, 29), (0, 2))]:
            with self.subTest(dates=dates):
                rows = {sid: dict.fromkeys(map(str, range(1, 32)), 'off') for sid in ('a', 'b')}
                for day in dates:
                    rows['a'][str(day)] = 'overtime'
                old, new = map(str, move)
                rows['a'][new], rows['b'][old], rows['b'][new] = 'early', 'early', 'overtime'
                improved = polish(p, rows, 1)
                self.assertEqual(three_shift_totals(p, improved), expected)
                self.assertEqual(improved['a'][new], 'overtime')
                self.assertEqual(improved['b'][old], 'overtime')
                p['locked'] = {'a': {int(old): 'overtime'}}
                self.assertEqual(polish(p, rows, 1), rows)
                p['locked'] = {}

    def test_local_and_published_compare_worst_then_second_then_rolling_windows(self):
        def candidate(scores, rolling):
            return {'allocation': {'overtimeSpacingProfile': scores, 'overtimeDistributionPenalty': rolling}}
        results = [candidate([1, 1, 1], 9), candidate([2, 0, 0], 9),
                   candidate([2, 1, 0], 0), candidate([2, 1, 0], 1)]
        results.extend([candidate([3, 0, 0], 3), candidate([3, 0, 0], 3), candidate([3, 0, 0], 0)])
        for r, empty, short in zip(results[-3:], (0, 0, 1), (0, 2, 0)):
            r['allocation'].update(overtimeEmptyThirds=empty, overtimeShortGaps=short)
        ranks = [rank(r) for r in results]
        script = 'console.log(JSON.stringify(' + json.dumps(results) + '.map(require("./public/creation-workflow.js").rank)))'
        local = json.loads(subprocess.check_output(['node', '-e', script], cwd=Path(__file__).resolve().parents[2]))
        self.assertEqual(ranks, local)
        self.assertTrue(all(a < b for a, b in zip(ranks, ranks[1:])))

    def test_new_policy_and_existing_table_use_same_score(self):
        raw, _ = exchange_fixture()
        raw.update(staffingTargetFirst=True, abDistribution=True, overtimeSpacing=True, overtimeDistribution=True)
        r = dispatch({'input': raw, 'seconds': 4, 'qualityFirst': True})
        self.assertEqual(r['status'], 'OPTIMAL')
        self.assertEqual(r['optimizationPolicy'], 'quality-first-23')
        self.assertEqual(rank(r), initial_rank(raw, normalize(raw), r['assignments']))
        self.assertEqual(r['allocation']['overtimeSpacingProfile'], [0])
        self.assertEqual(dispatch({'input': dict(raw, overtimeSpacing=1)})['status'], 'INVALID_INPUT')
