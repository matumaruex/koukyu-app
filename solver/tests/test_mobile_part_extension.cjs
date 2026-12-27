'use strict';
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const part=(id,startTime,endTime)=>({id,name:id,type:'part',startTime,endTime,monthlyDaysOff:9,nightShiftType:'none'});
const staff=[part('a','07:00','14:00'),part('b','14:00','15:00'),part('c','15:00','18:00'),part('d','14:00','18:00'),
 {id:'e',name:'e',type:'full',nightShiftType:'none',monthlyDaysOff:9,canOvertime:true}];
const raw={schemaVersion:4,savedTables:[],staff,schedules:{'2026-10':{requests:{},assignments:{},excludedStaff:['d']}}};
const h=harness(null,{current:raw});
h.eval("setTab('staff');editStaff(data.staff[0])");
const form=h.nodes['dialog-body'].all('form')[0],toggle=form.all('label').find(l=>l.text.includes('昼の必要人数')).all('input')[0];
const until=form.all('input').filter(i=>i.type==='time')[2];
assert(!toggle.checked&&until.disabled);
toggle.checked=true;toggle.onchange();assert(!until.disabled);
const submit=()=>form.onsubmit({preventDefault(){}});
until.value='14:00';submit();assert(h.nodes.dialog.open);
assert.equal(h.eval('data.staff[0].extensionEndTime'),undefined);
until.value='16:00';submit();assert(!h.nodes.dialog.open);
const re=harness(null,{current:JSON.parse(h.values.get('koukyu_v4_data'))});
assert.equal(re.get('data.staff[0].extensionEndTime'),'16:00');
re.eval("schedule().assignments=fullMonth({a:{1:'part',2:'part',3:'part'},b:{2:'part',3:'part'},c:{3:'part'},d:{1:'part'},e:{1:'overtime',2:'early',3:'late'}},days())");
re.eval('data.preferences.staffing={requiredStaff:[0,2,0],maxReducedSundays:0}');
const input=re.get('inputData()');
const table=(expr='monthTable(true)')=>re.eval(expr).all('tr').filter(r=>r.className==='roster-staff-row');
function check(rows,marks,count){
 const row=rows.find(r=>r.children[0].text==='a');
 assert.deepEqual(row.children.slice(1,5).map(c=>c.text),marks);
 const total=r=>r.children.find(c=>c.className==='total count-overtime');
 assert.equal(total(row).text,String(count));
 assert.equal(total(rows.find(r=>r.children[0].text==='e')).text,'1');
}
const expected=['P残','P残','P','公'];
for(const expr of ['monthTable(true)','monthTable(false,{landscape:true})','monthTable()'])check(table(expr),expected,2);
re.eval("data.savedTables.push(RosterStorage.capture(data,key(),'控え','saved'));schedule().assignments.c[2]='part'");
check(table(),['P残','P','P','公'],1);
re.eval("data.staff[2].startTime='15:01'");
check(table(),['P残','P残','P残','公'],3);
re.eval("data.staff[2].startTime='15:00';delete data.staff[0].extensionEndTime");
check(table(),['P','P','P','公'],0);
assert.deepEqual(re.get('inputData()'),input);
check(table('withSavedTable(data.savedTables[0],()=>monthTable())'),expected,2);
console.log('PASS: パート延長の設定・引き継ぎ・分担・対象外・手直し・集計・保存時点・計算入力の不変性');

// 10月16日起算の3日目と10日目は日曜日。同じ日の人数欄と同じ緩和枠だけを使う。
const workers=[{...staff[0],extensionEndTime:'16:00'},...['u','v','w','x'].map(id=>({...staff[4],id,name:id})),staff[3]];
const sun=harness(null,{current:{...raw,staff:workers,preferences:{staffing:{requiredStaff:[4,4,4],maxReducedSundays:1}}}});
sun.eval("schedule().excludedStaff=[];schedule().assignments=fullMonth({a:{1:'part',2:'part',3:'part',10:'part'},u:{1:'early',2:'early',3:'early',10:'early'},v:{1:'late',2:'late',3:'late',10:'late'},w:{1:'overtime',2:'overtime'},x:{1:'early'},d:{3:'part',10:'part'}},days())");
function marks(){
 const r=sun.eval('monthTable(true)').all('tr').find(r=>r.children[0].text==='a');
 return [1,2,3,10].map(d=>r.children[d].text);
}
assert.deepEqual(sun.get('effectiveNeedsAt(3)'),[3,3,4]);
assert.deepEqual(marks(),['P','P残','P','P残']);
for(const slots of [[0],[2],[0,2]]){
 sun.eval('data.preferences.staffing.sundayReductionSlots='+JSON.stringify(slots));
 assert.deepEqual(marks(),['P','P残','P残','P残']);
}
sun.eval('data.preferences.staffing.sundayReductionSlots=[1];schedule().dailyRequiredStaff={2:[4,3,4],3:[4,4,4]}');
assert.deepEqual(marks(),['P','P','P残','P']);
sun.eval('data.preferences.staffing.maxReducedSundays=0');
assert.deepEqual(marks(),['P','P','P残','P残']);
console.log('PASS: 昼の実人数、日曜の時間帯指定と上限、日別人数の優先');
