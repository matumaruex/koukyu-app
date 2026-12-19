'use strict';
// 実際の BackgroundJob と画面を通す。正常な表から意図的に行・日・記号を壊す。
const assert=require('node:assert/strict'),{harness,fullMonth,rankedResult}=require('./mobile_harness.cjs');
const raw={staff:['a','b'].map(id=>({id,name:'架空'+id,type:'full',nightShiftType:'all'})),schedules:{}};
const jobKey='koukyu_background_job_v1',workKey='koukyu_v4_work';
const tick=()=>new Promise(setImmediate);
const result=()=>({best:{status:'FEASIBLE',assignments:fullMonth({s0:{1:'early'},s1:{1:'night'}})},seconds:1,rounds:[]});
function existing(response){
 const h=harness(null,{current:raw,backgroundActual:true,response});
 h.ctx.old=fullMonth({a:{1:'late'},b:{1:'early'}});
 h.eval("schedule().assignments=old;schedule().workSignature=inputData().signature;schedule().meta={status:'VALID',tableSignature:JSON.stringify(old)};save(true);render()");
 return h;
}
(async()=>{
 const changes=[
  r=>delete r.best.assignments.s1,
  r=>r.best.assignments.x=r.best.assignments.s1,
  r=>{r.best.assignments.x=r.best.assignments.s1;delete r.best.assignments.s1;},
  r=>r.best.assignments.s1=null,
  r=>r.best.assignments.s1=Array(31).fill('off'),
  r=>delete r.best.assignments.s0[31],
  r=>r.best.assignments.s0[32]='early',
  r=>{delete r.best.assignments.s0[1];r.best.assignments.s0['01']='late';},
  r=>r.best.assignments.s0[1]='constructor',
  r=>r.best.assignments.s0[1]=['off'],
  r=>r.best.assignments.s0[1]=null,
  r=>delete r.best.assignments,
  r=>r.best.status='UNKNOWN',
  r=>delete r.rounds,
  r=>delete r.seconds,
  r=>{r.last=r.best;delete r.best;},
  r=>delete r.best
 ];
 for(const change of changes){
  const broken=result();change(broken);
  const h=existing(async p=>p.action==='start'?{runId:'broken'}:{status:'completed',result:broken});
  const stored=h.values.get(workKey),before=h.get('schedule()');
  await h.ctx.generate();
  assert.deepEqual(h.get('schedule()'),before,String(change));
  assert.equal(h.values.get(workKey),stored);
  assert.equal(h.get('state.busy'),false);
  assert(h.nodes.notice.textContent.includes('不完全'));
  assert(h.values.has(jobKey)&&h.nodes.view.text.includes('作成結果を再取得する'));
  assert(!h.nodes.view.text.includes('条件や表が変わったため'));
 }
 // 改善の失敗後も作成IDを保持。再読込しても壊れた応答なら保持し、同じIDだけ再取得する。
 let valid=false;
 const completed=result();completed.best=rankedResult(completed.best);
 completed.initialRank=require('../../public/creation-workflow.js').rank(rankedResult({allocation:{minor:1}}));
 const respond=async p=>p.action==='start'?{runId:'resume'}:{status:'completed',result:valid?completed:null};
 const h=existing(respond),stored=h.values.get(workKey);
 await h.ctx.generate('improve');assert(h.calls[0].initialAssignments);
 assert.equal(h.values.get(workKey),stored);
 const reopened=harness(null,{stored:Object.fromEntries(h.values),backgroundActual:true,response:respond});
 await tick();await tick();
 assert.equal(reopened.values.get(workKey),stored);assert(reopened.values.has(jobKey));
 valid=true;await reopened.click('作成結果を再取得する','view');await tick();
 assert.deepEqual(reopened.calls.map(p=>[p.action,p.runId]),[['status','resume'],['status','resume']]);
 assert(!reopened.values.has(jobKey));assert.equal(reopened.get('schedule().assignments.a[1]'),'early');
 // 初回作成では空の表のまま。受け取りを取り消して新規作成へ戻れる。
 const empty=harness(null,{current:raw,backgroundActual:true,response:async p=>p.action==='start'?{runId:'cancel'}:p.action==='cancel'?{status:'cancelled'}:{status:'completed',result:{}}});
 await empty.ctx.generate();assert(!empty.get('hasTable()')&&!empty.get('ready()'));
 await empty.click('以前の作成結果の受け取りを取り消す','view');
 assert(!empty.values.has(jobKey));assert(empty.nodes.view.text.includes('新しく作る'));
 // ローカルの不完全な候補を追加計算にも使わない。
 const bad={status:'FEASIBLE',assignments:{s0:{1:'off'}},search:{continueRecommended:true}};
 const pc=existing(async()=>bad);pc.eval("window.location={hostname:'127.0.0.1'}");
 const original=pc.values.get(workKey);
 await pc.ctx.generate();assert.equal(pc.calls.length,1);assert.equal(pc.values.get(workKey),original);
 assert(!pc.values.has(jobKey));
 // 完全な初回候補を受信した後の追加計算で異常があれば、先の候補を残す。
 let n=0;
 const extra=existing(async()=>++n===1?{...result().best,seconds:1,search:{done:true}}:bad);
 extra.eval("window.location={hostname:'127.0.0.1'}");
 await extra.ctx.generate();
 assert.equal(n,2);assert.equal(extra.get('schedule().assignments.a[1]'),'early');
 assert.equal(Object.keys(extra.get('schedule().assignments.b')).length,31);
 assert(extra.nodes.notice.textContent.includes('追加計算を完了できなかった'));
 // 調整時にも欠けた表を採用可能にしない。
 pc.ctx.storeAdjustment('a',1,'early');await pc.ctx.runAdjustment();
 assert.equal(pc.calls.at(-1).action,'adjust');assert(pc.nodes['dialog-body'].text.includes('不完全'));
 assert(!pc.nodes['dialog-body'].text.includes('この候補を採用する'));
 assert.equal(pc.get('schedule().assignments.a[1]'),'late');
 // 日数は対象期間から決まる。下書きも全職員・全日分を要求する。
 for(const [year,month,n] of [[2026,2,28],[2028,2,29],[2026,4,30],[2026,12,31]]){
  const payload={p:{year,month},map:{s0:'a',s1:'b'}};
  const r=result();r.best.status='DRAFT';r.best.assignments=fullMonth({s0:{},s1:{}},n);
  assert(h.ctx.completeRun(r,payload));delete r.best.assignments.s1[n];assert(!h.ctx.completeRun(r,payload));
 }
 console.log('PASS: incomplete results, retry, reload, cancellation, PC, adjustment, calendar');
})().catch(e=>{console.error(e);process.exit(1);});
