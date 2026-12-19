'use strict';
// 固定は入力、勤務と検査結果は作業表。片方だけ保存に失敗しても混在させない。
const assert=require('node:assert/strict'),{harness,fullMonth}=require('./mobile_harness.cjs');
const INPUT='koukyu_v4_data',WORK='koukyu_v4_work',period='2026-10';
const tick=()=>new Promise(setImmediate);
const raw={staff:[{id:'a',name:'架空A',type:'full',nightShiftType:'all'}],schedules:{
 [period]:{assignments:{},requests:{},locked:{a:{1:'early'}}}
}};
function setup(response=async()=>({status:'VALID',boundaryComplete:true})){
 const h=harness(raw,{response});
 h.ctx.rows=fullMonth({a:{1:'early',2:'early',3:'late'}});
 h.eval("schedule().assignments=rows;schedule().workSignature=inputData().signature;schedule().meta={status:'VALID',signature:inputData().signature,tableSignature:JSON.stringify(rows)};save(true);render()");
 return h;
}
const reopen=h=>harness(null,{stored:Object.fromEntries(h.values)});
const state=h=>h.get('[schedule().assignments.a[1],schedule().locked.a[1]??null,workChanged(),metadata()?.status??null]');
const original=['early','early',false,'VALID'];
function selectEdit(h,shift,fixed,landscape=false){
 if(landscape){
  h.ctx.openLandscapeTable();
  h.nodes['dialog-body'].all('td').find(e=>e.attributes.role==='button').click();
 }else h.eval('editShift(data.staff[0],1)');
 const body=h.nodes['dialog-body'];
 const selected=()=>body.all('button').filter(b=>b.attributes['aria-pressed']==='true').map(b=>b.value);
 assert.deepEqual(selected(),[state(h)[0]]);
 assert.equal(body.all('select').length,0);
 assert(!body.all('button').some(b=>['clear','part'].includes(b.value)));
 assert(body.all('button').some(b=>b.value==='overtime'&&b.attributes['data-exception']==='true'));
 const before=state(h);
 body.all('button').find(b=>b.value===shift).click();
 assert.deepEqual(selected(),[shift]);
 assert.deepEqual(state(h),before);
 body.all('input').find(e=>e.type==='checkbox').checked=fixed;
 return body;
}
function fail(h,key){
 const write=h.ctx.localStorage.setItem;
 h.ctx.localStorage.setItem=(k,v)=>{if(k===key)throw Error('QuotaExceededError');write(k,v);};
 return ()=>{h.ctx.localStorage.setItem=write;};
}
(async()=>{
 for(const key of [INPUT,WORK])for(const [shift,fixed,landscape] of [
  ['late',false,false],['early',false,false],['night',true,true],['late',true,true],['overtime',false,true]
 ]){
  let complete;
  const h=setup(()=>new Promise(resolve=>{complete=resolve;}));
  h.ctx.saveTableDialog();await h.click('保存する');
  const before=h.get('data'),saved=[...h.values],restore=fail(h,key);
  const body=selectEdit(h,shift,fixed,landscape);
  await h.click('変更を反映');
  assert(h.nodes.dialog.open&&body.text.includes('勤務と固定を保存できませんでした'));
  assert.equal(body.all('button').find(b=>b.value===shift).attributes['aria-pressed'],'true');
  assert.equal(body.all('input').find(e=>e.type==='checkbox').checked,fixed);
  assert.deepEqual(h.get('data'),before);assert.deepEqual([...h.values],saved);
  assert.equal(h.calls.length,0);assert.deepEqual(state(reopen(h)),original);
  restore();await h.click('変更を反映');
  assert.equal(h.calls.length,1);assert.equal(h.calls[0].action,'validate');
  // ボタンのクリックは非同期の検査を待たない。検査中の再読込では未確認を保つ。
  assert.deepEqual(state(reopen(h)),[shift,fixed?shift:null,false,null]);
  complete({status:'VALID',boundaryComplete:true});await tick();
  const after=reopen(h);
  assert.deepEqual(state(after),[shift,fixed?shift:null,false,'VALID']);
  assert.deepEqual(after.get('data.savedTables'),before.savedTables);
  assert.deepEqual(after.get('schedule().workSnapshot.schedule.assignments'),after.get('schedule().assignments'));
  assert.deepEqual(after.get('schedule().workSnapshot.schedule.locked'),after.get('schedule().locked'));
  if(shift==='overtime')assert.deepEqual(after.get('schedule().manualOverrides'),{a:{1:'overtime'}});
  if(shift==='night')assert.deepEqual(after.get('[schedule().assignments.a[2],schedule().assignments.a[3]]'),['nightOff','off']);
 }
 // 先の編集の検査中に別の保存が失敗しても、元表への検査応答は有効。
 let finish;
 const checking=setup(()=>new Promise(resolve=>finish=resolve));
 selectEdit(checking,'late',true);
 const pending=checking.click('変更を反映');await tick();
 assert.deepEqual(state(reopen(checking)),['late','late',false,null]);
 const restore=fail(checking,WORK);
 selectEdit(checking,'night',false);await checking.click('変更を反映');
 restore();assert.equal(checking.calls.length,1);
 finish({status:'INVALID',validationErrors:[{code:'request',staff:'s0',day:1}]});
 await pending;await tick();
 assert.deepEqual(state(reopen(checking)),['late','late',false,'INVALID']);
 // 別画面による変更は復元で上書きしない。
 const stale=setup();selectEdit(stale,'late',false);
 stale.values.set(INPUT,stale.values.get(INPUT)+' ');
 const current=[...stale.values];await stale.click('変更を反映');
 assert.deepEqual([...stale.values],current);assert.deepEqual(state(stale),original);
 assert(stale.get('state.storageError').includes('別の画面'));assert.equal(stale.calls.length,0);
 // 元入力の復元自体にも失敗した場合、成功や復元済みとは表示しない。
 const broken=setup(),set=broken.ctx.localStorage.setItem;let written=false;
 broken.ctx.localStorage.setItem=(k,v)=>{if(written)throw Error('Quota');set(k,v);written=true;};
 const body=selectEdit(broken,'late',false);await broken.click('変更を反映');
 assert(body.text.includes('復元に失敗'));assert(!body.text.includes('元の表を残しています'));
 assert.deepEqual(state(broken),original);assert.equal(broken.calls.length,0);
 console.log('PASS: 手編集の片側保存失敗・再試行・夜勤連動・旧検査・別画面・復元失敗');
})().catch(e=>{console.error(e);process.exitCode=1;});
