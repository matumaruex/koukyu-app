"""同じ公平さの仮回数で不足が消える6人例。日番号1は2月16日。"""
import asyncio
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from solver.background_normal import create_normal, normal
from solver.input_data import normalize
from solver.overtime_retry import alternatives, previous_pairs
from solver.service import dispatch, solve
from solver.tests.test_interval_spacing import FLAGS
from solver.validator import validate


def six():
    staff = [dict(id=f'x{i}', type='full', monthlyDaysOff=9, fixedDaysOff=True,
                  nightShiftType='all' if i < 4 else 'none', maxConsecutive=4, canOvertime=i >= 4)
             for i in range(6)]
    shifts = ('night', 'nightOff', 'off', 'early')
    history = {f'x{i}': [shifts[(d-i-1) % 4] for d in range(-4, 1)] for i in range(4)}
    required = {str(d): [3, 3, 3] for d in (1, 3, 7, 11, 15, 19, 23)}
    required.update({str(d): [1, 1, 2] for d in (4, 8, 12, 16, 20)})
    return dict(FLAGS, year=2026, month=2, staff=staff, history=history, maxConsecutiveOff=3,
                firstUnsharedRoster=True,
                maxReducedSundays=0, requiredStaff=[2, 2, 2], dailyRequiredStaff=required,
                excludedShifts={'x5': {'1': ['overtime'], '3': ['overtime']}})


def original():
    key = dict(N='night', R='nightOff', A='early', B='late', T='overtime', O='off')
    return {f'x{i}': {str(d): key[k] for d, k in enumerate(line, 1)} for i, line in enumerate((
        'NROONROBNRONROAOANROBNROBNRO', 'BBNRONROONROABNROAAONRONROON',
        'ONROABNROBNRONRONRONROABNROO', 'ROBNROBNROAONRONRONROONROANR',
        'TABOOATOAABOBOTOBOBBOABOABBA', 'AOABTOAOBOTBOABBOBTOABTAOOAB'))}


class OvertimeRetryTests(unittest.TestCase):
    def test_real_placement_changes_only_provisional_counts_and_restarts_proofs(self):
        raw, rows = six(), original()
        self.assertEqual([(e['code'], e['day']) for e in validate(raw, rows)], [('coverage', 3)])
        # 最初の仮配分だけ3:4にそろえる。確定回数は使わず、配置2回とも実計算。
        steps = []
        def step(trial, **options):
            if 'plannedOvertime' not in trial:
                return {'assignments': rows}
            result = solve(trial, **options)
            steps.append((result, options))
            return result
        with patch('solver.service.solve', step):
            result = dispatch(dict(input=raw, seed=5, seconds=5, qualityFirst=True,
                                   allowStaffingShortfall=True, allowRuleExceptions=True))
        self.assertEqual(len(steps), 2)
        draft, opts = steps[0][0], steps[1][1]
        self.assertEqual(draft['staffingShortfallTotal'], 1)
        self.assertTrue(draft['shortfallProvenMinimum'])
        self.assertNotIn('resume', opts)
        self.assertNotIn('initial_assignments', opts)
        self.assertTrue(result['overtimeRetry']['accepted'])
        self.assertEqual(result['overtimeRetry']['changes'][0],
                         dict(staff='x4', before=3, after=4, beforePairs=0))
        self.assertEqual(result['overtimeRetry']['otherPairs'], [])
        self.assertNotIn('shortfallLowerBound', result)
        self.assertNotIn('shortfallProvenMinimum', result)
        self.assertEqual(validate(raw, result['assignments']), [])
        m = result['allocation']
        self.assertEqual(m['overtimeByStaff'], {'x4': 4, 'x5': 3})
        self.assertEqual((m['overtimeTotal'], m['overtimeBalance'], m['surplusTotal'], m['nightSpread']),
                         (7, 1, 0, 0))
        self.assertGreaterEqual(m['fourOvertimePairs'], 1)
        self.assertFalse(result['boundaryComplete'])
        self.assertEqual(result['timing']['maxSeconds'], 5)
        if result['search']['resume']:
            self.assertEqual(result['search']['resume']['plannedOvertime'], m['overtimeByStaff'])

    def test_no_retry_for_equal_different_or_committed_counts(self):
        def choices(raw, a=3, b=4):
            return alternatives(normalize(raw), dict(x4=a, x5=b), validate(six(), original()))
        self.assertEqual(choices(six()), [('x4', 'x5')])
        self.assertEqual(choices(six(), 3, 3), [])
        for key, value in (('overtimeExact', 0), ('overtimeExact', 3), ('overtimePreference', 1),
                           ('nightShiftType', 'all'), ('monthlyDaysOff', 10)):
            raw = six()
            raw['staff'][4][key] = value
            self.assertEqual(choices(raw), [])
        self.assertEqual(choices(dict(six(), requests={'x4': list(range(10, 25))})), [])
        self.assertEqual(choices(dict(six(), locked={'x4': {'3': 'early'}})), [])
        raw = six()
        raw['history']['x5'] = ['off', 'off', 'off', 'off', 'overtime']
        raw['shiftRequests'] = {'x5': {'2': 'overtime'}}
        self.assertEqual(choices(raw), [])
        raw['history']['x4'] = ['overtime', 'off', 'overtime', 'overtime', 'off']
        self.assertEqual(previous_pairs(normalize(raw), original(), 'x4'), 1)

    def test_timeout_does_not_replace_draft_or_resume_another_plan(self):
        raw, rows = six(), original()
        draft = dict(status='DRAFT', assignments=rows, validationErrors=validate(raw, rows),
                     daytimeShortfallTotal=1, shortfallLowerBound=1,
                     search={'resume': {'stage': 'overtime', 'proven': {'conditions': True}}})
        req = dict(input=raw, qualityFirst=True, allowStaffingShortfall=True, seconds=6)
        with patch('solver.service.solve', side_effect=[{'assignments': rows}, draft, {'status': 'UNKNOWN'}]):
            r = dispatch(req)
        self.assertIs(r['assignments'], rows)
        self.assertFalse(r['overtimeRetry']['accepted'])
        self.assertEqual(r['shortfallLowerBound'], 1)
        resume = r['search']['resume']
        self.assertEqual(resume['plannedOvertime'], {'x4': 3, 'x5': 4})
        old = dict(raw)
        del old['firstUnsharedRoster']
        for args in (dict(resume=resume), dict(initialAssignments=rows), dict(improvementPass=True),
                     dict(input=old), dict(input=dict(raw, firstUnsharedRoster=False)),
                     dict(input=dict(raw, firstUnsharedRoster=1)),
                     dict(input=dict(raw, adjustments={'x4': {'1': 'overtime'}}))):
            with patch('solver.service.solve', return_value=draft) as run:
                dispatch(dict(req, **args))
                self.assertNotIn('_pause_after_conditions', run.call_args.kwargs)
                self.assertNotIn('_new_creation', run.call_args.kwargs)
        with patch('solver.service.solve', side_effect=[{'assignments': rows}, {'status': 'FEASIBLE'}]) as run:
            dispatch(req)
            self.assertEqual(run.call_count, 2)

    def test_both_workflows_keep_bounds_separate_and_relay_changed_counts(self):
        def compare(responses, create=False):
            steps = iter(responses)
            async def request(_):
                return next(steps)
            result = asyncio.run((create_normal if create else normal)({}, None, request))
            script = """
              const flow=require('./public/creation-workflow.js');
              const [op,responses]=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
              flow[op]({input:{},request:async()=>responses.shift(),nextSeed:()=>1})
                .then(r=>console.log(JSON.stringify(r.best)));
            """
            js = subprocess.check_output(['node', '-e', script], cwd=Path(__file__).parents[2],
                text=True, input=json.dumps(['create' if create else 'run', responses]))
            self.assertEqual(json.loads(js), result['best'])
            return result['best']
        a = dict(status='DRAFT', seconds=3, staffingShortfallTotal=2, shortfallLowerBound=2,
                 assignments={'x4': {'1': 'late'}}, allocation={'overtimeByStaff': {'x4': 3, 'x5': 4}},
                 search={'continueRecommended': True})
        b = dict(status='DRAFT', seconds=3, staffingShortfallTotal=1,
                 assignments={'x4': {'1': 'early'}}, allocation={'overtimeByStaff': {'x4': 4, 'x5': 3}})
        self.assertNotIn('shortfallLowerBound', compare([a, b]))
        changed = dict(status='FEASIBLE', seconds=3, assignments=b['assignments'], allocation=b['allocation'],
                       overtimeRetry={'accepted': True, 'attempts': 1})
        better = dict(status='OPTIMAL', seconds=3, assignments=changed['assignments'],
                      allocation={'overtimeByStaff': {'x5': 3, 'x4': 4}})
        self.assertEqual(compare([changed, better], True)['overtimeRetry'], changed['overtimeRetry'])
