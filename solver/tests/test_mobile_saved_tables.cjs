'use strict';
const {fullMonth}=require('./mobile_harness.cjs');
const assert=require('node:assert/strict'),Storage=require('../../public/roster-storage.js'),{harness}=require('./mobile_harness.cjs');
const staff=[{id:'a',name:'旧名A',type:'full',nightShiftType:'all',monthlyDaysOff:9,canOvertime:true},{id:'b',name:'職員B',type:'full',nightShiftType:'all',monthlyDaysOff:9}];
const shifts=Object.fromEntries(['early','late','night','nightOff','off','overtime','part'].map(v=>[v,v]));
const row=Object.fromEntries(Array.from({length:30},(_,i)=>[String(i+1),'off']));row['30']='night';
const manual=['off','off','off','off','off','off','nightOff'];
const raw={staff,schedules:{'2026-09':{assignments:{a:row,b:row},requests:{a:[6]},previous:{assignments:{a:{...row,'30':'off'},b:row},locked:{},meta:null}},'2026-10':{assignments:{a:{'1':'off'}},requests:{a:[7]},history:{a:manual},locked:{a:{'8':'early'}}}},preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[4,4,4],maxReducedSundays:3}}};
const clone=x=>JSON.parse(JSON.stringify(x));
(async()=>{
 for(const restoreInput of [false,true]){
  const h=harness(raw,{response:async()=>({status:'VALID',validationErrors:[],boundaryComplete:true})});
  h.eval(`{
   const r=data.savedTables[0],s=data.schedules[r.period];
   s.adjustments={a:{1:'early'}};s.adjustmentDraft={a:{2:'late'}};
   r.schedule.adjustments={a:{1:'off'}};
   savedApplyDialog(r);
  }`);
  assert(h.nodes['dialog-body'].text.includes('調整指定と調整案は引き継ぎません'));
  const saved=h.get('data.savedTables[0]');
  assert(await h.ctx.openSavedTable(saved.id,{restoreInput}));
  assert(h.get('!schedule().adjustments&&!schedule().adjustmentDraft&&!inputData().p.adjustments'));
  assert.deepEqual(h.get('schedule().assignments'),saved.schedule.assignments);
  assert.deepEqual(h.get('data.savedTables[0]'),saved);
 }

 // 職員画面で保存した日数・氏名・固定指定を、タブ移動・旧表の読込・再読込で維持する。
 const tabs=harness(raw,{response:async()=>({status:'VALID',validationErrors:[],boundaryComplete:true})});
 const archive=tabs.get('data.savedTables[0]');
 tabs.eval("setTab('staff');editStaff(data.staff[0])");
 const form=tabs.nodes['dialog-body'].all('form')[0];
 form.all('input')[0].value='現在の名前';
 form.all('input').find(i=>i.type==='number').value='12';
 form.all('select').find(s=>s.children.some(o=>o.value==='minimum')).value='fixed';
 form.onsubmit({preventDefault(){}});
 const currentStaff=tabs.get('data.staff');
 assert.equal(currentStaff[0].monthlyDaysOff,12);
 assert.equal(currentStaff[0].fixedDaysOff,true);
 for(const tab of ['schedule','requests','saved','staff']){
  tabs.eval('setTab('+JSON.stringify(tab)+')');
  assert.deepEqual(tabs.get('data.staff'),currentStaff);
 }
 await tabs.eval('openSavedTable(data.savedTables[0].id)');
 tabs.eval("setTab('staff')");
 assert.deepEqual(tabs.get('data.staff'),currentStaff);
 assert.deepEqual(tabs.get('data.savedTables[0]'),archive);
 assert.deepEqual(tabs.get('schedule().assignments'),archive.schedule.assignments);
 const again=harness(null,{current:JSON.parse(tabs.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:tabs.values.get('koukyu_v4_work')}});
 assert.equal(again.get('data.staff[0].monthlyDaysOff'),12);
 assert.equal(again.get('data.staff[0].fixedDaysOff'),true);
 // 対象外にした人がいた古い表も全行を参照でき、職員設定・次の作成では対象外を保つ。
 tabs.eval("setStaffIncluded('a',false)");
 await tabs.eval('openSavedTable(data.savedTables[0].id)');
 assert.deepEqual(tabs.get('activeStaff().map(st=>st.id)'),['b']);
 assert(tabs.get('workChanged()'));
 assert(tabs.nodes.view.all('table')[0].text.includes('旧名A'));
 assert(tabs.nodes.view.all('table')[0].text.includes('職員B'));
 const withExcluded=harness(null,{current:JSON.parse(tabs.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:tabs.values.get('koukyu_v4_work')}});
 assert.deepEqual(withExcluded.get('activeStaff().map(st=>st.id)'),['b']);
 assert.deepEqual(withExcluded.get('schedule().assignments'),archive.schedule.assignments);
 const h=harness(raw);assert.equal(h.get('state.loadError'),false);assert.equal(h.get('data.savedTables.length'),3);
 assert.equal(h.get('hasTable()'),false);assert.deepEqual(h.get('history().a'),manual);assert.equal(h.get('history().b[6]'),'night');
 assert.equal(h.values.get('koukyu_v3_data'),JSON.stringify(raw));assert(h.values.has('koukyu_v4_data'));
 const migrated=h.get('data.savedTables');assert.deepEqual(migrated[0].schedule.assignments.a,row);
 h.eval("data.schedules['2026-10'].assignments={a:{'1':'off'},b:{'1':'off'}};schedule().workSignature=inputData().signature;schedule().meta={status:'FEASIBLE',boundaryComplete:true};");
 h.eval('saveTableDialog()');await h.click('保存する');h.eval('saveTableDialog()');await h.click('保存する');
 assert.equal(h.get('data.savedTables.length'),5);const saved=h.get('data.savedTables.at(-1)');
 const disk=JSON.parse(h.values.get('koukyu_v4_data'));assert.deepEqual(disk.schedules['2026-10'].assignments,{});assert.equal(disk.savedTables.length,5);
 assert.deepEqual(disk.schedules['2026-10'].history.a,manual);assert.deepEqual(disk.schedules['2026-10'].locked,{a:{'8':'early'}});
 h.eval("data.staff[0].name='新名A';data.preferences.staffing.requiredStaff=[0,0,0];render();");
 assert.equal(h.get('hasTable()'),true);assert(h.get('workChanged()'));assert.deepEqual(h.get('data.savedTables.at(-1)'),saved);assert.deepEqual(h.get('history().a'),manual);
 h.eval('setTab("saved");');await h.click('開く','view');
 assert.equal(h.get('state.tab'),'saved');assert.equal(h.calls.length,0);
 assert.deepEqual(h.get('data.preferences.staffing.requiredStaff'),[0,0,0]);
 await h.click('反映する内容を確認','view');
 h.nodes['dialog-body'].all('input').at(-1).checked=true;
 await h.click('作業表に反映する');
 assert(h.nodes.view.text.includes('新名A'));assert(!h.nodes.view.text.includes('旧名A'));assert(!h.nodes.view.text.includes('必要人数：朝'));assert.deepEqual(h.get('data.preferences.staffing.requiredStaff'),[4,4,4]);
 assert(!h.nodes.view.text.includes('現在の条件と合わない'));assert.equal(h.calls.length,1);assert.equal(h.calls[0].action,'validate');assert.equal(h.get('state.tab'),'schedule');assert(h.nodes.view.text.includes('現在の公休表'));
 const restored=harness(null,{current:disk});assert.equal(restored.get('hasTable()'),false);assert.equal(restored.get('data.savedTables.length'),5);assert.deepEqual(restored.get('history().a'),manual);
 const roundtrip=h.get('checkBackup(RosterStorage.persisted(data))');assert.equal(roundtrip.savedTables.length,5);
 const bad=clone(disk);bad.savedTables[1].id=bad.savedTables[0].id;assert.throws(()=>h.ctx.checkBackup(bad));
 const missing=clone(disk);delete missing.savedTables;assert.throws(()=>h.ctx.checkBackup(missing));
 const snapshot=clone(disk.savedTables[0]);const imported=Storage.takeHistory(snapshot,'2026-10',staff,{a:manual},shifts);assert.deepEqual(imported.history.a,manual);assert.equal(imported.added,1);assert.equal(imported.history.b[6],'night');
 assert.throws(()=>Storage.takeHistory(snapshot,'2026-11',staff,{},shifts));
 const quota=harness(raw,{quota:true});assert.equal(quota.values.has('koukyu_v4_data'),false);assert.equal(quota.values.get('koukyu_v3_data'),JSON.stringify(raw));
 quota.eval("schedule().assignments={a:{'1':'off'}};schedule().workSignature=inputData().signature;saveTableDialog();");const before=quota.get('data.savedTables.length');await quota.click('保存する');assert.equal(quota.get('data.savedTables.length'),before);
 quota.eval('deleteSavedTable(data.savedTables[0].id)');assert.equal(quota.get('data.savedTables.length'),before);
 const id=h.get('data.savedTables.at(-1).id');h.eval('deleteSavedTable('+JSON.stringify(id)+')');assert.equal(h.get('data.savedTables.length'),4);assert.equal(JSON.parse(h.values.get('koukyu_v4_data')).savedTables.length,4);
 const draft=harness(raw,{response:async payload=>payload.action==='validate'?{status:'VALID',validationErrors:[],boundaryComplete:true}:{status:'DRAFT',assignments:fullMonth({s0:{'1':'early'},s1:{'1':'off'}}),unmetConditions:[{code:'coverage',day:1,time:420,actual:1,required:4}],boundaryComplete:true,optimizationPolicy:'quality-first-1'}});
 draft.eval("schedule().assignments={a:{'1':'off'},b:{'1':'off'}};schedule().workSignature=inputData().signature;schedule().meta={status:'DRAFT',unmetConditions:[],boundaryComplete:true};");
 const archives=draft.get('data.savedTables');await draft.ctx.generate(15);assert.equal(draft.calls[0].initialAssignments,undefined);assert.equal(draft.calls[0].adaptive,false);
 assert.equal(draft.get("schedule().assignments.a['1']"),'early');assert.deepEqual(draft.get('data.savedTables'),archives);assert.deepEqual(draft.get('history().a'),manual);assert.equal(draft.confirmations.length,0);
 await draft.ctx.generate(60);assert(draft.calls[1].initialAssignments);assert.equal(draft.calls[1].adaptive,false);assert.deepEqual(draft.calls[1].input.locked.s0,{'8':'early'});
 const failed=harness(raw);failed.eval("schedule().assignments={a:{'1':'off'}};schedule().workSignature=inputData().signature;schedule().meta={status:'FEASIBLE'};");await failed.ctx.generate(15);assert.equal(failed.get('hasTable()'),true);assert.equal(failed.get('data.savedTables.length'),3);assert(failed.nodes.notice.textContent.includes('元の表'));
 const editing=harness(raw,{response:async()=>({status:'VALID',validationErrors:[],boundaryComplete:true})});
 editing.eval("schedule().assignments={a:{'1':'off'},b:{'1':'off'}};schedule().workSignature=inputData().signature;editShift(data.staff[0],1);");
 const fixed=editing.nodes['dialog-body'].all('input').find(e=>e.type==='checkbox');assert.equal(fixed.checked,false);
 fixed.checked=true; // 実際に固定を変更したときの検査と前期の維持を確認する。
 await editing.click('変更を反映');assert.equal(editing.calls[0].action,'validate');assert.deepEqual(editing.get('history().a'),manual);assert.equal(JSON.parse(editing.values.get('koukyu_v4_data')).schedules['2026-10'].assignments.a,undefined);
 const originals=editing.get('data.savedTables');await editing.eval('openSavedTable(data.savedTables[0].id)');assert.deepEqual(editing.get('data.savedTables'),originals);assert.equal(editing.get('hasTable()'),true);
 const entry=harness(raw);entry.eval("editHistory('a')");entry.nodes['dialog-body'].all('button').find(b=>b.value==='night').click();entry.nodes['dialog-body'].all('button').find(b=>b.attributes['data-history-day']==='4').click();await entry.click('入力完了');
 assert.equal(entry.get('history().a[6]'),'night');await entry.ctx.generate(15);assert.equal(entry.calls[0].input.history.s0[6],'night');assert.equal(entry.get('history().a[6]'),'night');
 const exported=JSON.parse(await entry.ctx.backupFile().text());assert.deepEqual(exported.schedules['2026-10'].assignments,{});assert.equal(exported.schedules['2026-10'].history.a[6],'night');assert.equal(exported.savedTables.length,3);
 const loading=harness();await loading.nodes.import.onchange({target:{files:[{size:100,text:async()=>JSON.stringify(exported)}],value:'backup'}});assert.equal(loading.get('data.savedTables.length'),3);assert.equal(loading.get('history().a[6]'),'night');assert.equal(loading.get('hasTable()'),false);
 const broken=clone(disk);broken.schedules['2026-10'].history={a:['wrong']};assert.throws(()=>h.ctx.checkBackup(broken));
 const crowded=harness(raw);crowded.eval("data.staff=Array.from({length:40},(_,i)=>({id:'other'+i,name:'職員'+i,type:'full',nightShiftType:'none'}));");const registry=crowded.get('data.staff');await crowded.eval('openSavedTable(data.savedTables[0].id)');assert.deepEqual(crowded.get('data.staff'),registry);assert(crowded.nodes.notice.text.includes('40人を超える'));
 let finish;const race=harness(raw,{response:async()=>new Promise(resolve=>{finish=resolve;})});race.eval("schedule().assignments={a:{'1':'off'},b:{'1':'off'}};schedule().workSignature=inputData().signature;");const pending=race.ctx.validateCurrent();race.ctx.toggleRequest('a',2,'off');finish({status:'VALID',validationErrors:[],boundaryComplete:true});await pending;assert.equal(race.get('hasTable()'),true);assert(race.get('workChanged()'));assert.deepEqual(race.get('history().a'),manual);assert.equal(race.get('data.savedTables.length'),3);
 // 別期間の保存表を開くと一度で正本へ移り、元の保存表と他期間の作業表を保つ。
 const master=harness(raw,{response:async()=>({status:'VALID',validationErrors:[],boundaryComplete:true})});
 master.eval("schedule().assignments={a:{'1':'early'},b:{'1':'off'}};schedule().workSignature=inputData().signature;render();setTab('saved')");
 const source=master.get('data.savedTables[0]'),october=master.get("data.schedules['2026-10'].assignments"),archivesBefore=master.get('data.savedTables');
 assert.equal(master.nodes.view.all('table').length,0);assert(!master.nodes.view.text.includes('コピーして編集'));assert(!master.nodes.view.text.includes('今の表も残す場合'));
 assert.equal(await master.eval('openSavedTable(data.savedTables[0].id)'),true);assert.equal(master.get('state.tab'),'schedule');assert.equal(master.get('key()'),'2026-09');assert(!master.get('workChanged()'));assert.deepEqual(master.get('schedule().assignments'),source.schedule.assignments);assert.deepEqual(master.get("data.schedules['2026-10'].assignments"),october);assert.deepEqual(master.get('data.savedTables'),archivesBefore);assert.equal(master.confirmations.length,0);
 const reopen=from=>harness(null,{current:JSON.parse(from.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:from.values.get('koukyu_v4_work')}});
 const opened=reopen(master);assert.equal(opened.get('key()'),'2026-09');assert.equal(opened.get('state.tab'),'schedule');assert.deepEqual(opened.get('schedule().assignments'),source.schedule.assignments);assert.deepEqual(opened.get("data.schedules['2026-10'].assignments"),october);assert.equal(opened.calls.length,0);
 // 読込後の手直しは正本だけを更新。控えを保存すると別の記録になり、元の保存表を保つ。
 master.eval("applyShiftEdit(data.staff[0],1,'early',false);render()");assert.equal(master.get('schedule().assignments.a[1]'),'early');assert.deepEqual(master.get('data.savedTables'),archivesBefore);assert.equal(reopen(master).get('schedule().assignments.a[1]'),'early');master.eval('saveTableDialog()');await master.click('保存する');assert.equal(master.get('data.savedTables.length'),archivesBefore.length+1);assert.deepEqual(master.get('data.savedTables[0]'),source);
 await master.eval('openSavedTable(data.savedTables[0].id)');assert.equal(master.get('schedule().assignments.a[1]'),'off');master.eval('deleteSavedTable(data.savedTables[0].id)');assert.equal(master.get('hasTable()'),true);assert.equal(reopen(master).get('hasTable()'),true);
 // 作業表の書込に失敗した時は入力の保存も戻し、現在の表・期間・保存一覧を維持。
 const diskFail=harness(raw);diskFail.eval("schedule().assignments={a:{'1':'early'}};schedule().workSignature=inputData().signature;render();setTab('saved')");const beforeFail=diskFail.get('data'),beforeKeys=[...diskFail.values],beforePeriod=diskFail.get('key()');const set=diskFail.ctx.localStorage.setItem;let failOnce=true;diskFail.ctx.localStorage.setItem=(key,value)=>{if(key==='koukyu_v4_work'&&failOnce){failOnce=false;throw Error('Quota');}return set(key,value);};assert.equal(await diskFail.eval('openSavedTable(data.savedTables[0].id)'),false);assert.deepEqual(diskFail.get('data'),beforeFail);assert.equal(diskFail.get('key()'),beforePeriod);assert.equal(diskFail.get('state.tab'),'saved');assert.deepEqual([...diskFail.values],beforeKeys);assert(diskFail.nodes.notice.text.includes('切り替えを中止'));assert.equal(diskFail.calls.length,0);
 const inputFail=harness(raw,{quota:true});const protectedData=inputFail.get('data'),protectedStorage=[...inputFail.values];assert.equal(await inputFail.eval('openSavedTable(data.savedTables[0].id)'),false);assert.deepEqual(inputFail.get('data'),protectedData);assert.deepEqual([...inputFail.values],protectedStorage);
 // 通信がなくても読込・永続化は先に完了する。古い最適性の証明は流用しない。
 const offline=harness(raw);assert.equal(await offline.eval('openSavedTable(data.savedTables[0].id)'),true);assert.equal(offline.get('hasTable()'),true);assert.equal(offline.get('metadata()'),null);assert.equal(reopen(offline).get('key()'),'2026-09');assert.deepEqual(reopen(offline).get('schedule().assignments'),offline.get('schedule().assignments'));
 // 先に開いた表の検査が後から戻っても、最後に開いた正本へ古い検査結果を付けない。
 const complete=clone(raw);complete.schedules['2026-10'].assignments=fullMonth({a:{1:'off'},b:{1:'off'}});
 const ends=[],switching=harness(complete,{response:()=>new Promise(resolve=>ends.push(resolve))});const first=switching.eval('openSavedTable(data.savedTables[0].id)'),second=switching.eval('openSavedTable(data.savedTables[2].id)');const latest=switching.get('schedule().assignments'),latestPeriod=switching.get('key()');ends[1]({status:'VALID',boundaryComplete:true});await second;ends[0]({status:'INVALID',validationErrors:[{code:'request',staff:'s0',day:1}]});await first;assert.deepEqual(switching.get('schedule().assignments'),latest);assert.equal(switching.get('key()'),latestPeriod);assert.equal(switching.get('metadata().status'),'VALID');assert.deepEqual(reopen(switching).get('schedule().assignments'),latest);
 const busy=harness(raw);busy.eval('state.busy=true');const busyBefore=busy.get('data');assert.equal(await busy.eval('openSavedTable(data.savedTables[0].id)'),false);assert.deepEqual(busy.get('data'),busyBefore);assert.equal(await busy.ctx.openSavedTable('missing'),false);
 console.log('PASS: 旧表移行、複数保存、正本への読込・印刷、条件変更、前期履歴優先、バックアップ、容量不足時の保護、削除、新規/改善、失敗時、読込と復元');
})().catch(e=>{console.error(e);process.exitCode=1;});
