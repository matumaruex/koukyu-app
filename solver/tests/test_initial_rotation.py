"""未配布の初案だけで行う連動交換。前期7日＋今期28日の共通架空例。"""
from collections import Counter
from copy import deepcopy
from time import monotonic
import unittest
from unittest.mock import patch

from solver.engine import _checked_swap
from solver.input_data import normalize
from solver.interval_spacing import polish, rotate
from solver.sample_roster import fixture
from solver.table_rank import table_rank
from solver.tests.test_interval_spacing import FLAGS
from solver.validator import validate


OVERTIME = """
    ABOBAONROTAONROOBOABNROABONROBNROTB
    ROAOTNRONROOTBANROBOONROOABTNROABAB
    BTAONROTOANROBOOABNROOATNROTONROBBA
    NROTBBOOTNROBBOOTNROAABNROTOBOAANRO
    OBTNROOBTOABBANROTONROBOAOTNROOBAON
    BNROOAATOOONROTANROBTBAOTNROTOTBONR
    OANROBTNROTOANROOBTABONROTOAOBBNROT
    POPPOPPOPPOPOPPPOPPPPOPPOOOPPPPOPPP
    ABOAABBOAOBTOOBTAAOTBBOTABAOTAOTBBO
    AOBTAOBAOBBTOAATBOAOBTBOTABOOTBAOOT
    OABOOBBBOBAABOBABOOBAAOBBAOBABAOBOO
    BAOBBAAOBBOBAAOBABBOOBAAOBABBOOBAAO
    BOBOBAOABABOABBBOABAOABBOBOOOABOABO
"""
NIGHT = """
    BTOOBNROTOBANROOTBOBANROBAOBBOANRON
    ROAAOOBNROATOBTONROOOTNROBTOBOAATNR
    OOBNROTBOTAOBNROTOBNROTAOTNRONROOBA
    NROTBOATOBNROANROAOBTBONROTNROBOBAO
    ONROAONRONROTBOATNROTAOBBNROTONROOA
    BBTONROBOTBOAABNRONROBOTABOANROONRO
    OBNROTOANRONROOTBABONROTNROOATBBOTO
    POPOPPOPPOPOPPPOPPPPOPPPOOPOOPPPPOP
    AOTAOBOTOBOBAOTBOTABOBAOOAOTABOTBAB
    BAOTABAOTOATOBATOBBAOABOTOATOBBTAOB
    ABOBAABOBABAOOBOOBABAOBOABBOABAOBAB
    AAOBBBAOAAOBBBOABOAABOBOBABAOAOBOBB
    BABOBABOBOBABAOBOOBABOABAOOBBABOABA
"""


def rotation_case(pattern):
    raw, rows = fixture(), {}
    raw.update(**FLAGS, maxConsecutiveOff=3, requiredStaff=[5, 6, 5], maxReducedSundays=0,
               requests={'staff_01': [8, 9], 'staff_03': [15], 'morning': [18, 19]})
    codes = dict(A='early', B='late', O='off', N='night', R='nightOff', T='overtime', P='part')
    for st, line in zip(raw['staff'], pattern.split(), strict=True):
        sid = st['id']
        st['fixedDaysOff'] = True
        raw['history'][sid] = [codes[v] for v in line[:7]]
        rows[sid] = {str(d): codes[v] for d, v in enumerate(line[7:], 1)}
    return raw, rows


def finish(raw, rows):
    p = normalize(raw)
    deadline = monotonic() + 1
    return rotate(p, rows, deadline, _checked_swap(raw, p, deadline, False, lambda _: False))


class InitialRotationTests(unittest.TestCase):
    def check_rotation(self, raw, rows, cells):
        frozen = deepcopy(rows)
        p = normalize(raw)
        end = monotonic() + 1
        self.assertIs(polish(p, rows, end, _checked_swap(raw, p, end, False, lambda _: False)), rows)
        result = finish(raw, rows)
        self.assertEqual(rows, frozen)
        self.assertEqual(validate(raw, rows), [])
        self.assertEqual(validate(raw, result), [])
        self.assertLess(table_rank(p, result, []), table_rank(p, rows, []))
        self.assertEqual(sum(rows[s] != result[s] for s in rows), 3)
        self.assertEqual(sum(result[s][d] != rows[s][d] for s in rows for d in rows[s]), cells)
        for sid in rows:
            self.assertEqual(Counter(rows[sid].values()), Counter(result[sid].values()))
        for d in range(1, 29):
            old = [rows[s][str(d)] for s in rows]
            new = [result[s][str(d)] for s in rows]
            self.assertCountEqual(old, new)
            if d >= 22:
                self.assertEqual(old, new)
        return result

    def test_overtime_includes_previous_last_day(self):
        raw, rows = rotation_case(OVERTIME)
        for n in (7, 5):
            raw['history'] = {s: shifts[-n:] for s, shifts in raw['history'].items()}
            result = self.check_rotation(raw, rows, 6)
            self.assertEqual(raw['history']['staff_07'][-1], 'overtime')
            self.assertEqual([int(d) for d, v in result['staff_07'].items() if v == 'overtime'], [5, 12, 19, 28])

    def test_night_moves_with_recovery_only_when_helpers_are_protected(self):
        raw, rows = rotation_case(NIGHT)
        # 元の例では日勤の集中などが悪化するので持ち越す。
        self.assertIs(finish(raw, rows), rows)
        # 別の初期配置。2人のA/Bを4・12日目だけ入れ替えた場合は、新しい交換が通る。
        for sid in ('staff_09', 'staff_10'):
            row = rows[sid]
            row['4'], row['12'] = row['12'], row['4']
        result = self.check_rotation(raw, rows, 11)
        self.assertEqual([int(d) for d, v in result['staff_06'].items() if v == 'night'], [8, 12, 22, 26])

    def test_fixed_or_forbidden_cannot_move_even_for_a_better_interval(self):
        raw, rows = rotation_case(OVERTIME)
        for field, value in [('locked', {'4': 'overtime'}), ('shiftRequests', {'4': 'overtime'}),
                             ('adjustments', {'4': 'overtime'}), ('excludedShifts', {'5': ['overtime']})]:
            case = {**raw, field: {'staff_07': value}}
            self.assertEqual(validate(case, rows), [])
            self.assertIs(finish(case, rows), rows)

    def test_time_limit_during_check_keeps_previous(self):
        raw, rows = rotation_case(OVERTIME)
        p = normalize(raw)
        with patch('solver.interval_spacing.monotonic', return_value=0) as clock:
            def late(*_):
                clock.return_value = 1
                return True
            self.assertIs(rotate(p, rows, 1, late), rows)
            self.assertEqual(clock.return_value, 1)
            self.assertIs(rotate(p, rows, 1, self.fail), rows)
