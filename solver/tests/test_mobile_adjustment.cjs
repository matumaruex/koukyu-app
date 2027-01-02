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
 // 画面・保存の契約を模擬する。全体で悪化なしでも、誰の負担が増えるか先に示す。
 const change={staff:'s1',label:'残業の最短間隔',before:'9日',after:'3日',worse:true,better:false};
 const blank={...change,label:'残業の最長空白',before:'14日',after:'23日'};
 function options(){
  const first={...response({}),balanceAfter:{nightSpread:0},personalChanges:[{...change,label:'土日出勤'},change,blank,{...change,label:'土日の夜勤',worse:false}]};
  const alt=structuredClone(first);
  Object.assign(alt,{status:'FEASIBLE',minimumChangesProven:false,personalChanges:[],changeCount:4,
   vsMinimum:[{...change,label:'土日の残業',better:true,worse:false},{...change,before:'3日',after:'15日',better:true,worse:false}]});
  for(const staff of ['s0','s1']){
   alt.assignments[staff][2]='early';
   alt.differences.push({staff,day:2,before:'off',after:'early',specified:false});
  }
  return {...first,alternative:alt};
 }
 const more=setup({response:options}),body=more.nodes;
 more.ctx.saveTableDialog();await more.click('保存する');
 const saved=more.get('data.savedTables');
 more.eval("schedule().adjustments={b:{7:'off'}};schedule().workSignature=inputData().signature;delete schedule().meta;render();tableCheck={identity:tableCheckIdentity(),status:'failed',message:'確認の通信切れ'}");
 more.ctx.storeAdjustment('a',1,'late');
 await more.ctx.runAdjustment();
 assert(!more.calls.at(-1).allowWider);
 assert(!body['dialog-body'].text.includes('土日'));
 assert(!body['dialog-body'].text.includes('ほかの変化'));
 assert(body['dialog-body'].text.includes('架空B　残業の最短間隔：9日 → 3日'));
 assert(body['dialog-body'].all('details').some(node=>node.text.includes('架空B　残業の最長空白：14日 → 23日')));
 assert(!body['dialog-body'].text.includes('悪化はありません'));
 assert(!body['dialog-body'].text.includes('別案の変更を見る'));
 await more.click('採用せず指定に戻る');
 const box=body['dialog-body'].all('input').at(-1);assert.equal(box.checked,false);box.checked=true;
 const before=more.get('schedule()');
 await more.click('この指定で調整する');await new Promise(setImmediate);
 assert.equal(more.calls.at(-1).allowWider,true);
 assert(!body['dialog-body'].text.includes('土日'));
 assert(body['dialog-body'].text.includes('2人・1日・2マス → 2人・2日・4マス'));
 await more.click('別案の変更を見る');assert(!body['dialog-body'].text.includes('最少'));
 await more.click('変更を抑えた案に戻る');assert(body['dialog-body'].text.includes('最少'));
 await more.click('別案の変更を見る');assert.deepEqual(more.get('schedule()'),before);
 await more.click('この別案を採用する');
 assert.equal(more.calls.length,2);assert.equal(more.get('metadata().adjustment.minimumChangesProven'),false);
 assert.equal(reopen(more).get('schedule().assignments.a[2]'),'early');
 const accepted=more.get('schedule()'),input=more.values.get('koukyu_v4_data'),write=more.ctx.localStorage.setItem;
 more.ctx.localStorage.setItem=(k,v)=>{if(k==='koukyu_v4_work')throw Error('quota');write(k,v);};
 await more.click('調整前に戻す','view');
 assert.deepEqual(more.get('schedule()'),accepted);assert.equal(more.values.get('koukyu_v4_data'),input);
 more.ctx.localStorage.setItem=write;await more.click('調整前に戻す','view');
 assert.deepEqual(more.get('schedule()'),before);assert.deepEqual(more.get('data.savedTables'),saved);
 assert.equal(more.get('tableCheck.message'),'確認の通信切れ');
 assert.equal(reopen(more).get('schedule().adjustments.b[7]'),'off');
 assert.equal(reopen(more).get('schedule().adjustmentDraft.a[1]'),'late');
 assert(!more.nodes.view.text.includes('調整前に戻す'));
 // 未完の別案は見せず、検査済みの本案を残す。次の編集後は取り消さない。
 const partial=setup({response:()=>{const r=options();delete r.alternative.assignments.s1[31];return r;}});
 partial.ctx.storeAdjustment('a',1,'late');await partial.ctx.runAdjustment(15,true);
 assert(!partial.nodes['dialog-body'].text.includes('別案の変更を見る'));
 await partial.click('この候補を採用する');
 partial.ctx.storeAdjustment('a',2,'off');partial.ctx.undoAdjustment();
 assert.equal(partial.get('schedule().adjustments.a[1]'),'late');
 assert.equal(partial.get('schedule().adjustmentDraft.a[2]'),'off');
 // 採用前に送った検査を、取消後の元表に流用しない。
 let reply;
 const delayed=setup({response:p=>p.action==='validate'?new Promise(resolve=>reply=resolve):response(p)});
 delayed.eval("delete schedule().meta;render()");delayed.ctx.storeAdjustment('a',1,'late');
 const checking=delayed.ctx.validateCurrent();await new Promise(setImmediate);
 await delayed.ctx.runAdjustment();await delayed.click('この候補を採用する');
 await delayed.click('調整前に戻す','view');reply({status:'VALID'});await checking;
 assert.equal(delayed.get('metadata()'),null);assert.equal(delayed.get('tableCheck'),null);
 assert(delayed.nodes.view.text.includes('もう一度確認する'));
 // 日付越えでの別案採用、別タブの更新後の取消は拒否。
 const late=setup({response:options});late.ctx.storeAdjustment('a',1,'late');await late.ctx.runAdjustment(15,true);
 await late.click('別案の変更を見る');
 late.eval('Date=class extends Date{constructor(){super(2026,9,7)}}');
 await late.click('この別案を採用する');assert.deepEqual(late.get('schedule().assignments'),rows);
 const other=setup({response:options});other.ctx.storeAdjustment('a',1,'late');await other.ctx.runAdjustment();
 await other.click('この候補を採用する');
 other.values.set('koukyu_v4_work','another tab');await other.click('調整前に戻す','view');
 assert.equal(other.values.get('koukyu_v4_work'),'another tab');
 assert.equal(other.get('schedule().adjustments.a[1]'),'late');
 console.log('adjustment UI passed: preview, decline, accept, reload, backup, repeated targets, failed save, stale candidate, errors and cancel');
})().catch(e=>{console.error(e);process.exitCode=1});

