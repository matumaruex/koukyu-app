"""仮配分を変えられない探索と、同じ合計での最少差を区別する。"""
import unittest
from copy import deepcopy
from itertools import product

from solver.allocation import metrics, overtime_scales
from solver.background_normal import compare
from solver.input_data import normalize
from solver.overtime_preference import fixed_total_lower_bound
from solver.service import dispatch
from solver.tests import test_overtime_gap_tiers as gap
from solver.validator import validate


class OvertimeProofScopeTests(unittest.TestCase):
    def fixture(self):
        raw, rows = gap.OvertimeGapTests().fixture([1, 5, 9])
        raw['locked'] = deepcopy(rows)
        for sid in ('s0', 's1', 's2'):
            for d in ('1', '5', '9'):
                del raw['locked'][sid][d]
        other = deepcopy(rows)
        for d, sid in [('5', 's1'), ('9', 's2')]:
            other['s0'][d], other[sid][d] = 'off', 'overtime'
        return raw, rows, other

    def test_better_distribution_despite_fixed_plan_proof(self):
        raw, rows, other = self.fixture()
        for table, balance in [(rows, 3), (other, 0)]:
            self.assertEqual(validate(raw, table), [])
            m = metrics(normalize(raw), table)
            self.assertEqual((m['overtimeTotal'], m['overtimeBalance']), (3, balance))
        for options in [{}, dict(improvementPass=True, compareInitial=True),
                        dict(resume=dict(stage='conditions', plannedOvertime=dict(s0=3, s1=0, s2=0)))]:
            with self.subTest(options=options):
                r = dispatch(dict(input=raw, seconds=3, qualityFirst=True, initialAssignments=rows, **options))
                self.assertTrue(r['allocation']['fixedOvertimeDistribution'])
                f = r['overtimeFairness']
                self.assertEqual((f['balance'], f['arithmeticLowerBound']), (3, 0))
                self.assertEqual(f['scope'], 'FIXED_OVERTIME_BY_STAFF')
                self.assertTrue(f['fixedDistributionMinimumProven'])
                self.assertFalse(f['minimumSpreadProven'])
                self.assertFalse(r['search']['majorQualityReady'])
        for options in [{}, dict(initialAssignments=other)]:
            r = dispatch(dict(input=raw, seconds=3, qualityFirst=True, **options))
            f = r['overtimeFairness']
            self.assertEqual(f['scope'], 'FIXED_OVERTIME_TOTAL')
            self.assertTrue(f['minimumSpreadProven'])
            self.assertEqual(f['balance'], f['arithmeticLowerBound'])

    def test_user_exact_counts_are_not_temporary(self):
        raw, rows, _ = self.fixture()
        for st, count in zip(raw['staff'], (3, 0, 0)):
            st['overtimeExact'] = count
        r = dispatch(dict(input=raw, seconds=3, qualityFirst=True))
        self.assertEqual(r['assignments'], rows)
        f = r['overtimeFairness']
        self.assertTrue(f['minimumSpreadProven'])
        self.assertEqual(f['arithmeticLowerBound'], 3)
        self.assertEqual(f['idealSpread'], 3)

    def test_lower_bound_matches_exhaustive_integer_counts(self):
        raw, _, _ = self.fixture()
        raw['staff'][0]['overtimeExact'] = 2
        raw['staff'][1]['overtimePreference'] = 2
        raw['staff'][2]['monthlyDaysOff'] = 9
        raw['requests'] = {'s2': list(range(1, 15))}
        p = normalize(raw)
        expected = {}
        for b, c in product(range(7), range(6)):
            scores = (200, 100 * b - 200, 129 * c)
            total = 2 + b + c
            expected[total] = min(expected.get(total, 9999), max(scores) - min(scores))
        for total, best in expected.items():
            self.assertEqual(fixed_total_lower_bound(p, overtime_scales(p), total), best)

    def test_old_fixed_proof_does_not_win_tie(self):
        old = dict(status='FEASIBLE', allocation=dict(fixedOvertimeDistribution=True),
                   overtimeFairness=dict(minimumSpreadProven=True, balance=1))
        unknown = dict(old, overtimeFairness=dict(minimumSpreadProven=False))
        self.assertEqual(compare(old, unknown), 0)
        old['overtimeFairness'].update(scope='FIXED_OVERTIME_TOTAL', arithmeticLowerBound=0)
        self.assertEqual(compare(old, unknown), 0)
        old['overtimeFairness']['arithmeticLowerBound'] = 1
        self.assertLess(compare(old, unknown), 0)
