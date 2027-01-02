'use strict';
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
function start(){
 const staff=Array.from({length:7},(_,i)=>({id:'u'+i,name:'仮'+'ABCDEFG'[i],type:'full',nightShiftType:'all',monthlyDaysOff:9,fixedDaysOff:true,canOvertime:true}));
 const history=Object.fromEntries(staff.map(s=>[s.id,Array(5).fill('off')]));
 const current={schemaVersion:4,staff,savedTables:[],preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[2,2,2],maxReducedSundays:0}},
  schedules:{'2027-01':{requests:{u2:[3,17],u3:[3,17]},shiftRequests:{u0:{4:'night'},u1:{4:'night'}},assignments:{},history}}};
 const h=harness(null,{current,response:async()=>({status:'INFEASIBLE',seconds:.1})});
 h.eval('state.year=2027;state.month=1;render()');return h;
}
(async()=>{
 const h=start(),before=h.get('inputData().signature');
 await h.ctx.generate();
 const text=h.nodes.view.text;
 for(const s of ['1月19日（火）','夜勤は1日1人','仮A（希望夜勤）','仮B（希望夜勤）','仮Aの希望を確認','仮Bの希望を確認'])assert(text.includes(s),s);
 for(const s of ['1月18日','2月1日','中1日の残業','原因を特定できません'])assert(!text.includes(s),s);
 assert.equal(h.calls.length,0);
 await h.click('仮Bの希望を確認','view');
 assert(h.nodes['dialog-body'].text.includes('仮Bさんの希望入力'));
 assert.equal(h.get('inputData().signature'),before);
 const mixed=start();
 mixed.eval("schedule().excludedStaff=['u1'];schedule().locked={u0:{4:'night'}}");
 assert.equal(mixed.get('nightConflicts(inputData())').length,0,'本人の希望と固定を二重に数えない。対象外の人も数えない');
 mixed.eval("schedule().adjustments={u3:{4:'night'}}");
 const conflicts=mixed.get('certainIssues(inputData()).conflicts');
 assert.equal(conflicts.length,1);
 assert.match(conflicts[0].text,/仮A（希望夜勤・固定）、仮D（調整指定）/);
 assert.equal(mixed.get('certainIssues(inputData(),{}).conflicts').length,0,'調整中は今回の指定だけを使う');
 const unknown=start();
 unknown.eval("delete schedule().shiftRequests.u1;data.staff[4].overtimeExact=3");
 await unknown.ctx.generate();
 assert(unknown.calls.length>0,'重複を解消したら計算できる');
 const msg=unknown.nodes.view.text;
 assert(msg.includes('原因を特定できませんでした'),msg);
 for(const s of ['1月18日','2月1日','仮C','仮D','仮E','希望休が2人','夜勤の指定が重なっています'])assert(!msg.includes(s),s);
 console.log('PASS: 夜勤の重複を計算前に案内し、原因不明のときに希望休や職員名を推測しない');
})().catch(e=>{console.error(e);process.exitCode=1;});
