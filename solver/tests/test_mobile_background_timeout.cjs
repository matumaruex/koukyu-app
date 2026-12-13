'use strict';
// 通信期限は仮想タイマーで発火させ、実時間待ちや外部への送信をしない。
const assert=require('node:assert/strict'),{harness,fullMonth}=require('./mobile_harness.cjs');
const raw={staff:[{id:'a',name:'架空',type:'full',nightShiftType:'all'}],schedules:{}};
const key='koukyu_background_job_v1',tick=()=>new Promise(setImmediate);
const completed={status:'completed',result:{best:{status:'FEASIBLE',assignments:fullMonth({s0:{1:'early'}})},seconds:1,rounds:[]}};
function setup(response){
 const h=harness(null,{current:raw,backgroundActual:true,response});
 h.ctx.old=fullMonth({a:{1:'late'}});
 h.eval("schedule().assignments=old;schedule().workSignature=inputData().signature;schedule().meta={status:'VALID'};save(true);render()");
 const pending=new Map();
 h.ctx.setTimeout=(fn,ms)=>{pending.set(fn,ms);return fn;};
 h.ctx.clearTimeout=id=>pending.delete(id);
 h.fire=async ms=>{
  const entry=[...pending].find(([,delay])=>delay===ms);
  assert(entry,'missing timer '+ms);
  pending.delete(entry[0]);entry[0]();await tick();
 };
 return h;
}
(async()=>{
 let late,signal;
 const start=setup((p,opts)=>{signal=opts.signal;return new Promise(resolve=>late=resolve);});
 const lost=start.ctx.generate();start.ctx.generate();await tick();
 assert.equal(start.calls.length,1);assert.equal(start.calls[0].requireReceipt,true);
 await start.fire(20000);await lost;
 assert(signal.aborted);assert(!start.get('state.busy'));assert(!start.values.has(key));
 late({runId:'wrun_LOST'});await tick();
 assert.equal(start.calls.length,1);assert.equal(start.get('schedule().assignments.a[1]'),'late');

 let online=false,resolveOld;
 const h=setup(p=>{
  if(p.action==='start')return {runId:'wrun_TEST'};
  if(online)return completed;
  return new Promise(resolve=>resolveOld=resolve);
 });
 const first=h.ctx.generate();await tick();
 assert(!h.get('state.progressStage').includes('画面を離れても'));
 const stored=h.values.get(key);
 assert(stored);
 for(let i=0;i<3;i++){
  await h.fire(12000);
  if(i<2)await h.fire(4000);
 }
 await first;
 assert(!h.get('state.busy'));assert.equal(h.values.get(key),stored);
 assert(h.nodes.view.text.includes('作成結果を再取得する'));
 assert(h.nodes.notice.textContent.includes('一時停止'));
 assert.equal(h.get('schedule().assignments.a[1]'),'late');
 await h.ctx.generate();assert.equal(h.calls.length,4);
 online=true;await h.click('作成結果を再取得する','view');await tick();
 assert.equal(h.get('schedule().assignments.a[1]'),'early');assert(!h.values.has(key));
 assert.deepEqual(h.calls.map(p=>p.action),['start','status','status','status','status']);
 assert(h.calls.slice(1).every(p=>p.confirmStart&&p.runId==='wrun_TEST'&&p.token===h.calls[0].token));
 resolveOld({status:'failed'});await tick();
 assert.equal(h.get('schedule().assignments.a[1]'),'early');

 const body=setup(()=>{throw Error('unused');});
 let n=0;
 body.ctx.fetch=async()=>({ok:true,json:async()=>++n===1?{runId:'wrun_BODY'}:n===2?new Promise(()=>{}):completed});
 const retry=body.ctx.generate();await tick();await body.fire(12000);await body.fire(4000);await retry;
 assert.equal(body.get('schedule().assignments.a[1]'),'early');
 const stopped=setup(p=>p.action==='start'?{runId:'wrun_STOP'}:p.action==='cancel'?{status:'cancelled'}:new Promise(()=>{}));
 const run=stopped.ctx.generate();await tick();stopped.ctx.cancelGeneration();await stopped.fire(12000);await run;
 assert(!stopped.values.has(key));assert.equal(stopped.get('schedule().assignments.a[1]'),'late');
 assert.deepEqual(stopped.calls.map(p=>p.action),['start','status','cancel']);

 const quota=setup(p=>p.action==='start'?{runId:'wrun_QUOTA'}:{status:'cancelled'});
 const write=quota.ctx.localStorage.setItem;
 quota.ctx.localStorage.setItem=(k,v)=>{if(k===key)throw Error('Quota');write(k,v);};
 await quota.ctx.generate();
 assert.deepEqual(quota.calls.map(p=>p.action),['start','cancel']);
 const expired=setup(p=>p.action==='start'?{runId:'wrun_EXPIRED'}:{status:'expired'});
 await expired.ctx.generate();
 assert(!expired.values.has(key));assert(expired.nodes.notice.textContent.includes('確認期限'));
 assert.equal(expired.get('schedule().assignments.a[1]'),'late');
 const waiting=setup(p=>p.action==='start'?{runId:'wrun_WAIT'}:{status:'not_ready'});
 const slow=waiting.ctx.generate();await tick();
 for(let i=0;i<14;i++)await waiting.fire(4000);
 await slow;assert(waiting.values.has(key));assert(!waiting.get('state.busy'));
 const long=setup(p=>p.action==='start'?{runId:'wrun_LONG'}:{status:'running'});
 const startTime=Date.now();long.ctx.Date.now=()=>startTime;
 const polling=long.ctx.generate();await tick();
 assert(long.get('state.progressStage').includes('画面を離れても'));
 long.ctx.Date.now=()=>startTime+1200000;await long.fire(4000);await polling;
 assert(long.values.has(key));assert(!long.get('state.busy'));assert.equal(long.calls.length,2);
 console.log('PASS: 開始・本文の無応答、再取得、中止、容量不足、開始期限');
})().catch(e=>{console.error(e);process.exitCode=1;});
