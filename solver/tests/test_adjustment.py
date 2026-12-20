"""最小変更・希望との分離・繰り返し調整・不成立を架空データで確認する。"""
import unittest
from copy import deepcopy
from random import Random
from unittest.mock import patch
from solver.service import dispatch
from solver.engine import solve
from solver.validator import validate

def fixture():
    n=30;p=dict(year=2026,month=11,requiredStaff=[4,4,4],maxReducedSundays=0,maxExtraOffSpread=0,excludeNightFromConsecutive=True,partWeeklyLimit=False,maxConsecutiveOff=3,staffingTargetFirst=True,nightDistribution=True,nightGapSpacing=True,abDistribution=True,overtimeSpacing=True,overtimeGapTiers=True,staff=[],requests={},shiftRequests={},history={});rows={}
    for i in range(15):
        sid=f's{i:02}';night=i<3;phase=i if night else (i-3)//3;pattern=['night','nightOff','off'] if night else ['early','late','off','off']
        def shift(d):return pattern[(d-1+phase)%len(pattern)]
        rows[sid]={str(d):shift(d) for d in range(1,n+1)}
        p['history'][sid]=[shift(d) for d in range(-6,1)]
        p['staff'].append(dict(id=sid,type='full',monthlyDaysOff=list(rows[sid].values()).count('off'),fixedDaysOff=True,nightShiftType='all' if night else 'none',canOvertime=False,maxConsecutive=2,noThreeEarly=True))
        off=[d for d in range(1,n+1) if shift(d)=='off'];p['requests'][sid]=off[-2:]
    assert not validate(p,rows),validate(p,rows)
    return p,rows


def boundary_request(work, previous, current, **rules):
    raw, rows = fixture()
    raw.pop('maxConsecutiveOff')
    raw['staff'].append(dict(id='part', type='part', monthlyDaysOff=30-len(work), fixedDaysOff=True,
                             nightShiftType='none', startTime='10:00', endTime='14:00', **rules))
    rows['part'] = {str(d): 'part' if d in work else 'off' for d in range(1, 31)}
    old = deepcopy(raw)
    for p, tail in [(old, previous), (raw, current)]:
        if tail:
            p['history']['part'] = ['off'] * (7 - len(tail)) + tail
    return dict(action='adjust', input=raw, previousInput=old, baseAssignments=rows,
                adjustments={'s03': {'1': 'late'}}, seconds=5)


class BoundaryAdjustmentTests(unittest.TestCase):
    def test_changed_carry_cannot_turn_two_days_into_three(self):
        req = boundary_request([1], ['part'], ['part', 'part'], maxConsecutive=1)
        for key, actual in [('previousInput', 2), ('input', 3)]:
            errors = validate(req[key], req['baseAssignments'])
            self.assertEqual([(e['code'], e['actual']) for e in errors], [('consecutive', actual)])
        result = dispatch(req)
        self.assertEqual(result['status'], 'OPTIMAL')
        self.assertEqual(result['assignments']['part']['1'], 'off')
        self.assertEqual(result['retainedExceptions'], [])
        self.assertEqual(result['changeCount'], 4)  # 日勤の交換2マス＋パートの移動2マス
        req['input']['locked'] = {'part': {'1': 'part'}}
        self.assertEqual(dispatch(req)['status'], 'INFEASIBLE')

    def test_internal_exception_cannot_be_spent_at_boundary(self):
        req = boundary_request([1, 8, 9], ['part'], ['part', 'part'], maxConsecutive=1)
        req['input']['locked'] = {'part': {'8': 'part', '9': 'part'}}
        result = dispatch(req)
        self.assertEqual(result['status'], 'OPTIMAL')
        self.assertEqual(result['assignments']['part']['1'], 'off')
        self.assertEqual([(e['day'], e['actual']) for e in result['retainedExceptions']], [(9, 2)])
        req['input']['locked'] = {'part': {'1': 'part'}}
        self.assertEqual(dispatch(req)['status'], 'INFEASIBLE')
        # 更に前の勤務だけを直しても、直前の連勤数が同じなら元の例外を使える。
        req['input']['history']['part'][-3:] = ['part', 'off', 'part']
        self.assertEqual(dispatch(req)['assignments']['part'], req['baseAssignments']['part'])

    def test_changed_carry_removes_only_the_boundary_extension(self):
        # 前期末1日＋今期2日で＋1に達していた。前期を消しても今期内の＋1は2回残る。
        from solver.adjustment import repair_policy
        req = boundary_request([1, 2, 8, 9, 10, 15, 16, 17], ['part'], [],
                               maxConsecutive=2, allowConsecutivePlus1=True)
        limits, _ = repair_policy(req['previousInput'], req['input'], req['baseAssignments'])
        self.assertEqual(limits['part', 'consecutive_plus_one'], 1)
        self.assertEqual(dispatch(req)['assignments']['part'], req['baseAssignments']['part'])
        # 前期末を2日に延ばしても、今期内の例外枠に前期を含む分は入れない。
        req['input']['history']['part'] = ['off'] * 5 + ['part'] * 2
        limits, _ = repair_policy(req['previousInput'], req['input'], req['baseAssignments'])
        self.assertEqual(limits['part', 'consecutive_plus_one'], 1)
        result = dispatch(req)
        self.assertEqual(result['status'], 'OPTIMAL')
        self.assertLessEqual(sum(e['count'] for e in result['retainedExceptions']), 1)

    def test_rest_and_isolated_work_recheck_only_changed_days(self):
        from solver.adjustment import repair_policy
        for code, work, old, new, rules, expected in [
                ('no_consecutive_rest', [3, 30], [], ['off'], dict(noConsecutiveRest=True), 26),
                ('rest_streak', [5, 30], ['part', 'off'], ['part', 'off', 'off'], {}, 23),
                ('isolated_work', [1, 5], [], ['off'], dict(avoidIsolatedWork=True), 1),
                ('isolated_work', [5], ['part', 'part'], ['off', 'part'], dict(avoidIsolatedWork=True), 1)]:
            with self.subTest(code=code, work=work):
                req = boundary_request(work, old, new, **rules)
                if code == 'rest_streak':
                    for key in ('input', 'previousInput'):
                        req[key]['maxConsecutiveOff'] = 3
                limits, _ = repair_policy(req['previousInput'], req['input'], req['baseAssignments'])
                self.assertEqual(limits['part', code], expected)
                result = dispatch(req)
                self.assertEqual(result['status'], 'OPTIMAL')
                row = result['assignments']['part']
                if code == 'rest_streak':
                    self.assertIn('part', [row['1'], row['2']])
                elif code == 'isolated_work' and 1 in work:
                    # 初日を休みにする案と、2日目も出勤にする案はどちらも最少。
                    self.assertEqual(result['changeCount'], 4)
                    self.assertNotEqual((row['1'], row['2']), ('part', 'off'))
                    errors = validate(dict(req['input'], adjustments=req['adjustments']), result['assignments'])
                    self.assertEqual(errors, result['retainedExceptions'])
                    self.assertLessEqual(len(errors), expected)
                    for error in errors:
                        self.assertEqual((error['staff'], error['code']), ('part', code))
                        self.assertGreater(error['workDay'], 1)
                else:
                    self.assertEqual(row['1'], 'off' if 1 in work else 'part')


class AdjustmentTests(unittest.TestCase):
    def test_local_and_public_http_handlers_match_with_same_search_order(self):
        import io
        import json
        from api.schedule import handler
        from solver.app_server import AppHandler
        raw, rows = fixture()
        body = json.dumps(dict(action='adjust', input=raw, baseAssignments=rows,
                               adjustments={'s03': {'1': 'late'}}, seconds=5)).encode()
        class Connection:
            def __init__(self):
                self.output = bytearray()
            def makefile(self, *args):
                return io.BytesIO(b'POST /api/schedule HTTP/1.0\r\nHost: localhost\r\n'
                                 b'Content-Type: application/json\r\nContent-Length: '
                                 + str(len(body)).encode() + b'\r\n\r\n' + body)
            def sendall(self, value):
                self.output.extend(value)
        results = []
        for endpoint in (handler, AppHandler):
            conn = Connection()
            # 同じ探索順を両経路に与え、同点候補の違いと通信経路の違いを切り分ける。
            with patch('solver.search_order.shuffle', Random(7).shuffle):
                endpoint(conn, ('127.0.0.1', 1234), None)
            headers, data = bytes(conn.output).split(b'\r\n\r\n', 1)
            self.assertIn(b'200 OK', headers)
            result = json.loads(data)
            self.assertEqual(result['status'], 'OPTIMAL')
            self.assertEqual(result['changeCount'], 2)
            self.assertEqual(result['nightRestPreferences']['unmet'], [])
            self.assertEqual(result['balanceAfter']['nightPreferenceMisses'], 0)
            results.append(result['assignments'])
        self.assertEqual(results[0], results[1])

    def test_adjustment_reports_unchanged_miss_at_period_start(self):
        # 初日と2日目は連続した希望休。前期に夜勤がないため、配置目標の未達は初日だけ。
        raw, rows = fixture()
        sid = 's15'
        raw['staff'].append(dict(id=sid, type='full', monthlyDaysOff=30, fixedDaysOff=True,
                                 nightShiftType='all'))
        raw['requests'][sid] = [1, 2]
        raw['history'][sid] = ['off', 'early', 'off', 'early', 'off']
        rows[sid] = {str(d): 'off' for d in range(1, 31)}
        raw['fairnessExcludedStaff'] = [sid]
        raw.pop('maxConsecutiveOff')
        result = dispatch(dict(action='adjust', input=raw, baseAssignments=rows,
                               adjustments={'s03': {'1': 'late'}}, seconds=5))
        self.assertEqual(result['status'], 'OPTIMAL')
        self.assertEqual(result['balanceBefore']['nightPreferenceMisses'], 1)
        self.assertEqual(result['balanceAfter']['nightPreferenceMisses'], 1)
        checked = dispatch(dict(action='validate', input=dict(raw, adjustments={'s03': {'1': 'late'}}),
                                assignments=result['assignments']))
        self.assertEqual(checked['status'], 'VALID')
        pref = result['nightRestPreferences']
        self.assertEqual(pref, checked['nightRestPreferences'])
        self.assertEqual([(e['staff'], e['day']) for e in pref['unmet']], [(sid, 1)])
        self.assertTrue(result['minimumChangesProven'])
        self.assertFalse(pref.get('minimumUnmetProven'))

    def test_normal_polishing_keeps_accepted_adjustments(self):
        from solver.input_data import normalize
        from solver.ab_distribution import polish as polish_ab
        from solver.overtime_spacing import polish as polish_overtime
        raw = dict(year=2026, month=2, staff=[dict(id=sid, type='full', canOvertime=True)
                                            for sid in ('a', 'b')])
        ab = {sid: {str(d): shift if d <= 10 else 'off' for d in range(1, 29)}
              for sid, shift in (('a', 'early'), ('b', 'late'))}
        self.assertNotEqual(polish_ab(normalize(raw), ab, 1), ab)
        # 指定がなければ改善される配置でも、採用済みの勤務は動かさない。
        protected = dict(raw, adjustments=deepcopy(ab))
        self.assertEqual(polish_ab(normalize(protected), ab, 1), ab)
        overtime = {sid: dict.fromkeys(map(str, range(1, 29)), 'off') for sid in ('a', 'b')}
        for day in (1, 3, 5, 12, 18, 24):
            overtime['a'][str(day)], overtime['b'][str(day)] = (
                ('overtime', 'early') if day <= 5 else ('early', 'overtime'))
        raw.update(overtimeSpacing=True, overtimeDistribution=True, overtimeCycleLimit=True)
        self.assertNotEqual(polish_overtime(normalize(raw), overtime, 1), overtime)
        self.assertEqual(polish_overtime(normalize(dict(raw, adjustments=overtime)), overtime, 1), overtime)

    def test_existing_exception_is_limited_to_original_staff_and_unchanged_rule(self):
        raw, rows = fixture()
        raw.pop('maxConsecutiveOff')
        raw['staff'].append(dict(id='part', type='part', monthlyDaysOff=29, fixedDaysOff=True,
                                 nightShiftType='none', avoidIsolatedWork=True, startTime='10:00', endTime='14:00'))
        rows['part'] = {str(d): 'part' if d == 5 else 'off' for d in range(1, 31)}
        raw['locked'] = {'part': dict(rows['part'])}
        req = dict(action='adjust', input=raw, previousInput=deepcopy(raw), baseAssignments=rows,
                   adjustments={'s03': {'1': 'late'}}, seconds=5)
        result = dispatch(req)
        self.assertIn('assignments', result, result)
        self.assertEqual([(e['staff'], e['code']) for e in result['retainedExceptions']], [('part','isolated_work')])
        req['previousInput']['staff'][-1]['avoidIsolatedWork'] = False
        rejected = dispatch(req)
        self.assertEqual(rejected['status'], 'INFEASIBLE')
        self.assertTrue(rejected['conflictGroups'])

    def test_changed_exact_count_takes_priority_over_old_count(self):
        raw, rows = fixture()
        st = next(st for st in raw['staff'] if st['id'] == 's03')
        st['canOvertime'] = True
        previous = deepcopy(raw)
        st['overtimeExact'] = 1
        result = dispatch(dict(action='adjust', input=raw, previousInput=previous, baseAssignments=rows,
                               adjustments={'s03': {'1': 'overtime'}}, seconds=5))
        self.assertIn('assignments', result, result)
        self.assertEqual(list(result['assignments']['s03'].values()).count('overtime'), 1)

    def test_minimal_change_and_original_wishes_preserved(self):
        raw, rows = fixture(); original = deepcopy(raw)
        for targets, count in [({'s03': {'1': 'late'}}, 2), ({'s03': {'1': 'off'}}, 4)]:
            result = dispatch(dict(action='adjust', input=raw, baseAssignments=rows, adjustments=targets, seconds=5))
            self.assertEqual(result['status'], 'OPTIMAL', result)
            self.assertEqual(result['changeCount'], count)
            self.assertTrue(result['minimumChangesProven'])
            self.assertEqual(validate(dict(raw, adjustments=targets), result['assignments']), [])
        self.assertEqual(raw, original)

    def test_three_adjustments_preserve_accepted_targets(self):
        raw, rows = fixture(); targets = {}
        for sid, day, shift in [('s03', '1', 'late'), ('s04', '5', 'off'), ('s05', '9', 'off')]:
            targets.setdefault(sid, {})[day] = shift
            result = dispatch(dict(action='adjust', input=raw, baseAssignments=rows, adjustments=targets, seconds=5))
            self.assertIn('assignments', result, result)
            rows = result['assignments'];raw['adjustments'] = deepcopy(targets)
            self.assertEqual(validate(raw, rows), [])

    def test_wish_and_lock_conflicts_are_not_overwritten(self):
        for kind in ('requests', 'shiftRequests', 'locked'):
            raw, rows = fixture()
            raw[kind] = {'s03': [1]} if kind == 'requests' else {'s03': {'1': 'late'}}
            before = deepcopy(raw)
            result = dispatch(dict(action='adjust', input=raw, baseAssignments=rows, adjustments={'s03': {'1': 'early'}}))
            self.assertEqual(result['status'], 'CONFLICT', result)
            self.assertNotIn('assignments', result);self.assertEqual(raw, before)

    def test_impossible_boundary_and_timeout_return_no_table(self):
        raw, rows = fixture()
        result = dispatch(dict(action='adjust', input=raw, baseAssignments=rows, adjustments={'s01': {'1': 'night'}}, seconds=3))
        self.assertEqual(result['status'], 'INFEASIBLE');self.assertNotIn('assignments', result)
        result = dispatch(dict(action='adjust', input=raw, baseAssignments=rows, adjustments={'s03': {'1': 'off'}}, seconds=.000001))
        self.assertEqual(result['status'], 'UNKNOWN');self.assertNotIn('assignments', result)

    def test_invalid_input_and_staff_ids(self):
        raw, rows = fixture()
        for targets in ([], {'missing': {'1': 'off'}}, {'s03': {'0': 'off'}}, {'s03': {'01': 'off', '1': 'late'}}, {'s03': {'1': 'unknown'}}):
            result = dispatch(dict(action='adjust', input=raw, baseAssignments=rows, adjustments=targets))
            self.assertEqual(result['status'], 'INVALID_INPUT', result)
        del rows['s03']['1']
        self.assertEqual(dispatch(dict(action='adjust',input=raw,baseAssignments=rows))['status'],'INVALID_INPUT')

    def test_accepted_adjustments_are_hard_in_normal_generation_and_validation(self):
        raw, rows = fixture();raw['adjustments']={'s03': {'1': 'late'}}
        self.assertIn('adjustment', {e['code'] for e in validate(raw, rows)})
        # 他のマスを固定して矛盾を作る。通常作成でも指定を緩めない。
        raw['locked']=rows
        result=solve(raw,seconds=3)
        self.assertEqual(result['status'],'INFEASIBLE')

    def test_adjusted_off_does_not_become_wish_exemption(self):
        raw, rows=fixture();raw['adjustments']={'s03': {'3':'off','4':'off','5':'off','6':'off'}}
        for d in ('3','4','5','6'):rows['s03'][d]='off'
        self.assertIn('rest_streak',{e['code'] for e in validate(raw,rows)})

if __name__=='__main__':unittest.main()

