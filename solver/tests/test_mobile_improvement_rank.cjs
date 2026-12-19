'use strict';
// 手直し後の表には採点済みの集計がない。作成IDの受取とPCの継続計算の両方を通す。
const assert=require('node:assert/strict'),{harness,fullMonth,rankedResult}=require('./mobile_harness.cjs');
const raw={staff:[{id:'a',name:'架空甲',type:'full',nightShiftType:'all',canOvertime:false}],schedules:{}};
const job='koukyu_background_job_v1',work='koukyu_v4_work',message='元の表と比較できなかった';
const tick=()=>new Promise(setImmediate);
// この架空例は夜勤対象1人・残業対象なし。末尾3項目は微調整、残業分布、A/B配置。
function rank(minor){return [...Array(24).fill(0),minor,0,0];}
function run(minor=0){
 return {initialRank:rank(22),seconds:1,rounds:[],best:rankedResult({status:'FEASIBLE',
  assignments:fullMonth({s0:{8:'early'}}),seconds:1,allocation:{minor},search:{done:true}})};
}
function start(pc,result,stored){
 const response=async p=>{
  if(p.action==='start')return {runId:'comparison'};
  if(p.action==='status')return {status:'completed',result};
  return {...result.best,initialRank:result.initialRank};
 };
 const h=harness(null,{...(stored?{stored}:{current:raw}),backgroundActual:true,response});
 if(pc)h.eval("window.location={hostname:'127.0.0.1'}");
 if(!stored)h.eval("schedule().assignments=fullMonth({a:{8:'late'}},days());schedule().workSignature=inputData().signature;schedule().meta={status:'VALID',tableSignature:JSON.stringify(schedule().assignments)};save(true);render()");
 return h;
}
(async()=>{
 for(const pc of [false,true]){
  for(const damage of [
   r=>delete r.initialRank, r=>r.initialRank=null, r=>r.initialRank={}, r=>r.initialRank=[],
   r=>r.initialRank.push(0), r=>r.initialRank.pop(), r=>r.initialRank[26]=null,
   r=>r.initialRank[24]='22', r=>r.initialRank[24]=true, r=>r.initialRank[24]=1.5,
   r=>delete r.best.optimizationPolicy, r=>r.best.optimizationPolicy='quality-first-28',
   r=>delete r.best.allocation, r=>delete r.best.allocation.minor, r=>r.best.allocation.minor='0',
   r=>r.best.allocation.periodBalanceProfile=[null], r=>r.best.allocation.staffingTargetFirst=false
  ]){
   const result=run();damage(result);
   const h=start(pc,result),before=h.get('schedule()'),disk=h.values.get(work);
   await h.ctx.generate('improve');
   assert(h.calls[0].initialAssignments, String(damage));
   assert.deepEqual(h.get('schedule()'),before,String(damage));
   assert.equal(h.values.get(work),disk);
   assert(h.nodes.notice.textContent.includes(message),String(damage));
   assert.equal(h.values.has(job),!pc);
   assert(!h.get('state.busy'));
  }
  for(const [score,shift] of [[0,'early'],[22,'late'],[23,'late']]){
   const h=start(pc,run(score));
   await h.ctx.generate('improve');
   assert.equal(h.get('schedule().assignments.a[8]'),shift);
   assert(!h.values.has(job));assert(!h.nodes.notice.textContent.includes(message));
   if(score!==0)assert(h.nodes.toast.text.includes('元の表を保持'));
  }
  // 元表にも集計がある場合、比較元の欠落を古い集計で埋めない。
  const broken=run();delete broken.initialRank;
  const h=start(pc,broken);h.ctx.prior=rankedResult({allocation:{minor:42}});
  h.eval('Object.assign(schedule().meta,prior);save(true);render()');
  await h.ctx.generate('improve');
  assert.equal(h.get('schedule().assignments.a[8]'),'late');
  assert(h.nodes.notice.textContent.includes(message));
  // 同じ勤務に対する証明更新と、新規作成には影響しない。
  const proof=run(22);proof.best.status='OPTIMAL';proof.best.assignments.s0[8]='late';
  const same=start(pc,proof);await same.ctx.generate('improve');
  assert.equal(same.get('metadata().status'),'OPTIMAL');
  const fresh=start(pc,broken);broken.best.status='OPTIMAL';await fresh.ctx.generate('new');
  assert.equal(fresh.get('schedule().assignments.a[8]'),'early');
 }
 // 途中再開では残業0回も追加改善。再読込で検査情報を失っても新規扱いしない。
 const r=run();delete r.initialRank;
 const h=start(false,r);await h.ctx.generate('improve');
 const stored=Object.fromEntries(h.values),copy=JSON.parse(stored[work]);
 assert.equal(JSON.parse(stored[job]).startOvertime,0);
 delete copy.schedules['2026-10'].meta;
 const stale=start(false,run(),{...stored,[work]:JSON.stringify(copy)});await tick();await tick();
 assert.equal(stale.get('schedule().assignments.a[8]'),'late');
 assert(stale.nodes.notice.textContent.includes(message));assert(stale.values.has(job));
 const resumed=start(false,r,stored);await tick();await tick();
 assert(resumed.nodes.notice.textContent.includes(message));
 r.initialRank=rank(22);await resumed.click('作成結果を再取得する','view');await tick();
 assert.deepEqual(resumed.calls.map(p=>[p.action,p.runId]),[['status','comparison'],['status','comparison']]);
 assert.equal(resumed.get('schedule().assignments.a[8]'),'early');assert(!resumed.values.has(job));
 console.log('PASS: 比較元の欠損・評価方式・悪化と同点・証明更新・新規作成・再取得');
})().catch(e=>{console.error(e);process.exitCode=1;});
