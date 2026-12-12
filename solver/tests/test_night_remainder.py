"""夜勤の端数優先（3.39）：割り切れないときの多いほうを優先の人へ。無理なときだけ最少回数を例外にする。"""
import unittest
from itertools import product
from unittest.mock import patch
from ortools.sat.python import cp_model
from solver.service import dispatch
from solver.input_data import normalize
from solver.night_remainder import plan, report, max_nights
from solver.validator import validate
from solver.tests.test_night_fairness import six_staff

SCREEN = {'qualityFirst': True, 'allowStaffingShortfall': True, 'allowRuleExceptions': True, 'seconds': 20}


def nights(r):
    return {sid: list(row.values()).count('night') for sid, row in r['assignments'].items()}


def priority(*sids, month=10):
    # 2026年10月期は31日。夜勤できる6人で割ると基準5回・端数1回（6・5・5・5・5・5）。
    raw = six_staff(month)
    for st in raw['staff']:
        st['nightRemainderPriority'] = st['id'] in sids
    return raw


class PlanTests(unittest.TestCase):
    def test_base_extras_and_allowance(self):
        p = normalize(priority('s3'))
        self.assertEqual(plan(p), {'base': 5, 'extras': 1, 'priority': ['s3'],
                                   'fair': {'s0': 5, 's1': 5, 's2': 5, 's3': 6, 's4': 5, 's5': 5}, 'allowance': 0})
        # 9月期（30日）は割り切れる。優先の人も目安は基準＋1回まで。
        self.assertEqual(plan(normalize(priority('s3', month=9)))['extras'], 0)
        # 優先の人がいなければ使わない。夜勤なし・パートは対象外。
        self.assertIsNone(plan(normalize(six_staff(10))))
        raw = priority('s3')
        raw['staff'][3]['nightShiftType'] = 'none'
        self.assertIsNone(plan(normalize(raw)))
        for bad in ('yes', 1):
            raw = priority('s3')
            raw['staff'][3]['nightRemainderPriority'] = bad
            with self.assertRaises(ValueError):
                normalize(raw)

    def test_allowance_when_more_extras_than_priority_staff(self):
        raw = priority('s3')
        raw['staff'] = raw['staff'][:4]
        raw['history'] = {st['id']: ['off'] * 7 for st in raw['staff']}
        p = normalize(raw)
        # 31÷4＝基準7回・端数3回。優先の人が1人なら、残り2回はほかの人へ行くのが避けられない。
        self.assertEqual((plan(p)['base'], plan(p)['extras'], plan(p)['allowance']), (7, 3, 2))

    def test_validator_reports_only_exceptions_beyond_allowance(self):
        raw = priority('s3')
        a = {f's{i}': {str(d): 'off' for d in range(1, 32)} for i in range(6)}
        counts = {'s0': 6, 's1': 5, 's2': 5, 's3': 5, 's4': 5, 's5': 5}
        for sid, c in counts.items():
            for k in range(c):
                a[sid][str(1 + k * 3 + int(sid[1]) % 3)] = 'night'
        errors = [e for e in validate(raw, a) if e['code'] == 'night_remainder']
        self.assertEqual([(e['staff'], e['actual'], e['fair'], e['count']) for e in errors], [('s0', 6, 5, 1)])
        self.assertEqual(report(normalize(raw), a)['exceptions'], 1)

    def test_max_nights_is_a_safe_upper_bound(self):
        raw = priority('s3')
        raw['requests'] = {'s3': list(range(1, 20))}
        p = normalize(raw)
        # 期間の20日目以降の12日間だけ。夜勤→明け→公休で、最大4回。
        self.assertEqual(max_nights(p, p['staff'][3]), 4)
        self.assertGreaterEqual(max_nights(p, p['staff'][0]), 6)


def priority_conflict():
    # 2人の11〜13日目だけが未固定。5人目の初日の逆日勤は必ず1件残る。
    rows = ['NROAONROAO---AANROAANROAANRO', 'ANROAONROAONROAONROAANROAANR',
            'AONROAOANROANROAONROAANROAAN', 'AOANROANRO---NROAONROAANROAA',
            'BOAONROAONROAANROAANROAANROA']
    labels = dict(N='night', R='nightOff', O='off', A='early', B='late')
    ids = [f's{i}' for i in range(5)]
    return dict(year=2026, month=2, maxExtraOffSpread=1, requiredStaff=[1, 0, 1],
                staff=[dict(id=sid, type='full', nightShiftType='all', monthlyDaysOff=7,
                            maxConsecutive=6, dayShiftType='early', dayShiftFlexible=True,
                            nightRemainderPriority=i < 3) for i, sid in enumerate(ids)],
                history={sid: ['off'] * 5 for sid in ids}, fairnessExcludedStaff=ids,
                locked={sid: {str(d): labels[c] for d, c in enumerate(row, 1) if c != '-'}
                        for sid, row in zip(ids, rows)},
                excludedShifts={'s3': {'11': ['early', 'off'], '12': ['early', 'off']}},
                nightDistribution=True, nightGapSpacing=True, excludeNightFromConsecutive=True,
                overtimeSpacing=True, overtimeGapTiers=True, periodBalance=True, periodPreferenceTrade=True,
                abDistribution=True, staffingTargetFirst=True, overtimeCycleLimit=True,
                overtimeDistribution=True, partWeeklyLimit=False, maxConsecutiveOff=3)


def independent_minimum():
    # ソルバーを使わず、未固定6マスの全組合せから下限を求める。
    # 固定の夜勤回数は順に5,6,6,5,5。人数や連勤などの残りの条件は実際の候補で別途検査する。
    scores = []
    for entries in product('ABNRO', repeat=6):
        a, b = entries[:3], entries[3:]
        if any(v in 'AO' for v in b[:2]):
            continue
        if any((a[i] == 'N') + (b[i] == 'N') != (i == 0) for i in range(3)):
            continue
        if any((row[1] == 'R') != (row[0] == 'N') or row[0] == 'R'
               or row[2] == 'R' or (row[1] == 'R' and row[2] != 'O') for row in (a, b)):
            continue
        scores.append((1 + entries.count('B'), int(b[0] == 'N')))
    return min(scores)


class CalculationTests(unittest.TestCase):
    def test_day_shift_exceptions_precede_remainder(self):
        raw = priority_conflict()
        expected = independent_minimum()
        self.assertEqual(expected, (1, 1))
        for streak in (0, 3):
            if not streak:
                raw.pop('maxConsecutiveOff')
            else:
                raw['maxConsecutiveOff'] = streak
            r = dispatch(dict(SCREEN, input=raw, seconds=6))
            self.assertIn(r['status'], ('OPTIMAL', 'FEASIBLE'))
            self.assertEqual((r['exceptionCount'], r.get('nightRemainderExceptions', 0)), expected)
            self.assertEqual(r['assignments']['s3']['11'], 'night')
            self.assertCountEqual([e['code'] for e in validate(raw, r['assignments'])],
                                  ['day_shift_eligibility', 'night_remainder'])
            self.assertTrue(r['exceptionsProvenMinimum'] and r['nightRemainder']['proven'])
            self.assertEqual(r['optimizationPolicy'], 'quality-first-28')

    def test_positive_feasible_result_does_not_prove_either_minimum(self):
        raw = priority_conflict()
        solve = cp_model.CpSolver.solve

        def unproven(solver, model, *args, **kwargs):
            status = solve(solver, model, *args, **kwargs)
            # 1人分の夜勤上限の計算は通常どおり。予備探索は候補だけ得た場合を模擬する。
            if solver.parameters.num_search_workers != 1 and status == cp_model.OPTIMAL:
                self.assertGreater(solver.objective_value, 0)
                return cp_model.FEASIBLE
            return status

        with patch.object(cp_model.CpSolver, 'solve', unproven):
            r = dispatch(dict(SCREEN, input=raw, seconds=6))
        self.assertEqual(r['status'], 'UNKNOWN')
        self.assertEqual(r['search']['reason'], 'night_remainder_unconfirmed')
        self.assertTrue(r['search']['continueRecommended'])
        self.assertNotIn('assignments', r)
        self.assertNotIn('exceptionsProvenMinimum', r)

    def test_improvement_replaces_old_priority_and_proof(self):
        raw = priority_conflict()
        old = {sid: dict(row) for sid, row in raw['locked'].items()}
        old['s0'].update({'11': 'night', '12': 'nightOff', '13': 'off'})
        old['s3'].update({'11': 'late', '12': 'late', '13': 'off'})
        for resume in [None, dict(stage='placement', idle=0, proven={'conditions': True},
                                  optimizationPolicy='quality-first-27', nightDistributionPolicy='rolling-night-gap-2')]:
            r = dispatch(dict(SCREEN, input=raw, improvementPass=True, initialAssignments=old,
                              compareInitial=True, resume=resume, seconds=6))
            self.assertEqual(r.get('exceptionCount'), 1, r.get('errors'))
            self.assertEqual(r['nightRemainderExceptions'], 1)
            self.assertTrue(r['improved'])

    def test_extra_night_goes_to_the_priority_staff(self):
        for sid in ('s3', 's0'):
            r = dispatch(dict(SCREEN, input=priority(sid)))
            self.assertIn(r['status'], ('OPTIMAL', 'FEASIBLE'))
            self.assertEqual(nights(r)[sid], 6)
            self.assertEqual(sorted(nights(r).values()), [5, 5, 5, 5, 5, 6])
            self.assertEqual(r['nightRemainder']['exceptions'], 0)
            self.assertTrue(r['nightRemainder']['proven'])
            self.assertNotIn('nightRemainderExceptions', r)

    def test_proven_minimum_exceptions_when_the_priority_staff_cannot(self):
        raw = priority('s3')
        raw['requests'] = {'s3': list(range(1, 20))}
        raw['fairnessExcludedStaff'] = ['s3']
        r = dispatch(dict(SCREEN, input=raw))
        self.assertIn(r['status'], ('OPTIMAL', 'FEASIBLE'))
        self.assertEqual(nights(r)['s3'], 4)
        # 優先の人が受け持てない分（6−4＝2回）だけ、ほかの人が目安を超える。最少と証明して例外にする。
        self.assertEqual(r['nightRemainderExceptions'], 2)
        self.assertTrue(r['nightRemainder']['proven'])
        self.assertEqual(sum(e['count'] for e in r['ruleExceptions'] if e['code'] == 'night_remainder'), 2)
        # 厳密な作成では必ず守る条件なので作れない。
        self.assertEqual(dispatch({'input': raw, 'seconds': 10})['status'], 'INFEASIBLE')

    def test_unconfirmed_minimum_is_not_accepted(self):
        raw = priority('s3')
        with patch('solver.engine.REST_PROOF_SECONDS', 0.000001):
            r = dispatch(dict(SCREEN, input=raw))
        self.assertEqual(r['status'], 'UNKNOWN')
        self.assertNotIn('assignments', r)
        self.assertTrue(r['search']['continueRecommended'])

    def test_unset_priority_is_unchanged(self):
        r = dispatch(dict(SCREEN, input=six_staff(10)))
        self.assertNotIn('nightRemainder', r)


if __name__ == '__main__':
    unittest.main()
