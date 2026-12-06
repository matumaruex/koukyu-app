"""元の画面側のワークフローが返した架空の結果との比較。"""
import json
from copy import deepcopy
import subprocess
import unittest
from pathlib import Path
from solver.allocation import metrics
from solver.background_normal import create_normal, normal, rank
from solver.input_data import normalize
from solver.service import check_resume, dispatch, initial_rank

HERE=Path(__file__).parent


def night_gap_tables():
    staff = 'ABCDEF'
    raw = {'year': 2026, 'month': 10, 'requiredStaff': [0, 0, 0],
           'nightDistribution': True, 'nightGapSpacing': True,
           'overtimeSpacing': True, 'staffingTargetFirst': True, 'abDistribution': True,
           'staff': [{'id': sid, 'type': 'full', 'nightShiftType': 'all', 'monthlyDaysOff': 0}
                     for sid in staff],
           'history': {sid: ['off'] * 7 for sid in staff}, 'fairnessExcludedStaff': list(staff)}

    def table(owners):
        rows = {sid: {str(day): 'off' for day in range(1, 32)} for sid in staff}
        for day, sid in enumerate(owners, 1):
            rows[sid][str(day)] = 'night'
            if day < 31:
                rows[sid][str(day + 1)] = 'nightOff'
        return rows

    balanced = list('ABCDEF' * 5 + 'A')
    clustered = balanced[:]
    clustered[0], clustered[3] = clustered[3], clustered[0]
    tied = ['C' if sid == 'B' else 'B' if sid == 'C' else sid for sid in balanced]
    return raw, table(clustered), table(balanced), table(tied)


class NightGapApiTests(unittest.TestCase):
    def test_manual_baseline_rank_accepts_integer_day_keys(self):
        raw, clustered, _, _ = night_gap_tables()
        p = normalize(raw)
        integer_days = {sid: {int(day): shift for day, shift in row.items()} for sid, row in clustered.items()}
        self.assertEqual(initial_rank(raw, p, integer_days), initial_rank(raw, p, clustered))

    def test_validate_adds_observations_for_the_new_flag_only(self):
        raw, clustered, _, _ = night_gap_tables()
        request = {'action': 'validate', 'input': raw, 'assignments': clustered}
        result = dispatch(request)
        self.assertEqual(result['status'], 'VALID')
        self.assertEqual(result['validationErrors'], [])
        report = result['nightDistribution']
        self.assertEqual(report['policy'], 'rolling-night-gap-2')
        self.assertEqual((report['penalty'], report['gapExcessTotal'], report['gapExcessMax'],
                          report['combinedPenalty']), (0, 2, 2, 4))
        for actual in (dict(request, assignments={}), dict(request, input=dict(raw, nightGapSpacing=False))):
            self.assertNotIn('nightDistribution', dispatch(actual))
        for flags in ({'nightDistribution': False}, {'nightGapSpacing': None}, {'nightGapSpacing': 1},
                      {'nightGapSpacing': 'true'}, {'nightGapSpacing': []}):
            self.assertEqual(dispatch(dict(request, input=dict(raw, **flags)))['status'], 'INVALID_INPUT')
        legacy = dict(raw)
        del legacy['nightGapSpacing']
        self.assertNotIn('nightDistribution', dispatch(dict(request, input=legacy)))
        self.assertEqual(metrics(normalize(raw), clustered)['minor'] - metrics(normalize(legacy), clustered)['minor'], 400)

    def test_resume_keeps_the_new_policy_names(self):
        resume = {'stage': 'placement', 'optimizationPolicy': 'quality-first-27',
                  'nightDistributionPolicy': 'rolling-night-gap-2', 'idle': 0,
                  'proven': {}, 'proofValues': {}}
        self.assertEqual(check_resume(resume, True), resume)
        for key in ('optimizationPolicy', 'nightDistributionPolicy'):
            with self.assertRaises(ValueError):
                check_resume(dict(resume, **{key: 27}), True)

    def test_manual_edit_displays_the_same_gap_as_independent_validation(self):
        raw, clustered, balanced, _ = night_gap_tables()
        expected = []
        for rows in (clustered, balanced):
            checked = dispatch({'action': 'validate', 'input': raw, 'assignments': rows})
            self.assertEqual(checked['validationErrors'], [])
            expected.append(checked['nightDistribution']['gapExcessMax'])
        self.assertEqual(expected, [2, 0])
        script = """
            const {harness}=require('./mobile_harness.cjs');
            const {raw,tables}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
            const current={schemaVersion:4,savedTables:[],staff:raw.staff.map(st=>({...st,name:`職員${st.id}`})),
                schedules:{'2026-10':{assignments:{},requests:{},history:raw.history,
                    fairnessExcludedStaff:raw.fairnessExcludedStaff}},
                preferences:{staffing:{requiredStaff:raw.requiredStaff,maxReducedSundays:0}}};
            const page=harness(null,{current});
            page.eval('schedule().workSignature=inputData().signature');
            const displayed=tables.map(rows=>{
                page.eval(`schedule().assignments=${JSON.stringify(rows)};render()`);
                return Number(page.nodes.view.text.match(/夜勤のない日が目安を最も超えた日数：([0-9]+)日/)[1]);
            });
            process.stdout.write(JSON.stringify(displayed));
        """
        result = subprocess.run(['node', '-e', script], cwd=HERE, check=True, text=True, capture_output=True,
                                input=json.dumps({'raw': raw, 'tables': [clustered, balanced]}))
        self.assertEqual(json.loads(result.stdout), expected)


class BackgroundParityTests(unittest.IsolatedAsyncioTestCase):
    async def test_night_gap_ranks_and_adoption_match_browser(self):
        raw, clustered, balanced, tied = night_gap_tables()
        p = normalize(raw)

        def candidate(rows, done=True, proof=False):
            allocation = dict(metrics(p, rows), abDistributionPenalty=0)
            result = {'status': 'FEASIBLE', 'assignments': rows, 'seconds': 60,
                      'allocation': allocation, 'preferencePriorityProven': proof,
                      'search': {'done': done, 'continueRecommended': not done}}
            self.assertEqual(rank(result), initial_rank(raw, p, rows))
            return result

        bad, good, equal = map(candidate, (clustered, balanced, tied))
        self.assertEqual(rank(good), rank(equal))
        differences = [x - y for x, y in zip(rank(bad), rank(good)) if x != y]
        self.assertEqual(differences, [400])
        draft = dict(good, status='DRAFT', solverStatus='FEASIBLE', staffingShortfallTotal=1)
        optimal_draft = dict(draft, solverStatus='OPTIMAL')
        scenarios = (
            ([bad, good], None, 'create', good),
            ([good, equal], None, 'create', good),
            ([good, candidate(balanced, proof=True)], None, 'create', candidate(balanced, proof=True)),
            ([draft, optimal_draft], None, 'create', optimal_draft),
            ([candidate(balanced, False), equal], None, 'run', candidate(balanced, False)),
            ([dict(good, initialRank=rank(bad))], clustered, 'create', good),
        )
        for responses, initial, action, expected in scenarios:
            requests = []

            async def solve(request):
                requests.append(request)
                return responses[len(requests) - 1]

            payload = json.dumps({'responses': responses, 'initial': initial, 'action': action})
            script = ('const flow=require("./public/creation-workflow.js");const t=' + payload
                      + ';let i=0;flow[t.action]({input:{nightGapSpacing:true},initialAssignments:t.initial,'
                      'nextSeed:()=>1,request:async()=>t.responses[i++]}).then(r=>console.log(JSON.stringify('
                      '{best:r.best,initialRank:r.initialRank,ranks:t.responses.map(flow.rank)})));')
            browser = json.loads(subprocess.check_output(['node', '-e', script], cwd=HERE.parent.parent))
            python = await (normal if action == 'run' else create_normal)(raw, initial, solve)
            self.assertEqual(browser['ranks'], list(map(rank, responses)))
            self.assertEqual(browser['best'], python['best'])
            self.assertEqual(python['best'], expected | ({'initialRank': rank(bad)} if initial else {}))
            self.assertEqual(browser.get('initialRank'), python.get('initialRank'))
            if initial:
                self.assertTrue(requests[0]['compareInitial'])

    async def test_report_keeps_unconfirmed_stages_and_actual_budget_exit(self):
        for done in (False, True):
            response = {'status': 'FEASIBLE', 'seconds': 60, 'assignments': {'s0': {'1': 'early'}},
                        'search': {'done': done, 'continueRecommended': not done,
                                   'unconfirmedStages': ['placement'],
                                   'reason': 'stalled' if done else 'placement_unconfirmed'}}
            async def solve(_):
                return response
            result = await normal({}, None, solve)
            script = ('const flow=require("./public/creation-workflow.js");'
                      'flow.run({input:{},nextSeed:()=>1,request:async()=>(' + json.dumps(response)
                      + ')}).then(r=>console.log(JSON.stringify(r.rounds)));')
            rounds = json.loads(subprocess.check_output(['node', '-e', script], cwd=HERE.parent.parent))
            self.assertEqual(result['rounds'], rounds)
            self.assertEqual(rounds[-1]['unconfirmedStages'], ['placement'])
            self.assertEqual(bool(rounds[-1].get('timeLimitReached')), not done)

    def test_staffing_target_rank_matches_local_browser(self):
        # 不足 → 超過 → 残業合計。残業を増やすだけの候補は採用しない。
        candidates = [
            {'staffingShortfallTotal': shortage, 'allocation': {
                'staffingTargetFirst': True, 'surplusTotal': surplus, 'overtimeTotal': overtime}}
            for shortage, surplus, overtime in ((0, 0, 30), (0, 0, 31), (0, 2, 27), (1, 0, 0))]
        ranks = [rank(candidate) for candidate in candidates]
        script = ('const flow=require("./public/creation-workflow.js");'
                  'console.log(JSON.stringify(' + json.dumps(candidates) + '.map(flow.rank)))')
        browser_ranks = json.loads(subprocess.check_output(['node', '-e', script], cwd=HERE.parent.parent))
        self.assertEqual(browser_ranks, ranks)
        self.assertTrue(all(a < b for a, b in zip(ranks, ranks[1:])))

    async def test_new_arrangement_exceptions_match_browser_and_keep_better_candidate(self):
        base = {'status': 'FEASIBLE', 'seconds': 1, 'allocation': {'overtimeTotal': 0}}
        for field in ('isolatedWorkExceptions', 'restStreakExceptions'):
            with self.subTest(field=field):
                good = dict(base, assignments={'s0': {'1': 'early'}}, staffingShortfallTotal=1,
                            **{field: 0})
                bad = dict(base, assignments={'s0': {'1': 'late'}}, staffingShortfallTotal=0,
                           **{field: 1})
                for order in ([good, bad], [bad, good]):
                    replies = deepcopy(order)
                    replies[0]['search'] = {'continueRecommended': True}
                    replies[1]['search'] = {'done': True}
                    script = ('const flow=require("./public/creation-workflow.js");const rows='
                              + json.dumps(replies) + ';let i=0;flow.run({input:{},'
                              'nextSeed:()=>1,request:async()=>rows[i++]}).then(r=>console.log(JSON.stringify(r.best)));')
                    expected = json.loads(subprocess.check_output(
                        ['node', '-e', script], cwd=HERE.parent.parent, text=True))
                    iterator = iter(replies)
                    async def solve(_): return next(iterator)
                    result = await normal({}, None, solve)
                    self.assertEqual(result['best'], expected)
                    self.assertEqual(result['best'][field], 0)

    async def test_period_improvement_keeps_one_shared_reference_through_later_rounds(self):
        def reply(unmet, worst, shift):
            return {'status': 'FEASIBLE', 'seconds': 1, 'assignments': {'a': {'1': shift}},
                    'allocation': {'periodBalanceProfile': [worst], 'overtimeSpacingProfile': [0],
                                   'periodBalancePenalty': worst},
                    'nightRestPreferences': {'unmet': [{}] * unmet, 'metCount': 12 - unmet},
                    'search': {'done': True}}

        first, balanced, over = reply(7, 3, 'early'), reply(9, 2, 'late'), reply(10, 1, 'off')
        for result, severe in [(first, 3), (balanced, 1), (over, 0)]:
            result['allocation']['periodSevereStaff'] = severe
        first['status'] = 'OPTIMAL'
        for r in (balanced, over):
            r['allocation'].update(periodPreferenceReference=7, periodSevereReference=3)
        balanced['search'] = {'continueRecommended': True}
        replies = [first, balanced, over]
        calls = []
        async def solve(req):
            calls.append(req)
            return replies[len(calls) - 1]
        run = await create_normal({'periodBalance': True, 'nightGapSpacing': True}, None, solve)
        self.assertEqual(run['best'], balanced)
        self.assertEqual(calls[2]['input']['periodPreferenceReference'], 7)
        self.assertEqual(calls[2]['input']['periodSevereReference'], 3)
        script = ("const flow=require('./public/creation-workflow.js'), calls=[], replies=JSON.parse(process.argv[1]);"
                  "flow.create({input:{periodBalance:true,nightGapSpacing:true},nextSeed:()=>1,"
                  "request:async r=>{calls.push(r);return replies[calls.length-1]}})"
                  ".then(r=>console.log(JSON.stringify([r.best,calls[2].input.periodPreferenceReference,calls[2].input.periodSevereReference])))")
        self.assertEqual(json.loads(subprocess.check_output(['node','-e',script,json.dumps(replies)],
                                                           cwd=HERE.parents[1])), [balanced, 7, 3])

    async def test_automatic_improvement_preserves_tied_rows_and_time_budget(self):
        first = {'status': 'FEASIBLE', 'assignments': {'s0': {'1': 'early'}},
                 'allocation': {'minor': 3}, 'seconds': 60, 'search': {'done': True}}
        for score, expected in ((2, 'late'), (3, 'early'), (4, 'early')):
            with self.subTest(score=score):
                extra = dict(first, assignments={'s0': {'1': 'late'}}, allocation={'minor': score},
                             preferencePriorityProven=True)
                calls, stages = [], []
                async def solve(req):
                    calls.append(req)
                    return [first, extra][len(calls)-1]
                async def progress(stage): stages.append(stage)
                result = await create_normal({}, None, solve, progress)
                self.assertEqual(result['best']['assignments']['s0']['1'], expected)
                self.assertEqual(result['seconds'], 120)
                self.assertEqual(stages, ['conditions', 'improvement'])
                self.assertNotIn('improvementPass', calls[0])
                self.assertTrue(calls[1]['improvementPass'])
                self.assertEqual(calls[1]['initialAssignments'], first['assignments'])
                self.assertNotIn('resume', calls[1])

    async def test_second_pass_failure_and_proven_optimum(self):
        first = {'status': 'FEASIBLE', 'assignments': {'s0': {'1': 'early'}},
                 'seconds': 1, 'search': {'done': True}}
        replies = iter([first, {'status': 'WORKER_ERROR', 'seconds': 0}])
        async def solve(_): return next(replies)
        result = await create_normal({}, None, solve)
        self.assertEqual(result['best'], first)
        self.assertTrue(result['error'])
        for status in ({'status': 'OPTIMAL'}, {'status': 'DRAFT', 'solverStatus': 'OPTIMAL'}):
            replies = iter([dict(first, **status)])
            result = await create_normal({}, None, solve)
            self.assertEqual(len(result['rounds']), 1)

    async def test_single_work_priority_remains_above_rest_streak(self):
        replies = [{'status': 'FEASIBLE', 'seconds': 1, 'assignments': {'s0': {'1': 'early'}},
                    'isolatedWorkExceptions': 0, 'restStreakExceptions': 9,
                    'search': {'continueRecommended': True}},
                   {'status': 'FEASIBLE', 'seconds': 1, 'assignments': {'s0': {'1': 'late'}},
                    'isolatedWorkExceptions': 1, 'restStreakExceptions': 0,
                    'search': {'done': True}}]
        iterator = iter(replies)
        async def solve(_): return next(iterator)
        result = await normal({}, None, solve)
        self.assertEqual(result['best'], replies[0])

    async def test_normal(self):
        cases=json.loads((HERE/'background_normal_cases.json').read_text(encoding='utf8'))
        for case in cases:
            calls=[]
            async def solve(request):
                calls.append({k:v for k,v in request.items() if k not in ('allowStaffingShortfall','allowNightShortfall','allowRuleExceptions')})
                return case['replies'][len(calls)-1]
            result=await normal({'staff':[]},{'z':{'1':'off'}},solve)
            self.assertEqual(calls,case['calls'])
            self.assertEqual(result,case['result'])

    async def test_progress_contains_only_public_stage_names(self):
        stages = []
        async def progress(stage): stages.append(stage)
        replies = iter([{'status':'FEASIBLE','assignments':{'s0':{'1':'off'}},'seconds':2,
                         'search':{'continueRecommended':True,'resume':{'stage':'overtime'}}},
                        {'status':'OPTIMAL','assignments':{'s0':{'1':'off'}},'seconds':1}])
        async def solve(_): return next(replies)
        result = await normal({}, None, solve, progress=progress)
        self.assertEqual(stages, ['conditions', 'overtime'])
        self.assertTrue(result['done'])

    async def test_solver_error_retains_existing_best(self):
        best={'status':'FEASIBLE','assignments':{'s0':{'1':'off'}},'seconds':60,
              'allocation':{'overtimeTotal':2},'search':{'continueRecommended':True}}
        replies=iter([best,{'status':'WORKER_ERROR','seconds':0}])
        async def solve(_): return next(replies)
        result=await normal({},None,solve)
        self.assertEqual(result['best'],best)
        self.assertTrue(result['error'])

if __name__=='__main__': unittest.main()
