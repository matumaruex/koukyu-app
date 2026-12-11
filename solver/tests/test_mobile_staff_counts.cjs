'use strict';
// 人数欄は実人数のみ。時間帯・対象者・不足判定・保存時の条件は維持する。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const staff=['a','b','c','d','e','p','excluded'].map(id=>({id,name:'表示確認'+id,type:id==='p'?'part':'full',nightShiftType:'all',canOvertime:true,monthlyDaysOff:9,...(id==='p'?{startTime:'09:30',endTime:'17:45'}:{})}));
const raw={schemaVersion:4,savedTables:[],staff,schedules:{'2026-10':{requests:{},assignments:{},excludedStaff:['excluded']}},preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[4,5,3],maxReducedSundays:1}}};
const h=harness(null,{current:raw});
h.eval("schedule().assignments={a:{1:'early',2:'night',3:'early'},b:{1:'late',2:'night',3:'late'},c:{1:'overtime',3:'overtime'},d:{1:'night',3:'night'},e:{1:'nightOff',3:'nightOff'},p:{1:'part',3:'part'},excluded:{1:'overtime',2:'night',3:'overtime'}};schedule().workSignature=inputData().signature;render()");
const before=h.get('data'),signature=h.get('inputData().signature'),stored=[...h.values];
const tables=h.eval("[monthTable(true),monthTable(false),monthTable(false,{landscape:true}),withSavedTable(RosterStorage.capture(data,key(),'人数表示確認','counts'),()=>monthTable(false))]");
const expected=[['3','0','3','0'],['4','0','4','0'],['3','2','3','0'],['1','2','1','0']];
for(const table of tables){
 const rows=table.all('tr').filter(r=>(r.className||'').split(' ').includes('count-row'));
 assert.equal(rows.length,4);
 assert.deepEqual(rows.map(r=>r.children.slice(1,5).map(c=>c.text)),expected);
 for(const row of rows){
  const cells=row.children.slice(1,-1);assert.equal(cells.length,31);
  for(const cell of cells){assert.match(cell.text,/^\d+$/);assert(!cell.attributes['aria-label'].includes('必要'));}
  assert.equal(row.children.at(-1).text,'');assert.equal(row.children.at(-1).colSpan,5);
 }
 assert.equal(rows[0].children[1].className,'short');
 assert.equal(rows[1].children[1].className,'short');
 assert.equal(rows[2].children[1].className||'','');
 assert.equal(rows[0].children[3].className,'relaxed');
 assert.equal(rows[1].children[3].className,'relaxed');
 assert.equal(rows[3].children[1].className||'','');
 assert.equal(rows[3].children[2].className,'short');
 assert.equal(rows[3].children[4].className,'short');
 assert(rows[0].children[1].attributes['aria-label'].includes('3人（人数不足）'));
 assert(rows[3].children[4].attributes['aria-label'].includes('0人、未配置'));
}
assert.deepEqual(h.get('data'),before);assert.equal(h.get('inputData().signature'),signature);assert.deepEqual([...h.values],stored);assert.equal(h.calls.length,0);
console.log('PASS: 通常・横表示・印刷・保存表の実人数のみ表示、時間帯別の集計と不足・日曜緩和判定の保持');

const sun=harness(null,{current:raw});
sun.ctx.editStaffing();
const form=sun.nodes['dialog-body'].all('form')[0],checks=form.all('fieldset')[0].all('input');
assert.deepEqual(checks.map(c=>c.checked),[true,true,false]);
checks[0].checked=false;checks[1].checked=false;checks[2].checked=true;
form.onsubmit({preventDefault(){}});
assert.deepEqual(sun.get('inputData().p.sundayReductionSlots'),[2]);
assert.deepEqual(sun.get('minimumNeedsAt(3)'),[4,5,2]);
assert.deepEqual(sun.get('minimumNeedsAt(2)'),[4,5,3]);
assert(sun.get('inputData().signature').startsWith('rules-3.119:'));
