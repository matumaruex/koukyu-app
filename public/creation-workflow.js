(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.CreationWorkflow=api;})(globalThis,function(){
'use strict';
// 1回の通信は60秒以内。サーバーが「まだ良くなっている段階がある」と返す間は、続きから自動で呼び直す。
// 各段階は、最少と証明できたか一定時間良くならなかったときに次へ進み、すべて終われば完了。1回の探索は最大8分。新規作成では、その表から追加改善を1回行う。
const BASE_SECONDS=60,MAX_SECONDS=480;
function rank(r){return rankWithReference(r,r.allocation);}
function rankWithReference(r,baseline){const m=r.allocation||{};
 const reference=baseline?.periodPreferenceReference??m.periodPreferenceReference;
 const severe=baseline?.periodSevereReference??m.periodSevereReference;
 const unmet=r.nightRestPreferences?.unmet?.length||0;
 const allowed=Number.isInteger(severe)&&Number.isInteger(m.periodSevereStaff)&&m.periodSevereStaff<=severe-2?2:1;
 const preferenceCost=Number.isInteger(reference)?Math.max(0,unmet-reference-allowed):unmet;
 const tradeLimit=Number.isInteger(m.periodSevereStaff)?[Number(Number.isInteger(reference)&&preferenceCost>0)]:[];
 const ot=m.overtimeTotal||0,balance=m.overtimeBalance??m.overtimeSpread??0,surplus=m.surplusTotal||0;
 const spacing=[];
 if(m.overtimeSpacingProfile){
  spacing.push(m.extraOffSpread||0);
  if(Number.isInteger(m.fourOvertimePairs))spacing.push(m.fourOvertimePairs);
  if(m.periodBalanceProfile)spacing.push(...m.periodBalanceProfile,unmet);
  if(Number.isInteger(m.overtimeCrowding))spacing.push(m.overtimeSpanDeficit,m.overtimeCrowding);
  spacing.push(...m.overtimeSpacingProfile);
  if(Number.isInteger(m.overtimeEmptySections))spacing.push(m.overtimeEmptySections);
 }
 const distribution=m.overtimeSpacingProfile?[m.overtimeEmptyThirds,m.overtimeDistributionPenalty||0,m.overtimeShortGaps].filter(Number.isInteger):[];
 const allocationOrder=m.staffingTargetFirst?[surplus,ot,balance]:[ot,balance,surplus];
 const hardGaps=Number.isInteger(m.fourOvertimePairs)?[r.overtimeGapViolations||0]:[];
 return [...tradeLimit,...hardGaps,r.restExceptionCount||0,r.exceptionCount||0,r.nightRemainderExceptions||0,r.restBalanceExceptions||0,r.isolatedWorkExceptions||0,r.restStreakExceptions||0,r.staffingShortfallTotal||0,r.nightShortfallTotal||0,r.overtimeCycleExcess||0,preferenceCost,m.nightSpread||0,...allocationOrder,-(m.commonExtraDaysOff||0),...spacing,m.minor||0,...distribution,...(Number.isInteger(m.abDistributionPenalty)?[m.abDistributionPenalty]:[])];}
// 手動改善の採用時は、旧表の表示用に補うゼロを実際の評価と取り違えない。
function improvementRank(result){
 const m=result?.allocation;
 if(m?.staffingTargetFirst!==true||!Array.isArray(result.nightRestPreferences?.unmet))return null;
 const required=['nightSpread','surplusTotal','overtimeTotal','overtimeBalance','commonExtraDaysOff',
  'extraOffSpread','fourOvertimePairs','periodSevereStaff','overtimeSpanDeficit','overtimeCrowding',
  'overtimeEmptySections','minor','overtimeDistributionPenalty','abDistributionPenalty'];
 if(!required.every(k=>Number.isSafeInteger(m[k])))return null;
 if(!Array.isArray(m.periodBalanceProfile)||!Array.isArray(m.overtimeSpacingProfile))return null;
 if(result.status==='DRAFT'&&!Number.isSafeInteger(result.staffingShortfallTotal))return null;
 const values=rank(result);
 return values.every(Number.isSafeInteger)?values:null;
}
function compareRanks(x,y){for(let i=0;i<Math.min(x.length,y.length);i++)if(x[i]!==y[i])return x[i]-y[i];return x.length-y.length;}
// 旧版の固定配分内の証明を候補比較・画面の最少判定に使わない。
function overtimeMinimumProven(r){
 const f=r?.overtimeFairness;
 if(f?.minimumSpreadProven!==true||f.scope==='FIXED_OVERTIME_BY_STAFF')return false;
 // 保存表で固定フラグだけが失われても、証明範囲と下限の照合を省略しない。
 if(!r.allocation?.fixedOvertimeDistribution&&f.scope!=='FIXED_OVERTIME_TOTAL'&&
    !Object.hasOwn(f,'fixedDistributionMinimumProven')&&!Object.hasOwn(f,'arithmeticLowerBound'))return true;
 return f.scope==='FIXED_OVERTIME_TOTAL'&&Number.isInteger(f.arithmeticLowerBound)&&
  f.arithmeticLowerBound>=0&&f.balance===f.arithmeticLowerBound;
}
function compare(a,b){const quality=compareRanks(rank(a),rankWithReference(b,a.allocation));if(quality)return quality;
 // 同じ品質なら、既に確認できた最少証明を時間切れの応答で失わない。
 const proof=r=>[r.status==='OPTIMAL'||r.status==='DRAFT'&&r.solverStatus==='OPTIMAL',!!r.preferencePriorityProven,!!r.allocation?.minimumOvertimeProven,overtimeMinimumProven(r),!!r.shortfallProvenMinimum,!!r.nightFairness?.minimumSpreadProven];
 const u=proof(a),v=proof(b);for(let i=0;i<u.length;i++)if(u[i]!==v[i])return Number(v[i])-Number(u[i]);return 0;}
function candidate(r){return r?.assignments&&Object.keys(r.assignments).length>0&&['OPTIMAL','FEASIBLE','DRAFT'].includes(r.status);}
function distribution(r){
 const counts=r?.allocation?.overtimeByStaff;
 return counts?JSON.stringify(Object.keys(counts).sort().map(id=>[id,counts[id]])):null;
}
function carryRetry(previous,current){
 const retry=previous?.overtimeRetry;
 return retry&&!current.overtimeRetry&&distribution(previous)===distribution(current)&&(retry.accepted||current.staffingShortfallTotal)
   ?{...current,overtimeRetry:retry}:current;
}
async function run({input,initialAssignments,request,nextSeed,isCurrent=()=>true,onExtend=()=>{},improvement=false,compareInitial=false}){
 let initialRank=null,best=null,last=null,seconds=0,spent=0,error=null,resume=null,done=false;const rounds=[],bounds=new Map();
 while(MAX_SECONDS-spent>0.1){
  if(!isCurrent())return {stale:true};
  const budget=Math.min(BASE_SECONDS,MAX_SECONDS-spent),baseline=best?.assignments||initialAssignments;
  try{
   const started=Date.now();
   const r=await request({input,seconds:budget,adaptive:false,qualityFirst:true,...(improvement?{improvementPass:true}:{}),...(compareInitial&&!rounds.length?{compareInitial:true}:{}),seed:nextSeed(),...(baseline?{initialAssignments:baseline}:{}),...(resume?{resume}:{})});
   if(!isCurrent())return {stale:true};
   if(!rounds.length)initialRank=r.initialRank;
   last=r;
   const elapsed=Number.isFinite(r.seconds)&&r.seconds>=0?r.seconds:Math.max(0,(Date.now()-started)/1000);
   spent+=Number.isFinite(r.seconds)&&r.seconds>0?r.seconds:budget;
   seconds+=elapsed;rounds.push({seconds:elapsed,status:r.status,reason:r.search?.reason||null,stage:r.search?.resume?.stage||null,
    ...(Array.isArray(r.search?.unconfirmedStages)?{unconfirmedStages:r.search.unconfirmedStages}:{})});
   // 仮回数が違えば人数不足の下限も違う。採用表と同じ配分での下限だけ残す。
   if(Number.isInteger(r.shortfallLowerBound)){
    const key=distribution(r);
    bounds.set(key,Math.max(bounds.get(key)??0,r.shortfallLowerBound));
   }
   const improved=candidate(r)&&(!best||(input.nightGapSpacing===true
    ?compareRanks(rank(r),rankWithReference(best,r.allocation))<0||(sameAssignments(r.assignments,best.assignments)&&compare(r,best)<=0)
    :compare(r,best)<=0));
   if(improved){
    best=carryRetry(best,r);
    if(Number.isInteger(r.allocation?.periodPreferenceReference)){
     input={...input,periodPreferenceReference:r.allocation.periodPreferenceReference};
     if(Number.isInteger(r.allocation.periodSevereReference))input.periodSevereReference=r.allocation.periodSevereReference;
    }
   }
   if(['INVALID_INPUT','VALIDATION_FAILED'].includes(r.status)&&best){error='続きの計算を完了できませんでした。';break;}
   if(r.status==='WORKER_ERROR'){error='計算を完了できませんでした。';break;}
   if(['OPTIMAL','INFEASIBLE','INVALID_INPUT','VALIDATION_FAILED'].includes(r.status)){done=r.status==='OPTIMAL';break;}
   if(r.search?.done===true){done=true;break;}
   if(!(r.search?.continueRecommended===true||r.status==='UNKNOWN'))break;
   // 続きは、今いちばん良い表から再開する（悪化した応答の段階情報は使わない）。
   resume=improved||!best?(r.search?.resume||null):null;
   if(MAX_SECONDS-spent<=0.1){rounds.at(-1).timeLimitReached=true;break;}
   onExtend(r);
  }catch(e){if(!isCurrent())return {stale:true};error=e;break;}
 }
 const shortfallBound=bounds.get(distribution(best));
 if(best&&shortfallBound!==undefined&&Number.isInteger(best.staffingShortfallTotal))best={...best,shortfallLowerBound:Math.min(shortfallBound,best.staffingShortfallTotal)};
 return {best,last,seconds,rounds,error,done,stale:false,...(initialRank?{initialRank}:{})};
}
function sameAssignments(a,b){
 const staff=Object.keys(a);
 if(staff.length!==Object.keys(b).length)return false;
 return staff.every(id=>{
  const days=Object.keys(a[id]);
  return b[id]&&days.length===Object.keys(b[id]).length&&days.every(day=>a[id][day]===b[id][day]);
 });
}
async function create(options){
 if(options.initialAssignments)return run({...options,improvement:true,compareInitial:true});
 const first=await run(options),best=first.best;
 if(first.stale||first.error||!best||((best.status==='OPTIMAL'||best.solverStatus==='OPTIMAL')&&!(best.allocation?.periodBalancePenalty&&best.nightRestPreferences?.metCount)))return first;
 options.onImprove?.();
 const extra=await run({...options,initialAssignments:best.assignments,improvement:true,onExtend:options.onImprove});
 if(extra.stale)return extra;
 const other=extra.best;
 const useOther=other&&(compareRanks(rank(other),rankWithReference(best,other.allocation))<0||(sameAssignments(other.assignments,best.assignments)&&compare(other,best)<0));
 return {...extra,best:useOther?carryRetry(best,other):best,seconds:first.seconds+extra.seconds,rounds:first.rounds.concat(extra.rounds),automaticImprovement:true,error:extra.error||(!other?'追加計算を完了できませんでした。':null)};
}
return {BASE_SECONDS,MAX_SECONDS,rank,improvementRank,compare,compareRanks,sameAssignments,overtimeMinimumProven,run,create};
});
