'use strict';
const assert=require('node:assert/strict');
const {harness,fullMonth}=require('./mobile_harness.cjs');
const staff=[{id:'a',name:'職員甲',type:'full',canOvertime:true,nightShiftType:'all'},
 {id:'b',name:'職員乙',type:'full',canOvertime:true,nightShiftType:'none'}];
const h=harness(null,{current:{staff,schedules:{'2026-10':{requests:{},assignments:{}}}}});
const shifts=(days,kind='overtime')=>Object.fromEntries(days.map(d=>[d,kind]));
const panel=()=>h.eval('allocationSummary()');
const summaries=()=>panel().all('summary').map(e=>e.textContent);
const setRows=rows=>{
 h.ctx.schedule().assignments=fullMonth(rows);
 h.eval('schedule().workSignature=inputData().signature');
};

// 同じ職員でも勤務ごとに順序を変える。前期との組も数え、不明・0回は後ろに残す。
{
 const people=['甲','乙','丙','丁','戊'].map(name=>({id:name,name,type:'full',canOvertime:true,nightShiftType:'all'}));
 const t=harness(null,{current:{staff:people,schedules:{'2026-10':{requests:{},assignments:{}}}}});
 const s=t.ctx.schedule();
 s.history={丁:['off','off','off','off','overtime']};
 s.assignments=fullMonth({
  甲:{...shifts([1,6,11]),...shifts([17,20],'night')},
  乙:{...shifts([1,4,9]),...shifts([12,16],'night')},
  丙:{...shifts([10,13,16]),...shifts([14,19],'night')},
  丁:{2:'overtime',25:'night'},戊:{}
 });
 const before=t.get('data');
 const order=()=>t.eval('monthlyPlacementCounts()').children
  .filter(e=>e.tagName==='DETAILS'||(e.tagName==='P'&&e.text.includes('今期0回'))||e.text.includes('今期1回・'))
  .map(e=>e.text[0]).join('');
 assert.equal(order(),'甲乙丙丁戊丁丙乙甲戊');
 assert.deepEqual(t.get('data'),before);
 delete s.history.丁;
 assert.equal(order(),'甲乙丙丁戊丙乙甲丁戊');
}

// 2分割・3分割の回数も、甲の最短も同じ。24日目と27日目の担当だけを交代する。
function swap(last){
 setRows({a:shifts([1,4,11,17,21,last]),b:shifts([2,8,13,18,51-last,31])});
 assert.equal(panel().text.split('前半・後半 3・3回 ／ 序盤・中盤・終盤 2・2・2回').length-1,2);
}
swap(24);
assert(summaries().includes('職員甲：最短3日（2組）・今期のみ'));
assert(summaries().includes('職員乙：最短4日（1組）・今期のみ'));
assert(panel().text.includes('10/16 → 10/19'));
assert(panel().text.includes('11/5 → 11/8'));
swap(27);
assert(summaries().includes('職員甲：最短3日（1組）・今期のみ'));
assert(summaries().includes('職員乙：最短5日（2組）・今期のみ'));
assert(!panel().text.includes('11/5 → 11/8'));

// 前期内の組は集計せず、勤務ごとに前期の最後の開始日だけを拾う。明けは夜勤に含めない。
h.eval("schedule().history={a:['overtime','night','nightOff','off','overtime'],b:Array(7).fill('off')}");
setRows({a:{2:'night',3:'nightOff',6:'overtime',12:'overtime'},b:{1:'overtime'}});
const before=h.get('schedule()');
assert(summaries().includes('職員甲：最短5日（1組）・前期含む'));
assert(summaries().includes('職員甲：最短6日（2組）・前期含む'));
assert(panel().text.includes('前期10/12 → 10/17'));
assert(panel().text.includes('前期10/15 → 10/21'));
assert(!panel().text.includes('10/11 → 10/15'));
assert(panel().text.includes('職員乙：今期1回・前期との間隔は不明'));
assert.deepEqual(h.get('schedule()'),before);

// 7日分の先頭、保存当時と手直し後の違い、回数ゼロ、旧表の表示条件。
h.eval("schedule().history.a=['night','nightOff','off','off','off','off','off']");
setRows({a:{1:'night',2:'nightOff'},b:{}});
const saved=h.get("({staff:data.staff,preferences:data.preferences,period:key(),schedule:schedule()})");
h.ctx.saved=saved;
h.eval("delete schedule().history.a");
assert(!panel().text.includes('前期含む'));
assert(panel().text.includes('職員乙：今期0回'));
const archive=h.eval('withSavedTable(saved,()=>allocationSummary())').text;
assert(archive.includes('職員甲：最短7日（1組）・前期含む'));
assert(archive.includes('前期10/9 → 10/16'));
assert(!panel().text.includes('前期10/9'));

// 期間末の翌年・うるう日も日付差で数え、期間外のキーは参照しない。
for(const [year,month,n,expected] of [
 [2026,12,31,'12/31 → 1/15'],[2028,2,29,'2/29 → 3/15'],
 [2027,2,28,'2/28 → 3/15'],[2026,4,30,'4/30 → 5/15']
]){
 h.eval(`state.year=${year};state.month=${month}`);
 h.ctx.schedule().assignments=fullMonth({a:shifts([n-15,n]),b:{}},n);
 h.ctx.schedule().assignments.a[n+1]='overtime';
 h.eval('schedule().workSignature=inputData().signature');
 assert(summaries().includes('職員甲：最短15日（1組）・今期のみ'));
 assert(panel().text.includes(expected));
}
h.eval("schedule().workSignature='rules-3.103:{}'");
assert(!panel().text.includes('月内配分と間隔'));
console.log('PASS: 夜勤・残業の開始間隔、同じ最短の組数、前期境界と保存表');
