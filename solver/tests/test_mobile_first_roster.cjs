'use strict';
// 許可を付けるのは最初の新規依頼だけ。既存の勤務、調整、控え、署名には持ち越さない。
const assert=require('node:assert/strict'),{harness,fullMonth}=require('./mobile_harness.cjs');
const raw={staff:[{id:'a',name:'架空A',type:'full',nightShiftType:'all'}],schedules:{}};
const answer={status:'OPTIMAL',assignments:fullMonth({s0:{1:'early'}}),seconds:1,search:{done:true},boundaryComplete:true};
const tick=()=>new Promise(setImmediate);
function make(response=async()=>answer,actual=false){
 const h=harness(null,{current:raw,response,backgroundActual:actual});
 if(!actual)h.eval("window.location={hostname:'localhost'}");
 return h;
}
(async()=>{
 const fresh=make(),sig=fresh.get('inputData().signature');
 await fresh.ctx.generate('new');
 assert.equal(fresh.calls[0].input.firstUnsharedRoster,true);
 assert.equal(fresh.get('inputData().signature'),sig);
 assert.equal(fresh.get('schedule().workSignature'),sig);
 assert(!JSON.stringify([...fresh.values]).includes('firstUnsharedRoster'));
 await fresh.ctx.generate('new');
 assert.equal(fresh.calls.at(-1).input.firstUnsharedRoster,undefined);
 await fresh.ctx.generate('improve');
 assert.equal(fresh.calls.at(-1).input.firstUnsharedRoster,undefined);
 fresh.ctx.saveTableDialog();await fresh.click('保存する');
 fresh.eval('schedule().assignments={};delete schedule().meta;delete schedule().workSignature');
 await fresh.ctx.generate('new');
 assert.equal(fresh.calls.at(-1).input.firstUnsharedRoster,undefined);
 const specified=make();
 specified.eval("schedule().adjustments={a:{1:'early'}}");
 await specified.ctx.generate('new');
 assert.equal(specified.calls[0].input.firstUnsharedRoster,undefined);
 assert(!specified.calls[0].input.adjustments);
 assert(specified.get('!schedule().adjustments&&schedule().workSignature===inputData().signature'));
 const failed=make(async()=>({status:'INFEASIBLE'}));
 failed.eval("schedule().adjustments={a:{1:'late'}};schedule().locked={a:{2:'off'}}");
 await failed.ctx.generate('new');
 assert(!failed.calls[0].input.adjustments);
 assert.equal(failed.calls[0].input.locked.s0[2],'off');
 assert.equal(failed.get('schedule().adjustments.a[1]'),'late');
 await failed.ctx.generate('improve');
 assert.equal(failed.calls.at(-1).input.adjustments.s0[1],'late');
 const blocked=make();
 await blocked.ctx.generate('new');
 blocked.eval("schedule().adjustments={a:{1:'early'}};save(true);schedule().workSignature=inputData().signature;render()");
 const original=blocked.get('schedule().assignments'),write=blocked.ctx.localStorage.setItem;
 blocked.ctx.localStorage.setItem=(k,v)=>{if(k==='koukyu_v4_work')throw Error('quota');write(k,v);};
 await blocked.ctx.generate('new');
 assert.equal(blocked.get('schedule().adjustments.a[1]'),'early');
 assert.deepEqual(blocked.get('schedule().assignments'),original);
 // 公開版の受け取りを使う経路でも、作成の最初の送信だけで判定できる。
 const cloud=make(async p=>p.action==='start'?{runId:'wrun_TEST'}:
  {status:'completed',result:{best:answer,last:answer,seconds:1,rounds:[{}],done:true}},true);
 await cloud.ctx.generate('new');
 assert.equal(cloud.calls[0].action,'start');
 assert.equal(cloud.calls[0].input.firstUnsharedRoster,true);
 assert.equal(cloud.get('schedule().assignments.a[1]'),'early');
 cloud.eval("schedule().adjustments={a:{1:'late'}};schedule().adjustmentDraft={a:{2:'late'}}");
 await cloud.ctx.generate('new');
 assert(!cloud.calls.filter(c=>c.action==='start')[1].input.adjustments);
 assert(cloud.get('!schedule().adjustments&&!schedule().adjustmentDraft&&!workChanged()'));
 assert.equal(cloud.calls.filter(c=>c.action==='start')[1].input.firstUnsharedRoster,undefined);
 // 作成中に条件は変わらず、表だけ変わった場合も上書きしない。
 let finish;
 const race=make(()=>new Promise(resolve=>finish=resolve));
 const started=race.ctx.generate('new');await tick();
 race.ctx.newer=fullMonth({a:{1:'late'}});
 race.eval('schedule().assignments=newer');
 finish(answer);await started;
 assert.equal(race.get('schedule().assignments.a[1]'),'late');
 console.log('新規作成の範囲・署名・古い応答 ok');
})().catch(e=>{console.error(e);process.exitCode=1;});
