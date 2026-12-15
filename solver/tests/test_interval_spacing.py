"""残業・夜勤の交換を、独立検査、実日付と通常作成の順位で照合する。"""
from collections import Counter
from copy import deepcopy
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from solver import interval_spacing
from solver.background_normal import rank
from solver.engine import _checked_swap
from solver.input_data import normalize
from solver.service import dispatch
from solver.tests.test_night_distribution import clustered_fixture, night_row
from solver.tests.test_overtime_fairness import overtime_fixture
from solver.tests.test_rank_contract import browser
from solver.validator import validate


FLAGS = dict(overtimeGapTiers=True, overtimeSpacing=True, periodBalance=True, periodPreferenceTrade=True,
             nightGapSpacing=True, nightDistribution=True, overtimeDistribution=True, abDistribution=True,
             staffingTargetFirst=True, overtimeCycleLimit=True, partWeeklyLimit=False, excludeNightFromConsecutive=True)


def overtime_case():
    raw, rows = overtime_fixture()
    raw.update(**FLAGS, maxConsecutiveOff=3, requiredStaff=[1, 0, 1], dailyRequiredStaff={},
               requests={'s0': [6]}, shiftRequests={'s1': {'8': 'overtime'}},
               adjustments={'s0': {'17': 'overtime'}}, fairnessExcludedStaff=[])
    for i, st in enumerate(raw['staff']):
        st.update(monthlyDaysOff=9, maxConsecutive=4)
        sid = st['id']
        if i >= 3:
            raw['history'][sid] = [('night', 'nightOff', 'off')[(d - 1 - i) % 3] for d in range(-4, 1)]
            continue
        raw['history'][sid] = ['early', 'early', 'off', 'early', 'off']
        dates = [[1, 4, 13, 17, 21, 27], [2, 8, 11, 18, 24, 31], []][i]
        st.update(overtimeExact=len(dates), fixedDaysOff=True)
        rest = [3, 6, 9, 13 if i == 1 else 11, 15, 19, 23, 26, 29]
        rows[sid] = {str(d): 'overtime' if d in dates else 'off' if d in rest else 'early'
                     for d in range(1, 32)}
    for d in map(str, range(1, 32)):
        shifts = Counter(row[d] for row in rows.values())
        day = shifts['early'] + shifts['overtime']
        raw['dailyRequiredStaff'][d] = [day + 1, day, shifts['overtime'] + 1]
    raw['locked'] = {sid: {d: s for d, s in row.items() if sid not in ('s0', 's1') or d not in ('11', '13')}
                     for sid, row in rows.items()}
    return raw, rows


def night_case():
    raw, _ = clustered_fixture()
    raw.update(**FLAGS)
    for st in raw['staff']:
        st.pop('nightRemainderPriority', None)
    dates = [[5, 11, 18, 25, 30], [4, 9, 13, 20, 26], [7, 14, 19, 22, 28],
             [1, 8, 15, 21, 27], [2, 6, 12, 17, 24, 31], [3, 10, 16, 23, 29]]
    return raw, {f's{i}': night_row(31, days) for i, days in enumerate(dates)}


def finish(raw, rows):
    p = normalize(raw)
    deadline = monotonic() + 1
    return interval_spacing.polish(p, rows, deadline, _checked_swap(raw, p, deadline, False, lambda _: False))


class IntervalTests(unittest.TestCase):
    def test_short_gap_repetition_and_longest_blank_are_protected_per_person(self):
        before = [([3, 3, 5, 7], 6), ([3, 5, 5, 7], 6)]
        better = ([3, 4, 4, 7], 6)
        self.assertIsNotNone(interval_spacing._gain(before, [better, before[1]]))
        self.assertIsNone(interval_spacing._gain(before, [better, ([3, 3, 6, 7], 6)]))
        self.assertIsNone(interval_spacing._gain(before, [better, ([4, 4, 5, 8], 7)]))
        self.assertIsNone(interval_spacing._gain(before, before))

    def check_swap(self, raw, before, after):
        self.assertNotEqual(before, after)
        self.assertEqual(validate(raw, before), [])
        self.assertEqual(validate(raw, after), [])
        for sid in before:
            self.assertEqual(Counter(before[sid].values()), Counter(after[sid].values()))
            def weekends(row):
                return sum((int(d) + 3) % 7 >= 5 and value not in ('nightOff', 'off') for d, value in row.items())
            self.assertEqual(weekends(before[sid]), weekends(after[sid]))
        for d in map(str, range(1, 32)):
            self.assertEqual(Counter(row[d] for row in before.values()), Counter(row[d] for row in after.values()))

    def test_overtime_reaches_both_rankers_and_retains_fixed_counts(self):
        raw, rows = overtime_case()
        frozen = deepcopy(rows)
        request = dict(input=raw, initialAssignments=rows, qualityFirst=True, improvementPass=True,
                       compareInitial=True, seconds=4, seed=1)
        with patch('solver.interval_spacing.polish', side_effect=lambda p, rows, *_: rows):
            old = dispatch(request)
        result = dispatch(request)
        self.assertEqual(old.get('assignments'), rows, old.get('errors'))
        self.assertEqual(rows, frozen)
        after = result['assignments']
        self.check_swap(raw, rows, after)
        self.assertEqual([int(d) for d, s in after['s1'].items() if s == 'overtime'], [2, 8, 13, 18, 24, 31])
        self.assertEqual(result['allocation']['surplusTotal'], 0)
        self.assertEqual(result['allocation']['overtimeByStaff'], {'s0': 6, 's1': 6, 's2': 0})
        self.assertTrue(result['improved'])
        self.assertLess(rank(result), result['initialRank'])
        self.assertEqual(browser([[result, old]])[0][:2], [rank(result), -1])

    def test_neighbouring_nights_move_with_recovery_and_rest(self):
        raw, rows = night_case()
        after = finish(raw, rows)
        self.check_swap(raw, rows, after)
        self.assertEqual(after['s1'], night_row(31, [4, 9, 14, 20, 26]))
        self.assertEqual(after['s2'], night_row(31, [7, 13, 19, 22, 28]))

    def test_protected_cells_and_exclusions_prevent_exchange(self):
        for field, value in [('requests', {'s0': [6, 11]}), ('locked', {'s0': {'11': 'off'}}),
                             ('excludedShifts', {'s0': {'11': ['overtime']}}),
                             ('shiftRequests', {'s1': {'11': 'overtime'}}),
                             ('adjustments', {'s0': {'13': 'overtime'}})]:
            raw, rows = overtime_case()
            if field == 'locked':
                raw[field]['s0'].update(value['s0'])
            else:
                raw.setdefault(field, {}).update(value)
            self.assertEqual(validate(raw, rows), [], field)
            self.assertIs(finish(raw, rows), rows, field)

    def test_previous_period_can_veto_an_apparent_improvement(self):
        # 6日目を4日目へ移すと今期の間隔は5日から7日。前期末からは6日から4日へ縮む。
        raw, rows = overtime_fixture()
        raw.update(**FLAGS, dailyRequiredStaff={}, locked={})
        for sid, dates in [('s0', [6, 11, 18, 26]), ('s1', [4, 14, 20, 27]), ('s2', [])]:
            rows[sid] = {str(d): 'overtime' if d in dates else 'off' for d in range(1, 32)}
        raw['history']['s1'][-1] = 'overtime'
        protected = {sid: set(range(1, 32)) - {4, 6} for sid in rows}
        def moves():
            return list(interval_spacing._moves(normalize(raw), rows, 'overtime', protected, monotonic() + 1))
        self.assertTrue(moves())
        for n in (5, 7):
            raw['history']['s0'] = ['off'] * (n - 1) + ['overtime']
            self.assertFalse(moves())

    def test_weekend_work_cannot_be_transferred_to_the_other_person(self):
        # 同じ31日間で、11・13日目が土曜・月曜となる期間に替える。
        raw, rows = overtime_case()
        raw.update(year=2026, month=12)
        self.assertEqual(validate(raw, rows), [])
        self.assertIs(finish(raw, rows), rows)

    def test_deadline_and_failed_verification_keep_original(self):
        raw, rows = overtime_case()
        p = normalize(raw)
        reject = Mock(return_value=False)
        self.assertIs(interval_spacing.polish(p, rows, monotonic() + 1, reject), rows)
        reject.assert_called_once()
        with patch('solver.interval_spacing.monotonic', return_value=10) as clock:
            def late(*_):
                clock.return_value = 11
                return True
            self.assertIs(interval_spacing.polish(p, rows, 11, late), rows)
            self.assertIs(interval_spacing.polish(p, rows, 11, self.fail), rows)
