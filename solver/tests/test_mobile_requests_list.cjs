'use strict';
// 一覧→入力→完了→再読込を通して、希望・確認状態・旧表を保持する。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={schemaVersion:4,savedTables:[],staff:[
 {id:'b',name:'職員B',type:'full',canOvertime:true,nightShiftType:'all',monthlyDaysOff:9,noConsecutiveRest:true,nightRemainderPriority:true,overtimePreference:2},
 {id:'a',name:'職員A',type:'part',nightShiftType:'none',monthlyDaysOff:11,startTime:'09:00',endTime:'17:00'},
 {id:'c',name:'職員C',type:'full',nightShiftType:'none',monthlyDaysOff:9}],
 schedules:{'2026-10':{assignments:{},requests:{b:[7]},shiftRequests:{b:{8:'early',9:'night'}},requestReviewed:{b:true},excludedStaff:['c'],fairnessExcludedStaff:['c'],history:{b:Array(7).fill('off')}}},
 preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[4,4,4],maxReducedSundays:0}}};
function start(options={}){const h=harness(null,{current:raw,...options});h.eval("setTab('requests')");return h;}
const day=(h,d)=>h.nodes['dialog-body'].all('button').find(e=>e.attributes['data-request-day']===String(d));
const mode=h=>h.nodes['dialog-body'].all('div').find(e=>e.className==='input-buttons');
const leave=h=>h.nodes['dialog-body'].all('label').find(e=>e.text.startsWith('長期休暇')).all('input')[0];
const row=(h,id)=>h.nodes.view.all('div').find(e=>e.className?.startsWith('staff-row')&&e.text.includes('職員'+id));
(async()=>{
 // 保存前の編集は確認済み・未確認のどちらでも一覧、計算、端末に反映しない。
 for(const reviewed of [true,false]){
  const current=structuredClone(raw),s=current.schedules['2026-10'];
  s.requestReviewed.b=reviewed;s.paidLeave={b:[7]};s.excludedShifts={b:{11:['night']}};
  const draft=start({current}),input=draft.get('inputData()'),saved=draft.values.get('koukyu_v4_data');
  const mark=reviewed?'希望済':'希望未';
  assert(row(draft,'B').text.includes(mark));
  draft.ctx.editRequests('b');
  const choose=k=>mode(draft).children.find(b=>b.value===k).click();
  choose('clear');day(draft,7).click();day(draft,8).click();
  choose('overtime');day(draft,10).click();
  await draft.click('除外希望を入力');choose('clear');day(draft,11).click();
  leave(draft).checked=true;leave(draft).onchange();
  assert.deepEqual(draft.get('inputData()'),input);
  assert.equal(draft.values.get('koukyu_v4_data'),saved);
  draft.ctx.confirm=()=>false;await draft.click('閉じる');assert(draft.nodes.dialog.open);
  draft.ctx.confirm=()=>true;await draft.click('閉じる');assert(!draft.nodes.dialog.open);
  assert.deepEqual(draft.get('inputData()'),input);
  assert.equal(draft.values.get('koukyu_v4_data'),saved);
  assert(row(draft,'B').text.includes(mark));
  draft.ctx.editRequests('b');
  assert(day(draft,7).text.endsWith('有'));assert(day(draft,8).text.endsWith('A'));
  assert(day(draft,11).text.includes('×'));assert(!leave(draft).checked);
 }
 const clear=start();clear.ctx.editRequests('b');
 const pick=k=>mode(clear).children.find(b=>b.value===k).click();
 assert.equal(clear.nodes['dialog-body'].all('select').length,0);
 assert(!clear.nodes['dialog-body'].text.includes('×は除外希望'));
 pick('paidLeave');day(clear,6).click();pick('clear');
 for(const d of [6,7,8])day(clear,d).click();
 assert(!day(clear,7).text.endsWith('公'));assert(!day(clear,8).text.endsWith('A'));
 assert.equal(clear.get("requestAt('b',9)"),'night');
 await clear.click('除外希望を入力');
 assert(!clear.nodes['dialog-body'].text.includes('勤務を選んで日付'));
 for(const k of ['exclude-night','exclude-early']){pick(k);day(clear,11).click();}
 assert(day(clear,11).text.includes('×'));
 pick('clear');day(clear,11).click();
 await clear.click('入力完了');assert.deepEqual(clear.get("exclusionsAt('b',11)"),[]);assert.equal(clear.get("requestCount('b')"),1);clear.ctx.editRequests('b');await clear.click('除外希望を入力');pick('clear');
 assert.equal(mode(clear).children.find(b=>b.attributes['aria-pressed']==='true').value,'clear');
 await clear.click('通常の希望に戻る');
 assert.equal(mode(clear).children[0].attributes['aria-pressed'],'true');
 const ex=start();ex.ctx.editRequests('b');await ex.click('除外希望を入力');
 for(const kind of ['night','overtime']){
  mode(ex).children.find(b=>b.value==='exclude-'+kind).click();day(ex,12).click();
 }
 await ex.click('入力完了');
 assert.deepEqual(ex.get('Object.values(inputData().p.excludedShifts)[0][12]'),['night','overtime']);
 assert(ex.get('inputData().signature').startsWith('rules-3.123:'));
 ex.eval("data.staff.find(st=>st.id==='b').nightRemainderPriority=false");
 assert(ex.get('inputData().signature').startsWith('rules-3.118:'));
 ex.eval("data.staff.find(st=>st.id==='b').nightRemainderPriority=true");
 ex.ctx.editRequests('b');await ex.click('除外希望を入力');mode(ex).children.find(b=>b.value==='exclude-overtime').click();day(ex,12).click();await ex.click('入力完了');assert.deepEqual(ex.get('schedule().excludedShifts.b[12]'),['night']);
 const restored=harness(null,{current:JSON.parse(ex.values.get('koukyu_v4_data'))});
 assert.deepEqual(restored.get('schedule().excludedShifts.b[12]'),['night']);
 const h=start(),before=h.get('inputData()');
 assert.deepEqual(h.nodes.view.all('strong').map(e=>e.text),['職員B','職員A','職員C']);for(const id of ['B','A','C'])assert.deepEqual(row(h,id).all('button').map(b=>b.attributes['data-input-kind']),['requests','history']);assert(row(h,'B').text.includes('前期済'));assert(row(h,'A').text.includes('前期未'));
 assert(row(h,'B').text.includes('希望済'));assert(row(h,'A').text.includes('希望未'));assert(row(h,'C').text.includes('対象外'));assert.equal(h.nodes.view.all('input').length,0);assert(!h.nodes.view.text.includes('長期休暇'));
 h.ctx.editRequests('c');assert.equal(leave(h).checked,true);await h.click('閉じる');assert.deepEqual(h.get('inputData()'),before);
 assert.equal(h.nodes.view.all('select').length,0);assert(!h.nodes.view.text.includes('公休表を作る'));assert(!h.nodes.view.text.includes('希望休：'));
 // 3.41の追加ルール・時間を変えず、開く/閉じるだけでは条件も確認状態も変わらない。
 h.ctx.editRequests('b');assert.equal(h.nodes.dialog.open,true);assert(h.nodes['dialog-body'].text.includes('希望休：1日 ／ 有給：0日 ／ 希望出勤：1日 ／ 希望夜勤：1日'));
 assert(!h.nodes['dialog-body'].text.includes('希望の種類を選んで'));assert(!h.nodes['dialog-body'].text.includes('すべて必ず守る指定'));
 await h.click('閉じる');assert.equal(h.nodes.dialog.open,false);assert.deepEqual(h.get('inputData()'),before);
 assert.equal(before.p.overtimeCycleLimit,true);assert.equal(before.p.staff[1].nightRemainderPriority,true);assert.equal(before.p.staff[1].noConsecutiveRest,true);
 // 作業表は作成時の希望を残し、希望の編集後も勤務を保持する。
 h.eval("schedule().assignments={b:{1:'early',7:'off'},a:{1:'part'}};schedule().workSignature=inputData().signature;render()");
 const snapshot=h.get('schedule().workSnapshot'),assignments=h.get('schedule().assignments'),history=h.get('schedule().history');assert(snapshot);
 h.ctx.editRequests('b');day(h,10).click();assert(!h.get('schedule().requests.b').includes(10));assert.equal(h.get('schedule().requestReviewed.b'),true);assert(row(h,'B').text.includes('希望済'));assert(h.nodes['dialog-body'].text.includes('希望休：2日'));
 // 希望の種類変更・置換・再クリック解除。すべての記号は種類にかかわらず表示する。
 mode(h).children.find(b=>b.value==='night').click();day(h,10).click();assert(!h.get('schedule().requests.b').includes(10));assert(day(h,10).text.endsWith('S'));assert(day(h,8).text.endsWith('A'));assert(h.nodes['dialog-body'].text.includes('希望夜勤：2日'));
 day(h,10).click();assert.equal(h.get('schedule().shiftRequests.b[10]??null'),null);
 await h.click('入力完了');assert.equal(h.nodes.dialog.open,false);assert(row(h,'B').text.includes('希望済'));assert.equal(h.get('state.reqStaff'),'b');assert.deepEqual(h.get('schedule().assignments'),assignments);assert.deepEqual(h.get('schedule().workSnapshot'),snapshot);assert.deepEqual(h.get('schedule().history'),history);
 // パートにA/夜勤を提示しない。未入力の完了は希望なし。
 h.ctx.editRequests('a');assert.deepEqual(mode(h).children.map(e=>e.value),['off','paidLeave','part','clear']);await h.click('入力完了');assert(row(h,'A').text.includes('希望済'));assert(h.nodes.view.text.includes('希望 2/2人'));
 assert(!h.nodes.view.text.includes('公休表を作る'));
 // 長期休暇は従来の公休比較設定だけを今期に保存する。
 h.ctx.editRequests('b');const beforeLeaveSnapshot=h.get('schedule().workSnapshot'),checkbox=leave(h);assert.equal(checkbox.checked,false);checkbox.checked=true;checkbox.onchange();assert.equal(checkbox.checked,true);assert.equal(h.get('schedule().requestReviewed.b'),true);assert.deepEqual(h.get('schedule().workSnapshot'),beforeLeaveSnapshot);assert.deepEqual(h.get('schedule().history'),history);assert.deepEqual(h.get('schedule().fairnessExcludedStaff'),['c']);assert.deepEqual(h.get('schedule().requests.b'),[7]);assert.deepEqual(h.get('schedule().excludedStaff'),['c']);
 await h.click('閉じる');h.ctx.editRequests('b');assert.equal(leave(h).checked,false);leave(h).checked=true;leave(h).onchange();await h.click('入力完了');assert.deepEqual(h.get('schedule().fairnessExcludedStaff'),['c','b']);
 // 対象外の人も編集可能だが、参加を勝手に変えない。
 h.ctx.editRequests('c');day(h,12).click();await h.click('入力完了');assert.deepEqual(h.get('schedule().requests.c'),[12]);assert.deepEqual(h.get('schedule().excludedStaff'),['c']);
 const reopen=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:h.values.get('koukyu_v4_work')}});reopen.eval("setTab('requests')");assert(row(reopen,'B').text.includes('希望済'));assert(row(reopen,'A').text.includes('希望済'));assert.deepEqual(reopen.get('schedule().assignments'),assignments);
 reopen.ctx.editRequests('b');assert.equal(leave(reopen).checked,true);await reopen.click('閉じる');
 reopen.ctx.changePeriod(1);assert.deepEqual(reopen.get('schedule().fairnessExcludedStaff||[]'),[]);assert.deepEqual(reopen.get('schedule().requests'),{});
 // 古い入力画面の操作は別の期へ書き込めない。
 h.ctx.editRequests('b');const staleDay=day(h,13),staleLeave=leave(h);h.ctx.changePeriod(1);staleDay.click();staleLeave.checked=true;staleLeave.onchange();assert.deepEqual(h.get('schedule().fairnessExcludedStaff||[]'),[]);assert.deepEqual(h.get('schedule().requests'),{});assert.equal(h.nodes.dialog.open,false);
 // 容量不足では希望・確認・長期休暇を戻す。入力画面は閉じず失敗を示す。
 const q=start({quota:true}),original=q.get('schedule().requests');q.ctx.editRequests('b');day(q,11).click();await q.click('入力完了');assert.deepEqual(q.get('schedule().requests'),original);assert.equal(q.get('schedule().requestReviewed.b'),true);assert(q.nodes['dialog-body'].text.includes('この端末に保存できませんでした'));
 q.ctx.editRequests('a');await q.click('入力完了');assert.notEqual(q.get('schedule().requestReviewed.a??null'),true);assert.equal(q.nodes.dialog.open,true);assert(q.nodes['dialog-body'].text.includes('この端末に保存できませんでした'));
 q.ctx.editRequests('b');const failedLeave=leave(q);failedLeave.checked=true;failedLeave.onchange();await q.click('入力完了');assert.deepEqual(q.get('schedule().fairnessExcludedStaff'),['c']);assert.equal(failedLeave.checked,true);assert.equal(q.nodes.dialog.open,true);assert(q.nodes['dialog-body'].text.includes('この端末に保存できませんでした'));
 const empty=start({current:{...raw,staff:[],schedules:{}}});assert(empty.nodes.view.text.includes('職員を登録する'));
 console.log('PASS: 希望の1行一覧、種類・日数・完了・再編集、入力画面内の長期休暇・対象外・期間分離、保存失敗の復元、旧表・前期・計算条件の保持');
})().catch(e=>{console.error(e);process.exitCode=1;});
