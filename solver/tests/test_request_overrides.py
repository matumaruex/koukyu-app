"""希望勤務で指定した本人・日・勤務だけ、通常の勤務可否を上書きする。"""
from copy import deepcopy
import unittest

from solver.capacity_bounds import domains, shortage_bounds
from solver.engine import solve
from solver.input_data import normalize
from solver.night_remainder import plan
from solver.service import dispatch
from solver.tests.test_night_rest import roomy_fixture
from solver.validator import validate


def fixture():
    raw = roomy_fixture()
    raw['staff'] = raw['staff'][:8]
    raw['history'] = {st['id']: ['off'] * 7 for st in raw['staff']}
    raw.update(requiredStaff=[0, 0, 0], requestOverrides=True, overtimeCycleLimit=True,
               excludeNightFromConsecutive=True, overtimeGapTiers=True,
               shiftRequests={'s0': {'1': 'late', '3': 'overtime', '9': 'night'},
                              's1': {'1': 'early', '5': 'night'}})
    raw['staff'][0].update(dayShiftType='early', nightShiftType='none', canOvertime=False)
    raw['staff'][1].update(dayShiftType='late', nightShiftType='weekday')
    for st in raw['staff'][1:]:
        st['overtimeExact'] = 0
    return raw


class RequestOverrideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = fixture()
        cls.result = solve(cls.raw, seconds=8, optimize=False)
        assert cls.result['status'] in ('OPTIMAL', 'FEASIBLE'), cls.result
        cls.rows = cls.result['assignments']

    def test_one_day_only_and_fairness(self):
        self.assertFalse(validate(self.raw, self.rows))
        for sid, wishes in self.raw['shiftRequests'].items():
            for day, shift in wishes.items():
                self.assertEqual(self.rows[sid][day], shift)
        row = self.rows['s0']
        self.assertEqual([row[str(d)] for d in (9, 10, 11)], ['night', 'nightOff', 'off'])
        for k in ('late', 'overtime', 'night'):
            self.assertEqual(list(row.values()).count(k), 1)
        self.assertEqual(list(self.rows['s1'].values()).count('early'), 1)
        self.assertEqual(self.result['allocation']['overtimeTotal'], 1)
        self.assertNotIn('s0', self.result['allocation']['overtimeByStaff'])
        self.assertEqual(self.result['overtimeFairness']['arithmeticLowerBound'], 0)
        self.assertNotIn('s0', self.result['nightFairness']['byStaff'])
        self.assertEqual(sum(self.result['nightFairness']['byStaff'].values()), 27)
        self.assertEqual(self.result['nightFairness']['filledNights'], 28)
        self.assertEqual(self.result['nightFairness']['idealSpread'], 1)
        self.assertEqual(dispatch(dict(action='validate', input=self.raw, assignments=self.rows))['status'], 'VALID')

    def test_scope_and_removal(self):
        for day, shift, code in [('1', 'late', 'day_shift_eligibility'),
                                 ('3', 'overtime', 'overtime_eligibility'), ('9', 'night', 'night_eligibility')]:
            raw = deepcopy(self.raw)
            del raw['shiftRequests']['s0'][day]
            raw['locked'] = {'s0': {day: shift}}
            self.assertIn(code, {e['code'] for e in validate(raw, self.rows)})
            self.assertEqual(solve(raw, seconds=4, optimize=False)['status'], 'INFEASIBLE')
        legacy = dict(self.raw, requestOverrides=False)
        self.assertIn('night_eligibility', {e['code'] for e in validate(legacy, self.rows)})
        with self.assertRaises(ValueError):
            normalize(dict(self.raw, requestOverrides=1))

    def test_manual_exceptions_belong_to_the_edited_table_only(self):
        raw = deepcopy(self.raw)
        overrides = raw.pop('shiftRequests')
        raw.pop('requestOverrides')
        req = dict(action='validate', input=raw, assignments=self.rows)
        result = dispatch(dict(req, manualOverrides=overrides))
        self.assertEqual(result['status'], 'VALID', result['validationErrors'])
        # 取り消した1マスの条件だけが元に戻る。希望や通常計算には伝わらない。
        partial = deepcopy(overrides)
        del partial['s0']['3']
        errors = dispatch(dict(req, manualOverrides=partial))['validationErrors']
        self.assertEqual([(e['staff'], e['day'], e['code']) for e in errors],
                         [('s0', 3, 'overtime_eligibility')])
        self.assertEqual({e['code'] for e in dispatch(req)['validationErrors']},
                         {'overtime_eligibility', 'night_eligibility', 'day_shift_eligibility'})
        for action in ('adjust', 'solve'):
            self.assertEqual(dispatch(dict(req, action=action, manualOverrides=overrides))['status'], 'INVALID_INPUT')
        raw['staff'][1]['nightRemainderPriority'] = True
        self.assertEqual(plan(normalize(raw), manual_nights={9})['extras'], 27 % 7)

    def test_manual_exceptions_do_not_hide_other_errors(self):
        raw, rows = deepcopy(self.raw), deepcopy(self.rows)
        overrides = raw.pop('shiftRequests')
        raw['requests'] = {'s0': [3]}
        rows['s0']['4'] = overrides['s0']['4'] = 'overtime'
        rows['s0']['10'] = 'off'
        req = dict(action='validate', input=raw, assignments=rows, manualOverrides=overrides)
        errors = dispatch(req)['validationErrors']
        self.assertTrue({'request', 'adjacent_overtime', 'night_link'} <= {e['code'] for e in errors})
        for bad in ({'s0': {'3': 'early'}}, {'s0': {'0': 'night'}}, {'other': {}}, {'s1': []}):
            self.assertEqual(dispatch(dict(req, manualOverrides=bad))['status'], 'INVALID_INPUT')
        raw['staff'][0].update(type='part', startTime='09:00', endTime='17:00')
        self.assertEqual(dispatch(req)['status'], 'INVALID_INPUT')

    def test_domains_and_remainder(self):
        raw = deepcopy(self.raw)
        raw['staff'][1]['nightRemainderPriority'] = True
        p = normalize(raw)
        self.assertEqual((plan(p)['base'], plan(p)['extras']), divmod(27, 7))
        self.assertNotIn('localConflict', shortage_bounds(raw))
        for sid, day, shift in [(0, 1, 'late'), (0, 3, 'overtime'), (0, 9, 'night'),
                                (0, 10, 'nightOff'), (1, 5, 'night'), (1, 6, 'nightOff')]:
            self.assertEqual(domains(p, p['staff'][sid], day), {shift})
        self.assertFalse({'late', 'night', 'overtime'} & domains(p, p['staff'][0], 15))

    def test_other_rules_remain_mandatory(self):
        for wishes in [{'1': 'part'}, {'3': 'overtime', '4': 'overtime'},
                       {'3': 'overtime', '5': 'overtime'}, {'9': 'night', '11': 'early'},
                       {str(d): 'overtime' for d in range(1, 22, 3)}]:
            raw = deepcopy(self.raw)
            raw['shiftRequests']['s0'] = wishes
            with self.subTest(wishes=wishes):
                self.assertEqual(solve(raw, seconds=4, optimize=False)['status'], 'INFEASIBLE')
        raw = deepcopy(self.raw)
        raw['staff'][0].update(type='part', startTime='09:00', endTime='17:00')
        self.assertEqual(solve(raw, seconds=4, optimize=False)['status'], 'INFEASIBLE')
        raw = deepcopy(self.raw)
        raw['shiftRequests']['s1']['8'] = 'overtime'
        self.assertEqual(solve(raw, seconds=4, optimize=False)['status'], 'INFEASIBLE')

    def test_flexible_day_does_not_add_a_penalty(self):
        raw = deepcopy(self.raw)
        raw['staff'][0]['dayShiftFlexible'] = True
        result = solve(raw, seconds=6, optimize=False, allow_staffing_shortfall=True,
                       allow_rule_exceptions=True)
        self.assertIn(result['status'], ('FEASIBLE','OPTIMAL'))
        self.assertFalse(any(e['code'] == 'day_shift_eligibility' and e.get('day') == 1
                             for e in validate(raw, result['assignments'])))
