"""通常作成・追加改善の残業配分を、架空の勤務と独立検査で確認する。"""
import unittest
from copy import deepcopy

from solver.background_normal import rank
from solver.service import dispatch
from solver.tests.test_interval_spacing import FLAGS
from solver.tests.test_overtime_fairness import overtime_fixture
from solver.tests.test_rank_contract import browser
from solver.validator import validate


def roster():
    # 夜勤・明けは固定。3日ごとに通し勤務が3人必要な9日間を7人で分ける。
    raw, rows = overtime_fixture()
    days = range(2, 27, 3)
    raw.update(FLAGS, requiredStaff=[1, 0, 1], dailyRequiredStaff={str(d): [4, 3, 4] for d in days})
    for i in range(4):
        sid = f't{i}'
        raw['staff'].append(dict(raw['staff'][0], id=sid))
        raw['history'][sid] = ['off'] * 7
        raw['fairnessExcludedStaff'].append(sid)
    for i in range(3):
        raw['staff'][i]['overtimePreference'] = i + 1
    remaining = dict(s0=4, s1=5, s2=3, t0=2, t1=4, t2=4, t3=5)
    for sid in remaining:
        rows[sid] = {str(d): 'off' for d in range(1, 32)}
    raw['locked'] = deepcopy(rows)
    for d in days:
        for sid in remaining:
            del raw['locked'][sid][str(d)]
        for sid in sorted(remaining, key=remaining.get, reverse=True)[:3]:
            rows[sid][str(d)] = 'overtime'
            remaining[sid] -= 1
    return raw, rows


def calculate(raw, **options):
    return dispatch(dict(input=raw, seconds=4, qualityFirst=True, allowStaffingShortfall=True,
                         allowRuleExceptions=True, **options))


class RedistributionTests(unittest.TestCase):
    def test_new_and_improve_include_all_staff_and_discard_old_plan_proofs(self):
        raw, before = roster()
        self.assertEqual(validate(raw, before), [])
        old = {sid: list(row.values()).count('overtime') for sid, row in before.items()
               if sid not in ('s3', 's4', 's5')}
        self.assertEqual(old['s2'], 3)
        manual = dict(initialAssignments=before, improvementPass=True, compareInitial=True)
        stale = dict(stage='placement', plannedOvertime=old, proven={'overtime_fairness': True})
        results = []
        for options in ({}, manual, dict(manual, resume=stale)):
            with self.subTest(mode=list(options)):
                r = calculate(raw, **options)
                self.assertEqual(validate(raw, r['assignments']), [])
                m = r['allocation']
                self.assertEqual(m['overtimeByStaff'], dict(s0=4, s1=5, s2=6, t0=3, t1=3, t2=3, t3=3))
                self.assertEqual((m['overtimeTotal'], m['overtimeBalance'], m['surplusTotal']), (27, 0, 0))
                self.assertFalse(m['fixedOvertimeDistribution'])
                self.assertNotIn('plannedOvertime', r['search'].get('resume') or {})
                results.append((r, bool(options)))
        # 3経路の採用判定を同じNode.jsプロセスで照合する。
        comparisons = browser([(r, r) for r, _ in results])
        for (r, improving), (js_rank, _, proven) in zip(results, comparisons, strict=True):
            self.assertTrue(proven)
            self.assertEqual(js_rank, rank(r))
            if improving:
                self.assertLess(js_rank, r['initialRank'])

    def test_exact_and_forced_gap_across_period_are_respected(self):
        raw, _ = roster()
        raw['staff'][0]['overtimeExact'] = 0
        raw['staff'][1]['overtimeExact'] = 5
        raw['history']['t0'][-1] = 'overtime'
        raw['shiftRequests'] = {'t0': {'2': 'overtime'}}
        r = calculate(raw)
        self.assertEqual(validate(raw, r['assignments']), [])
        counts = r['allocation']['overtimeByStaff']
        self.assertEqual((counts['s0'], counts['s1']), (0, 5))
        self.assertGreaterEqual(counts['t0'], 4)
        self.assertEqual(r['allocation']['overtimeGapMinimumStaff'], ['t0'])
        self.assertEqual(r['allocation']['overtimeTotal'], 27)

    def test_triple_gap_is_still_impossible(self):
        raw, _ = roster()
        raw['history']['s2'][-3:] = ['overtime', 'off', 'overtime']
        raw['shiftRequests'] = {'s2': {'2': 'overtime'}}
        self.assertEqual(calculate(raw)['status'], 'INFEASIBLE')

    def test_unreachable_preference_does_not_override_exclusions_or_increase_total(self):
        raw, _ = roster()
        # ＋3回の担当者は、残業が必要な9日間のうち4日だけ担当可能。
        raw['excludedShifts'] = {'s2': {str(d): ['overtime'] for d in range(2, 15, 3)}}
        r = calculate(raw)
        self.assertEqual(validate(raw, r['assignments']), [])
        m = r['allocation']
        self.assertEqual((m['overtimeTotal'], m['surplusTotal']), (27, 0))
        self.assertEqual(m['overtimeByStaff']['s2'], 4)
        self.assertGreater(m['overtimeBalance'], 0)
        self.assertTrue(r['overtimeFairness']['minimumSpreadProven'])
        self.assertEqual(r['overtimeFairness']['reason'], 'constraints')
