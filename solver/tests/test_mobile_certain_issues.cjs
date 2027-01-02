'use strict';
// 原因案内は入力の確実な範囲だけ。診断用に希望を外した案を成立表と呼ばない。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
function start(response){
 const staff=Array.from({length:7},(_,i)=>({id:'u'+i,name:'仮'+'ABCDEFG'[i],type:'full',nightShiftType:'all',monthlyDaysOff:9,fixedDaysOff:true,canOvertime:false}));
 const history=Object.fromEntries(staff.map(s=>[s.id,Array(5).fill('off')]));
 history.u1[4]='night';history.u2.splice(-2,2,'night','nightOff');
 const current={schemaVersion:4,staff,savedTables:[],preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[3,3,2],maxReducedSundays:0}},
  schedules:{'2026-02':{requests:{u0:[5],u1:[1,5],u5:[5]},assignments:{},history}}};
 const h=harness(null,{current,response:async()=>response});h.eval('state.year=2026;state.month=2;render()');return h;
}
const issues=h=>h.get('certainIssues(inputData())');
(async()=>{
 const failure={status:'INFEASIBLE',fixedGapConflicts:[],diagnosis:{status:'EXPLAINED',proven:true,droppedWishes:[{kind:'request',staff:'s1',day:1}]}};
 const h=start(failure),before=h.get('inputData().signature');
 await h.ctx.generate();
 const text=h.nodes.view.text;
 for(const s of ['仮B 2月16日','2月15日（日）の夜勤の翌日は明け','希望休とは両立しません','希望だけ直しても','2月20日','昼は最大2人／必要3人','朝・夕は合わせて延べ1枠以上不足'])assert(text.includes(s),s);
 for(const s of ['残業配分','残業の仮配分','外すと作れます'])assert(!text.includes(s),s);
 await h.click('仮Bの希望を確認','view');assert(h.nodes['dialog-body'].text.includes('仮Bさんの希望入力'));
 assert.equal(h.get('inputData().signature'),before);
 h.eval('schedule().requests.u1=[5]');
 assert.equal(issues(h).conflicts.length,0);assert.equal(issues(h).shortages.length,1);
 h.eval("schedule().requests.u2=[4,7,10,13,16,19,22,25,28]");
 assert(issues(h).conflicts[0].text.includes('少なくとも10日'));
 h.eval("schedule().requests.u2.splice(-1,1,1);schedule().locked={u2:{'01':'off'}}");
 assert.equal(issues(h).conflicts.length,0,'希望・固定・夜勤後の同じ日を重ねて数えない');
 h.eval("schedule().requests.u2=[];schedule().locked={};schedule().requests.u1=[1];schedule().paidLeave={u1:[1]}");
 assert(issues(h).conflicts[0].text.includes('有給'));
 h.eval("delete schedule().history.u1");assert.equal(issues(h).conflicts.length,0,'不明な前期は推定しない');
 h.eval("schedule().locked={u1:{1:'early'}}");assert(issues(h).conflicts[0].text.includes('固定'));
 h.eval("schedule().requests={};schedule().locked={};delete schedule().paidLeave;schedule().excludedShifts={u2:{1:['off']}}");
 assert(issues(h).conflicts[0].text.includes('除外希望'));
 // 前期は実績どおりに残す。作業表のない形式4、または条件変更後に限って当日の固定だけ確認・解除。
 for(const stale of [false,true]){
  const lock=start({status:'INFEASIBLE',fixedGapConflicts:[]});
  if(stale)lock.eval("schedule().assignments={u1:{1:'nightOff'},u2:{1:'off'}};schedule().workSignature=inputData().signature;schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'VALID'};render();data.savedTables.push(RosterStorage.capture(data,key(),'旧表','saved'))");
  lock.eval("schedule().requests={};schedule().locked={u1:{1:'early',4:'late'},u2:{2:'early'}};schedule().adjustments={u1:{6:'late'}};save(true);render()");
  await lock.ctx.generate();
  const prior=lock.get('data'),priorWork=lock.values.get('koukyu_v4_work');
  const jump=()=>lock.click('仮Bの固定を確認','view');
  await jump();assert(lock.nodes['dialog-body'].text.includes('仮B 2月16日（月）'));
  await lock.click('キャンセル');assert.deepEqual(lock.get('data'),prior);
  await jump();const write=lock.ctx.localStorage.setItem;
  lock.ctx.localStorage.setItem=()=>{throw Error('quota');};
  await lock.click('この日の固定だけ解除する');
  assert(lock.nodes.dialog.open);assert.deepEqual(lock.get('data'),prior);
  lock.ctx.localStorage.setItem=write;await lock.click('この日の固定だけ解除する');
  assert(!lock.nodes.dialog.open);
  const expected=prior.schedules['2026-02'];delete expected.locked.u1[1];
  assert.deepEqual(lock.get('schedule().locked'),expected.locked);
  assert.deepEqual(lock.get('schedule().history'),expected.history);
  assert.deepEqual(lock.get('schedule().adjustments'),expected.adjustments);
  assert.deepEqual(lock.get('schedule().assignments'),expected.assignments);
  assert.deepEqual(lock.get('data.savedTables'),prior.savedTables);
  assert.equal(lock.values.get('koukyu_v4_work'),priorWork);
  assert.deepEqual(JSON.parse(lock.values.get('koukyu_v4_data')).schedules['2026-02'].locked,expected.locked);
 }
 // 日曜は最も減らせる条件。日付ごとの指定には適用しない。
 const sun=start();sun.eval("schedule().requests={u0:[7],u1:[7],u5:[7]};data.preferences.staffing={requiredStaff:[3,3,2],maxReducedSundays:1}");
 assert.equal(issues(sun).shortages.length,0);
 sun.eval("schedule().dailyRequiredStaff={7:[3,3,2]}");assert.equal(issues(sun).shortages[0].day,7);
 sun.eval("data.staff.push({id:'p',name:'仮P',type:'part',startTime:'07:00',endTime:'18:00'})");
 assert.equal(issues(sun).shortages.length,0);
 sun.eval("data.staff.at(-1).startTime='10:01'");assert(issues(sun).shortages[0].text.includes('昼は最大2人'));
 const scoped=start(failure);
 scoped.eval("schedule().requests={};data.staff[0].canOvertime=true");
 await scoped.ctx.generate();assert(scoped.nodes.view.text.includes('今回の残業の仮配分では表を作れません'));
 scoped.eval("data.staff[0].overtimeExact=3");await scoped.ctx.generate();assert(!scoped.nodes.view.text.includes('仮配分では'));
 const draft=start();
 draft.eval("schedule().requests.u1=[5];data.staff[0].canOvertime=true;schedule().assignments=fullMonth({...Object.fromEntries(data.staff.map(st=>[st.id,{}])),u0:{1:'off'}},days());schedule().workSignature=inputData().signature;schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'DRAFT',optimizationPolicy:OPTIMIZATION_POLICY,overtimeRetry:{attempts:1,accepted:false},unmetConditions:[{code:'coverage',day:5,time:600,actual:2,required:3}]};render()");
 assert(draft.nodes.view.text.includes('残業の仮回数を入れ替えても'));
 draft.eval("delete schedule().meta.overtimeRetry;schedule().meta.allocation={fixedOvertimeDistribution:false};render()");
 assert(!draft.nodes.view.text.includes('今回の残業の仮配分'));
 assert(draft.nodes.view.text.includes('人数不足が残る下書き'));
 await draft.click('2月20日（金）の必要人数を確認','view');
 assert.equal(draft.nodes['dialog-body'].all('select')[0].value,'5');
 assert(draft.nodes['dialog-body'].all('details')[0].open);
 draft.eval("schedule().assignments=fullMonth({...Object.fromEntries(data.staff.map(st=>[st.id,{}])),u0:{1:'overtime',3:'overtime',9:'overtime',20:'overtime'},u1:{4:'overtime',10:'overtime',15:'overtime'},u2:{5:'overtime',7:'overtime'}},days());schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'FEASIBLE',overtimeRetry:{accepted:true,changes:[{staff:'s0',before:3,after:4,beforePairs:0},{staff:'s1',before:4,after:3,beforePairs:1}],otherPairs:[{staff:'s2',beforePairs:0}]}};render()");
 for(const s of ['仮A 3→4回（中1日 0→1組）','仮B 4→3回（中1日 1→0組）','仮C （中1日 0→1組）'])assert(draft.nodes.view.text.includes(s),s);
 console.log('PASS: 明け・重複・人数上限・時間帯・仮回数と不足、修正先');
})().catch(e=>{console.error(e);process.exitCode=1;});
