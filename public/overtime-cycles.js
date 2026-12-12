(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.OvertimeCycles=api;})(globalThis,function(){
'use strict';
// A残は1回の出勤サイクル（公休・明けで区切った出勤のひと続き、夜勤を含む）に1回まで（3.40）。計算側の overtime_cycles.report と同じ数え方。
// wishOnly は今期の残がすべて希望勤務・固定・確定した調整指定のいずれかと一致する場合。超過の原因は判定しない。
function sources(schedule,id,day){
 const labels=[];
 if(schedule.shiftRequests?.[id]?.[day]==='overtime')labels.push('希望勤務');
 if(schedule.locked?.[id]?.[day]==='overtime')labels.push('固定');
 if(schedule.adjustments?.[id]?.[day]==='overtime')labels.push('調整指定');
 return labels;
}
function carry(history){let value=0;for(const k of history||[])value=k==='overtime'?1:k==='off'||k==='nightOff'?0:value;return value;}
function scan(row,days,fixedOvertime,history){const items=[];let seen=carry(history),start=null,count=0,extra=0,computed=0;for(let day=1;day<=days+1;day++){const k=day<=days?row?.[day]:'off';if(k==='off'||k==='nightOff'){if(extra)items.push({start,end:day-1,overtime:count,count:extra,wishOnly:!computed});seen=0;start=null;count=0;extra=0;computed=0;continue;}if(start===null)start=day;if(k!=='overtime')continue;extra+=seen;seen=1;count++;if(!fixedOvertime(day))computed++;}return items;}
return {carry,scan,sources};
});
