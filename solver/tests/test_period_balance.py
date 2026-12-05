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
