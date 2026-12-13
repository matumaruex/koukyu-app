'use strict';
const assert=require('node:assert/strict'),{harness,fullMonth}=require('./mobile_harness.cjs');
const raw={staff:[{id:'a',name:'架空A',type:'full',nightShiftType:'all'}],schedules:{}};
const valid={status:'VALID',validationErrors:[],boundaryComplete:true};
const disk=h=>[...h.values];
const reopen=h=>harness(null,{stored:Object.fromEntries(h.values)});
async function setup(response=async()=>valid,day4='off'){
 const h=harness(raw,{response});
 h.ctx.rows=fullMonth({a:{1:'early',4:day4}});
 h.eval("schedule().assignments=rows;data.preferences.staffing.requiredStaff=[1,0,1];schedule().workSignature=inputData().signature;render();saveTableDialog()");
 await h.click('保存する');
 h.eval("toggleRequest('a',4,'paidLeave');schedule().shiftRequests={a:{2:'late'}};schedule().dailyRequiredStaff={5:[2,3,4]};schedule().locked={a:{1:'late'}};schedule().assignments.a[1]='late';data.preferences.staffing.requiredStaff=[5,6,7];schedule().workSignature=inputData().signature;save(true);setTab('saved')");
 return h;
}
async function preview(h){
 const before=disk(h),snapshot=h.get('data');
 await h.click('開く','view');
 assert(h.nodes.view.text.includes('閲覧中'));
 assert.equal(h.get('state.tab'),'saved');
 assert.equal(h.calls.length,0);assert.deepEqual(disk(h),before);assert.deepEqual(h.get('data'),snapshot);
 await h.click('反映する内容を確認','view');
 const dialog=h.nodes['dialog-body'];
 for(const label of ['有給：10月19日 → なし','希望勤務','固定勤務','10月20日 必要人数','5・6・7 → 1・0・1'])assert(dialog.text.includes(label),label);
 const boxes=dialog.all('input');assert.equal(boxes.length,2);assert(boxes.every(b=>!b.checked));
 return boxes;
}
(async()=>{
 for(const inputs of [false,true])for(const common of [false,true]){
  const h=await setup(),before=h.get('data'),boxes=await preview(h);
  boxes[0].checked=inputs;boxes[1].checked=common;
  await h.click('作業表に反映する');
  await new Promise(setImmediate);assert.equal(h.get('metadata().status'),'VALID');
  assert.equal(h.calls.length,1);
  assert.equal(h.calls[0].action,'validate');
  assert.deepEqual(h.calls[0].input.requiredStaff,common?[1,0,1]:[5,6,7]);
  assert.deepEqual(h.calls[0].input.requests.s0,inputs?[]:[4]);
  assert.equal(h.get('schedule().assignments.a[1]'),'early');
  assert.deepEqual(h.get('data.savedTables'),before.savedTables);
  const re=reopen(h);
  assert.deepEqual(re.get('schedule().paidLeave?.a||[]'),inputs?[]:[4]);
  assert.equal(re.get('schedule().locked?.a?.[1]||null'),inputs?null:'late');
  assert.deepEqual(re.get('needsAt(1)'),common?[1,0,1]:[5,6,7]);
  assert.deepEqual(re.get('needsAt(5)'),inputs?re.get('needsAt(1)'):[2,3,4]);
  await h.click('反映前に戻す','view');
  const undo=reopen(h);
  assert.deepEqual(undo.get('schedule().paidLeave.a'),[4]);
  assert.deepEqual(undo.get('needsAt(1)'),[5,6,7]);
  assert.equal(undo.get('schedule().assignments.a[1]'),'late');
  assert.deepEqual(undo.get('data.savedTables'),before.savedTables);
 }
 const invalid=await setup(async()=>({status:'INVALID',validationErrors:[{code:'request',staff:'s0',day:4}]}),'early');
 await preview(invalid);await invalid.click('作業表に反映する');await new Promise(setImmediate);
 assert(invalid.nodes.view.text.includes('要修正'));assert(invalid.nodes.view.text.includes('有給の希望日への出勤'));
 assert.equal(reopen(invalid).get('metadata().status'),'INVALID');
 const cancel=await setup(),before=disk(cancel),boxes=await preview(cancel);
 boxes[0].checked=true;cancel.ctx.confirm=()=>false;
 await cancel.click('作業表に反映する');await cancel.click('キャンセル');
 assert.deepEqual(disk(cancel),before);assert.equal(cancel.calls.length,0);
 await cancel.click('保存一覧に戻る','view');
 assert.deepEqual(disk(cancel),before);
 const edit=await setup();await preview(edit);await edit.click('作業表に反映する');
 edit.eval("toggleRequest('a',7,'off');render();undoSavedTable()");
 assert(edit.get('schedule().requests.a.includes(7)'));assert(!edit.nodes.view.text.includes('反映前に戻す'));
 let finish;
 const late=await setup(()=>new Promise(resolve=>{finish=resolve;}));await preview(late);
 const applying=late.click('作業表に反映する');
 await late.click('反映前に戻す','view');finish(valid);await applying;
 assert.equal(late.get('schedule().assignments.a[1]'),'late');
 assert(!late.get('!!metadata()'));
 const quota=await setup();await preview(quota);await quota.click('作業表に反映する');
 const applied=disk(quota),write=quota.ctx.localStorage.setItem;
 quota.ctx.localStorage.setItem=(k,v)=>{if(k==='koukyu_v4_work')throw Error('quota');write(k,v);};
 await quota.click('反映前に戻す','view');assert.deepEqual(disk(quota),applied);
 assert.equal(quota.get('schedule().assignments.a[1]'),'early');
 console.log('PASS: 保存表の閲覧・反映範囲4通り・再検査・再読込・取消・編集後保護・遅い応答・容量不足');
})().catch(e=>{console.error(e);process.exitCode=1;});