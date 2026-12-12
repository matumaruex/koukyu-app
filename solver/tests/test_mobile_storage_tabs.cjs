'use strict';
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={staff:['a','b'].map(id=>({id,name:'架空'+id,type:'full'})),schedules:{}};
const INPUT='koukyu_v4_data',WORK='koukyu_v4_work';
function pair(){
 const a=harness(raw);
 a.eval("schedule().assignments={a:{1:'early'},b:{1:'off'}};schedule().workSignature=workInputSignature();render()");
 const b=harness(null,{stored:Object.fromEntries(a.values)});
 b.ctx.localStorage=a.ctx.localStorage;
 return [a,b];
}
const read=(h,key)=>JSON.parse(h.values.get(key));
(async()=>{
 // storage イベントがまだ届かない場合でも、古い希望入力で控えを消さない。
 const [a,b]=pair();
 a.eval('saveTableDialog()');await a.click('保存する');
 assert.equal(read(a,INPUT).savedTables.length,1);
 const after=[...a.values];
 b.eval("toggleRequest('b',4,'off')");
 assert.equal(read(a,INPUT).savedTables.length,1,'別タブが追加した保存表を保持');
 assert.deepEqual([...a.values],after);
 assert(b.get('state.storageError').includes('再読み込み'));
 assert(!b.get("requestAt('b',4)==='off'"));
 assert.equal(b.eval('persistOpenedTable()'),false);
 assert.deepEqual([...a.values],after);
 // 新しい画面からの追加入力は可能。別タブで削除された控えも復活させない。
 const c=harness(null,{stored:Object.fromEntries(a.values)});
 assert(c.eval("toggleRequest('b',4,'off')"));
 assert.equal(read(c,INPUT).savedTables.length,1);
 a.ctx.localStorage=c.ctx.localStorage;
 c.eval('data.savedTables=[];save(true)');
 assert.equal(a.eval('save(true)'),false);
 assert.equal(read(c,INPUT).savedTables.length,0);
 // 作業表だけが変わったときも、描画・表の切り替え・入力のすべてで保護する。
 const [x,y]=pair();
 x.eval("schedule().assignments.a[1]='late';render()");
 const changed=[...x.values];
 y.eval("schedule().assignments.a[1]='off';render()");
 assert.equal(read(x,WORK).schedules['2026-10'].assignments.a[1],'late');
 assert.equal(y.eval('persistOpenedTable()'),false);
 assert.equal(y.eval('save(true)'),false);
 assert.deepEqual([...x.values],changed);
 for(const key of [INPUT,WORK]){
  const [h,old]=pair();h.values.delete(key);
  assert.equal(old.eval('save(true)'),false);
  old.eval('render()');assert(!h.values.has(key));
 }
 // 編集権の取得前は初回保存もしない。後発タブでは計算の途中復帰も始めない。
 let grant;
 const locks={request:async(name,opts,callback)=>{
  assert.equal(name,'koukyu-v4-editor');assert(opts.ifAvailable);grant=callback;
 }};
 const first=harness(raw,{locks});
 assert(!first.values.has(INPUT)&&!first.values.has(WORK));
 const held=grant({});
 assert(first.values.has(INPUT)&&first.values.has(WORK));
 const stored=Object.fromEntries(first.values);
 const second=harness(null,{stored,locks});
 await grant(null);
 assert(second.get('storageBlocked'));assert(!second.eval('save(true)'));
 assert.deepEqual(Object.fromEntries(second.values),stored);
 assert.equal(second.calls.length,0);
 first.ctx.window.onpagehide();await held;
 assert(!first.eval('save(true)'));
 first.ctx.window.onpageshow({persisted:true});assert(first.get('storageBlocked'));
 // ロックを待つ間の更新、または画面から離れた後のコールバックで保存しない。
 const late=harness(null,{stored,locks});
 late.values.set(WORK,'{}');await grant({});
 assert(late.get('storageBlocked'));assert.equal(late.values.get(WORK),'{}');
 const left=harness(raw,{locks});
 left.ctx.window.onpagehide();await grant({});
 assert(!left.values.has(INPUT)&&!left.values.has(WORK));
 console.log('PASS: 別タブの控え・入力・作業表の上書き防止');
})().catch(e=>{console.error(e);process.exitCode=1;});
