'use strict';
// 旧表そのものは保存したまま、全日・全員と検査記録を各表示経路で照合する。
const assert=require('node:assert/strict'),{harness,fullMonth}=require('./mobile_harness.cjs');
const raw={staff:['a','b','x'].map(id=>({id,name:'架空'+id,type:'full',nightShiftType:'all',monthlyDaysOff:9})),
 schedules:{'2026-02':{assignments:{},requests:{},excludedStaff:['x'],shiftRequests:{a:{4:'early'}}}}};
const wait=()=>new Promise(setImmediate);
const unchecked='この表の条件確認は未完了です',partial='勤務表が不完全です';
function check(h,record,incomplete,valid){
 const inspect=expr=>h.get(record?'withSavedTable(data.savedTables[0],()=>'+expr+')':'withWorkingTable(()=>'+expr+')');
 assert.equal(inspect('!!ready()'),valid);
 const print=h.nodes.view.children.find(e=>e.className==='print-only');
 const panel=h.nodes.view.children.filter(e=>e!==print).map(e=>e.text).join('');
 for(const text of [panel,print.text,inspect('monthTable(false,{landscape:true}).text')]){
  assert.equal(text.includes(unchecked),!valid);
  assert.equal(text.includes(partial),incomplete);
 }
}
(async()=>{
 const src=harness(raw);
 src.ctx.rows=fullMonth({a:{4:'early'},b:{1:'late'}},28);
 src.eval("state.year=2026;state.month=2;state.tab='schedule';schedule().assignments=rows;schedule().workSignature=inputData().signature;schedule().meta={status:'VALID',tableSignature:JSON.stringify(rows)};render();saveTableDialog()");
 await src.click('保存する');
 const file=JSON.parse(await src.ctx.backupFile().text());
 for(const mode of ['control','day','row','empty','unknown','unsigned','mismatch','absent']){
  const obj=structuredClone(file),w=obj.work.schedules['2026-02'],incomplete=['day','row'].includes(mode);
  for(const s of [w,w.workSnapshot.schedule,obj.savedTables[0].schedule]){
   if(mode==='day')delete s.assignments.a[4];
   if(mode==='row')delete s.assignments.b;
   if(incomplete)s.meta.tableSignature=JSON.stringify(s.assignments);
   if(mode==='empty')s.meta={};
   if(mode==='unknown')s.meta.status='UNKNOWN';
   if(mode==='unsigned')delete s.meta.tableSignature;
   if(mode==='mismatch')s.assignments.a[4]='late';
   if(mode==='absent')delete s.meta;
  }
  const start=harness(null,{stored:Object.fromEntries(src.values)});
  await start.nodes.import.onchange({target:{files:[{size:1000,text:async()=>JSON.stringify(obj)}],value:'backup'}});
  await start.click('バックアップに切り替える');await wait();
  const h=harness(null,{stored:Object.fromEntries(start.values)});
  h.eval("state.tab='schedule';render()");
  check(h,false,incomplete,mode==='control');
  assert.deepEqual(h.get('schedule().assignments'),w.assignments);
  if(incomplete){
   for(const label of ['さらに改善する','指定して調整する'])assert(!h.nodes.view.text.includes(label));
   await h.ctx.generate('improve');await h.ctx.runAdjustment();
   assert.equal(h.calls.length,0);
  }
  h.eval('previewSavedTable(data.savedTables[0])');
  check(h,true,incomplete,mode==='control');
  h.eval("state.tab='schedule';data.staff[0].monthlyDaysOff=8;render()");
  assert(h.get('workChanged()'));
  check(h,false,incomplete,mode==='control');
  const exported=JSON.parse(await h.ctx.backupFile().text());
  assert.deepEqual(exported.savedTables[0].schedule.assignments,w.assignments);
  assert.deepEqual(exported.work.schedules['2026-02'].assignments,w.assignments);
  assert.equal(h.calls.length,0);
 }
 // 欠損のある旧表からは、同意した場合に限って末尾7日分のある職員だけ取り込む。
 const history=harness(null,{stored:Object.fromEntries(src.values)});
 history.eval("delete data.savedTables[0].schedule.assignments.b;state.month=3;render();historyImportDialog()");
 const old=history.get('schedule().history||{}');
 history.ctx.confirm=message=>{assert(message.includes(partial));return false;};
 await history.click('未入力の人だけ取り込む');
 assert.deepEqual(history.get('schedule().history||{}'),old);
 history.ctx.confirm=()=>true;
 await history.click('未入力の人だけ取り込む');
 assert.deepEqual(history.get('schedule().history'),{a:Array(7).fill('off')});
 // 検査サービスが誤って VALID を返しても欠けた表は未確認。補修後の再検査は反映する。
 const edit=harness(null,{stored:Object.fromEntries(src.values),response:async()=>({status:'VALID',boundaryComplete:true})});
 edit.eval("delete schedule().assignments.a[4];render()");
 await edit.ctx.validateCurrent();
 check(edit,false,true,false);
 edit.eval('editShift(activeStaff()[0],4)');
 edit.nodes['dialog-body'].all('button').find(b=>b.value==='early').click();
 await edit.click('変更を反映');await wait();
 check(edit,false,false,true);
 assert.equal(edit.calls.length,2);
 assert.deepEqual(edit.get('schedule().assignments'),src.get('schedule().assignments'));
 src.eval("schedule().meta={status:'INVALID',validationErrors:{}};render()");
 assert(src.nodes.view.text.includes('要修正'));
 assert(src.nodes.view.text.includes(unchecked));
 assert(!src.get('!!ready()'));
 console.log('PASS: 勤務の欠損・検査記録の不整合を復元、印刷、保存表、条件変更後も警告し、勤務を保持');
})().catch(e=>{console.error(e);process.exitCode=1;});
