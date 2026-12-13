(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.BackgroundJob=api;})(globalThis,function(){
'use strict';
const KEY='koukyu_background_job_v1';
function load(){try{const v=JSON.parse(localStorage.getItem(KEY)||'null');return v&&v.version===1&&typeof v.runId==='string'&&typeof v.token==='string'?v:null;}catch(e){return null;}}
function store(job){localStorage.setItem(KEY,JSON.stringify(job));}
function clear(job){const v=load();if(v&&v.runId===job.runId)localStorage.removeItem(KEY);}
function randomToken(){const bytes=new Uint8Array(32);crypto.getRandomValues(bytes);return [...bytes].map(v=>v.toString(16).padStart(2,'0')).join('');}
// 応答ヘッダーだけでなく本文の受信にも期限を設ける。中断を無視する通信でも操作を戻す。
async function call(payload,timeout){
 const controller=new AbortController();
 let timer;
 const deadline=new Promise((_,reject)=>{
  timer=setTimeout(()=>{controller.abort();reject(Error('通信が時間切れになりました。'));},timeout);
 });
 async function request(){
  const r=await fetch('/api/background',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),cache:'no-store',signal:controller.signal});
  const value=await r.json();
  if(!r.ok)throw Object.assign(Error(value?.error||'作成サービスとの通信を確認できません。'),{status:r.status});
  return value;
 }
 try{return await Promise.race([request(),deadline]);}
 finally{clearTimeout(timer);}
}
async function start(details,identity,isCurrent=()=>true){
 const token=randomToken();let response;
 // 開始は再送しない。端末にIDを保存してから、状況取得で初めて計算を許可する。
 try{response=await call({...details,action:'start',token,requireReceipt:true},20000);}
 catch(e){throw Error('作成の開始を確認できませんでした。通信を確認してからもう一度お試しください。');}
 if(typeof response?.runId!=='string'||!response.runId)throw Error('作成の開始を確認できませんでした。');
 const job={version:1,token,runId:response.runId,...identity,startedAt:Date.now()};
 // 中止後に届いた作成IDは、呼び出し元で取り消す。後続の受け取り情報には触れない。
 if(isCurrent()){
  try{store(job);}
  catch(e){cancel(job);throw Error('作成状況をこの端末に保存できませんでした。端末の保存設定を確認してください。');}
 }
 return job;
}
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function pause(){
 return Object.assign(Error('作成状況の確認を一時停止しました。通信を確認し、「作成結果を再取得する」を押してください。計算はやり直しません。'),{keepJob:true});
}
async function wait(job,{isCurrent=()=>true,onWait=()=>{}}={}){
 let failures=0,notReady=0;
 const until=Date.now()+20*60*1000;
 while(isCurrent()){
  if(Date.now()>=until)throw pause();
  let r;
  try{
   r=await call({action:'status',token:job.token,runId:job.runId,confirmStart:true},12000);
   if(!['completed','failed','cancelled','expired','pending','running','not_ready'].includes(r?.status))throw Error();
  }catch(e){
   if(!isCurrent())return {stale:true};
   if(e.status===403||e.status===410)throw e;
   if(++failures>=3)throw pause();
   onWait(true);
   await sleep(4000);
   continue;
  }
  if(!isCurrent())return {stale:true};
  failures=0;
  if(r.status==='completed')return r.result;
  if(r.status==='expired')throw Error('開始の確認期限が過ぎたため計算は始まりませんでした。もう一度作成してください。');
  if(r.status==='failed'||r.status==='cancelled')throw Error('作成を完了できませんでした。元の表は残っています。');
  if(r.status==='not_ready'&&++notReady>=15)throw pause();
  onWait(false,r.status==='not_ready'?'starting':r.stage);
  await sleep(4000);
 }
 return {stale:true};
}
async function cancel(job){
 if(!job)return;
 clear(job);
 try{
  for(let i=0;i<6;i++){
   const r=await call({action:'cancel',token:job.token,runId:job.runId},5000);
   if(r.status!=='not_ready')return;
   await sleep(1000);
  }
 }catch(e){}
}
return {load,clear,start,wait,cancel};
});
