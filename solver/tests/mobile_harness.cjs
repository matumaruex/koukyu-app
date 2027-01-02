'use strict';
// 実際の画面コードを動かし、保存領域・操作・通信の境界を検査する。
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
class Element{
 constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.textContent='';this.attributes={};this.dataset={};this.value='';this.style={};this.classList={add(){},remove(){}};}
 append(...values){for(const v of values)this.children.push(v);}
 prepend(...values){this.children.unshift(...values);}
 replaceChildren(...values){this.children=values;}
 setAttribute(k,v){this.attributes[k]=String(v);}
 removeAttribute(k){delete this.attributes[k];}
 addEventListener(){} focus(){} scrollIntoView(){} click(){return this.onclick?.({preventDefault(){}});}
 showModal(){this.open=true;} close(){this.open=false;}
 get lastChild(){return this.children.at(-1);}
 get text(){return this.textContent+this.children.map(v=>v instanceof Element?v.text:String(v)).join('');}
 all(tag){return [...(this.tagName===tag.toUpperCase()?[this]:[]),...this.children.flatMap(v=>v instanceof Element?v.all(tag):[])];}
}
function harness(raw,options={}){
 class Clock extends Date{constructor(...args){super(...(args.length?args:[new Date(2026,9,6,12).getTime()]));}}
 const values=new Map(raw?[['koukyu_v3_data',JSON.stringify(raw)]]:[]),nodes={},all=[],period=new Element(),calls=[],confirmations=[],timers=[];
 if(options.current){values.clear();values.set('koukyu_v4_data',JSON.stringify(options.current));}
 // 作業中の表など、ほかの保存キーを読み込み前に置く。
 for(const[k,v]of Object.entries(options.stored||{}))values.set(k,v);
 const nav=[...fs.readFileSync(path.join(__dirname,'../../public/index.html'),'utf8').matchAll(/data-tab="([^"]+)"/g)].map(([,tab])=>{const e=new Element('button');e.dataset.tab=tab;return e;});
 const ctx={fullMonth,console,Date:Clock,Math,JSON,Set,Map,AbortController,File,URL,crypto:require('node:crypto').webcrypto,
  navigator:{storage:{persist:async()=>true}},window:{print(){}},confirm:message=>{confirmations.push(message);return true;},
  document:{getElementById:id=>nodes[id]??=new Element(),createElement:tag=>{const e=new Element(tag);all.push(e);return e;},querySelector:()=>period,querySelectorAll:selector=>selector==='[data-tab]'?nav:all.filter(e=>['BUTTON','INPUT','SELECT'].includes(e.tagName))},
  localStorage:{getItem:k=>values.get(k)??null,setItem:(k,v)=>{if(options.quota)throw Error('Quota');values.set(k,v);},removeItem:k=>values.delete(k)},
  setTimeout:fn=>{timers.push(fn);return timers.length;},clearTimeout(){},setInterval:()=>1,clearInterval(){},
  fetch:async(url,opts)=>{const body=JSON.parse(opts.body);calls.push(body);const response=options.response?await options.response(body,opts):{status:'UNKNOWN'};return {ok:true,json:async()=>response};}};
 if(options.locks){
  ctx.navigator.locks=options.locks;
  ctx.document.body=new Element('body');
  ctx.window.addEventListener=(type,fn)=>{ctx.window['on'+type]=fn;};
 }
 vm.createContext(ctx);
 const root=path.join(__dirname,'../../public');
 vm.runInContext(fs.readFileSync(path.join(root,'consecutive-rest.js'),'utf8'),ctx);vm.runInContext(fs.readFileSync(path.join(root,'overtime-cycles.js'),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(path.join(root,'overtime-preference.js'),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(path.join(root,'auto-holiday-policy.js'),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(path.join(root,'roster-storage.js'),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(path.join(root,'creation-workflow.js'),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(path.join(root,'auto-creation-workflow.js'),'utf8'),ctx);
 if(options.backgroundActual)vm.runInContext(fs.readFileSync(path.join(root,'background-job.js'),'utf8'),ctx);else ctx.BackgroundJob={load:()=>null,clear:()=>{},cancel:()=>{},start:async(details,identity)=>({...details,...identity}),wait:async(job,opts)=>{opts.onWait?.(false,'conditions');let seed=0;return ctx.CreationWorkflow.create({input:job.input,initialAssignments:job.initialAssignments,request:p=>ctx.api({...p,allowStaffingShortfall:true,allowNightShortfall:false,allowRuleExceptions:true}),nextSeed:()=>++seed,isCurrent:opts.isCurrent,onExtend:opts.onExtend});}};
 vm.runInContext(fs.readFileSync(path.join(root,'auto-roster-ui.js'),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(path.join(root,'exception-analysis.js'),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(path.join(root,'mobile.js'),'utf8'),ctx);
 // 保存時の条件の描画は、正本への読込とは独立に検証する（古い作業表にも共通）。
 vm.runInContext(`function testSavedSnapshot(record){const view=$('view');view.replaceChildren();withSavedTable(record,()=>{const panel=card();appendResultReports(panel);panel.append(monthTable(false,{onLandscape:()=>openLandscapeTable(record),reportsShown:true}));decorateRosterExplanations(panel);view.append(panel);const print=el('div',undefined,'print-only');print.append(monthTable());view.append(print);});}`,ctx);
 return {ctx,values,nodes,calls,confirmations,timers,eval:s=>vm.runInContext(s,ctx),get:s=>JSON.parse(vm.runInContext('JSON.stringify('+s+')',ctx)),click:async(name,where='dialog-body')=>{const button=nodes[where].all('button').find(e=>e.text===name);if(!button)throw Error('Missing button '+name+' in '+nodes[where].text);await button.click();}};
}
// 正常な作成応答を模すテスト用。指定した職員の省略日だけを埋め、受信処理自体には介入しない。
function fullMonth(rows,n=31,fill='off'){
 const base=Object.fromEntries(Array.from({length:n},(_,i)=>[i+1,fill]));
 return Object.fromEntries(Object.entries(rows).map(([id,row])=>[id,{...base,...row}]));
}
// 正常な追加改善を模擬する試験用。比較元の順位はテスト側で別途指定する。
function rankedResult(result){
 return {optimizationPolicy:'quality-first-27',nightRestPreferences:{unmet:[]},...result,
  allocation:{staffingTargetFirst:true,nightSpread:0,surplusTotal:0,overtimeTotal:0,overtimeBalance:0,
   commonExtraDaysOff:0,extraOffSpread:0,fourOvertimePairs:0,periodSevereStaff:0,periodBalanceProfile:[0],
   overtimeSpanDeficit:0,overtimeCrowding:0,overtimeSpacingProfile:[],overtimeEmptySections:0,
   minor:0,overtimeDistributionPenalty:0,abDistributionPenalty:0,...result.allocation}};
}
module.exports={harness,Element,fullMonth,rankedResult};
