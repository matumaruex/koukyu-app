"""同じ入力で探索順だけを反転し、同点の選択と避けられない負担を区別する。"""
from copy import deepcopy
import unittest
from unittest.mock import patch

from solver.input_data import normalize
from solver.overtime_retry import alternatives
from solver.service import dispatch, initial_rank
from solver.tests.test_interval_spacing import FLAGS
from solver.validator import validate


DAYS = range(1, 31)
SLOTS = (3, 7, 11, 15, 19, 23)


def fixture():
    raw = dict(FLAGS, year=2026, month=9, requiredStaff=[0, 0, 0], maxReducedSundays=0,
               staff=[], history={}, locked={}, maxConsecutiveOff=3)
    # 夜勤の3人は全日固定。日勤の対称性に影響しない。
    for i in range(3):
        sid = f'n{i}'
        raw['staff'].append(dict(id=sid, type='full', nightShiftType='all',
                                 monthlyDaysOff=10, fixedDaysOff=True))
        pattern = ['night', 'nightOff', 'off']
        raw['locked'][sid] = {str(d): pattern[(d - 1 - i) % 3] for d in DAYS}
        raw['history'][sid] = [pattern[(d - 1 - i) % 3] for d in range(-4, 1)]
    return raw


def daytime(adjust=False):
    raw = fixture()
    raw['dailyRequiredStaff'] = {'16': [7, 7 if adjust else 6, 2]}
    for i in range(7 if adjust else 6):
        sid = f's{i}'
        raw['staff'].append(dict(id=sid, type='full', nightShiftType='none', monthlyDaysOff=10,
                                 fixedDaysOff=True, canOvertime=not adjust,
                                 dayShiftType='both' if adjust else 'early'))
        pattern = ['early', 'late' if adjust else 'early', 'off']
        if i == 6:
            pattern = ['late', 'early', 'off']
        raw['locked'][sid] = {str(d): pattern[(d - 1) % 3] for d in DAYS if d != 16}
        raw['history'][sid] = ['off'] * 5
    return raw


class SearchOrderTests(unittest.TestCase):
    def both_orders(self, request):
        original = deepcopy(request)
        results = []
        # 乱数の偶然や特定の職員IDに依存せず、同じseedで2通りの順を試す。
        for reorder in (lambda values: None, list.reverse):
            with patch('solver.search_order.shuffle', reorder):
                results.append(dispatch(request))
            self.assertEqual(request, original)
        return results

    def create(self, raw):
        results = self.both_orders(dict(input=raw, seconds=10, qualityFirst=True,
                                        allowStaffingShortfall=True, allowRuleExceptions=True))
        rows = [result['assignments'] for result in results]
        p = normalize(raw)
        self.assertEqual(initial_rank(raw, p, rows[0]), initial_rank(raw, p, rows[1]))
        return rows

    def test_equivalent_overtime_workers(self):
        raw = daytime()
        workers = set()
        for rows in self.create(raw):
            self.assertEqual(validate(raw, rows), [])
            assigned = [sid for sid, row in rows.items() if row['16'] == 'overtime']
            self.assertEqual(len(assigned), 1)
            workers.update(assigned)
        self.assertEqual(len(workers), 2)

    def test_one_shortage_on_six_equivalent_days(self):
        raw = fixture()
        raw['staff'].append(dict(id='p', type='part', startTime='09:00', endTime='15:00',
                                 monthlyDaysOff=10, fixedDaysOff=True, maxConsecutive=6))
        raw['history']['p'] = ['part', 'off', 'part', 'off', 'part']
        rest = {1, 5, 9, 13, 17, 21, 25, 27, 29}
        raw['locked']['p'] = {str(d): 'off' if d in rest else 'part' for d in DAYS if d not in SLOTS}
        raw['dailyRequiredStaff'] = {str(d): [0, 1, 0] for d in SLOTS}
        missing = set()
        for rows in self.create(raw):
            errors = validate(raw, rows)
            self.assertEqual([e['code'] for e in errors], ['coverage'])
            self.assertIn(errors[0]['day'], SLOTS)
            missing.add(errors[0]['day'])
        self.assertEqual(len(missing), 2)

    def test_minimum_adjustment_changes_partner_only_when_possible(self):
        raw = daytime(adjust=True)
        before = deepcopy(raw['locked'])
        for i in range(7):
            before[f's{i}']['16'] = 'late' if i == 6 else 'early'
        self.assertEqual(validate(raw, before), [])
        specified = {'s6': {'16': 'early'}}

        def partners():
            request = dict(action='adjust', input=raw, previousInput=deepcopy(raw),
                           baseAssignments=before, adjustments=specified)
            for result in self.both_orders(request):
                self.assertTrue(result['minimumChangesProven'])
                self.assertEqual(result['changeCount'], 2)
                self.assertEqual(validate(dict(raw, adjustments=specified), result['assignments']), [])
                worse = {c['staff'] for c in result['personalChanges'] if c['worse']} - {'s6'}
                self.assertEqual(len(worse), 1)
                yield worse.pop()

        self.assertEqual(len(set(partners())), 2)
        for i in (0, 1, 3, 4, 5):
            raw['locked'][f's{i}']['16'] = 'early'
        self.assertEqual(list(partners()), ['s2', 's2'])

    def test_retry_cutoff_shuffles_ties_but_keeps_priority(self):
        p = normalize(daytime())
        counts = dict(s0=3, s1=3, s2=3, s3=3, s4=4, s5=2)
        with patch('solver.search_order.shuffle', list.reverse):
            pairs = alternatives(p, counts, [dict(code='coverage', day=16)])
        self.assertEqual(pairs, [('s3', 's4'), ('s2', 's4')])
