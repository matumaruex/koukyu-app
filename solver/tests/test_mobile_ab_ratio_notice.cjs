'use strict';
const assert=require('node:assert/strict');
const {harness}=require('./mobile_harness.cjs');
const staff=['一人目','二人目','Aのみ','パート'].map((name,i)=>({id:'s'+i,name,type:i===3?'part':'full',dayShiftType:i===2?'early':'both'}));
const h=harness(null,{current:{staff,schedules:{'2026-10':{requests:{},assignments:{}}}}});
const row=(a,b)=>Object.fromEntries([...Array(a).fill('early'),...Array(b).fill('late'),'overtime','night'].map((v,i)=>[i+1,v]));
h.ctx.rows={s0:row(10,0),s1:row(2,8),s2:row(12,0),s3:row(0,0)};
h.eval('schedule().assignments=clone(rows);schedule().workSignature=inputData().signature;render()');
const roster=h.nodes.view.all('article').find(e=>e.id==='roster-result');
const warning=roster.all('section').find(e=>e.className==='result-attention');
assert(warning.text.includes('対象2人中0人が目安内'));
assert(warning.text.includes('全体比率：A60％・B40％'));
assert(warning.text.includes('一人目：A10回・B0回（全体比率での目安はA6回）　片側のみ'));
assert(warning.text.includes('二人目：A2回・B8回'));
assert(!warning.text.includes('Aのみ：')&&!warning.text.includes('パート：'));
// 横画面で偏りがある場合も、注意を開いたときだけ詳細を表示する。
h.ctx.openLandscapeTable();
const panel=h.nodes['dialog-body'].all('section').find(e=>e.className==='landscape-notice-panel');
assert(panel.hidden&&panel.text.includes('配分に偏り'));
assert(!h.nodes['dialog-body'].all('div').find(e=>e.className==='month-wrap').text.includes('月間のA・B配分'));
h.nodes.dialog.close();
assert(h.eval('monthTable()').text.includes('配分に偏り'));
h.ctx.saved=h.get("RosterStorage.capture(data,key(),'保存した表','saved')");
h.eval("data.staff[0].name='変更後';testSavedSnapshot(saved)");
assert(h.nodes.view.text.includes('一人目：A10回・B0回'));
h.ctx.rows={s0:row(2,1),s1:row(1,1),s2:row(6,0),s3:row(0,0)};
h.eval('schedule().assignments=fullMonth(rows,days())');
assert.equal(h.eval('abRatioNotice()'),null);
h.eval(`schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'FEASIBLE',signature:inputData().signature,
  search:{reason:'placement_unconfirmed',unconfirmedStages:['placement']},
  workflow:{rounds:[{timeLimitReached:true}]}};render()`);
const current=h.nodes.view.all('article').find(e=>e.id==='roster-result');
assert(current.text.includes('対象2人中2人が目安内'));
assert(current.text.includes('勤務の配置全体')&&current.text.includes('計算時間の上限'));
assert(h.eval('monthTable()').text.includes('対象2人中2人が目安内'));
for(const editable of [true,false]){
 const table=h.eval('monthTable('+editable+',{landscape:true})');
 assert(!table.text.includes('月間のA・B配分'));
 assert(!table.text.includes('表のマスを押すと'));
}
h.ctx.rows={s0:row(1,0),s1:row(0,0)};
h.eval('schedule().assignments=clone(rows)');
assert.equal(h.eval('abRatioNotice()'),null);
h.eval('schedule().assignments={}');
assert.equal(h.eval('abRatioNotice()'),null);

function notice(meta){
  h.ctx.testMeta=meta;
  return h.eval('searchCompletionNotice(testMeta)')?.text||'';
}
const candidate={status:'FEASIBLE',search:{reason:'placement_unconfirmed',unconfirmedStages:['overtime_fairness','placement']}};
const capped=notice({...candidate,workflow:{rounds:[{reason:'conditions_unconfirmed',timeLimitReached:true}]}});
assert(capped.includes('残業回数の配分、勤務の配置全体'));
assert(capped.includes('計算時間の上限'));
assert(!capped.includes('希望・人数・夜勤'));
const historical=notice({status:'DRAFT',search:{reason:'placement_unconfirmed'}});
assert(historical.includes('勤務の配置')&&!historical.includes('時間の上限'));
assert(notice({status:'FEASIBLE',search:{reason:'stalled'}}).includes('一定時間'));
assert.equal(notice({status:'VALID'}),'');
assert.equal(notice({status:'OPTIMAL',search:{reason:'confirmed',unconfirmedStages:[]}}),'');
console.log('PASS: 月間A・Bの実数、対象者、目安の丸め、手直し・保存・横表示、未確認段階と終了理由');
