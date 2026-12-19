'use strict';
// 保存表の勤務はA、今の固定はB。再作成入力・編集結果・保存された控えを別々に確認する。
const assert=require('node:assert/strict'),{harness,fullMonth}=require('./mobile_harness.cjs');
const tick=()=>new Promise(setImmediate);
const raw={staff:[{id:'a',name:'架空甲',type:'full',nightShiftType:'all'}],
 schedules:{'2026-10':{requests:{},assignments:{}}}};
const reopen=h=>harness(null,{stored:Object.fromEntries(h.values)});
const pair=h=>h.get('[schedule().assignments.a[8],schedule().locked?.a?.[8]??null,inputData().p.locked.s0?.[8]??null,metadata()?.status]');
const conflict=['early','late','late','INVALID'];
const response=async({input,assignments})=>{
 const locked=input.locked.s0?.[8];
 return locked&&locked!==assignments.s0[8]
  ?{status:'INVALID',validationErrors:[{code:'locked',staff:'s0',day:8}]}
  :{status:'VALID',boundaryComplete:true};
};
async function start(){
 const h=harness(raw,{response});
 h.ctx.rows=fullMonth({a:{8:'early',9:'late',10:'early'}});
 h.eval("schedule().assignments=rows;schedule().workSignature=workInputSignature();render();saveTableDialog()");
 await h.click('保存する');
 h.eval('editShift(data.staff[0],8)');
 const body=h.nodes['dialog-body'];
 body.all('button').find(b=>b.value==='late').click();
 body.all('input').find(e=>e.type==='checkbox').checked=true;
 await h.click('変更を反映');await tick();
 assert.deepEqual(pair(h),['late','late','late','VALID']);
 await h.eval('openSavedTable(data.savedTables[0].id)');
 assert.deepEqual(pair(h),conflict);
 return h;
}
function open(h,landscape=false){
 if(landscape)h.ctx.openLandscapeTable();
 const page=landscape?h.nodes['dialog-body']:h.nodes.view;
 const cell=page.all('td').filter(td=>td.attributes.role==='button')[7];
 assert(cell.attributes['aria-label'].includes('固定はB（遅出）'));
 assert(!cell.attributes['aria-label'].includes('（固定）'));
 cell.click();
 const body=h.nodes['dialog-body'];
 assert(body.text.includes('表はA（早出）、再作成時の固定はB（遅出）'));
 assert(!body.all('input').some(e=>e.type==='checkbox'));
 const [choice]=body.all('select');
 const shift=body.all('button').find(b=>b.attributes['aria-pressed']==='true');
 assert.equal(shift.value,'early');assert.equal(choice.value,'');
 return {body,shift,choice};
}
(async()=>{
 for(const landscape of [false,true]){
  const h=await start(),before=h.get('data'),stored=[...h.values];
  const {body,choice}=open(h,landscape);
  await h.click('変更を反映');
  assert(body.text.includes('再作成時の固定の扱いを選んでください'));
  assert(h.nodes.dialog.open);
  choice.value='keep';await h.click('変更を反映');await tick();
  assert.deepEqual(h.get('data'),before);assert.deepEqual([...h.values],stored);
  assert.deepEqual(pair(reopen(h)),conflict);assert.equal(h.calls.length,2);
 }
 for(const [action,shift,expected] of [
  ['replace','early','early'],['clear','early',null],['keep','late','late'],['replace','night','night']
 ]){
  const h=await start(),archive=h.get('data.savedTables');
  const edit=open(h,action==='replace');
  edit.choice.value=action;edit.body.all('button').find(b=>b.value===shift).click();
  await h.click('変更を反映');await tick();
  assert.equal(h.calls.length,3);
  const last=h.calls.at(-1);
  assert.equal(last.action,'validate');assert.equal(last.assignments.s0[8],shift);
  assert.equal(last.input.locked.s0?.[8]??null,expected);
  const next=reopen(h);
  assert.deepEqual(pair(next),[shift,expected,expected,'VALID']);
  assert.deepEqual(next.get('data.savedTables'),archive);
  if(shift==='night')assert.deepEqual(next.get('[schedule().assignments.a[9],schedule().assignments.a[10]]'),['nightOff','off']);
  else assert.deepEqual(next.get('[schedule().assignments.a[9],schedule().assignments.a[10]]'),['late','early']);
 }
 // 固定だけの変更でも、作業表を保存できなければ入力と検査結果を一緒に戻す。
 const h=await start(),edit=open(h),set=h.ctx.localStorage.setItem;
 edit.choice.value='replace';
 h.ctx.localStorage.setItem=(k,v)=>{if(k==='koukyu_v4_work')throw Error('quota');set(k,v);};
 await h.click('変更を反映');await tick();
 assert(h.nodes.dialog.open&&edit.body.text.includes('保存できませんでした'));
 assert.equal(edit.choice.value,'replace');assert.equal(h.calls.length,2);
 assert.deepEqual(pair(h),conflict);assert.deepEqual(pair(reopen(h)),conflict);
 h.ctx.localStorage.setItem=set;
 await h.click('変更を反映');await tick();
 assert.deepEqual(pair(reopen(h)),['early','early','early','VALID']);
 // 保存側の入力も戻した場合は食い違いなし。指定調整への近道は未反映の固定を書き換えない。
 const back=await start(),conflicted=open(back),saved=back.get('data');
 conflicted.choice.value='replace';
 await back.click('この勤務を指定して周りも調整');
 assert(conflicted.body.text.includes('先に「変更を反映」'));
 assert.deepEqual(back.get('data'),saved);
 await back.click('閉じる');
 await back.eval('openSavedTable(data.savedTables[0].id,{restoreInput:true})');
 assert.deepEqual(pair(back),['early',null,null,'VALID']);
 back.eval('editShift(data.staff[0],8)');
 assert.equal(back.nodes['dialog-body'].all('input').find(e=>e.type==='checkbox').checked,false);
 // 欠けた日を開いて何も選ばなければ、公休の補完も固定の解除も行わない。
 const gap=await start();
 gap.eval('delete schedule().assignments.a[8];editShift(data.staff[0],8)');
 assert(gap.nodes['dialog-body'].text.includes('表は未入力、再作成時の固定はB'));
 await gap.click('変更を反映');
 assert.deepEqual(gap.get('[schedule().assignments.a[8]??null,schedule().locked.a[8]]'),[null,'late']);
 assert.equal(gap.calls.length,2);
 console.log('PASS: 保存表と固定の不一致・維持・再固定・解除・夜勤連動・保存失敗と再試行');
})().catch(e=>{console.error(e);process.exitCode=1;});
