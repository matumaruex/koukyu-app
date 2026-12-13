'use strict';
const assert=require('node:assert/strict'),{harness,fullMonth}=require('./mobile_harness.cjs');
const input='koukyu_v4_data',work='koukyu_v4_work';
const fixture=()=>harness({staff:[{id:'a',name:'架空A',type:'full',nightShiftType:'all',monthlyDaysOff:9}],schedules:{}});
const reopen=h=>harness(null,{stored:Object.fromEntries(h.values)});
const read=(h,file)=>h.nodes.import.onchange({target:{files:[file],value:'backup'}});
const importJson=(h,obj)=>read(h,{size:100,text:async()=>JSON.stringify(obj)});
const disk=h=>[h.values.get(input),h.values.get(work)];
const accept=h=>h.click('バックアップに切り替える');
function setTable(h,shift='early'){
 h.ctx.rows=fullMonth({a:{1:shift,2:'night',3:'nightOff',4:'off'}},h.get('days()'));
 h.eval("schedule().locked={a:{1:rows.a[1]}};schedule().assignments=rows;schedule().workSignature=inputData().signature;schedule().adjustmentOrigin=schedule().workSignature;schedule().meta={status:'VALID',tableSignature:JSON.stringify(rows)};save(true);render()");
}
(async()=>{
 const h=fixture();h.ctx.changePeriod(2);setTable(h);
 h.ctx.saveTableDialog();await h.click('保存する');
 h.ctx.toggleRequest('a',6,'paidLeave');h.ctx.render();
 assert(h.get('workChanged()'));
 h.ctx.changePeriod(1);setTable(h,'late');
 h.eval('delete schedule().meta;render()');
 const file=h.ctx.backupFile(),exported=JSON.parse(await file.text()),before=disk(h);
 assert.equal(exported.schemaVersion,5);
 assert.equal(exported.savedTables.length,1);
 assert.deepEqual(exported.work,h.get('workState()'));
 assert.deepEqual(Object.keys(exported.work.schedules),['2026-12','2027-01']);
 assert.deepEqual(exported.schedules['2027-01'].assignments,{});
 await read(h,file);
 assert(h.nodes['dialog-body'].text.includes('置き換わる現在の作業表 2期間：2026-12、2027-01'));
 await h.click('キャンセル');assert.deepEqual(disk(h),before);
 await read(h,file);await accept(h);
 assert.deepEqual(h.get('workState()'),exported.work);
 const same=reopen(h);
 assert.deepEqual(same.get('workState()'),exported.work);
 assert.equal(same.get('metadata()'),null);
 assert.equal(same.get('schedule().locked.a[1]'),'late');
 assert.equal(same.get('data.savedTables.length'),1);
 same.ctx.changePeriod(-1);assert(same.get('workChanged()'));
 assert.deepEqual(same.get('schedule().paidLeave.a'),[6]);
 assert.deepEqual(same.get('schedule().workSnapshot.schedule.requests'),{});
 assert.equal(same.calls.length,0);
 // 空の端末へ移しても入力キーに結果を混ぜない。
 const fresh=harness();await read(fresh,file);
 assert.deepEqual(fresh.get('workState()'),exported.work);
 assert.deepEqual(reopen(fresh).get('workState()'),exported.work);
 assert.equal(JSON.parse(fresh.values.get(input)).schemaVersion,4);
 assert(!Object.hasOwn(JSON.parse(fresh.values.get(input)),'work'));
 const legacy=JSON.parse(await fixture().ctx.backupFile().text());
 assert.equal(legacy.schemaVersion,4);
 const saved=disk(fresh);
 await importJson(fresh,legacy);
 assert(fresh.nodes['dialog-body'].text.includes('現在の作業表はすべて消えます'));
 fresh.ctx.confirm=()=>false;await accept(fresh);assert.deepEqual(disk(fresh),saved);
 fresh.ctx.confirm=()=>true;await accept(fresh);
 assert(!reopen(fresh).get('hasTable()'));
 assert.deepEqual(JSON.parse(fresh.values.get(work)).schedules,{});
 // 別の期間での容量不足でも、入力と作業表の両方を元どおりにする。
 for(const key of [input,work]){
  const dest=fixture();setTable(dest);const original=disk(dest),write=dest.ctx.localStorage.setItem;
  await read(dest,file);
  dest.ctx.localStorage.setItem=(k,v)=>{if(k===key)throw Error('Quota');write(k,v);};
  await accept(dest);
  assert(dest.nodes['dialog-body'].text.includes('元のデータと作業表を残しています'));
  assert.deepEqual(disk(dest),original);assert.equal(dest.get('key()'),'2026-10');
  assert.equal(reopen(dest).get('schedule().assignments.a[1]'),'early');
  dest.ctx.localStorage.setItem=write;await accept(dest);
  assert.deepEqual(reopen(dest).get('workState()'),exported.work);
 }
 for(const breakFile of [
  v=>delete v.work,
  v=>v.work.version=7,
  v=>v.work.activePeriod='2026-13',
  v=>v.work.schedules['2027-01'].assignments.a[1]='early',
  v=>v.work.schedules['2027-01'].workSnapshot.period='2026-12',
  v=>{const w=v.work.schedules['2026-12'];delete w.workSnapshot;w.assignments.a[32]='off';},
  v=>delete v.schedules['2027-01']
 ]){
  const dest=fixture();setTable(dest);const original=disk(dest),bad=structuredClone(exported);
  breakFile(bad);await importJson(dest,bad);
  assert(dest.nodes.notice.textContent);assert.deepEqual(disk(dest),original);
  assert(!dest.nodes.dialog.open);
 }
 let shared=false;h.ctx.navigator.share=async()=>{shared=true;};h.ctx.confirm=()=>false;
 await h.ctx.shareBackup();assert(!shared);
 console.log('PASS: 作業表付きバックアップの往復・複数期間・旧形式・中止・破損・容量不足・共有');
})().catch(e=>{console.error(e);process.exitCode=1;});