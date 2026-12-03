"""元の画面側のワークフローが返した架空の結果との比較。"""
import json
from copy import deepcopy
import subprocess
import unittest
from pathlib import Path
from solver.background_normal import create_normal, normal, rank

HERE=Path(__file__).parent

class BackgroundParityTests(unittest.IsolatedAsyncioTestCase):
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
