"""10日窓の集中だけを減らし、元の勤務条件と同点時の配置を保つ。"""
import unittest
from collections import Counter
from copy import deepcopy

from solver.ab_distribution import penalty, polish
from solver.background_normal import rank
from solver.input_data import normalize
from solver.service import dispatch, initial_rank
from solver.tests.test_monthly_allocation import exchange_fixture


class AbDistributionTests(unittest.TestCase):
    def test_windows_preserve_daily_and_monthly_counts_and_wishes(self):
        staff = [{'id': sid, 'type': 'full'} for sid in ('s0', 's1', 's2')]
        staff[2]['dayShiftType'] = 'early'
        p = normalize({'year': 2026, 'month': 2, 'staff': staff,
                       'locked': {'s0': {'7': 'early'}}, 'shiftRequests': {'s1': {'9': 'late'}}})
        rows = {s['id']: {str(d): 'off' for d in range(1, 29)} for s in staff}
        for d in range(5, 25):
            rows['s0'][str(d)], rows['s1'][str(d)] = ('early', 'late') if d < 15 else ('late', 'early')
        rows['s2']['15'] = 'early'
        original = deepcopy(rows)
        after = polish(p, rows, 1)
        self.assertLess(penalty(p, after), penalty(p, rows))
        self.assertEqual(rows, original)
        self.assertEqual(after['s2'], rows['s2'])
        self.assertEqual(after['s0']['7'], 'early')
        self.assertEqual(after['s1']['9'], 'late')
        for sid in rows:
            self.assertEqual(Counter(after[sid].values()), Counter(rows[sid].values()))
            self.assertEqual([d for d in rows[sid] if rows[sid][d] == 'off'],
                             [d for d in after[sid] if after[sid][d] == 'off'])
        for d in rows['s0']:
            self.assertEqual(sorted(row[d] for row in rows.values()), sorted(row[d] for row in after.values()))
        self.assertEqual(polish(p, after, 1), after)

    def test_normal_request_and_baseline_rank(self):
        raw, _ = exchange_fixture()
        raw.update(abDistribution=True, staffingTargetFirst=True)
        result = dispatch({'input': raw, 'seconds': 4, 'qualityFirst': True})
        self.assertEqual(result['status'], 'OPTIMAL')
        self.assertEqual(result['optimizationPolicy'], 'quality-first-21')
        self.assertEqual(initial_rank(raw, normalize(raw), result['assignments']), rank(result))
        self.assertEqual(result['allocation']['abDistributionPenalty'], rank(result)[-1])
        raw['abDistribution'] = 'yes'
        self.assertEqual(dispatch({'input': raw})['status'], 'INVALID_INPUT')
