// Exercise the same Intl implementation without adding a browser or npm dependency.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/timezone.js', 'utf8');
const {resolve, formatter} = vm.runInNewContext(source + '\nMarketTime');
for (const [lang, expected] of Object.entries({
  zh:'Asia/Shanghai', 'zh-Hant':'Asia/Shanghai', en:'America/New_York', ja:'Asia/Tokyo'
})) {
  assert.equal(resolve(lang, 'auto'), expected);
  assert.equal(resolve(lang, '../../bad'), expected);
  assert.equal(resolve(lang, 'America/Los_Angeles'), 'America/Los_Angeles');
}
for (const [zone, winter, summer] of [
  ['Asia/Shanghai','20:00','20:00'], ['Asia/Tokyo','21:00','21:00'],
  ['America/New_York','07:00','08:00'], ['America/Los_Angeles','04:00','05:00'],
  ['Europe/London','12:00','13:00'], ['UTC','12:00','12:00']
]) {
  const format = formatter('en', zone);
  assert.equal(format(Date.UTC(2026, 0, 1, 12)), '2026-01-01 ' + winter);
  assert.equal(format(Date.UTC(2026, 6, 1, 12)), '2026-07-01 ' + summer);
}
const east = formatter('en', 'America/New_York');
assert.equal(east(Date.UTC(2026,2,8,6,59)), '2026-03-08 01:59');
assert.equal(east(Date.UTC(2026,2,8,7)), '2026-03-08 03:00');
const fall = Date.UTC(2026,10,1,5,30);
assert.equal(east(fall,'short'), east(fall+3600000,'short'));
assert.notEqual(east(fall,'tooltip'), east(fall+3600000,'tooltip'));
