"""途中の勤務を固定して、非負の予備判定をまとめて証明する。"""
import unittest
from unittest.mock import patch

from ortools.sat.python import cp_model
from solver.engine import _confirm_zero_exceptions
from solver.service import dispatch
from solver.tests.test_night_remainder import priority
from solver.tests.test_rest_balance import with_rest
from solver.validator import validate


def fixture():
    raw = with_rest(priority('s0'), ('s2', 's3'))
    raw.update(overtimeGapTiers=True, maxConsecutiveOff=3, maxExtraOffSpread=2)
    raw['staff'][0]['noConsecutiveRest'] = True
    raw['staff'][1]['avoidIsolatedWork'] = True
    rows = {}
    for i, st in enumerate(raw['staff']):
        sid = st['id']
        cycle = ['night', 'nightOff', 'off', 'off', 'early', 'early']
        if i == 0:
            cycle[3:5] = ['early', 'off']
        rows[sid] = {str(d): cycle[(d - 1 - i) % 6] for d in range(1, 32)}
        raw['history'][sid] = [cycle[(d - 1 - i) % 6] for d in range(-6, 1)]
    return raw, rows


class ZeroProofTests(unittest.TestCase):
    def test_current_model_is_checked_without_fixing_the_main_search(self):
        model = cp_model.CpModel()
        off = model.new_bool_var('off')
        x = {('s', 0, 'off'): off, ('s', 0, 'early'): off.Not()}
        rows = {'s': {'1': 'off'}}
        self.assertTrue(_confirm_zero_exceptions(model, x, rows, [1 - off], 1))
        self.assertFalse(_confirm_zero_exceptions(model, x, rows, [off], 1))
        model.add(off == 0)
        self.assertFalse(_confirm_zero_exceptions(model, x, rows, [1 - off], 1))
        self.assertEqual(cp_model.CpSolver().solve(model), cp_model.OPTIMAL)

    def test_unknown_is_not_a_proof(self):
        with patch.object(cp_model.CpSolver, 'solve', return_value=cp_model.UNKNOWN):
            self.assertFalse(_confirm_zero_exceptions(cp_model.CpModel(), {}, {}, [], 1))

    def test_same_minima_when_combined_check_succeeds_or_times_out(self):
        raw, rows = fixture()
        self.assertEqual(validate(raw, rows), [])
        raw['locked'] = rows
        req = dict(input=raw, seconds=6, qualityFirst=True, initialAssignments=rows,
                   allowStaffingShortfall=True, allowRuleExceptions=True)
        with patch('solver.engine._confirm_zero_exceptions', wraps=_confirm_zero_exceptions) as check:
            checked = dispatch(req)
        check.assert_called_once()
        self.assertEqual(checked['noConsecutiveRest']['seconds'], 0)
        self.assertEqual(checked['nightRemainder']['seconds'], 0)
        self.assertEqual(checked['restBalance']['seconds'], 0)
        with patch('solver.engine._confirm_zero_exceptions', return_value=False) as fallback:
            separate = dispatch(req)
        fallback.assert_called_once()
        for result in (checked, separate):
            self.assertEqual(result['assignments'], rows)
            for key in ('noConsecutiveRest', 'nightRemainder', 'restBalance', 'isolatedWork', 'restStreak'):
                self.assertTrue(result[key]['proven'])
                self.assertEqual(result[key].get('minimum', result[key].get('excess')), 0)

    def test_positive_exception_still_requires_minimization(self):
        raw, rows = fixture()
        raw['staff'][0]['avoidIsolatedWork'] = True
        raw['locked'] = rows
        with patch('solver.engine._confirm_zero_exceptions') as check:
            result = dispatch(dict(input=raw, seconds=6, qualityFirst=True, initialAssignments=rows,
                                   allowStaffingShortfall=True, allowRuleExceptions=True))
        self.assertEqual(check.call_count, 0)
        self.assertGreater(result['isolatedWork']['minimum'], 0)
        self.assertTrue(result['isolatedWork']['proven'])
