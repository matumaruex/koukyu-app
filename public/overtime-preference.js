(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.OvertimePreference=api;})(globalThis,function(){
'use strict';
const POLICY='quality-first-25';
const labels=['通常','少し多め（＋1回目安）','多め（＋2回目安）','多め（＋3回目安）','多め（＋4回目安）'];
function choices(){return labels.map((text,value)=>[String(value),text]);}
function check(value){if(value===undefined)return 0;if(!Number.isInteger(value)||value<0||value>=labels.length)throw Error('残業の配分は通常または＋1〜＋4回の目安から選んでください。');return value;}
function label(value){return labels[check(value)];}
return {POLICY,check,label,choices};
});
