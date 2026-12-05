import unittest

from ortools.sat.python import cp_model

from solver.background_normal import allocation_rank
from solver.period_balance import WEIGHT, build, profile


class PeriodBalanceTests(unittest.TestCase):
    def test_each_shift_is_balanced_separately_even_when_combined_counts_are_even(self):
        days = 30
        staff = [{'id': sid, 'type': 'full', 'canOvertime': True, 'nightShiftType': 'all'} for sid in ('a', 'b')]
        p = {'days': days, 'staff': staff}
        rows = {s['id']: {str(d): 'off' for d in range(1, days+1)} for s in staff}
        for d in (2, 6, 10):
            rows['a'][str(d)] = 'night'
            rows['a'][str(d+15)] = 'overtime'
        people, cost = profile(p, rows)
        self.assertGreater(people[0], 0)
        model = cp_model.CpModel()
        flags = {(sid, d, shift): model.new_constant(int(row[str(d+1)] == shift))
                 for sid, row in rows.items() for d in range(days) for shift in ('night','overtime')}
        objective = build(model, days, flags, {shift: rows.keys() for shift in ('night','overtime')})
        solver = cp_model.CpSolver()
        self.assertEqual(solver.solve(model), cp_model.OPTIMAL)
        self.assertEqual(solver.value(objective), WEIGHT * cost)
        rows['a'].update({str(d): 'off' for d in range(1,31)})
        for d in (2, 12, 22):
            rows['a'][str(d)] = 'night'
            rows['a'][str(d+3)] = 'overtime'
        self.assertEqual(profile(p, rows), ([0,0,0,0], 0))

    def test_worst_staff_first_and_no_reward_for_worsening_other_staff(self):
        base = {'overtimeSpacingProfile': [0]}
        def rank(scores):
            return allocation_rank(dict(base, periodBalanceProfile=scores))
        self.assertLess(rank([2,2,1]), rank([3,0,0]))
        self.assertLess(rank([3,0,0]), rank([3,1,0]))

    def test_repeat_improvement_uses_the_original_reference(self):
        from unittest.mock import patch
        from solver.input_data import normalize
        from solver.night_preferences import report
        from solver.service import dispatch
        from solver.tests.test_background_parity import night_gap_tables

        raw, rows, _, _ = night_gap_tables()
        raw.update(periodBalance=True, requests={'A': [6, 12, 18, 24]})
        baseline = len(report(normalize(raw), rows)['unmet'])
        self.assertGreater(baseline, 1)
        payload = dict(input=raw, qualityFirst=True, improvementPass=True, initialAssignments=rows)
        with patch('solver.service.solve', return_value={'status': 'UNKNOWN'}) as solve:
            dispatch(payload)
            self.assertEqual(solve.call_args.args[0]['periodPreferenceReference'], baseline)
            raw['periodPreferenceReference'] = baseline - 1
            dispatch(payload)
            self.assertEqual(solve.call_args.args[0]['periodPreferenceReference'], baseline - 1)
            dispatch(dict(payload, improvementPass=False))
            self.assertNotIn('periodPreferenceReference', solve.call_args.args[0])

    def test_monthly_budget_is_shared_by_all_staff_and_matches_browser(self):
        from pathlib import Path
        from solver.background_normal import rank
        import json
        import subprocess

        def candidate(worst, unmet):
            return {'allocation': {'periodBalanceProfile': [worst, 0], 'overtimeSpacingProfile': [0],
                                   'periodPreferenceReference': 7},
                    'nightRestPreferences': {'unmet': [{}] * unmet}}

        cases = [candidate(worst, unmet) for worst, unmet in [(3, 7), (2, 8), (1, 9), (0, 11), (2, 7)]]
        scores = [rank(case) for case in cases]
        self.assertLess(scores[1], scores[0])
        self.assertLess(scores[1], scores[2])
        self.assertLess(scores[0], scores[3])
        self.assertLess(scores[4], scores[1])
        js = "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(r => require('./public/creation-workflow.js').rank(r))))"
        browser = subprocess.check_output(['node', '-e', js, json.dumps(cases)], cwd=Path(__file__).resolve().parents[2])
        self.assertEqual(scores, json.loads(browser))

    def test_polish_improves_two_staff_without_changing_shift_totals(self):
        from collections import Counter
        from solver.input_data import normalize
        from solver.period_balance import polish
        from solver.tests.test_overtime_fairness import overtime_fixture
        from solver.validator import validate

        raw, rows = overtime_fixture()
        raw.update(periodBalance=True, dailyRequiredStaff={}, locked={})
        for sid, dates in [('s0', (1,6,11)), ('s1', (19,24,29)), ('s2', ())]:
            rows[sid] = {str(d): 'overtime' if d in dates else 'off' for d in range(1,32)}
        raw['locked'] = {sid: {d:v for d,v in row.items() if sid not in ('s0','s1') or d not in ('6','24')}
                         for sid,row in rows.items()}
        p = normalize(raw)
        best = polish(p, rows, 1, lambda prev, candidate: not validate(raw,candidate))
        self.assertLess(profile(p,best)[0], profile(p,rows)[0])
        self.assertEqual(validate(raw,best), [])
        for sid in rows:
            self.assertEqual(Counter(rows[sid].values()), Counter(best[sid].values()))
        for day in rows['s0']:
            self.assertEqual(Counter(row[day] for row in rows.values()), Counter(row[day] for row in best.values()))
