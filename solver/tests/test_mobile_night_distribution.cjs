'use strict';
const {fullMonth}=require('./mobile_harness.cjs');
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={schemaVersion:4,savedTables:[],staff:[
 {id:'a',name:'職員A',type:'full',nightShiftType:'all',monthlyDaysOff:9},
 {id:'b',name:'職員B',type:'full',nightShiftType:'none',monthlyDaysOff:9}],
 schedules:{'2026-10':{assignments:{},requests:{a:[7]},history:{a:Array(7).fill('off')}}},
 preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[4,4,4],maxReducedSundays:0}}};
const ids=[...'abcdef'],period='2026-10',workKey='koukyu_v4_work',dataKey='koukyu_v4_data';
const gapLabel='夜勤のない日が目安を最も超えた日数';
const staff=ids.map(id=>({id,name:`職員${id.toUpperCase()}`,type:'full',nightShiftType:'all',monthlyDaysOff:0}));
const input={...raw,staff,preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[0,0,0],maxReducedSundays:0}},
 schedules:{[period]:{assignments:{},requests:{},history:Object.fromEntries(ids.map(id=>[id,Array(7).fill('off')])),fairnessExcludedStaff:ids}}};
function rows(owners){
 const shifts=Object.fromEntries(ids.map(id=>[id,Object.fromEntries(owners.map((_,i)=>[i+1,'off']))]));
 for(const [i,id] of owners.entries()){
  shifts[id][i+1]='night';
  if(i+1<owners.length)shifts[id][i+2]='nightOff';
 }
 return shifts;
}
const balancedOwners=[...'abcdef'.repeat(5)+'a'];
const clusteredOwners=[...balancedOwners];
[clusteredOwners[0],clusteredOwners[3]]=[clusteredOwners[3],clusteredOwners[0]];
const balanced=rows(balancedOwners),clustered=rows(clusteredOwners);
const remoteRows=assignments=>Object.fromEntries(ids.map((id,i)=>[`s${i}`,assignments[id]]));
function setWorkingTable(h,assignments){
 h.eval(`schedule().assignments=${JSON.stringify(assignments)};schedule().workSignature=inputData().signature;render()`);
}
const storedTables=h=>({current:JSON.parse(h.values.get(dataKey)),stored:{[workKey]:h.values.get(workKey)}});

(async()=>{
 const h=harness(null,{current:raw});
 assert.equal(h.get('inputData().p.nightDistribution'),true,'通常作成に自動で適用する');
 assert.equal(h.get('inputData().p.nightGapSpacing'),true);
 assert(h.get('inputData().signature').startsWith('rules-3.104:'));
 assert.equal(h.get('OPTIMIZATION_POLICY'),'quality-first-27');
 assert.equal(h.get('OvertimePreference.POLICY'),h.get('OPTIMIZATION_POLICY'));
 h.eval("schedule().assignments={a:{'1':'night','2':'nightOff','7':'off'},b:{'1':'early'}};schedule().workSignature=inputData().signature;render()");
 const values=Object.fromEntries(h.values),work=JSON.parse(values.koukyu_v4_work),table=work.schedules['2026-10'];
 delete table.workSnapshot;
 table.workSignature=table.workSignature.replace(/,"maxConsecutiveOff":3}(?=\|staff:|$)/,'}').replace(/,"partWeeklyLimit":false}(?=\|staff:|$)/,'}').replace(/,"excludeNightFromConsecutive":true}(?=\|staff:|$)/,'}').replace(',"staffingTargetFirst":true','').replace(',"abDistribution":true','').replace(',"overtimeSpacing":true','').replace(',"nightGapSpacing":true','').replace('rules-3.104:','rules-3.56:').replace(',"nightDistribution":true','').replace(',"overtimeDistribution":true','');
 table.meta={status:'OPTIMAL',optimizationPolicy:'quality-first-13',signature:table.workSignature,allocation:{minimumOvertimeProven:true}};
 const reopened=harness(null,{current:JSON.parse(values.koukyu_v4_data),stored:{...values,koukyu_v4_work:JSON.stringify(work)}});
 assert(reopened.get('hasTable()'));
 assert(reopened.get('workChanged()'));
 assert.equal(reopened.get('metadata()'),null,'旧表の証明を現在の評価に流用しない');
 assert.deepEqual(reopened.get('schedule().assignments'),table.assignments);
 assert.deepEqual(reopened.get('schedule().workSnapshot.schedule.requests.a'),[7]);
 assert.deepEqual(reopened.get('schedule().workSnapshot.schedule.history.a'),Array(7).fill('off'));
 assert(reopened.nodes.view.text.includes('最新の条件とは異なる条件で作成した表です。'));
 let sent;
 const remote=harness(null,{current:raw,backgroundActual:true,response:async p=>{
  if(p.action==='start'){sent=p.input;return {runId:'wrun_NEW'};}
  return {status:'completed',result:{best:{status:'FEASIBLE',assignments:fullMonth({s0:{'1':'off'},s1:{'1':'off'}}),seconds:1,allocation:{overtimeTotal:0}},seconds:1,rounds:[],done:true}};
 }});
 await remote.ctx.generate('new');
 assert.equal(sent.nightDistribution,true,'サーバーの継続計算にも同じ条件を渡す');
 assert.equal(sent.nightGapSpacing,true);
 assert(remote.get('hasTable()'));

 // 旧署名、および同じ版の署名に新フラグがなかった作業表を当時のまま復元する。
 const source=harness(null,{current:input});
 setWorkingTable(source,clustered);
 const newSignature=source.get('schedule().workSignature');
 assert(source.nodes.view.text.includes(`${gapLabel}：2日`));
 for(const version of ['3.103','3.104']){
  const options=storedTables(source),savedWork=JSON.parse(options.stored[workKey]);
  const table=savedWork.schedules[period];
  delete table.workSnapshot;
  table.workSignature=newSignature.replace('3.104',version).replace(',"nightGapSpacing":true','');
  table.meta={tableSignature:JSON.stringify(table.assignments),status:'OPTIMAL',optimizationPolicy:'quality-first-26',signature:table.workSignature,
   allocation:{minimumOvertimeProven:true}};
  options.stored[workKey]=JSON.stringify(savedWork);
  const old=harness(null,{...options,response:async()=>({status:'OPTIMAL',assignments:remoteRows(balanced),seconds:1})});
  assert(old.get('workChanged()'));
  assert.equal(old.get('schedule().workSignature'),table.workSignature);
  assert.equal(old.get('metadata()'),null);
  assert(old.nodes.view.text.includes('残業合計が最少であることを確認しました'));
  assert(!old.nodes.view.text.includes(gapLabel));
  assert.deepEqual(old.get('schedule().assignments'),clustered);
  old.eval('saveTableDialog()');await old.click('保存する');
  const saved=old.get('data.savedTables[0]');
  assert.equal(saved.schedule.workSignature,table.workSignature);
  assert.equal(await old.eval('openSavedTable(data.savedTables[0].id)'),true);
  assert.deepEqual(old.get('data.savedTables[0]'),saved);
  assert.deepEqual(old.get('schedule().assignments'),clustered);
  assert(!old.nodes.view.text.includes(gapLabel));
  await old.ctx.generate('new');
  assert.equal(old.calls.length,1);
  assert.equal(old.calls[0].initialAssignments,undefined);
  assert.equal(old.calls[0].input.nightGapSpacing,true);
 }

 // 保存後に夜勤資格が変わっても、開いた表は保存時の条件から同じ日数を表示する。
 source.eval('saveTableDialog()');await source.click('保存する');
 const saved=source.get('data.savedTables[0]');
 source.eval("data.staff[0].nightShiftType='none';data.staff[3].nightShiftType='none';render()");
 assert.equal(await source.eval('openSavedTable(data.savedTables[0].id)'),true);
 assert.equal(source.get('schedule().workSignature'),newSignature);
 assert.deepEqual(source.get('data.savedTables[0]'),saved);
 assert.deepEqual(source.get('schedule().assignments'),clustered);
 assert(source.nodes.view.text.includes(`${gapLabel}：2日`));
 const restored=harness(null,storedTables(source));
 assert(restored.nodes.view.text.includes(`${gapLabel}：2日`));
 assert.deepEqual(restored.get('schedule().assignments'),clustered);

 // 夜勤を元の担当に戻す手編集後は、検査応答の集計と同じ0日を表示する。
 const edited=harness(null,{current:input,response:async()=>({status:'VALID',boundaryComplete:true,
  nightDistribution:{policy:'rolling-night-gap-2',gapExcessMax:0}})});
 setWorkingTable(edited,clustered);
 assert(edited.nodes.view.text.includes(`${gapLabel}：2日`));
 edited.eval("applyShiftEdit(data.staff[0],4,'off',false);applyShiftEdit(data.staff[3],1,'off',false);applyShiftEdit(data.staff[0],1,'night',false);editShift(data.staff[3],4)");
 edited.nodes['dialog-body'].all('button').find(b=>b.value==='night').click();
 await edited.click('変更を反映');
 await new Promise(setImmediate);
 assert.equal(edited.calls[0].action,'validate');
 assert.equal(edited.calls[0].input.nightGapSpacing,true);
 assert.deepEqual(edited.calls[0].assignments,remoteRows(balanced));
 assert.equal(edited.get('metadata().nightDistribution.gapExcessMax'),0);
 assert.equal(edited.get('nightGapExcessMax()'),0);
 assert(edited.nodes.view.text.includes(`${gapLabel}：0日`));
 console.log('PASS: 夜勤分散の通常作成・表示・手編集・旧表と保存時の条件の復元');
})().catch(e=>{console.error(e);process.exit(1);});
