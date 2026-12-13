'use strict';
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const period='2026-02',staff=[{id:'a',name:'職員A',type:'full',monthlyDaysOff:9,nightShiftType:'all'}];
const schedule={requests:{},assignments:{a:{4:'early'}},locked:{a:{'04':'early'}}};
const record={id:'t',name:'保存表',createdAt:'2026-02-01T00:00:00Z',period,staff,schedule};
const raw={schemaVersion:4,staff,schedules:{[period]:schedule},savedTables:[record]};
const duplicate={'04':'late','4':'early'};
const h=harness(null);
function parse(input){h.ctx.fixture=input;return h.get('checkBackup(fixture)');}
const parsed=parse(raw);
assert.deepEqual(parsed.schedules[period].locked.a,{4:'early'});
assert.deepEqual(parsed.savedTables[0].schedule.locked.a,{4:'early'});
assert.deepEqual(schedule.locked.a,{'04':'early'});
const previous={...schedule,locked:{a:{'004':'early'}}};
const legacy={staff,schedules:{[period]:{...schedule,previous}}};
assert.deepEqual(parse(legacy).savedTables[1].schedule.locked.a,{4:'early'});
const message=/2026-02 職員Aの4日目の固定勤務が重複/;
for(const row of [duplicate,{'004':'early','04':'early'}]){
 const input=structuredClone(raw);
 input.schedules[period].locked.a=row;
 assert.throws(()=>parse(input),message);
 const failed=harness(null,{current:input});
 assert(failed.get('state.loadError'));assert.match(failed.get('state.error'),message);
 assert.equal(failed.values.get('koukyu_v4_data'),JSON.stringify(input));
}
for(const day of ['0','29','4.0','+4',' 4','4e0']){
 assert.throws(()=>parse({staff,schedules:{[period]:{...schedule,locked:{a:{[day]:'early'}}}}}),/固定勤務の日付/);
}
const badRecord={...record,schedule:{...schedule,locked:{a:duplicate}}};
assert.throws(()=>parse({...raw,savedTables:[badRecord]}),message);
assert.throws(()=>parse({staff,schedules:{[period]:{...schedule,previous:badRecord.schedule}}}),message);
const work=JSON.stringify({version:2,schedules:{[period]:{workSignature:'old',assignments:schedule.assignments,workSnapshot:badRecord}}});
const current={...raw,schedules:{[period]:{requests:{},assignments:{}}},savedTables:[]};
const reload=harness(null,{current,stored:{koukyu_v4_work:work}});
assert(reload.get('state.loadError'));assert.match(reload.get('state.error'),message);
assert.equal(reload.values.get('koukyu_v4_work'),work);
assert.equal(reload.values.get('koukyu_v4_data'),JSON.stringify(current));
console.log('PASS: 固定勤務の重複と旧形式の読み込み・保存表・作業表の保護');
