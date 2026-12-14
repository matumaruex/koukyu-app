'use strict';
const {fullMonth}=require('./mobile_harness.cjs');
// 候補の採否・保存失敗・古い応答・希望との分離を画面本体で確かめる。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={schemaVersion:4,savedTables:[],staff:[{id:'a',name:'架空A',type:'full',nightShiftType:'none',monthlyDaysOff:9},{id:'b',name:'架空B',type:'full',nightShiftType:'none',monthlyDaysOff:9}],schedules:{'2026-10':{assignments:{},requests:{a:[7]},history:{a:Array(7).fill('off'),b:Array(7).fill('off')}}},preferences:{maxExtraOffSpread:1}};
const rows=fullMonth({a:{'1':'early','7':'off'},b:{'1':'late','7':'off'}});
function setup(options={}){const h=harness(null,{current:raw,...options});h.ctx.rows=rows;h.eval("schedule().assignments=clone(rows);schedule().workSignature=inputData().signature;schedule().meta={status:'VALID',tableSignature:JSON.stringify(rows),boundaryComplete:true};render()");return h;}
function response(p){if(p.action==='validate')return {status:'VALID',boundaryComplete:true};return {status:'OPTIMAL',assignments:fullMonth({s0:{'1':'late','7':'off'},s1:{'1':'early','7':'off'}}),changeCount:2,minimumChangesProven:true,boundaryComplete:true,adjustmentPolicy:'minimum-changes-1',seconds:.2,balanceBefore:{nightSpread:0},balanceAfter:{nightSpread:1},differences:[{staff:'s0',day:1,before:'early',after:'late',specified:true},{staff:'s1',day:1,before:'late',after:'early',specified:false}]};}
const reopen=h=>harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:h.values.get('koukyu_v4_work')}});
(async()=>{
 const h=setup({response:async p=>response(p)});assert(h.nodes.view.text.includes('指定して調整する'));
 h.eval('schedule().adjustmentOrigin=inputData().signature');
 h.ctx.storeAdjustment('a',1,'late');await h.ctx.runAdjustment();
 assert.equal(h.calls.at(-1).previousInput.staff[0].id,'s0');
 assert.equal(reopen(h).get('schedule().adjustmentOrigin'),h.get('schedule().adjustmentOrigin'));
 assert.deepEqual(h.get('schedule().assignments'),rows);assert.deepEqual(h.get('schedule().requests'),{a:[7]});
 assert(h.nodes['dialog-body'].text.includes('夜勤回数の差：0 → 1'));assert(h.nodes['dialog-body'].text.includes('自動調整'));
 assert.deepEqual(h.calls.at(-1).adjustments,{s0:{'1':'late'}});assert.deepEqual(h.calls.at(-1).input.requests.s0,[7]);
 await h.click('採用せず指定に戻る');assert.deepEqual(h.get('schedule().assignments'),rows);
 await h.ctx.runAdjustment();await h.click('この候補を採用する');
 assert.equal(h.get('schedule().assignments.a[1]'),'late');assert.deepEqual(h.get('schedule().adjustments'),{a:{'1':'late'}});assert.equal(h.get('metadata().status'),'VALID');
 assert.deepEqual(reopen(h).get('schedule().adjustments'),{a:{'1':'late'}});assert.equal(reopen(h).get('schedule().assignments.a[1]'),'late');
 h.ctx.saveTableDialog();await h.click('保存する');const exported=JSON.parse(h.values.get('koukyu_v4_data'));assert.deepEqual(exported.savedTables.at(-1).schedule.adjustments,{a:{'1':'late'}});assert(!exported.savedTables.at(-1).schedule.adjustmentDraft);
 h.ctx.storeAdjustment('b',2,'off');assert.equal(h.get('adjustmentDraft().a[1]'),'late');assert.equal(h.get('inputData().p.adjustments.s0[1]'),'late');assert(!h.get('inputData().p.adjustments.s1??null'));
 // 元の前期実績と変更後の実績を別々に送り、残った例外は上限・実際の長さまで示す。
 const boundary=setup({response:async p=>({...response(p),adjustmentPolicy:'minimum-changes-2',
  retainedExceptions:[{staff:'s0',code:'consecutive',day:9,actual:4,limit:3}]})});
 boundary.eval("schedule().history.a[6]='early'");
 await boundary.ctx.resumeRosterEditing();boundary.ctx.openAdjustment();
 assert(boundary.nodes['dialog-body'].text.includes('前期の実績を直した場合'));
 boundary.ctx.storeAdjustment('a',1,'late');await boundary.ctx.runAdjustment();
 const sent=boundary.calls.at(-1);
 assert.equal(sent.previousInput.history.s0.at(-1),'off');
 assert.equal(sent.input.history.s0.at(-1),'early');
 assert(boundary.nodes['dialog-body'].text.includes('4連勤目（上限3日）'));
 // 調整前後で未達件数が同じでも、候補の職員・日付を表示し、旧表の最少証明は引き継がない。
 const prefs={rule:'night-request-gap-1',requestedCount:1,metCount:0,unmet:[{staff:'s0',day:7}]};
 const warn='夜勤後にできなかった希望休',name='架空A：10月22日';
 const withMiss=setup({response:async p=>({...response(p),balanceBefore:{nightPreferenceMisses:1},
  balanceAfter:{nightPreferenceMisses:1},nightRestPreferences:prefs})});
 withMiss.eval("data.staff[0].nightShiftType='all';schedule().workSignature=inputData().signature;schedule().meta.nightRestPreferences={rule:'night-request-gap-1',minimumUnmetProven:true,unmet:[{staff:'s1',day:1}]};save(true);render()");
 withMiss.ctx.storeAdjustment('a',1,'late');await withMiss.ctx.runAdjustment();
 assert(withMiss.nodes['dialog-body'].text.includes(warn)&&withMiss.nodes['dialog-body'].text.includes(name));
 assert.equal(withMiss.get('metadata().nightRestPreferences.unmet[0].staff'),'s1');
 await withMiss.click('この候補を採用する');
 assert.deepEqual(withMiss.get('metadata().nightRestPreferences'),prefs);
 assert(withMiss.get('metadata().adjustment.minimumChangesProven'));
 assert(!withMiss.nodes.view.text.includes('この件数が最少です'));
 assert.equal(withMiss.calls.length,1);
 const again=reopen(withMiss);
 for(const screen of [withMiss,again]){
  assert(screen.nodes.view.text.includes(name));
  assert(screen.nodes.view.children.find(e=>e.className==='print-only').text.includes(warn));
  assert.equal(screen.get('schedule().assignments.a[7]'),'off');
 }
 again.ctx.saveTableDialog();await again.click('保存する');
 assert.deepEqual(again.get('data.savedTables.at(-1).schedule.meta.nightRestPreferences'),prefs);
 again.eval('testSavedSnapshot(data.savedTables.at(-1))');assert(again.nodes.view.text.includes(name));
 // 候補で未達が解消されたら元の注意は残さない。
 const resolved=setup({response:async p=>({...response(p),nightRestPreferences:{...prefs,metCount:1,unmet:[]}})});
 resolved.ctx.pref=prefs;resolved.eval("schedule().meta.nightRestPreferences=pref;render()");
 assert(resolved.nodes.view.text.includes(warn));
 resolved.ctx.storeAdjustment('a',1,'late');await resolved.ctx.runAdjustment();
 assert(!resolved.nodes['dialog-body'].text.includes(warn));
 await resolved.click('この候補を採用する');
 assert(!resolved.nodes.view.text.includes(warn));assert(!reopen(resolved).nodes.view.text.includes(warn));
 // 旧版の調整表は前期も含めて再集計する。希望連休は先頭のみで、夜勤不可の人は対象外。
 const legacy=reopen(withMiss);
 legacy.eval("const s=schedule();delete s.meta.nightRestPreferences;s.requests={a:[1,2,7],b:[1]};s.history.a=['off','early','night','nightOff','off'];s.workSignature=inputData().signature;render()");
 assert(legacy.nodes.view.text.includes(warn+'：1件')&&legacy.nodes.view.text.includes(name));
 legacy.eval("s.history.a=['off','off','off','off','off'];render()");
 assert(legacy.get('workChanged()'));assert(legacy.nodes.view.text.includes(warn+'：1件'));
 legacy.eval('s.workSignature=inputData().signature;render()');
 assert(legacy.nodes.view.text.includes(warn+'：2件'));
 legacy.eval("s.history.a=['off','off','off','off','off','night','nightOff'];s.requests.a=[1,2];s.workSignature=inputData().signature;render()");
 assert(!legacy.nodes.view.text.includes(warn));assert.equal(legacy.calls.length,0);
 // 書込失敗なら候補も入力も元に戻し、再試行できる。
 const q=setup({response:async p=>response(p)});q.ctx.storeAdjustment('a',1,'late');await q.ctx.runAdjustment();q.ctx.localStorage.setItem=()=>{throw Error('quota')};await q.click('この候補を採用する');assert.deepEqual(q.get('schedule().assignments'),rows);assert.equal(q.get('schedule().adjustments??null'),null);
 // 条件が変わった後の候補は採用しない。
 const stale=setup({response:async p=>response(p)});stale.ctx.storeAdjustment('a',1,'late');await stale.ctx.runAdjustment();stale.eval('schedule().requests.a.push(8)');await stale.click('この候補を採用する');assert.deepEqual(stale.get('schedule().assignments'),rows);
 for(const status of ['UNKNOWN','INFEASIBLE','CONFLICT']){const f=setup({response:async()=>({status})});f.ctx.storeAdjustment('a',1,'late');await f.ctx.runAdjustment();assert.deepEqual(f.get('schedule().assignments'),rows);assert(!f.nodes['dialog-body'].text.includes('この候補を採用する'));}
 const why=setup({response:async()=>({status:'INFEASIBLE',conflictGroups:['職員1の2026-10-17までの連勤上限2日','2026-10-16 07:00の必要人数4人']})});
 why.ctx.storeAdjustment('a',2,'late');await why.ctx.runAdjustment();
 assert(why.nodes['dialog-body'].text.includes('架空Aの10月17日（土）までの連勤上限2日'));
 assert(why.nodes['dialog-body'].text.includes('07:00の必要人数4人'));
 let finish;const c=setup({response:()=>new Promise(resolve=>finish=resolve)});c.ctx.storeAdjustment('a',1,'late');const task=c.ctx.runAdjustment();await new Promise(setImmediate);c.ctx.cancelGeneration();finish(response({}));await task;assert.deepEqual(c.get('schedule().assignments'),rows);
 console.log('adjustment UI passed: preview, decline, accept, reload, backup, repeated targets, failed save, stale candidate, errors and cancel');
})().catch(e=>{console.error(e);process.exitCode=1});

