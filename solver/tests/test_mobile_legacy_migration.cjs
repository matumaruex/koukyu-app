'use strict';
// 前期の末尾7日と手入力を、形式番号のない旧入力からの移行と保存表からの読込で照合する。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const storage=require('../../public/roster-storage.js');
const staff=['a','b'].map(id=>({id,name:'架空'+id,type:'full',nightShiftType:'all',monthlyDaysOff:9}));
const last=['early','late','off','early','night','nightOff','off'],manual=Array(7).fill('off');
const shifts=Object.fromEntries(last.map(x=>[x,x]));
for(const [period,next,n] of [['2025-02','2025-03',28],['2024-02','2024-03',29],['2026-04','2026-05',30],['2026-12','2027-01',31]]){
 const row=Object.fromEntries(last.map((v,i)=>[n-6+i,v]));
 const old={staff,schedules:{
  [next]:{requests:{},assignments:{},history:{b:manual}},
  [period]:{requests:{},assignments:{a:row,b:row},previous:{assignments:{a:{1:'off'}}}}
 }};
 const h=harness(old);
 assert.equal(h.get('state.loadError'),false);
 const data=h.get('data'),tables=data.savedTables;
 assert.deepEqual(data.schedules[next].history,{a:last,b:manual});
 assert.equal(tables.length,2);
 assert.deepEqual(tables[1].schedule.assignments.a,{'1':'off'});
 assert.deepEqual(storage.takeHistory(tables[0],next,staff,{b:manual},shifts),{history:{a:last,b:manual},added:1});
 const input=h.get('RosterStorage.persisted(data)');
 assert.deepEqual(harness(null,{current:input}).get('data.savedTables'),tables);
 const bad=structuredClone(input);
 bad.savedTables[0].creationMode='unknown';
 assert.throws(()=>h.ctx.checkBackup(bad),/作成方式/);
}
// 職員ごとの夜勤の扱いは、同名の全体設定を外しても残す。
const h=harness({staff:[{...staff[0],excludeNightFromConsecutive:true},staff[1]],schedules:{}});
const {p}=h.get('inputData()');
assert.equal(p.staff[0].excludeNightFromConsecutive,true);
for(const key of ['nightGapSpacing','overtimeSpacing','abDistribution','staffingTargetFirst','maxConsecutiveOff',
 'partWeeklyLimit','excludeNightFromConsecutive','overtimeDistribution','nightDistribution','restCountBalance',
 'overtimeCycleLimit','overtimeGapTiers','periodBalance','periodPreferenceTrade'])delete p[key];
function restore(version,suffix,input=p){
 h.ctx.old='rules-'+version+':'+JSON.stringify(input)+suffix;
 h.eval("schedule().assignments={a:{1:'off'},b:{1:'early'}};delete schedule().workSnapshot;schedule().workSignature=old;schedule().meta={status:'OPTIMAL'};ensureWorkSnapshot()");
 assert.equal(h.get('metadata()'),null);
 return h.eval('schedule().workSnapshot?.staff[0].maxConsecutive');
}
for(const suffix of ['','|staff:["a","b"]']){
 assert.equal(restore('3.31',suffix),2);
 assert.equal(restore('3.44',suffix),3);
 assert.equal(restore('3.44',suffix,{...p,requests:{s0:[1]}}),undefined);
}
assert.equal(restore('3.44','|staff:["b","a"]'),undefined);
assert.equal(restore('9.99',''),undefined);
const changed=structuredClone(p);
delete changed.staff[0].excludeNightFromConsecutive;
assert.equal(restore('3.44','',changed),undefined);
console.log('PASS: 前期28〜31日・年越し・手入力の保護、旧署名と職員ID・職員別設定の照合');
