"""通常作成の公開版と画面版を、実装とは別に定めた順位・証明の期待値で照合する。"""
import json
from pathlib import Path
import subprocess
import unittest

from solver.background_normal import compare, proof, rank


def browser(pairs):
    script = """
    const flow = require('./public/creation-workflow.js');
    const pairs = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
    console.log(JSON.stringify(pairs.map(([a,b]) => [
      flow.rank(a), Math.sign(flow.compare(a,b)), flow.overtimeMinimumProven(a)
    ])));
    """
    return json.loads(subprocess.check_output(
        ['node', '-e', script], input=json.dumps(pairs), text=True, cwd=Path(__file__).resolve().parents[2]))


class RankContractTests(unittest.TestCase):
    def test_order_including_optional_profiles_and_legacy(self):
        # 順位の各位置が入れ替わると分かるよう、別々の値を使う。
        a = dict(periodSevereStaff=3, periodSevereReference=4, periodPreferenceReference=9,
                 nightSpread=13, staffingTargetFirst=True, surplusTotal=14, overtimeTotal=15,
                 overtimeBalance=16, overtimeSpread=99, commonExtraDaysOff=17,
                 overtimeSpacingProfile=[25, 26], extraOffSpread=18, fourOvertimePairs=19,
                 periodBalanceProfile=[20, 21], overtimeSpanDeficit=23, overtimeCrowding=24,
                 overtimeEmptySections=27, minor=28, overtimeEmptyThirds=29,
                 overtimeDistributionPenalty=30, overtimeShortGaps=31, abDistributionPenalty=32)
        r = dict(overtimeGapViolations=2, restExceptionCount=3, exceptionCount=4,
                 nightRemainderExceptions=5, restBalanceExceptions=6, isolatedWorkExceptions=7,
                 restStreakExceptions=8, staffingShortfallTotal=9, nightShortfallTotal=10,
                 overtimeCycleExcess=11, nightRestPreferences={'unmet': [{}] * 22}, allocation=a)
        expected = list(range(1, 33))
        expected[16] = -17
        old = dict(allocation=dict(overtimeTotal=2, overtimeSpread=3, surplusTotal=4, minor=5))
        cases = [
            (r, expected),
            (dict(r, allocation=dict(a, periodSevereStaff=2)), expected[:11]+[11]+expected[12:]),
            (dict(r, allocation=dict(a, periodPreferenceReference=21)), [0]+expected[1:11]+[0]+expected[12:]),
            (dict(r, allocation=dict(a, overtimeBalance=0)), expected[:15]+[0]+expected[16:]),
            (old, [0]*11+[2, 3, 4, 0, 5]),
        ]
        results = browser([(value, value) for value, _ in cases])
        for (value, order), (js_order, tie, _) in zip(cases, results, strict=True):
            self.assertEqual(rank(value), order)
            self.assertEqual(js_order, order)
            self.assertEqual(tie, 0)

    def test_proof_priority_and_scope_on_ties(self):
        total = dict(minimumSpreadProven=True, scope='FIXED_OVERTIME_TOTAL', arithmeticLowerBound=1, balance=1)
        fixed = dict(fixedOvertimeDistribution=True)
        priorities = [
            dict(status='DRAFT', solverStatus='OPTIMAL'),
            dict(preferencePriorityProven=True),
            dict(allocation=dict(minimumOvertimeProven=True)),
            dict(allocation=fixed, overtimeFairness=total),
            dict(shortfallProvenMinimum=True),
            dict(nightFairness=dict(minimumSpreadProven=True)),
        ]
        pairs = [(p, q, -1) for p, q in zip(priorities, priorities[1:]+[{}])]
        for index, value in enumerate(priorities):
            self.assertEqual(proof(value), [i == index for i in range(6)])
        for fair in [dict(total, scope='FIXED_OVERTIME_BY_STAFF'), dict(total, balance=3),
                     dict(total, balance=True), dict(total, arithmeticLowerBound=True),
                     dict(total, minimumSpreadProven='false'), dict(total, arithmeticLowerBound=-1, balance=-1),
                     dict(minimumSpreadProven=True, fixedDistributionMinimumProven=True)]:
            for allocation in [fixed, {}]:
                pairs.append((dict(allocation=allocation, overtimeFairness=fair), {}, 0))
        pairs.extend([
            (dict(allocation=fixed, overtimeFairness=dict(minimumSpreadProven=True)), {}, 0),
            (dict(overtimeFairness=dict(minimumSpreadProven=True)), {}, -1),
            (dict(overtimeFairness=dict(total, balance=0, arithmeticLowerBound=0)), {}, -1),
            (dict(status='OPTIMAL', exceptionCount=1), {}, 1),
        ])
        # 追加改善の許容件数は両方の表に候補側の同じ基準を適用する。
        m = dict(periodSevereStaff=1, periodSevereReference=3, periodPreferenceReference=1)
        candidate = dict(allocation=m, nightRestPreferences={'unmet': [{}]*3})
        previous = dict(allocation=dict(m, periodPreferenceReference=0), nightRestPreferences={'unmet': [{}]*3})
        pairs.append((candidate, previous, 0))
        results = browser([(a, b) for a, b, _ in pairs])
        for (a, b, expected), (_, js_sign, js_min) in zip(pairs, results, strict=True):
            with self.subTest(a=a, b=b):
                delta = compare(a, b)
                self.assertEqual((delta > 0) - (delta < 0), expected)
                self.assertEqual(js_sign, expected)
                self.assertEqual(js_min, proof(a)[3])
