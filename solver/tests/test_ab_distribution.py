"""月間のA・B比率と10日間の集中を、希望・固定・日別人数を保って改善する。"""
import unittest
from collections import Counter
from copy import deepcopy

from solver.ab_distribution import penalty, polish
from solver.allocation import ab_ratio_report
from solver.background_normal import rank
from solver.input_data import normalize
from solver.service import dispatch, initial_rank
from solver.tests.test_monthly_allocation import exchange_fixture


class AbDistributionTests(unittest.TestCase):
    def test_ten_a_zero_b_can_be_balanced_with_same_day_exchanges(self):
        raw = {'year': 2026, 'month': 2, 'staff': [{'id': sid, 'type': 'full'} for sid in ('a','b')],
               'locked': {'a': {'1': 'early'}}, 'shiftRequests': {'b': {'6': 'late'}}}
        p = normalize(raw)
        rows = {sid: {str(d): 'off' for d in range(1, 29)} for sid in ('a', 'b')}
        for day in range(1, 21, 2):
            rows['a'][str(day)] = 'early'
        for day in (1, 3, 5, 6, 7, 9, 11, 13, 15, 17):
            rows['b'][str(day)] = 'early' if day in (15, 17) else 'late'
        original = deepcopy(rows)
        after = polish(p, rows, 1)
        report = ab_ratio_report(p, after)
        self.assertEqual(report['deviationTotal'], 0)
        for row in report['byStaff'].values():
            self.assertEqual((row['early'], row['late']), (6, 4))
        self.assertEqual(rows, original)
        self.assertEqual(after['a']['1'], 'early')
        self.assertEqual(after['b']['6'], 'late')
        for day in rows['a']:
            self.assertEqual(sorted(r[day] for r in rows.values()), sorted(r[day] for r in after.values()))

    def test_first_day_exchange_respects_history_and_fixed_days(self):
        raw = {'year': 2026, 'month': 2, 'staff': [{'id': sid, 'type': 'full'} for sid in ('a','b')],
               'history': {'b': ['off'] * 3 + ['overtime', 'early']},
               'shiftRequests': {'b': {'2': 'late'}}, 'locked': {'a': {'3':'early'}}}
        rows = {sid: {str(d): shift if d <= 3 else 'off' for d in range(1,29)}
                for sid,shift in (('a','early'),('b','late'))}
        self.assertEqual(polish(normalize(raw), rows, 1)['b']['1'], 'early')
        raw['staff'][1]['noThreeEarly'] = True
        self.assertEqual(polish(normalize(raw), rows, 1), rows)

    def test_monthly_imbalance_is_checked_even_without_ten_day_clustering(self):
        p = normalize({'year': 2026, 'month': 2, 'staff': [{'id': s, 'type': 'full'} for s in ('a','b')]})
        rows = {s: {str(d): work if d in (1, 19) else 'off' for d in range(1, 29)}
                for s, work in (('a','early'),('b','late'))}
        self.assertEqual(penalty(p, rows), 0)
        self.assertEqual(ab_ratio_report(p, polish(p, rows, 1))['deviationTotal'], 0)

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
