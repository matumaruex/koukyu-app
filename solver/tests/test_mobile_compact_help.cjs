'use strict';
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const h=harness(null,{current:{schemaVersion:4,savedTables:[],
 staff:[{id:'a',name:'職員A',type:'full',nightShiftType:'all',monthlyDaysOff:9}],
 schedules:{'2026-10':{assignments:{},requests:{}}}}});
h.eval("schedule().assignments=fullMonth({a:{1:'early'}},days());schedule().workSignature=inputData().signature;schedule().meta={status:'DRAFT',signature:inputData().signature,tableSignature:JSON.stringify(schedule().assignments),unmetConditions:[{code:'coverage',day:1,time:420,actual:1,required:2}]};render()");
h.ctx.openLandscapeTable();
const body=h.nodes['dialog-body'];
const period=body.all('span').find(e=>e.className==='landscape-period');
assert(period.text.includes('10月16日')&&!period.text.includes('不足'));
const shortage=body.all('button').find(b=>b.text==='不足');
assert(shortage);
shortage.click();
assert.equal(shortage.attributes['aria-expanded'],'true');
h.nodes.dialog.close();
for(const [action,title,phrases] of [
 ['editShift(data.staff[0],1)','固定・夜勤と次期への引き継ぎ',['固定は選んだ日','前期の表から取り込む']],
 ['openAdjustment()','調整の仕組みと例外の扱い',['候補を見てから採用','例外は引き継ぎません']],
 ['settings()','追加公休の配分ルールと計算例',['公休日数を固定','どちらも追加2日']]
]){
 h.eval(action);
 const help=body.all('details').find(e=>e.all('summary').some(s=>s.text===title));
 assert(help&&!help.open,title);
 for(const phrase of phrases)assert(help.text.includes(phrase),phrase);
 h.nodes.dialog.close();
}
h.eval("data.savedTables.push(RosterStorage.capture(data,key(),'控え','id'));setTab('saved')");
assert(!h.nodes.view.text.includes('「開く」で保存時'));
assert(h.nodes.view.all('button').some(b=>b.text==='開く'));
console.log('PASS: 横画面の不足・手直し・調整・配分・保存一覧');
