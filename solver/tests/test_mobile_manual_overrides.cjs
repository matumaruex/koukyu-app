'use strict';
// 完成表で本人・日・勤務を明示した場合だけ例外を使い、作成条件には残さない。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const staff=[
 {id:'a',name:'甲',type:'full',dayShiftType:'late',canOvertime:false,nightShiftType:'none'},
 {id:'b',name:'乙',type:'full',dayShiftType:'early',canOvertime:true,nightShiftType:'weekday'},
 {id:'p',name:'丙',type:'part',startTime:'09:00',endTime:'17:00'}];
const response=async()=>({status:'VALID',boundaryComplete:true});
function start(){
 const h=harness({staff,schedules:{'2026-10':{assignments:{},requests:{}}}},{response});
 h.eval("schedule().assignments=fullMonth({a:{1:'late'},b:{1:'early'},p:{1:'part'}},days());schedule().workSignature=inputData().signature;save(true);render()");
 return h;
}
const open=(h,i,d)=>{h.eval('editShift(data.staff['+i+'],'+d+')');return h.nodes['dialog-body'];};
const options=dialog=>dialog.all('button').filter(b=>b.value);
const marks=dialog=>options(dialog).filter(b=>b.attributes['data-exception']==='true').map(b=>b.value);
const select=(dialog,k)=>options(dialog).find(b=>b.value===k).click();
const apply=async h=>{await h.click('変更を反映');await new Promise(setImmediate);};
(async()=>{
 const h=start(),before=h.get('inputData()');
 assert.deepEqual(marks(open(h,1,1)),['late','night']); // 金曜
 assert.deepEqual(marks(open(h,1,4)),['late']); // 月曜
 assert.deepEqual(options(open(h,2,1)).map(b=>b.value),['off','part']);
 const dialog=open(h,0,1);
 assert.deepEqual(marks(dialog),['early','night','overtime']);
 select(dialog,'overtime');
 assert(dialog.text.includes('この表のこの日だけ'));
 assert(dialog.all('input').find(e=>e.type==='checkbox').disabled);
 await h.click('この勤務を指定して周りも調整');
 assert(dialog.text.includes('この例外は'));
 await apply(h);
 assert.deepEqual(h.get('inputData()'),before);
 assert.equal(h.calls.at(-1).action,'validate');
 assert.deepEqual(h.calls.at(-1).manualOverrides,{s0:{1:'overtime'}});
 assert.equal(h.get('schedule().assignments.a[1]'),'overtime');
 assert.equal(h.get('metadata().status'),'VALID');
 assert(h.nodes.view.text.includes('手直しの例外 1件'));
 const fresh=harness(null,{stored:Object.fromEntries(h.values),response});
 assert.deepEqual(fresh.get('schedule().manualOverrides'),{a:{1:'overtime'}});
 const damaged=fresh.get('RosterStorage.backup(data,workState())');
 damaged.work.schedules['2026-10'].workSnapshot.schedule.manualOverrides.a[1]='night';
 fresh.ctx.damaged=damaged;
 assert.throws(()=>fresh.eval('RosterStorage.prepareFile(damaged,checkInputBackup,SHIFT)'),/手直しの例外/);
 const restored=fresh.get('RosterStorage.prepareFile(RosterStorage.backup(data,workState()),checkInputBackup,SHIFT).data');
 assert.deepEqual(restored.schedules['2026-10'].manualOverrides,{a:{1:'overtime'}});
 fresh.eval('saveTableDialog()');await fresh.click('保存する');
 fresh.ctx.openLandscapeTable();
 const body=fresh.nodes['dialog-body'];
 assert(body.text.includes('手直しの例外 1件'));
 body.all('td').find(e=>e.attributes.role==='button'&&e.attributes['aria-label'].includes('甲')).click();
 select(body,'early');await apply(fresh);
 assert.deepEqual(fresh.calls.at(-1).manualOverrides,{s0:{1:'early'}});
 await fresh.click('閉じる');
 select(open(fresh,0,1),'late');await apply(fresh);
 assert.equal(fresh.calls.at(-1).manualOverrides,undefined);
 assert(!fresh.nodes.view.text.includes('手直しの例外'));
 await fresh.eval('openSavedTable(data.savedTables[0].id)');
 assert.deepEqual(fresh.calls.at(-1).manualOverrides,{s0:{1:'overtime'}});
 assert.deepEqual(fresh.get('inputData()'),before);
 // 夜勤変更で上書きされる翌日・翌々日の手直しは解除する。
 select(open(fresh,0,2),'early');await apply(fresh);
 select(open(fresh,0,3),'overtime');await apply(fresh);
 select(open(fresh,0,1),'night');await apply(fresh);
 assert.deepEqual(fresh.get('[1,2,3].map(d=>schedule().assignments.a[d])'),['night','nightOff','off']);
 assert.deepEqual(fresh.calls.at(-1).manualOverrides,{s0:{1:'night'}});
 fresh.eval('RosterStorage.clearResult(schedule())');
 assert.equal(fresh.eval('schedule().manualOverrides'),undefined);
 // 固定は勝手に解除しない。明示的に外した場合だけ曜日制限のある夜勤に変更できる。
 const pinned=start();
 pinned.eval("schedule().locked={b:{1:'early'}};schedule().workSignature=inputData().signature;render()");
 const pinnedDialog=open(pinned,1,1);
 select(pinnedDialog,'night');await apply(pinned);
 assert(pinnedDialog.text.includes('固定を外して'));
 assert.equal(pinned.calls.length,0);
 assert.equal(pinned.get('schedule().locked.b[1]'),'early');
 pinnedDialog.all('input').find(e=>e.type==='checkbox').checked=false;
 await apply(pinned);
 assert.deepEqual(pinned.calls.at(-1).manualOverrides,{s1:{1:'night'}});
 assert.equal(pinned.eval('schedule().locked.b[1]'),undefined);
 // 例外の希望勤務そのものは従来どおり固定できる。
 const wish=start();
 wish.eval("schedule().shiftRequests={a:{1:'overtime'}};schedule().workSignature=inputData().signature");
 const screen=open(wish,0,1);
 select(screen,'overtime');
 const pin=screen.all('input').find(e=>e.type==='checkbox');
 assert(!pin.disabled);pin.checked=true;
 await apply(wish);
 assert.equal(wish.calls.at(-1).manualOverrides,undefined);
 assert.equal(wish.calls.at(-1).input.requestOverrides,true);
 assert.equal(wish.get('schedule().locked.a[1]'),'overtime');
 console.log('PASS: 完成表の例外勤務、通常・横表示、固定・夜勤連動、保存・復元と例外解除');
})().catch(e=>{console.error(e);process.exitCode=1;});
