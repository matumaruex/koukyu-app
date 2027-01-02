'use strict';
// 旧オン・オフの保存値に影響されず、希望と対象職員を送ることを確認する。
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {harness,fullMonth}=require('./mobile_harness.cjs');
const source=fs.readFileSync(path.join(__dirname,'../../public/mobile.js'),'utf8');
assert(!source.includes('function nightRestRequestControl'));
assert(!source.includes('function setNightRestRequired'));
assert(!source.includes('この職員の希望休は、できるだけ夜勤後にする'));
const staff=[{id:'a',name:'職員A',type:'full',nightShiftType:'all',monthlyDaysOff:9},
 {id:'b',name:'職員B',type:'full',nightShiftType:'none',monthlyDaysOff:9},
 {id:'c',name:'職員C',type:'part',nightShiftType:'none',monthlyDaysOff:9,startTime:'09:00',endTime:'16:00'},
 {id:'d',name:'職員D',type:'full',nightShiftType:'all',monthlyDaysOff:9}];
const assignments=fullMonth({a:{6:'off'},b:{},c:{}});
const h=harness(null,{current:{schemaVersion:4,staff,savedTables:[],schedules:{},
 preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[4,4,4],maxReducedSundays:3}}}});
h.ctx.savedFixture={assignments,requests:{a:[6],b:[6],c:[6],d:[6]},nightRestRequiredStaff:[],excludedStaff:['d']};
h.eval("state.year=2026;state.month=3;state.reqStaff='a';Object.assign(schedule(),clone(savedFixture))");
const first=h.get('inputData()');
assert(!Object.hasOwn(first.p,'nightRestRequiredStaff'));
assert.equal(first.p.overtimeCycleLimit,true);
assert.equal(first.p.staff.length,3);
assert.deepEqual(Object.values(first.map),['a','b','c']);
assert.deepEqual(first.p.requests.s0,[6]);
h.eval("schedule().nightRestRequiredStaff=['a']");
assert.equal(h.get('inputData().signature'),first.signature);
assert(first.signature.startsWith('rules-3.104:'));
// 表が完全で現行の署名なら検査結果を使える。同じ表でも旧署名なら使わない。
h.eval(`schedule().workSignature=workInputSignature();
 schedule().meta={status:'OPTIMAL',signature:schedule().workSignature,tableSignature:JSON.stringify(schedule().assignments)}`);
assert.equal(h.eval('metadata()?.status'),'OPTIMAL');
h.eval(`schedule().workSignature=schedule().meta.signature=schedule().workSignature.replace('rules-3.104:','rules-3.12:')`);
assert.equal(h.get('metadata()'),null);
assert.deepEqual(h.get('schedule().requests.a'),[6]);
assert.deepEqual(h.get('schedule().assignments'),assignments);
console.log('PASS: チェック項目を削除し、旧設定に関係なく同じ条件を送信。希望・表・対象職員を保持');
