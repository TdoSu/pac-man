// Optional DOM interaction smoke test. Runtime/report generation does not need Node or jsdom.
// ARCH_POWER_JSDOM=/path/to/jsdom node tests/report_ui.cjs
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {JSDOM, VirtualConsole} = require(process.env.ARCH_POWER_JSDOM || 'jsdom');
const root = path.resolve(__dirname, '..');
function load(name) {
  const errors = [];
  const console = new VirtualConsole();
  console.on('jsdomError', error => errors.push(error.message));
  const dom = new JSDOM(fs.readFileSync(path.join(root, 'reports', name), 'utf8'), {
    runScripts: 'dangerously', virtualConsole: console,
    beforeParse(window) {
      // jsdom does not implement modal presentation, focus trapping or native Esc behavior.
      // These polyfills ONLY allow testing our dialog data and close-button handlers.
      window.HTMLDialogElement.prototype.showModal = function() {this.setAttribute('open', '');};
      window.HTMLDialogElement.prototype.close = function() {this.removeAttribute('open');};
    }
  });
  assert.deepEqual(errors, []);
  return dom;
}
function change(window, key, value) {
  const input = window.document.getElementById(key);
  input.value = value;
  input.dispatchEvent(new window.Event('input'));
}
const demo = load('demo.html');
const {window} = demo;
const $ = id => window.document.getElementById(id);
assert.equal($('installed').textContent, '1,482');
assert.equal($('people').textContent, '3,291');
assert.equal($('mode').textContent, 'DEMO');
const names = () => [...window.document.querySelectorAll('.person-name')].map(n => n.textContent);
assert.equal(window.document.querySelectorAll('.rank-item .avatar').length, 5);
assert.deepEqual(names(), ['Developer B', 'Developer D', 'Developer C', 'Developer E', 'Developer A']);
assert.deepEqual([...window.document.querySelectorAll('.score')].map(n => n.textContent), ['82.45', '71.10', '59.25', '45.30', '36.75']);
window.document.querySelector('.rank-button').click();
assert.equal($('details').open, true);
assert.equal($('detail-title').textContent, 'Developer B — 影响范围分析');
assert.equal($('direct-count').textContent, '12');
assert.equal($('indirect-count').textContent, '846');
assert.equal($('impact-value').textContent, '57.9%');
$('close-details').click();
assert.equal($('details').open, false);
for (const key of ['package_count', 'direct_reverse', 'indirect_reverse', 'pagerank']) change(window, key, 0);
assert.equal($('zero-note').hidden, false);
assert([...window.document.querySelectorAll('.score')].every(n => n.textContent === '0.00'));
change(window, 'package_count', 100);
assert.equal(names()[0], 'Developer A');
assert.equal(window.document.querySelector('.score').textContent, '100.00');
$('reset').click();
assert.equal(names()[0], 'Developer B');
assert.equal($('package_count-value').value, '15%');
const local = load('index.html');
const document = local.window.document;
assert.equal(document.getElementById('mode').textContent, 'LOCAL');
assert(Number(document.getElementById('people').textContent.replaceAll(',', '')) > 0);
assert(document.getElementById('ranking-title').textContent.includes('混合主体'));
assert(document.getElementById('weight-coverage').textContent.includes('项目剩余'));
assert(document.querySelectorAll('.entity-badge').length>0);
for (const view of ['organizations','project_leaderboard','project_leadership']) {
  assert([...document.getElementById('view').options].some(option=>option.value===view));
}
document.getElementById('entity-type').value='Package';
document.getElementById('entity-type').dispatchEvent(new local.window.Event('change'));
assert([...document.querySelectorAll('.entity-badge')].every(b=>b.textContent==='软件包边界'));
document.getElementById('view').value='project_leaderboard';
document.getElementById('view').dispatchEvent(new local.window.Event('change'));
document.querySelector('.rank-button').click();
assert(document.getElementById('detail-evidence').textContent.includes('项目总权重'));
assert(document.getElementById('detail-evidence').textContent.includes('Project Residual'));
assert(document.querySelector('.allocation-tree'));
document.getElementById('close-details').click();
document.getElementById('view').value='upstream_contributor';
document.getElementById('view').dispatchEvent(new local.window.Event('change'));
assert(document.getElementById('ranking-title').textContent.includes('上游开发者'));
assert.equal(document.querySelectorAll('.rank-item').length, 25);
assert.equal(document.querySelectorAll('.rank-item .avatar').length, 25);
assert([...document.querySelectorAll('.avatar img')].every(image => image.src.startsWith('data:image/')));
assert(document.getElementById('weight-coverage').textContent.includes('Unknown'));
document.querySelector('.rank-button').click();
assert.equal(document.getElementById('details').open, true);
assert.equal(document.getElementById('evidence-details').hidden, false);
assert(document.getElementById('detail-evidence').textContent.includes('数据来源'));
document.getElementById('close-details').click();
document.getElementById('view').value='arch_maintainer';
document.getElementById('view').dispatchEvent(new local.window.Event('change'));
assert(document.getElementById('ranking-title').textContent.includes('Arch'));
assert.equal(document.querySelectorAll('.rank-item').length,25);
document.getElementById('next').click();
assert(document.getElementById('page-count').textContent.startsWith('26'));
document.getElementById('search').value='no-such-contributor-fixture';
document.getElementById('search').dispatchEvent(new local.window.Event('input'));
assert.equal(document.querySelectorAll('.rank-item').length,0);
document.getElementById('search').value='';document.getElementById('search').dispatchEvent(new local.window.Event('input'));
document.getElementById('view').value='packages';document.getElementById('view').dispatchEvent(new local.window.Event('change'));
assert.equal(document.querySelector('.person-name').textContent,'glibc');
document.getElementById('coverage-button').click();
assert.equal(document.getElementById('coverage-dialog').open,true);
assert(document.getElementById('coverage-body').textContent.includes('优先补充'));
assert(document.getElementById('coverage-body').textContent.includes('真正未知的权重比例'));
assert(document.getElementById('coverage-body').textContent.includes('与原个人模型比较'));
document.getElementById('close-coverage').click();
console.log('PASS: demo scores/order, sliders, zero weights, reset, detail figures, close handler, real people, role views, pagination/search, evidence, coverage, package regression.');
console.log('Native dialog presentation/focus/Esc and CSS layout require a browser check.');
demo.window.close();local.window.close();
