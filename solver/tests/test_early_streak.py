"""職員別のA・A残の3連続禁止と期間境界。"""
import unittest

from solver.engine import solve
from solver import ab_distribution, overtime_spacing
from solver.input_data import normalize
from solver.service import check_resume
from solver.validator import validate, is_rule_exception
from solver.tests.test_night_rest import roomy_fixture


class EarlyStreakTests(unittest.TestCase):
    def test_resume_preserves_the_staff_selection_and_checks_its_type(self):
        data = {'stage': 'conditions', 'noThreeEarlyStaff': ['s0', 's2']}
        self.assertEqual(check_resume(data, True)['noThreeEarlyStaff'], ['s0', 's2'])
        for invalid in ('s0', [True], ['']):
            with self.assertRaises(ValueError):
                check_resume(dict(data, noThreeEarlyStaff=invalid), True)

    def test_polish_cannot_move_an_early_or_overtime_into_a_boundary_streak(self):
        raw = {'year': 2026, 'month': 2, 'staff': [
            {'id': sid, 'type': 'full', 'canOvertime': True} for sid in ('a', 'b')],
            'history': {'a': ['off'] * 3 + ['early', 'early']}}
        for polish in (ab_distribution.polish, overtime_spacing.polish):
            with self.subTest(polish=polish.__module__):
                rows = {sid: dict.fromkeys(map(str, range(1, 29)), 'off') for sid in ('a', 'b')}
                if polish == ab_distribution.polish:
                    for d in range(1, 11):
                        rows['a'][str(d)], rows['b'][str(d)] = 'late', 'early'
                    for d in (14, 16, 18, 20, 22):
                        rows['a'][str(d)], rows['b'][str(d)] = 'early', 'late'
                    raw['locked'] = {sid: {d: s for d, s in row.items() if d not in ('1', '20')}
                                     for sid, row in rows.items()}
                else:
                    raw['locked'] = {}
                    rows['a'].update({'1': 'late', '14': 'overtime', '17': 'overtime'})
                    rows['b'].update({'1': 'overtime', '14': 'late'})
                raw['staff'][0]['noThreeEarly'] = False
                self.assertNotEqual(polish(normalize(raw), rows, 1)['a']['1'], 'late')
                raw['staff'][0]['noThreeEarly'] = True
                self.assertEqual(polish(normalize(raw), rows, 1), rows)

    def test_model_counts_overtime_and_keeps_rule_in_drafts(self):
        raw = roomy_fixture()
        staff = raw['staff'][0]
        raw['requiredStaff'] = [0, 0, 0]
        raw['history']['s0'][-2:] = ['early', 'overtime']
        raw['locked'] = {'s0': {'1': 'early'}}
        result = solve(raw, seconds=5, optimize=False)
        self.assertIn(result['status'], ('OPTIMAL', 'FEASIBLE'))
        staff['noThreeEarly'] = True
        for draft in (False, True):
            result = solve(raw, seconds=5, optimize=False, allow_staffing_shortfall=draft,
                           allow_rule_exceptions=draft)
            self.assertEqual(result['status'], 'INFEASIBLE')
            self.assertNotIn('assignments', result)
        raw['locked']['s0']['1'] = 'late'
        raw['locked']['s0'].update({'2': 'early', '3': 'overtime'})
        result = solve(raw, seconds=5, optimize=False)
        self.assertIn(result['status'], ('OPTIMAL', 'FEASIBLE'))
        self.assertNotIn(result['assignments']['s0']['4'], ('early', 'overtime'))
        self.assertEqual(validate(raw, result['assignments']), [])
        raw['shiftRequests'] = {'s0': {'4': 'early'}}
        self.assertEqual(solve(raw, seconds=5, optimize=False)['status'], 'INFEASIBLE')

    def test_manual_validation_reports_third_day_only_for_selected_staff(self):
        raw = roomy_fixture()
        raw['staff'][0]['noThreeEarly'] = True
        row = {d: 'off' for d in range(1, 29)}
        row.update({1: 'early', 2: 'late', 3: 'early', 4: 'overtime', 5: 'early',
                    8: 'overtime', 9: 'early', 10: 'early', 26: 'early', 27: 'early', 28: 'overtime'})
        table = {st['id']: dict(row) for st in raw['staff']}
        raw['history']['s0'] = ['early', 'early', 'early', 'overtime', 'early']
        errors = [e for e in validate(raw, table) if e['code'] == 'three_early']
        self.assertEqual([(e['staff'], e['day']) for e in errors],
                         [('s0', d) for d in (1, 5, 10, 28)])
        self.assertFalse(any(is_rule_exception(normalize(raw), e) for e in errors))
        raw['staff'][0]['noThreeEarly'] = 1
        with self.assertRaises(ValueError):
            normalize(raw)
