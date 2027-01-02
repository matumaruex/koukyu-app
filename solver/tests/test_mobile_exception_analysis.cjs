'use strict';
// 自動作成・保存からの呼び出しを避け、押された例外だけを作成時の条件で調べる。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={schemaVersion:4,savedTables:[],staff:[
 {id:'local-id',name:'職員甲',type:'part',nightShiftType:'none',startTime:'07:00',endTime:'14:00',monthlyDaysOff:12,maxConsecutive:3,fixedDaysOff:true}],
 schedules:{'2026-10':{requests:{},assignments:{},dailyRequiredStaff:{2:[1,0,0]}}},
 preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[1,1,0],maxReducedSundays:0}}};
function setup(response){
 const h=harness(null,{current:structuredClone(raw),response});
 h.eval("schedule().assignments=fullMonth({'local-id':{}},days(),'part');schedule().workSignature=inputData().signature;schedule().meta={status:'VALID',boundaryComplete:true,signature:inputData().signature,tableSignature:JSON.stringify(schedule().assignments)};render()");
 return h;
}
const panel=h=>h.nodes.view.all('section').find(e=>e.className.includes('result-warning')&&e.text.includes('人数超過の例外'));
const tap=(p,text)=>p.all('button').find(b=>b.text===text).click();
const answer=(opts={})=>({status:'INSPECTED',notes:[],trials:[],options:[],...opts});
(async()=>{
 const h=setup(body=>{
  if(body.stage==='quick')return answer({more:true,notes:['【s0】の公休は固定です。']});
  if(body.stage==='pairs')return answer({trials:[{label:'2条件',outcome:'UNKNOWN'}]});
  if(!body.cursor)return answer({more:true,next:1,trials:[{label:'元のまま',outcome:'INFEASIBLE'}]});
  return answer({more:true,options:[{label:'【s0】の公休を増やす',changes:[{staff:'s0',day:2,before:'part',after:'off'}],effects:['人数超過 1→0']}]});
 });
 const report=panel(h),before=h.get('data'),stored=[...h.values];
 assert(report.text.includes('10月17日（土） 昼10:00　必要0人 ／ 実際1人'));
 assert(!report.text.includes('最少'));assert(!report.text.includes('公休は固定'));
 assert.equal(h.calls.length,0);
 const marked=h.nodes.view.all('td').filter(td=>td.className==='surplus');
 assert(marked.length);assert(marked.every(td=>td.text==='1'&&td.attributes['aria-label'].includes('人数超過')));
 await tap(report,'詳しく調べる');
 assert.deepEqual(h.calls.map(r=>r.stage),['quick','search','search']);
 assert(h.calls.every(r=>r.action==='inspect'&&r.issue.code==='surplus'&&r.issue.day===2&&r.issue.time===600));
 assert(!JSON.stringify(h.calls).includes('職員甲'));assert(!JSON.stringify(h.calls).includes('local-id'));
 assert(report.text.includes('職員甲の公休は固定'));assert(report.text.includes('両立しません'));
 assert(report.text.includes('人数超過 1→0'));assert(report.text.includes('全員の勤務を検査済み'));
 await tap(report,'2つの条件を組み合わせて調べる（最大60秒）');
 assert(report.text.includes('時間内に確認できませんでした'));
 await tap(report,'詳細を閉じる');await tap(report,'詳しく調べる');assert.equal(h.calls.length,4);
 assert.deepEqual(h.get('data'),before);assert.deepEqual([...h.values],stored);
 h.ctx.openLandscapeTable();assert(h.nodes['dialog-body'].text.includes('人数超過の例外：1件'));
 await h.click('閉じる');
 h.eval("data.savedTables.push(RosterStorage.capture(data,key(),'控え','example')); data.staff[0].name='今の名前';schedule().assignments['local-id']['1']='off';testSavedSnapshot(data.savedTables[0])");
 await tap(panel(h),'詳しく調べる');assert(panel(h).text.includes('職員甲の公休'));assert.equal(h.calls.length,4);
 h.eval("schedule().workSignature=inputData().signature;render()");
 await tap(panel(h),'詳しく調べる');assert.equal(h.calls.length,7);
 let resolve;
 const slow=setup(()=>new Promise(done=>{resolve=done;})),box=panel(slow);
 const pending=tap(box,'詳しく調べる');await tap(box,'中止');resolve(answer({notes:['遅い結果'],more:true}));await pending;
 assert(box.text.includes('中止しました'));assert(!box.text.includes('遅い結果'));assert.equal(slow.calls.length,1);
 const fail=setup(()=>{throw Error('通信失敗');});
 await tap(panel(fail),'詳しく調べる');assert(panel(fail).text.includes('通信失敗'));assert(panel(fail).text.includes('詳しく調べる'));
 console.log('PASS: 人数超過の印、押したときだけ調査、段階表示、保存時の条件、再利用、中止、通信失敗');
})().catch(e=>{console.error(e);process.exitCode=1;});
