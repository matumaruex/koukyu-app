'use strict';
// 3.48 エジプト（王墓）の見た目：周囲の装飾を維持し、表は白地・黒文字、土日の列を淡い色で見分ける。
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{harness}=require('./mobile_harness.cjs');
const root=path.join(__dirname,'../../public');
const raw={schemaVersion:4,savedTables:[],staff:[{id:'a',name:'職員A',type:'full',monthlyDaysOff:9,nightShiftType:'all',canOvertime:true},{id:'b',name:'職員B',type:'full',monthlyDaysOff:9,nightShiftType:'all',canOvertime:true}],
 schedules:{'2026-10':{requests:{},assignments:{},history:{a:Array(5).fill("off"),b:Array(5).fill("off")}}},preferences:{maxExtraOffSpread:1,staffing:{requiredStaff:[0,0,0],maxReducedSundays:0}}};
const every=node=>[node,...node.children.filter(v=>v&&typeof v==='object').flatMap(every)],find=(node,test)=>every(node).filter(test);
(()=>{
 // まとめの数字：集計値と表示行を確認する。
 const h=harness(raw);h.eval("schedule().assignments={a:{'1':'night','2':'nightOff','3':'off','4':'overtime'},b:{'1':'off','2':'night','3':'nightOff'}};schedule().workSignature=inputData().signature;schedule().meta={status:'VALID',signature:inputData().signature};render()");
 const summary=h.eval('allocationSummary()');
 assert(summary.text.includes('夜勤：1〜1回 ／ 差0回'));assert(summary.text.includes('この表の残業：合計1回 ／ 人数超過：'));
 const stats=find(summary,e=>e.className==='stat-line');
 assert.equal(stats.length,2);assert.equal(stats[0].children[1].textContent,'1〜1回');
 // 守れている項目に印のクラス。
 assert(find(h.nodes.view,e=>(e.className||'').split(' ').includes('ok-line')).some(p=>p.textContent==='残の1サイクル1回：守れています'));
 // 希望ありの表と印刷はtest_mobile_table_layout.cjsで確認する。
 assert(!h.nodes.view.text.includes('赤い文字は、希望を入れた日です。'));

 // 画面と版：読み込みの番号をそろえ、下の4つの画面と設定・期間の部品を残す。
 const html=fs.readFileSync(path.join(root,'index.html'),'utf8'),versions=[...html.matchAll(/\?v=(\d+)/g)].map(m=>m[1]);
 assert(versions.length>=10);assert.equal(new Set(versions).size,1);
 assert.deepEqual([...html.matchAll(/data-tab="([^"]+)"/g)].map(m=>m[1]),['schedule','requests','staff','saved']);
 for(const id of ['settings','previous','next','month','period-label','notice','view','toast','dialog','dialog-body','import'])assert(html.includes(`id="${id}"`),id);
 // APIとフッターの一致はtest_public_api.pyで確認。設定も実際のフッターに追従すること。
 const footer=html.match(/<footer>(公休表 \d+\.\d+)<\/footer>/)[1];
 h.ctx.document.querySelector('footer').textContent=footer;
 h.eval('settings()');
 assert(h.nodes['dialog-body'].text.includes(footer));
 // 暗い配色は画面だけ（@media screen の中）。印刷の規則には入れない。
 const css=fs.readFileSync(path.join(root,'mobile.css'),'utf8'),start=css.indexOf('@media screen{'),theme=css.slice(start);
 assert(start>0);assert.match(theme,/\.month-table td\.wished\s*\{[^}]*\bcolor\s*:/);
 // スマホでは題字と目を横に並べ、月の選択欄と前後のボタンは押せる高さを保つ。
 const compact=theme.slice(theme.indexOf('@media(max-width:600px){')).split('\n}')[0];
 assert.match(compact,/\.top \.eg-title\{[^}]*flex-direction:row/);
 assert(Number(compact.match(/\.top \.period input\s*\{[^}]*min-height:\s*(\d+)px/)[1])>=44);
 assert(Number(theme.match(/\.top \.period button\s*\{[^}]*min-height:\s*(\d+)px/)[1])>=44);
 assert.match(compact,/\.top:has\(\.period\[hidden\]\) \.eg-title\s*\{[^}]*padding-bottom:\s*0\b/);
 const background=theme.match(/body\s*\{[^}]*\bbackground(?:-color)?\s*:\s*([^;}]+)/)[1].trim();
 for(const block of css.matchAll(/@media print\s*\{([^@]*)\}/g))assert(!block[1].includes(background));
 // 象形文字は切り出した書体を自前で配る（外部の読み込みに失敗しても印が四角にならない）。ライセンスを同梱。
 assert(css.includes('src:url(/fonts/egypt-glyphs.woff2)'));assert(fs.statSync(path.join(root,'fonts/egypt-glyphs.woff2')).size>0);
 assert(fs.readFileSync(path.join(root,'fonts/OFL.txt'),'utf8').includes('SIL Open Font License'));
 console.log('egypt theme ok');
})();
