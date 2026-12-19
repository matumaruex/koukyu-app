'use strict';
const {fullMonth,rankedResult}=require('./mobile_harness.cjs');
// 実画面で、続きの自動計算（段階が終わるまで・各回の上限8分）、送信する条件、失敗・悪化・古い応答の保護を確認する。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={staff:[{id:'local',name:'職員',type:'full',nightShiftType:'all'}],schedules:{}};
function result(ot,{done=false,stage='overtime',short}={}){return {status:short===undefined?'FEASIBLE':'DRAFT',assignments:fullMonth({s0:{'1':'off'}}),seconds:60,
 ...(short===undefined?{}:{staffingShortfallTotal:short}),
 allocation:{overtimeTotal:ot,nightSpread:0},search:{done,continueRecommended:!done,resume:done?null:{stage,idle:3,proven:{}}},boundaryComplete:true,optimizationPolicy:'quality-first-27'};}
const buttons=h=>h.nodes.view.all('button').map(b=>b.textContent);
(async()=>{
 // 仮配分で解が出なかった要求の端数も、累計と次の要求の残り枠に反映する。
 const budgets=[];
 const timed=await require('../../public/creation-workflow.js').run({
  input:{overtimeGapTiers:true},nextSeed:()=>1,request:async req=>{
   budgets.push(req.seconds);
   return {status:'UNKNOWN',seconds:budgets.length===8 ? 0.375 : req.seconds};
  }});
 assert.deepEqual(budgets,[...Array(8).fill(60),59.625]);
 assert.equal(timed.seconds,480);
 assert.equal(timed.rounds[7].seconds,.375);
 assert(timed.rounds.at(-1).timeLimitReached);
 assert.equal(timed.done,false);
 // 段階が終わるまで続きを呼び、前回の表と再開位置を渡す。新規と改善、既存の表あり・なし。
 for(const existing of [false,true]){
  for(const mode of ['new','improve']){
   const manual=existing&&mode==='improve';
   let n=0,progress=null;
   const h=harness(raw,{response:async req=>{
    if(req.improvementPass&&!manual)return result(2,{done:true});
    n++;
    if(n===3)progress=h.get('state.progressStage');
    const r=result(5-n,{done:n===3,stage:n===1?'conditions':'overtime'});
    if(!manual)return r;
    if(req.compareInitial)r.initialRank=h.ctx.CreationWorkflow.rank(rankedResult(result(5)));
    return rankedResult(r);
   }});
   if(existing)h.eval("schedule().assignments=fullMonth({local:{'1':'off'}},days());schedule().workSignature=inputData().signature;schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'FEASIBLE'};");
   const archives=h.get('data.savedTables');await h.ctx.generate(mode);
   const count=manual?3:4;assert.equal(h.calls.length,count);assert.equal(h.calls[0].adaptive,false);assert.equal(h.calls[0].qualityFirst,true);
   assert.equal(h.calls[0].allowStaffingShortfall,true);assert.equal(h.calls[0].allowNightShortfall,false);assert.equal(h.calls[0].allowRuleExceptions,true);
   assert.equal(!!h.calls[0].initialAssignments,existing&&mode==='improve');assert.equal(h.calls[0].resume,undefined);
   assert.deepEqual(h.calls[1].initialAssignments,fullMonth({s0:{'1':'off'}}));
   assert.deepEqual(h.calls[1].resume,{stage:'conditions',idle:3,proven:{}});assert.deepEqual(h.calls[2].resume,{stage:'overtime',idle:3,proven:{}});
   assert(progress.includes('画面を離れても作成を続けます'));
   assert.equal(h.calls.reduce((t,c)=>t+c.seconds,0),60*count);
   assert.equal(h.get('schedule().meta.allocation.overtimeTotal'),2);assert.equal(h.get('schedule().meta.seconds'),60*count);
   assert.equal(h.get('schedule().meta.workflow.done'),true);assert(buttons(h).includes('さらに改善する'));
   assert.deepEqual(h.get('data.savedTables'),archives);assert.equal(h.confirmations.length,0);
  }
 }
 const interrupted=harness(raw,{response:async req=>req.resume?{status:'INVALID_INPUT'}:result(3)});
 await interrupted.ctx.generate();
 assert.equal(interrupted.calls.length,2);
 const retained=interrupted.get('schedule().meta');
 assert.equal(retained.workflow.rounds[1].status,'INVALID_INPUT');
 assert(retained.workflow.rounds[1].seconds<1);
 assert(retained.seconds<61);
 assert(interrupted.get('state.error').includes('完了できなかった'));
 // 良くなり続ける場合も各8分で止め、「さらに改善する」を残す。
 const capped=harness(raw,{response:async()=>result(3)});await capped.ctx.generate();
 assert.equal(capped.calls.length,16);assert.equal(capped.calls.reduce((t,c)=>t+c.seconds,0),960);
 assert.equal(capped.get('schedule().meta.workflow.done'),false);assert(buttons(capped).includes('さらに改善する'));
 // 同じ評価の別配置や証明だけ良い別配置では勤務を動かさない。手動改善も1回だけ。
 for(const local of [false,true]){
  let attempt=0;
  const h=harness(raw,{response:async req=>{
   attempt++;
   const r=result(3,{done:true});
   if(req.improvementPass){r.assignments.s0[1]='early';r.preferencePriorityProven=true;}
   if(req.compareInitial){
    r.initialRank=h.ctx.CreationWorkflow.rank(rankedResult(result(3)));
    return rankedResult(r);
   }
   return r;
  }});
  if(local)h.eval("window.location={hostname:'127.0.0.1'}");
  await h.ctx.generate();
  assert.equal(attempt,2);assert.equal(h.get('schedule().assignments.local[1]'),'off');
  assert.equal(h.get('schedule().meta.seconds'),120);
  await h.ctx.generate('improve');
  assert.equal(attempt,3);assert.equal(h.get('schedule().assignments.local[1]'),'off');
  assert.equal(h.get('schedule().meta.seconds'),120);
  assert(h.nodes.toast.text.includes('元の表を保持'));
 }
 // 人数不足の理論上の下限は回をまたいで高い方を使う。
 let k=0;const bound=harness(raw,{response:async()=>({...result(3,{done:++k%2===0,short:5}),shortfallLowerBound:k===1?2:undefined})});await bound.ctx.generate();
 assert.equal(bound.get('schedule().meta.shortfallLowerBound'),2);assert(bound.nodes.view.text.includes('あと最大3か所減る可能性'));
 const stable=harness(raw,{response:async()=>result(3,{done:true})});await stable.ctx.generate();assert.equal(stable.calls.length,2);
 // 全段階を終えた応答でも、未確認の残業差が残れば手動の改善を隠さない。
 const unconfirmed=harness(raw,{response:async()=>({...result(3,{done:true}),overtimeFairness:{minimumSpreadProven:false}})});
 await unconfirmed.ctx.generate();assert.equal(unconfirmed.calls.length,2);assert(buttons(unconfirmed).includes('さらに改善する'));
 // 停滞終了や公平性の証明だけを理由に、ほかの最少が未確認の表の改善を隠さない。
 for(const missing of ['overtime','placement','metadata']){
  const h=harness(raw,{response:async()=>({...result(3,{done:true}),preferencePriorityProven:true,
   allocation:{overtimeTotal:3,minimumOvertimeProven:missing!=='overtime'},
   overtimeFairness:missing==='metadata'?undefined:{minimumSpreadProven:true}})});
  await h.ctx.generate();assert.equal(h.get('schedule().meta.workflow.done'),true);assert(buttons(h).includes('さらに改善する'));
  assert(h.nodes.view.text.includes('最少の確認が未完了です。'));
  const oldRows=h.get('schedule().assignments');await h.click('さらに改善する','view');await new Promise(setImmediate);
  assert.deepEqual(h.calls[2].initialAssignments,{s0:oldRows.local});assert.equal(h.calls[2].resume,undefined);assert.equal(h.calls.length,3);
  // 条件を編集した古い表、条件違反の表は改善しない。
  h.eval("schedule().requests.local=[2];render()");assert(!buttons(h).includes('さらに改善する'));
 }
 // 全体の最少を確認した通常・人数不足ありの表では非表示。証明が旧方式なら隠さない。
 for(const draft of [false,true]){
  const h=harness(raw,{response:async()=>({...result(3,{done:true,...(draft?{short:1}:{})}),
   ...(draft?{solverStatus:'OPTIMAL'}:{status:'OPTIMAL'})})});
  await h.ctx.generate();assert(!buttons(h).includes('さらに改善する'));
  h.eval("schedule().meta.optimizationPolicy='quality-first-7';render()");assert(buttons(h).includes('さらに改善する'));
 }
 const invalid=harness(raw);invalid.eval("schedule().assignments=fullMonth({local:{1:'off'}},days());schedule().workSignature=inputData().signature;schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'INVALID',workflow:{done:true}};render()");assert(!buttons(invalid).includes('さらに改善する'));
 invalid.eval("schedule().meta.status='VALID';render()");assert(buttons(invalid).includes('さらに改善する'));
 // 作れないときは、理由調べの結果（外す希望）を名前と日付で出す。
 const impossible=harness(raw,{response:async()=>({status:'INFEASIBLE',seconds:.1,diagnosis:{status:'EXPLAINED',proven:true,missingNights:[],droppedWishes:[{kind:'request',staff:'s0',day:3,shift:'off'}]}})});
 await impossible.ctx.generate();assert.equal(impossible.calls.length,1);assert.equal(impossible.get('hasTable()'),false);
 assert(impossible.nodes.view.text.includes('診断候補では次の1件を外しました'));assert(!impossible.nodes.view.text.includes('外すと作れます'));assert(impossible.nodes.view.text.includes('職員 10月18日（日）の希望休'));
 const nights=harness(raw,{response:async()=>({status:'INFEASIBLE',seconds:.1,diagnosis:{status:'EXPLAINED',proven:true,missingNights:[3,4,5,10],droppedWishes:[]}})});
 await nights.ctx.generate();
 const nightText=nights.nodes.view.text;
 assert(nightText.includes('夜勤の不足は最少で4日'));
 assert(nightText.includes('この候補で夜勤が未配置の日：10月18日（日）〜10月20日（火）、10月25日（日）'));
 assert(nightText.includes('未配置の日が変わる場合があります'));
 assert(!/入れる人がいない|埋められない日|希望を外しても埋まりません/.test(nightText));
 for(const proven of [true,false,undefined]){
  const diagnosis={status:'EXPLAINED',proven,missingNights:[3],droppedWishes:[{kind:'request',staff:'s0',day:4}],restShortfalls:[{staff:'s0',required:2,actual:1,missing:1}]};
  const mixed=harness(raw,{response:async()=>({status:'INFEASIBLE',seconds:.1,diagnosis})});
  await mixed.ctx.generate();
  const text=mixed.nodes.view.text;
  assert(text.includes(proven?'最少で1日':'不足日数をさらに減らせるかは未確認'));
  assert.equal(text.includes('最少'),!!proven);
  assert(text.includes('この候補で外した希望・固定')&&text.includes('10月19日（月）の希望休')&&text.includes('1回不足'));
  assert(!text.includes('外すと作れます'));
 }
 const unknown=harness(raw);await unknown.ctx.generate();assert.equal(unknown.calls.length,8);assert(unknown.nodes.notice.textContent.includes('不可能と判定したわけではありません'));
 let n=0;const failure=harness(raw,{response:async()=>{if(n++)throw Error('offline');return result(3);}});await failure.ctx.generate();assert.equal(failure.get('hasTable()'),true);assert.equal(failure.get('schedule().meta.allocation.overtimeTotal'),3);assert(failure.nodes.notice.textContent.includes('確認済み'));
 // 公開版と同じ処理エラー応答をローカル版で受け取った場合も、確認済みの表を残す。
 n=0;const workerFailure=harness(raw,{response:async()=>n++?{status:'WORKER_ERROR',seconds:0}:result(3)});
 workerFailure.eval("window.location={hostname:'127.0.0.1'}");
 await workerFailure.ctx.generate();
 assert.equal(workerFailure.calls.length,2);
 assert.equal(workerFailure.get('schedule().meta.allocation.overtimeTotal'),3);
 assert(workerFailure.nodes.notice.textContent.includes('確認済み'));
 // 悪化した応答は採用せず、その段階情報も使わない（いちばん良い表から最初の段階をやり直す）。
 n=0;const worse=harness(raw,{response:async()=>result(n++?5:3,{done:n>2})});await worse.ctx.generate();
 assert.equal(worse.get('schedule().meta.allocation.overtimeTotal'),3);assert.equal(worse.calls[2].resume,undefined);
 n=0;const proof=harness(raw,{response:async()=>({...result(3,{done:n>0}),preferencePriorityProven:n++===0})});await proof.ctx.generate();assert.equal(proof.get('schedule().meta.preferencePriorityProven'),true);
 const previous=harness(raw,{response:async()=>{throw Error('offline');}});previous.eval("schedule().assignments=fullMonth({local:{'1':'off'}},days());schedule().workSignature=inputData().signature;schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'FEASIBLE',allocation:{overtimeTotal:2}};");await previous.ctx.generate('improve');assert.equal(previous.get('hasTable()'),true);assert.equal(previous.get('schedule().meta.allocation.overtimeTotal'),2);
 let finish;const stale=harness(raw,{response:()=>new Promise(r=>{finish=r;})});const pending=stale.ctx.generate();await new Promise(setImmediate);stale.eval("schedule().requests.local=[2]");finish(result(3));await pending;assert.equal(stale.get('hasTable()'),false);assert.equal(stale.calls.length,1);
 console.log('PASS: 段階が終わるまで続きを自動計算（再開位置・最良の表を渡す）、各回の上限8分、途中経過、下限の表示、作れない理由、失敗/悪化/古い応答の保護');
})().catch(e=>{console.error(e);process.exitCode=1;});
