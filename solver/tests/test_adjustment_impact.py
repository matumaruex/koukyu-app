"""架空の11/16〜12/15。変更数の証明、個人の負担と、配る前だけの別案を照合する。"""
import unittest
from collections import Counter
from copy import deepcopy
from time import monotonic
from unittest.mock import patch

from solver.adjustment_impact import refine, personal_changes
from solver.input_data import normalize
from solver.service import dispatch
from solver.tests.test_interval_spacing import FLAGS
from solver.validator import validate


def adjustment(overtime=None, move_to=16):
    raw = dict(FLAGS, year=2026, month=11, staff=[], history={}, maxConsecutiveOff=3,
               requiredStaff=[4, 6, 4] if overtime else [3, 4, 3], dailyRequiredStaff={},
               maxReducedSundays=0, maxExtraOffSpread=0)
    rows = {}
    for i, sid in enumerate('ABCDEFGHIJKL' if overtime else 'ABCDEFGHI'):
        pattern = ('night', 'nightOff', 'off') if i < 3 else ('early', 'late', 'off')
        rows[sid] = {str(j + 1): pattern[(i + j) % 3] for j in range(30)}
        raw['history'][sid] = list(rows[sid].values())[-7:]
        raw['staff'].append(dict(id=sid, type='full', nightShiftType='all' if i < 3 else 'none',
                                 monthlyDaysOff=10, fixedDaysOff=True, maxConsecutive=3, noThreeEarly=True,
                                 canOvertime=sid in (overtime or {})))
    if overtime:
        for sid, dates in overtime.items():
            for d in dates:
                rows[sid][str(d)] = 'overtime'
                raw['dailyRequiredStaff'][str(d)] = [4, 6, 5]
        specify = {'4': 'early', str(move_to): 'overtime'}
    else:
        specify = {'1': 'early', '4': 'early'}
        for d in specify:
            rows['D'][d], rows['E'][d] = rows['E'][d], rows['D'][d]
    assert not validate(raw, rows)
    return dict(action='adjust', input=raw, previousInput=deepcopy(raw), baseAssignments=rows,
                adjustments={'D': specify}, seconds=15)


OVERTIME = {'D': [1, 4], 'G': [7, 16], 'J': [22, 25]}


class PersonalImpact(unittest.TestCase):
    def check_table(self, req, result, size):
        before, after = req['baseAssignments'], result['assignments']
        actual = {(s, int(d)) for s, row in before.items() for d in row if row[d] != after[s][d]}
        self.assertEqual(len(actual), size)
        self.assertEqual(result['changeCount'], size)
        self.assertEqual({(c['staff'], c['day']) for c in result['differences']}, actual)
        self.assertEqual(validate(dict(req['input'], adjustments=req['adjustments']), after), [])
        self.assertEqual(result['balanceAfter']['surplusTotal'], 0)

    def test_same_four_cells_without_moving_ab_bias(self):
        req = adjustment()
        for seed in (1, 2):
            out = dispatch(dict(req, seed=seed, allowWider=True))
            self.check_table(req, out, 4)
            self.assertTrue(out['minimumChangesProven'])
            self.assertEqual(out['balanceAfter']['abDeviation'], 0)
            self.assertEqual({c['staff'] for c in out['differences']}, {'D', 'E'})
            self.assertNotIn('alternative', out)

    def test_fixed_partner_does_not_hide_individual_loss(self):
        req = adjustment()
        req['input']['locked'] = {'E': {'4': 'early'}}
        out = dispatch(req)
        self.check_table(req, out, 4)
        self.assertEqual(out['assignments']['E']['4'], 'early')
        self.assertTrue(any(c['staff'] == 'G' and c['before'] == '10:10' and c['worse']
                            for c in out['personalChanges']))

    def test_two_automatic_changes_can_move_together_without_adding_a_person(self):
        req = adjustment()
        raw = dict(req['input'], adjustments=req['adjustments'])
        p = normalize(raw)
        before = req['baseAssignments']
        first = deepcopy(before)
        # 最少案でGに2日とも集中。片方だけEに移すと変更人数が2人から3人になる。
        for d in ('1', '4'):
            first['D'][d], first['G'][d] = first['G'][d], first['D'][d]
        self.assertEqual(validate(raw, first), [])
        self.assertTrue(any(c['staff'] == 'G' and c['worse'] for c in personal_changes(p, before, first)))
        best, _ = refine(raw, p, before, first, monotonic() + 1, False)
        self.assertEqual(validate(raw, best), [])
        self.assertFalse(any(c['worse'] for c in personal_changes(p, before, best)))
        self.assertEqual({(sid, d) for sid in best for d in best[sid] if best[sid][d] != before[sid][d]},
                         {(sid, d) for sid in ('D', 'E') for d in ('1', '4')})

    def test_opt_in_does_not_replace_the_minimum_or_copy_its_proof(self):
        req = adjustment(OVERTIME)
        original = deepcopy(req)
        minimum = dispatch(req)
        self.assertNotIn('alternative', minimum)
        self.assertLess(minimum['balanceAfter']['overtimeCrowding'], minimum['balanceBefore']['overtimeCrowding'])
        bad = minimum['personalChanges'][0]
        self.assertTrue(bad['worse'])
        self.assertEqual((bad['staff'], bad['label'], bad['before'], bad['after']),
                         ('G', '残業の最短間隔', '9日（1組）', '3日（1組）'))
        out = dispatch(dict(req, allowWider=True))
        self.check_table(req, out, 4)
        self.assertEqual(out['assignments'], minimum['assignments'])
        self.assertTrue(out['minimumChangesProven'])
        alt = out['alternative']
        self.check_table(req, alt, 6)
        self.assertEqual(alt['status'], 'FEASIBLE')
        self.assertFalse(alt['minimumChangesProven'])
        self.assertNotIn('alternative', alt)
        self.assertFalse(any(c['worse'] for c in alt['vsMinimum']))
        self.assertTrue(any(c['better'] and c['staff'] == 'G' for c in alt['vsMinimum']))
        for sid, gap in zip('DGJ', [15, 15, 21]):
            row = alt['assignments'][sid]
            self.assertEqual(Counter(row.values()), Counter(req['baseAssignments'][sid].values()))
            a, b = sorted(int(d) for d, shift in row.items() if shift == 'overtime')
            self.assertEqual(b - a, gap)
        self.assertEqual(original, req)

    def test_no_alternative_on_timeout_or_new_burden(self):
        req = adjustment(OVERTIME)
        with patch('solver.adjustment_impact.monotonic', return_value=float('inf')):
            out = dispatch(dict(req, allowWider=True))
        self.check_table(req, out, 4)
        self.assertNotIn('alternative', out)
        req = adjustment({'D': [4, 7], 'G': [1, 19], 'J': [13, 28]}, 19)
        out = dispatch(dict(req, allowWider=True))
        self.check_table(req, out, 4)
        self.assertNotIn('alternative', out)

    def test_no_reallocation_when_only_moving_overtime_to_someone_else_can_fill_the_day(self):
        req = adjustment()
        raw, rows = req['input'], req['baseAssignments']
        raw['staff'][3]['canOvertime'] = raw['staff'][5]['canOvertime'] = True
        raw['dailyRequiredStaff'] = {'28': [3, 4, 4]}
        raw['excludedShifts'] = {'D': {'29': ['overtime'], '30': ['overtime']}}
        rows['D']['28'] = 'overtime'
        raw['locked'] = {sid: {d: s for d, s in row.items() if int(d) <= 27} for sid, row in rows.items()}
        req.update(previousInput=deepcopy(raw), adjustments={'D': {'28': 'off'}}, allowWider=True)
        self.assertEqual(validate(raw, rows), [])
        out = dispatch(req)
        self.assertEqual(out['status'], 'INFEASIBLE')
        self.assertNotIn('assignments', out)
        self.assertNotIn('alternative', out)
