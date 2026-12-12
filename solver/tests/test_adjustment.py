"""最小変更・希望との分離・繰り返し調整・不成立を架空データで確認する。"""
import unittest
from copy import deepcopy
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
class AdjustmentTests(unittest.TestCase):
    def test_local_and_public_http_handlers_return_the_same_candidate(self):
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

