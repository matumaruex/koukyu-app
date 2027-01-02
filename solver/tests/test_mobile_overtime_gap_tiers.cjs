'use strict';
const assert = require('node:assert/strict');
const {harness} = require('./mobile_harness.cjs');
const staff = [{id: 's0', name: '職員甲', type: 'full', canOvertime: true}];
const h = harness(null, {current: {staff, schedules: {'2026-10': {requests: {}, assignments: {}}}}});
h.eval(`schedule().history = {s0: ['off','off','off','overtime','off']};
       schedule().assignments = fullMonth({s0: {1:'overtime',3:'overtime',14:'overtime',28:'overtime'}},days());
       schedule().workSignature = inputData().signature; render()`);
assert.equal(h.get('inputData().p.overtimeGapTiers'), true);
const warning = h.eval('overtimeGapNotice()').text;
assert(warning.includes('職員甲：10月14日（水）・10月16日（金）'));
assert(warning.includes('職員甲：10月16日（金）・10月18日（日）'));
assert(h.eval('monthTable(false,{landscape:true})').text.includes('月4回の残業で中1日'));
h.eval("schedule().assignments.s0[31] = 'overtime'");
assert.equal(h.eval('overtimeGapNotice()'), null);
const conflict = h.get("fixedGapIssues([{staff:'s0', count:3, days:[0,2]}],{s0:'s0'})");
assert(conflict.items[0].includes('職員甲（月3回の配分）：10月15日（木）・10月17日（土）'));
console.log('PASS: 月4回だけ中1日の日付を表示し前期末を含む');

assert.equal(h.get('inputData().p.periodBalance'), true);
assert.equal(h.get('inputData().p.periodPreferenceTrade'), true);
h.eval(`schedule().meta={tableSignature:JSON.stringify(schedule().assignments),status:'FEASIBLE',signature:inputData().signature,
  allocation:{periodPreferenceReference:7,periodSevereReference:4,periodSevereStaff:2},
  nightRestPreferences:{unmet:[{staff:'s0',day:1}]}}`);
const explanation=h.eval('nightPreferencePanel()').text;
assert(explanation.includes('比較元4人、今回2人'));
assert(explanation.includes('2人以上減る場合だけ月全体で2件まで'));
const distribution=h.eval('allocationSummary()').text;
assert(distribution.includes('職員別の夜勤・残業の月内配分'));
assert(distribution.includes('前半・後半 3・2回 ／ 序盤・中盤・終盤 2・1・2回'));

// 配分の根拠は計算結果がある人だけに、実際の回数とともに表示する。
h.eval("schedule().meta.allocation.overtimeGapMinimumStaff=['s0']");
const reason=h.eval('overtimeFairnessSummary()').text;
assert(reason.includes('月4回以上が必要')&&reason.includes('職員甲（5回）'));
h.eval('delete schedule().meta.allocation.overtimeGapMinimumStaff');
assert(!h.eval('overtimeFairnessSummary()').text.includes('月4回以上が必要'));
h.eval("schedule().adjustments={s0:{2:'overtime'}}");
assert(h.get("fixedGapIssues([{staff:'s0', count:3, days:[0,2]}],{s0:'s0'},schedule().adjustments)").items[0].includes('調整指定'));
assert(!h.get("fixedGapIssues([{staff:'s0', count:3, days:[0,2]}],{s0:'s0'})").items[0].includes('調整指定'));
assert(h.get("gapMinimumNote(['s0'],{s0:'s0'})").includes('職員甲は中1日の残業が決まっているため、月4回以上が必要'));
assert.equal(h.get("gapMinimumNote(undefined,{s0:'s0'})"),'');
