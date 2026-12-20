'use strict';
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={schemaVersion:4,savedTables:[],staff:[
 {id:'a',name:'職員A',type:'full',dayShiftType:'early',nightShiftType:'none',canOvertime:false,monthlyDaysOff:9},
 {id:'b',name:'職員B',type:'full',dayShiftType:'late',nightShiftType:'weekday',canOvertime:true,monthlyDaysOff:9},
 {id:'p',name:'職員P',type:'part',startTime:'09:00',endTime:'17:00',monthlyDaysOff:9}],
 schedules:{'2026-10':{requests:{},assignments:{}}}};
const start=(current=raw)=>{const h=harness(null,{current});h.ctx.setTab('requests');return h;};
const mode=h=>h.nodes['dialog-body'].all('div').find(e=>e.className==='input-buttons');
const day=(h,d)=>h.nodes['dialog-body'].all('button').find(e=>e.attributes['data-request-day']===String(d));
function select(h,k){mode(h).children.find(b=>b.value===k).click();}
const h=start(),staff=h.get('data.staff'),old=h.get('inputData().signature');
h.ctx.editRequests('a');
assert.deepEqual(mode(h).children.map(o=>o.value),['off','paidLeave','early','late','overtime','night','clear']);
assert.deepEqual(mode(h).children.filter(o=>o.text.includes('※')).map(o=>o.value),['late','overtime','night']);
for(const [d,k] of [[1,'late'],[3,'overtime'],[9,'night']]){
 select(h,k);
 assert.equal(mode(h).children.find(b=>b.attributes['aria-pressed']==='true').attributes['data-exception'],'true');
 day(h,d).click();
 assert.equal(day(h,d).attributes['data-request-exception'],'entered');
 assert(day(h,d).text.includes('※'));
}
h.nodes['dialog-body'].all('button').find(b=>b.text==='入力完了').click();
assert.deepEqual(h.get('inputData().p.shiftRequests.s0'),{1:'late',3:'overtime',9:'night'});
assert(h.get('inputData().signature').startsWith('rules-3.150:'));
assert(h.get('usesNightGapSpacing(inputData().signature)'));
assert.equal(h.get('inputData().p.requestOverrides'),true);
assert.deepEqual(h.get('data.staff'),staff);
assert.deepEqual(h.get('inputData().p.staff[0].nightShiftType'),'none');
assert.equal(h.get('inputData().p.staff[0].canOvertime'),false);
const fresh=start(JSON.parse(h.values.get('koukyu_v4_data')));
assert.equal(fresh.get('inputData().signature'),h.get('inputData().signature'));
fresh.ctx.editRequests('a');
for(const [d,k] of [[1,'late'],[3,'overtime'],[9,'night']]){
 select(fresh,k);day(fresh,d).click();
}
fresh.nodes['dialog-body'].all('button').find(b=>b.text==='入力完了').click();
assert.equal(fresh.get('inputData().signature'),old);
fresh.ctx.editRequests('b');
// 10月16日は金曜、19日は月曜。
select(fresh,'night');
assert.equal(day(fresh,1).attributes['data-request-exception'],'preview');
assert.equal(day(fresh,4).attributes['data-request-exception'],undefined);
day(fresh,4).click();
fresh.nodes['dialog-body'].all('button').find(b=>b.text==='入力完了').click();
assert.equal(fresh.eval('inputData().p.requestOverrides'),undefined);
fresh.ctx.editRequests('b');select(fresh,'night');
day(fresh,1).click();
fresh.nodes['dialog-body'].all('button').find(b=>b.text==='入力完了').click();
assert.equal(fresh.get('inputData().p.requestOverrides'),true);
fresh.ctx.editRequests('b');
select(fresh,'early');day(fresh,8).click();
assert.equal(day(fresh,8).attributes['data-request-exception'],'entered');
fresh.ctx.editRequests('p');
assert.deepEqual(mode(fresh).children.map(o=>o.value),['off','paidLeave','part','clear']);
// 保存表と作業表は当時の条件で表示する。
h.eval("schedule().workSignature=inputData().signature;state.archiveView=true");
assert.equal(h.get('inputData().p.requestOverrides'),true);
h.eval("schedule().workSignature='rules-3.119:'");
assert.equal(h.eval('inputData().p.requestOverrides'),undefined);
console.log('PASS: 希望入力の勤務可否・曜日・例外表示、保存・解除、パートと旧表の保護');
