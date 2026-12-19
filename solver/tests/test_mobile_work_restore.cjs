'use strict';
const {fullMonth}=require('./mobile_harness.cjs');
// 作業中の表が開き直しても戻ること、条件が変わっても戻ること、固定したマスの表示を確認する。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const staff=[{id:'a',name:'職員A',type:'full',nightShiftType:'all',monthlyDaysOff:9,canOvertime:true},{id:'b',name:'職員B',type:'full',nightShiftType:'all',monthlyDaysOff:9}];
const raw={staff,schedules:{'2026-10':{assignments:{},requests:{a:[7]},locked:{a:{'8':'early'}}}},preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[4,4,4],maxReducedSundays:3}}};
const table="schedule().assignments=fullMonth({a:{'1':'early','8':'early'},b:{'1':'off'}},days());schedule().workSignature=inputData().signature;schedule().meta={status:'FEASIBLE',boundaryComplete:true,tableSignature:JSON.stringify(schedule().assignments)};render();";
const reopen=(from,extra={})=>harness(null,{current:{...JSON.parse(from.values.get('koukyu_v4_data')),...extra},stored:{koukyu_v4_work:from.values.get('koukyu_v4_work')}});
(async()=>{
 // 作業中の表は入力データとは別のキーに残し、入力データには混ぜず、書き出しには別枠で含める。
 const h=harness(raw);h.eval(table);
 const work=JSON.parse(h.values.get('koukyu_v4_work'));
 assert.deepEqual(work.schedules['2026-10'].assignments.a,fullMonth({a:{'1':'early','8':'early'}}).a);
 assert.equal(work.schedules['2026-10'].meta.status,'FEASIBLE');
 assert.deepEqual(JSON.parse(h.values.get('koukyu_v4_data')).schedules['2026-10'].assignments,{});
 const exported=JSON.parse(await h.ctx.backupFile().text());
 assert.deepEqual(exported.schedules['2026-10'].assignments,{});
 assert.deepEqual(exported.work,work);
 assert.equal(h.timers.length,0);

 // 開き直すと、表と確認結果がそのまま戻る。
 const reopened=reopen(h);
 assert.equal(reopened.get('hasTable()'),true);
 assert.equal(reopened.get('metadata().status'),'FEASIBLE');
 assert(reopened.nodes.view.text.includes('現在の公休表'));
 assert(!reopened.nodes.view.text.includes('この表は自動保存され、'));
 assert.equal(reopened.calls.length,0);

 // 3.93の残業優先で作った表は、勤務を残し、新しい評価の証明には使わない。
 assert.equal(h.get('inputData().p.staffingTargetFirst'),true);
 const prior=JSON.parse(JSON.stringify(work)),old=prior.schedules['2026-10'];
 delete old.workSnapshot;
 old.workSignature=old.workSignature.replace(',"abDistribution":true','').replace(',"overtimeSpacing":true','').replace(',"nightGapSpacing":true','').replace('rules-3.104:','rules-3.73:').replace(',"staffingTargetFirst":true','');
 old.meta={status:'OPTIMAL',signature:old.workSignature,optimizationPolicy:'quality-first-19'};
 const migrated=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:JSON.stringify(prior)}});
 assert.deepEqual(migrated.get('schedule().assignments'),old.assignments);
 assert(migrated.get('workChanged()'));
 assert.equal(migrated.get('metadata()'),null);

 // 3.94の作業表も保持し、当時の証明を新しい評価で使わない。
 assert.equal(h.get('inputData().p.abDistribution'),true);
 old.workSignature=work.schedules['2026-10'].workSignature.replace(',"abDistribution":true','').replace(',"overtimeSpacing":true','').replace(',"nightGapSpacing":true','').replace('rules-3.104:','rules-3.94:');
 old.meta={status:'OPTIMAL',signature:old.workSignature,optimizationPolicy:'quality-first-20'};
 const from394=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:JSON.stringify(prior)}});
 assert.deepEqual(from394.get('schedule().assignments'),old.assignments);
 assert(from394.get('workChanged()'));
 assert.equal(from394.get('metadata()'),null);

 // 3.95の保存配置を保ち、残業の新しい基準で再計算する。
 assert.equal(h.get('inputData().p.overtimeSpacing'),true);
 old.workSignature=work.schedules['2026-10'].workSignature.replace(',"overtimeSpacing":true','').replace(',"nightGapSpacing":true','').replace('rules-3.104:','rules-3.95:');
 old.meta={status:'OPTIMAL',signature:old.workSignature,optimizationPolicy:'quality-first-21'};
 const from395=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:JSON.stringify(prior)}});
 assert.deepEqual(from395.get('schedule().assignments'),old.assignments);
 assert(from395.get('workChanged()'));
 assert.equal(from395.get('metadata()'),null);

 // 3.98の作業表は表示でき、月3回の新しい配置の証明とは区別する。
 old.workSignature=work.schedules['2026-10'].workSignature.replace(',"nightGapSpacing":true','').replace('rules-3.104:','rules-3.96:');
 old.meta={status:'OPTIMAL',signature:old.workSignature,optimizationPolicy:'quality-first-22'};
 const from398=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:JSON.stringify(prior)}});
 assert.deepEqual(from398.get('schedule().assignments'),old.assignments);
 assert(from398.get('workChanged()'));
 assert.equal(from398.get('metadata()'),null);

 // 3.99の月3回用の証明は新しい入力に使わず、当時の勤務を復元する。
 old.workSignature=work.schedules['2026-10'].workSignature.replace(',"nightGapSpacing":true','').replace('rules-3.104:','rules-3.99:');
 old.meta={status:'OPTIMAL',signature:old.workSignature,optimizationPolicy:'quality-first-23'};
 const from399=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:JSON.stringify(prior)}});
 assert.deepEqual(from399.get('schedule().assignments'),old.assignments);
 assert(from399.get('workChanged()'));
 assert.equal(from399.get('metadata()'),null);

 // 以前の勤務を復元し、新しい職員設定で作る表には当時の証明を使わない。
 for(const [version,policy] of [['3.100','quality-first-24'],['3.101','quality-first-25'],['3.102','quality-first-25']]){
  old.workSignature=work.schedules['2026-10'].workSignature.replace(',"nightGapSpacing":true','').replace('rules-3.104:',`rules-${version}:`);
  old.meta={status:'OPTIMAL',signature:old.workSignature,optimizationPolicy:policy};
  const reopened=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:JSON.stringify(prior)}});
  assert.deepEqual(reopened.get('schedule().assignments'),old.assignments);
  assert(reopened.get('workChanged()'));
  assert.equal(reopened.get('metadata()'),null);
 }

 // 希望休の達成基準が変わるため旧作業表を無効化。入力・固定・保存表は保持する。
 const legacy=JSON.parse(JSON.stringify(work));legacy.version=1;delete legacy.schedules['2026-10'].workSnapshot;
 legacy.schedules['2026-10'].workSignature=legacy.schedules['2026-10'].workSignature.replace(/,"maxConsecutiveOff":3}(?=\|staff:|$)/,'}').replace(/,"partWeeklyLimit":false}(?=\|staff:|$)/,'}').replace(/,"excludeNightFromConsecutive":true}(?=\|staff:|$)/,'}').replace(',"staffingTargetFirst":true','').replace(',"abDistribution":true','').replace(',"overtimeSpacing":true','').replace(',"nightGapSpacing":true','').replace('rules-3.104:','rules-3.30:');
 legacy.schedules['2026-10'].meta.signature=legacy.schedules['2026-10'].workSignature;
 legacy.schedules['2026-10'].meta.optimizationPolicy='quality-first-4';
 const current=JSON.parse(h.values.get('koukyu_v4_data'));
 const upgraded=harness(null,{current,stored:{koukyu_v4_work:JSON.stringify(legacy)}});
 assert.equal(upgraded.get('hasTable()'),false);
 assert.equal(upgraded.get('metadata()'),null);
 assert.deepEqual(upgraded.get('data.savedTables'),h.get('data.savedTables'));
 assert.deepEqual(upgraded.get('schedule().locked'),h.get('schedule().locked'));
 const changed=harness(null,{current:{...current,staff:staff.map(s=>({...s,monthlyDaysOff:10}))},stored:{koukyu_v4_work:JSON.stringify(legacy)}});
 assert.equal(changed.get('hasTable()'),false);

 // 「新しく作る」の結果も、計算が終わった時点で残る。
 const made=harness(raw,{response:async p=>p.action==='validate'?{status:'VALID',validationErrors:[],boundaryComplete:true}:{status:'FEASIBLE',assignments:fullMonth({s0:{'1':'early'},s1:{'1':'off'}}),boundaryComplete:true,seconds:1}});
 await made.ctx.generate('new');
 assert.deepEqual(JSON.parse(made.values.get('koukyu_v4_work')).schedules['2026-10'].assignments.a,fullMonth({a:{'1':'early'}}).a);
 assert.equal(reopen(made).get('hasTable()'),true);

 // 条件を変えても表は残り、作成時の条件とともに復元する。
 reopened.ctx.toggleRequest('b',3,'off');
 assert.equal(reopened.get('hasTable()'),true);
 assert.equal(reopened.get('workChanged()'),true);
 assert(reopened.nodes.view.text.includes('最新の条件とは異なる条件で作成した表です。'));
 assert.equal(reopen(reopened).get('hasTable()'),true);

 // 作成時の条件を持つ表は、入力変更後の再読込でも表示する。
 const stale=reopen(h,{staff:staff.map(s=>({...s,monthlyDaysOff:10}))});
 assert.equal(stale.get('hasTable()'),true);
 assert.equal(stale.get('workChanged()'),true);
 assert.equal(stale.get('metadata()'),null);

 // 壊れた作業データは無視し、入力データは通常どおり読み込む。
 for(const bad of ['not json','{"version":1,"schedules":{"2026-10":{"workSignature":"x","assignments":{"a":{"1":"???"}}}}}','{"version":9,"schedules":{}}']){
  const b=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data')),stored:{koukyu_v4_work:bad}});
  assert.equal(b.get('state.loadError'),false);assert.equal(b.get('hasTable()'),false);assert.deepEqual(b.get('history()'),{});
 }

 // 容量不足でも動作は止めない（作業中の表が残らないだけ）。
 const quota=harness(raw,{quota:true});quota.eval(table);
 assert.equal(quota.values.has('koukyu_v4_work'),false);assert.equal(quota.get('hasTable()'),true);

 // 固定したマスを開くとチェックが入っていて、そのまま反映しても固定は外れない。
 const lock=harness(raw,{response:async()=>({status:'VALID',validationErrors:[],boundaryComplete:true})});lock.eval(table);
 lock.eval('editShift(data.staff[0],8)');
 assert.equal(lock.nodes['dialog-body'].all('input').find(e=>e.type==='checkbox').checked,true);
 await lock.click('変更を反映');
 assert.deepEqual(lock.get('schedule().locked.a'),{'8':'early'});
 lock.eval('editShift(data.staff[0],1)');
 assert.equal(lock.nodes['dialog-body'].all('input').find(e=>e.type==='checkbox').checked,false);

 // 表の固定マスには印と読み上げ用の「固定」が付き、凡例は出さない。
 lock.eval('state.tab="schedule";render();');
 const labels=lock.nodes.view.all('td').map(td=>td.attributes['aria-label']||'');
 assert.equal(labels.filter(t=>t.includes('（固定）')).length,1);
 assert(labels.some(t=>t.startsWith('職員A')&&t.includes('（固定）')));
 assert(!lock.nodes.view.text.includes('太枠のマスは固定した勤務'));
 console.log('PASS: 作業中の表を開き直しても復元、条件変更後も保持、条件を復元できない旧データと壊れたデータは使わない、容量不足でも継続、固定マスのチェックと印');
})().catch(e=>{console.error(e);process.exitCode=1;});
