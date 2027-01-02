'use strict';
// 表の操作・注意・凡例を配置し直しても、表示中の表と保存時の条件を保持する。
const assert=require('node:assert/strict'),{harness}=require('./mobile_harness.cjs');
const raw={schemaVersion:4,savedTables:[],staff:[
 {id:'a',name:'作成時の職員A',type:'full',monthlyDaysOff:9,nightShiftType:'all',canOvertime:true,minConsecutiveRest:1},
 {id:'b',name:'作成時の職員B',type:'full',monthlyDaysOff:9,nightShiftType:'all'}],
 schedules:{'2026-10':{requests:{a:[7]},assignments:{},locked:{a:{1:'early'}},history:{a:Array(5).fill('off'),b:Array(5).fill('off')}}},
 preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[0,0,0],maxReducedSundays:0}}};
function start(){const h=harness(null,{current:raw});h.eval("schedule().assignments=fullMonth({a:{'1':'early','2':'overtime','3':'early','4':'early','7':'off','8':'off'},b:{'1':'night','2':'nightOff','3':'off'}},days());schedule().workSignature=inputData().signature;schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'DRAFT',signature:inputData().signature,optimizationPolicy:OPTIMIZATION_POLICY,boundaryComplete:true,ruleExceptions:[{code:'consecutive',staff:'s0',day:4,actual:4,limit:3,plusOne:false}],unmetConditions:[{code:'coverage',day:1,time:420,actual:1,required:2}],nightRestPreferences:{rule:'night-request-gap-1',unmet:[{staff:'s0',day:7}],minimumUnmetProven:false}};render()");return h;}
const cls=(e,c)=>(e.className||'').split(' ').includes(c);
const wrap=h=>h.nodes.view.all('div').find(e=>cls(e,'month-wrap'));
const part=(w,c)=>w.children.find(e=>e&&cls(e,c));
const visible=e=>e.className==='print-only'?'':e.textContent+e.children.map(c=>typeof c==='object'&&c.children?visible(c):String(c)).join('');
(async()=>{
 const h=start(),w=wrap(h),heading=part(w,'month-heading'),operations=part(w,'month-operations'),scroll=part(w,'scroll');
 assert(heading&&operations&&scroll);assert(w.children.indexOf(heading)<w.children.indexOf(operations));assert(w.children.indexOf(operations)<w.children.indexOf(scroll));
 const restFold=part(w,'report-fold');assert(restFold&&restFold.tagName==='DETAILS'&&!restFold.open);assert.equal(restFold.all('summary')[0].text,'連休の確認');assert(restFold.text.includes('作成時の職員A'));assert(w.children.indexOf(restFold)<w.children.indexOf(heading));
 assert.equal(heading.all('button').filter(b=>b.text==='横画面で見る').length,1);
 assert.equal(h.nodes.view.all('button').filter(b=>b.text==='横画面で見る').length,1);
 assert(operations.text.includes('表のマスを押すと、その日の勤務を変更できます。'));assert(!operations.text.includes('太枠'));
 for(const text of ['記号・ルールの説明','赤い文字は、希望','太い点線枠と角の印','A 早出7:00','人数欄は実際/必要','希望休の初日は'])assert(!w.text.includes(text),text);assert(!part(w,'month-guide'));
 const text=visible(h.nodes.view);assert.equal(text.split('夜勤後にできなかった希望休').length-1,1);assert.equal(text.split('希望休の初日は').length-1,0);
 assert(!text.includes('赤い人数欄は人数不足・夜勤未配置です。'));
 const roster=h.nodes.view.all('article').find(e=>e.id==='roster-result'),attention=roster.children.find(e=>cls(e,'result-attention'));
 assert(roster.children.indexOf(attention)<roster.children.indexOf(w));assert(attention.text.includes('4連勤目'));
 const actions=part(w,'month-table-actions');assert(actions);assert.equal(w.children.indexOf(actions),w.children.indexOf(scroll)+1);assert.equal(w.children.at(-1),actions);assert.deepEqual(actions.all('button').map(b=>b.text),['この表を保存','印刷する（A4横）']);assert.equal(h.nodes.view.all('button').filter(b=>b.text==='この表を保存').length,1);for(const removed of ['現在の入力条件から','正本','この表は自動保存され、'])assert(!text.includes(removed));
 // 折りたたみの開閉は見た目だけを変え、注意・表・保存を変更しない。
 const foldData=h.get('data'),foldStorage=[...h.values],foldSignature=h.get('inputData().signature'),foldRows=scroll.all('tr').map(r=>r.children.map(c=>c.text));for(const fold of roster.all('details').filter(d=>cls(d,'report-fold'))){assert(!fold.open);fold.open=true;fold.open=false;}assert.deepEqual(h.get('data'),foldData);assert.deepEqual([...h.values],foldStorage);assert.equal(h.get('inputData().signature'),foldSignature);assert.deepEqual(scroll.all('tr').map(r=>r.children.map(c=>c.text)),foldRows);assert(attention.text.includes('4連勤目'));
 // 表直下の保存・印刷は従来どおり動く。
 actions.all('button')[0].click();await h.click('保存する');assert.equal(h.get('data.savedTables.length'),1);let printCalls=0;h.ctx.window.print=()=>{printCalls++;};actions.all('button')[1].click();assert.equal(printCalls,1);

 // 印刷は注意を表の上へ、横表示は見出し横のボタンから開く。
 const printable=h.nodes.view.all('div').find(e=>e.className==='print-only'),printed=printable.all('div').find(e=>cls(e,'month-wrap'));
 assert.equal(printed.all('button').length,0);assert(!part(printed,'month-operations'));
 assert(printed.children.indexOf(part(printed,'month-notices'))<printed.children.indexOf(part(printed,'scroll')));
 assert(!part(printed,'month-guide'));assert(!printed.text.includes('記号・ルールの説明'));assert(!printed.all('details').some(d=>cls(d,'report-fold')));assert(printed.all('div').some(d=>cls(d,'consecutive-rest-summary')));
 const before=h.get('data'),signature=h.get('inputData().signature');heading.all('button')[0].click();assert(h.nodes.dialog.open);
 const viewer=h.nodes['dialog-body'];assert(!viewer.all('button').some(b=>b.text==='横画面で見る'));assert(!viewer.text.includes('表のマスを押すと'));
 assert(viewer.all('td').some(td=>td.attributes.role==='button'&&td.onclick));
 const viewed=viewer.all('div').find(e=>cls(e,'month-wrap'));assert(!part(viewed,'month-notices'));assert(part(viewed,'scroll'));const notice=viewer.all('section').find(e=>cls(e,'landscape-notice-panel'));assert(notice&&notice.hidden);assert(notice.text.includes('夜勤後にできなかった希望休'));assert(viewer.children[0].all('button').some(b=>b.text==='不足' && notice.text.includes('注意4件') && notice.text.includes('人数超過の例外')));
 await h.click('閉じる');assert.deepEqual(h.get('data'),before);assert.equal(h.get('inputData().signature'),signature);assert.equal(h.calls.length,0);

 // 保存した表は、表のそばのボタンから保存時の職員・期間で開く。
 const saved=start();saved.eval("data.savedTables.push(RosterStorage.capture(data,key(),'保存した表','saved'));data.staff[0].name='現在の別名';state.month=11;testSavedSnapshot(data.savedTables.find(r=>r.id==='saved'))");
 const sw=wrap(saved);assert(!part(sw,'month-operations'));assert(part(sw,'month-heading').all('button').some(b=>b.text==='横画面で見る'));
 assert.equal(visible(saved.nodes.view).split('夜勤後にできなかった希望休').length-1,1);
 const snapshot=saved.get('data');part(sw,'month-heading').all('button')[0].click();assert(saved.nodes['dialog-body'].text.includes('作成時の職員A'));assert(!saved.nodes['dialog-body'].text.includes('現在の別名'));await saved.click('閉じる');assert.deepEqual(saved.get('data'),snapshot);
 const stale=start();stale.eval("data.staff[0].monthlyDaysOff=10;save(true);render()");assert(stale.get('workChanged()'));assert(!part(wrap(stale),'month-operations'));assert(part(wrap(stale),'month-heading').all('button').some(b=>b.text==='横画面で見る'));
 // 赤文字にする対象は希望休・希望勤務だけ。自動の明け・公休や、希望のない固定は通常表示。
 const color=start();color.eval("schedule().shiftRequests={a:{'2':'overtime'},b:{'1':'night'}};schedule().locked.a['2']='overtime';schedule().workSignature=inputData().signature;schedule().meta.signature=inputData().signature;");
 const colorData=color.get('data'),colorSignature=color.get('inputData().signature'),colorStorage=[...color.values];
 color.eval("const originalCreate=document.createElement;document.createElement=tag=>{const node=originalCreate(tag);node.classList.add=(...names)=>{node.className=[...new Set([...(node.className||'').split(' ').filter(Boolean),...names])].join(' ');};return node;};const painted=[monthTable(true),monthTable(false),monthTable(false,{landscape:true}),withSavedTable(RosterStorage.capture(data,key(),'配色確認','colors'),()=>monthTable(false))];document.createElement=originalCreate;");
 const painted=color.eval('painted');for(const table of painted){
  const rows=table.all('table')[0].all('tr').filter(r=>r.className==='roster-staff-row'),wishes=[];
  rows.forEach((r,i)=>r.children.slice(1,-5).forEach((cell,d)=>{if(cls(cell,'wished'))wishes.push(`${i}:${d+1}`);}));
  assert.deepEqual(wishes,['0:2','0:7','1:1']);assert(!cls(rows[0].children[1],'wished'));assert(!cls(rows[1].children[2],'wished'));assert(!cls(rows[1].children[3],'wished'));
 }
 const editable=painted[0].all('table')[0].all('tr').find(r=>r.className==='roster-staff-row');assert(cls(editable.children[2],'locked')&&cls(editable.children[2],'wished'));assert(cls(editable.children[4],'exception'));assert(!cls(editable.children[4],'wished'));
 assert.deepEqual(color.get('data'),colorData);assert.equal(color.get('inputData().signature'),colorSignature);assert.deepEqual([...color.values],colorStorage);assert.equal(color.calls.length,0);
 // 日数と背景は共通で、色分けの要素には「固定／以上」だけを入れる。
 const settings=start();settings.eval("data.staff[0].fixedDaysOff=true;data.staff[1].fixedDaysOff=false;setTab('staff')");const badges=settings.nodes.view.all('span').filter(e=>cls(e,'staff-days-off'));assert.equal(badges.length,2);assert.deepEqual(badges.map(b=>b.text),['公休9日固定','公休9日以上']);assert(badges.every(b=>b.className==='staff-days-off'));assert.deepEqual(badges.map(b=>b.children[0].text),['公休9日','公休9日']);assert.deepEqual(badges.map(b=>b.children[1].text),['固定','以上']);assert(cls(badges[0].children[1],'staff-days-off-fixed'));assert(cls(badges[1].children[1],'staff-days-off-minimum'));
 console.log('PASS: 横表示ボタンと操作を表の直前へ・記号とルールの説明を削除・注意を上に保持・重複整理・印刷/保存表/旧表の保持');
})().catch(e=>{console.error(e);process.exitCode=1;});
