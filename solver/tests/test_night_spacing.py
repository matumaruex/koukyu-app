"""夜勤の仕上げ：後半に寄った夜勤を、回数・日別人數・希望を保って前へ均す。すべて架空データ。"""
import unittest
from collections import Counter
from copy import deepcopy

from solver.input_data import normalize
from solver.night_distribution import report, gap_excess, gap_stale
from solver.night_spacing import polish
from solver.validator import validate


def build(nights, priority, wishes=None):
    rows = {f's{i}': {} for i in range(6)}
    for i, days in enumerate(nights):
        row = rows[f's{i}']
        for d in range(1, 32):
            row[str(d)] = 'off'
        for d in days:
            row[str(d)] = 'night'
            if d < 31:
                row[str(d + 1)] = 'nightOff'
        for d in range(1, 32):
            if (row[str(d)] == 'off' and (d + i) % 5 and d not in days
                    and (d - 1) not in days and (d - 2) not in days):
                row[str(d)] = 'early' if i % 2 == 0 else 'late'
    staff = []
    for i in range(6):
        offs = sum(1 for v in rows[f's{i}'].values() if v == 'off')
        staff.append({'id': f's{i}', 'type': 'full', 'nightShiftType': 'all',
                      'monthlyDaysOff': offs, 'maxConsecutive': 6,
                      'nightRemainderPriority': i == priority})
    raw = {'year': 2026, 'month': 10, 'requiredStaff': [0, 0, 0],
           'maxReducedSundays': 0, 'nightDistribution': True,
           'staff': staff, 'fairnessExcludedStaff': list(rows),
           'history': {sid: ['off'] * 7 for sid in rows}}
    if wishes:
        raw['shiftRequests'] = wishes
    return raw, rows


def score(p, rows):
    rep = report(p, rows)
    return rep, sum(10 * r['penalty'] + r['gapExcess'] for r in rep['byStaff'].values())


class GapMeasureTests(unittest.TestCase):
    def test_back_loaded_pattern_is_flagged(self):
        # 先頭10日が空で残りに均等に入る形は、窓ペナルティ0でも間隔の超過で拾う。
        self.assertEqual(gap_excess([11, 15, 20, 26, 31], 31), 4)
        self.assertEqual(gap_stale([11, 15, 20, 26, 31], 31), 3)
        self.assertEqual(gap_excess([1, 4, 16, 22, 27], 31), 5)
        self.assertEqual(gap_excess([3, 8, 13, 19, 24], 31), 1)
        self.assertEqual(gap_excess([], 31), 0)
        self.assertEqual(gap_stale([], 31), 0)


class NightSpacingTests(unittest.TestCase):
    def test_back_loaded_nights_are_spread_forward(self):
        # s0 は 11,15,20,26,31（先頭10日が空）。15・20 は希望勤務で動かせない。
        raw, rows = build([[11, 15, 20, 26, 31], [3, 7, 13, 19, 24, 29],
                           [1, 5, 9, 17, 22], [2, 6, 12, 18, 25],
                           [4, 8, 14, 21, 28], [10, 16, 23, 27, 30]],
                          priority=1, wishes={'s0': {'15': 'night', '20': 'night'}})
        p = normalize(raw)
        before_rep, before_score = score(p, rows)
        self.assertEqual(before_rep['byStaff']['s0']['gapExcess'], 4)
        self.assertGreater(before_score, 0)
        original = deepcopy(rows)
        after = polish(p, rows, 5)
        self.assertEqual(rows, original)
        after_rep, after_score = score(p, after)
        self.assertLess(after_rep['byStaff']['s0']['nights'][0], 11)
        self.assertLess(after_score, before_score)
        self.assertLessEqual(after_rep['penalty'], before_rep['penalty'])
        # 回数・公休数・日別の夜勤人数は不変、希望勤務は保持、検証エラーは増えない。
        for sid in rows:
            self.assertEqual(Counter(after[sid].values())['night'],
                             Counter(rows[sid].values())['night'])
            self.assertEqual(Counter(after[sid].values())['off'],
                             Counter(rows[sid].values())['off'])
        for d in range(1, 32):
            self.assertEqual(sum(after[sid][str(d)] == 'night' for sid in rows), 1)
        self.assertEqual(after['s0']['15'], 'night')
        self.assertEqual(after['s0']['20'], 'night')
        hard = ('night_link', 'night_rest', 'request', 'shift_request', 'locked',
                'night_eligibility')
        self.assertEqual([e for e in validate(raw, after) if e['code'] in hard], [])
        self.assertLessEqual(len(validate(raw, after)), len(validate(raw, rows)))

    def test_even_table_is_returned_unchanged(self):
        raw, rows = build([[5, 11, 17, 23, 29], [3, 9, 15, 21, 27],
                           [1, 7, 13, 19, 25, 31], [2, 8, 14, 20, 26],
                           [4, 10, 16, 22, 28], [6, 12, 18, 24, 30]],
                          priority=2)
        p = normalize(raw)
        _, before_score = score(p, rows)
        self.assertEqual(before_score, 0)
        self.assertEqual(polish(p, rows, 5), rows)


if __name__ == '__main__':
    unittest.main()
