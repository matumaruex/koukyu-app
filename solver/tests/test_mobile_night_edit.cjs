'use strict';
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const night={1:'night',2:'nightOff',3:'off'},locked={2:'nightOff',3:'off'};
function start(row=night,pins=locked){
 const raw={staff:[{id:'a',name:'架空A',type:'full',nightShiftType:'all'}],
  schedules:{'2026-10':{assignments:{},requests:{},locked:{a:pins}}}};
 const h=harness(raw,{response:async()=>({status:'VALID',boundaryComplete:true})});
 h.ctx.row=structuredClone(row);
 h.eval("schedule().assignments={a:row};schedule().workSignature=workInputSignature();schedule().meta={status:'FEASIBLE',tableSignature:JSON.stringify(schedule().assignments)};save(true);render()");
 return h;
}
const snapshot=h=>[h.get('schedule()'),[...h.values]];
const reopen=h=>harness(null,{stored:Object.fromEntries(h.values)});
const pins=h=>h.get('schedule().locked.a');
async function edit(h,day,shift,fixed){
 h.eval('editShift(data.staff[0],'+day+')');
 const d=h.nodes['dialog-body'];
 if(shift!==undefined)d.all('button').find(b=>b.value===shift).click();
 if(fixed!==undefined)d.all('input').find(e=>e.type==='checkbox').checked=fixed;
 await h.click('変更を反映');await new Promise(setImmediate);
}
(async()=>{
 {
  const end=start(Object.fromEntries(Array.from({length:31},(_,i)=>[i+1,'off'])),{});
  end.eval("editShift(data.staff[0],31)");
  const dialog=end.nodes['dialog-body'];
  assert(dialog.text.includes('次期の勤務には自動で反映されません'));
  assert(dialog.text.includes('前期の表から取り込む'));
  dialog.all('button').find(b=>b.value==='night').click();
  await end.click('変更を反映');await new Promise(setImmediate);
  end.eval('saveTableDialog()');await end.click('保存する');
  end.eval("changePeriod(1);setTab('requests')");
  assert.deepEqual(end.get('history()'),{});
  await end.click('前期の表から取り込む','view');await end.click('未入力の人だけ取り込む');
  assert.equal(end.get('history().a.at(-1)'),'night');
 }
 // 夜勤・明け・公休を開いてそのまま確定しても、固定も検査結果も変わらない。
 for(const day of [1,2,3]){
  const h=start(),before=snapshot(h);
  await edit(h,day);
  assert.deepEqual(pins(h),locked);
  assert.deepEqual(snapshot(h),before);assert.equal(h.calls.length,0);
  assert.equal(h.nodes.dialog.open,false);
  assert.deepEqual(pins(reopen(h)),locked);
 }
 const toggle=start();
 await edit(toggle,1,'night',true);
 assert.deepEqual(pins(toggle),night);
 await edit(toggle,1,'night',false);
 assert.deepEqual(pins(reopen(toggle)),locked);
 assert.deepEqual(toggle.calls[1].input.locked.s0,locked);
 await edit(toggle,2,'nightOff',false);
 assert.deepEqual(pins(toggle),{3:'off'});
 // 連動先の公休が固定済みでも、同じ勤務ならそのまま残す。
 const added=start({1:'early',2:'late',3:'off'},{3:'off'});
 await edit(added,1,'night',false);
 assert.deepEqual(added.get('schedule().assignments.a'),night);
 assert.deepEqual(pins(reopen(added)),{3:'off'});
 assert.equal(added.calls[0].action,'validate');
 const single=start({1:'early',2:'early',3:'early'},{});
 await edit(single,1,'night',true);
 assert.deepEqual(pins(single),{1:'night'});
 await edit(single,1,'early',false);
 assert.deepEqual(single.get('schedule().assignments.a'),{1:'early',2:'off',3:'off'});
 // 翌々日だけの衝突でも、当日や翌日を先に書き換えない。
 for(const [row,locks,shift,day] of [
  [{1:'early',2:'early',3:'late'},{3:'late'},'night',3],
  [{1:'early',2:'early'},{2:'early'},'nightOff',2],
  [night,locked,'early',2]
 ]){
  const h=start(row,locks),before=snapshot(h);
  await edit(h,1,shift,true);
  assert.deepEqual(snapshot(h),before);assert.equal(h.calls.length,0);
  assert(h.nodes.dialog.open);
  const message=h.nodes['dialog-body'].text;
  assert(message.includes(h.get('dateLabel('+day+')'))&&message.includes('固定')&&message.includes('→'));
 }
 const end=start({},{});
 const n=end.get('days()');
 await edit(end,n-1,'night',true);
 assert.deepEqual(end.get('schedule().assignments.a'),{[n-1]:'night',[n]:'nightOff'});
 await edit(end,n,'night',false);
 assert.equal(end.get('schedule().assignments.a[days()]'),'night');
 assert(!end.get('Object.hasOwn(schedule().assignments.a,days()+1)'));
 console.log('PASS: 夜勤の無変更・固定の独立・連動・衝突・期末・再読み込み');
})().catch(e=>{console.error(e);process.exitCode=1;});
