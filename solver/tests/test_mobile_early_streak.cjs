'use strict';
const assert = require('node:assert/strict');
const {harness} = require('./mobile_harness.cjs');

const raw = {
  schemaVersion: 4, savedTables: [],
  staff: [{id: 'a', name: '職員A', type: 'full'}, {id: 'b', name: '職員B', type: 'full'}],
  schedules: {'2026-10': {requests: {}, assignments: {}}}
};
const h = harness(null, {current: raw});
const signature = h.get('inputData().signature');
function openForm() {
  h.eval('editStaff(data.staff[0])');
  const form = h.nodes['dialog-body'].all('form')[0];
  const box = form.all('label').find(label => label.text.includes('A・A残の3連続を禁止')).all('input')[0];
  return {box, save: () => form.onsubmit({preventDefault(){}})};
}
const edit = openForm();
assert.equal(edit.box.checked, false);
edit.box.checked = true;
edit.save();
assert.equal(JSON.parse(h.values.get('koukyu_v4_data')).staff[0].noThreeEarly, true);
assert.equal(h.get('inputData().p.staff[0].noThreeEarly'), true);
assert(!Object.hasOwn(h.get('inputData().p.staff[1]'), 'noThreeEarly'));
assert.notEqual(h.get('inputData().signature'), signature);
const error = {code:'three_early', staff:'s0', day:3};
assert.match(h.ctx.errorsText([error], {s0:'a'}), /職員A.*10月18日.*A・A残が3日連続/);
assert.equal(h.ctx.ruleException(error, {s0:'a'}), false);
const again = openForm();
assert.equal(again.box.checked, true);
again.box.checked = false;
again.save();
assert.equal(h.get('inputData().signature'), signature);
assert.throws(() => h.ctx.checkBackup({...raw, staff:[{...raw.staff[0], noThreeEarly:'yes'}]}));
