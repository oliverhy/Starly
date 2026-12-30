const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const root = path.resolve(__dirname, '../main/ets');
const page = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const start = page.indexOf('  private applyCodexThreadDetail(');
assert(start >= 0);
const end = page.indexOf('\n  private ', start + 1);
const method = page.slice(start, end);
const compile = source => ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const context = { exports: {} };
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexModels.ets'), 'utf8')), context);
const task = context.exports.parseCodexThread({ id: 'thread', statusSource: 'local-history',
  statusObservedAt: 123, statusEvent: 'task_complete' });
assert.equal(task.statusSource, 'local-history');
assert.equal(task.statusObservedAt, 123);
assert.equal(task.statusEvent, 'task_complete');
vm.runInContext(compile(`class Harness {${method}}`) + ';this.Harness=Harness;', context);
const h = new context.Harness();
let prepends = 0, mutations = 0;
Object.assign(h, { selectedCodexTaskId: 'thread', selectedCodexStatus: 'idle',
  selectedCodexTitle: 'current', codexHistoryRequestId: 'older-request',
  acceptOlderCodexHistory() { prepends++; },
  applyCodexTaskDelta() { mutations++; }, rememberCodexTaskStatus() { mutations++; } });
const oldPage = { id: 'thread', updateMode: 'older', status: 'active', title: 'stale',
  messages: [], hasMoreBefore: false };
h.applyCodexThreadDetail(oldPage, 'older-request');
assert.equal(prepends, 1);
assert.equal(mutations, 0);
assert.equal(h.selectedCodexStatus, 'idle');
assert.equal(h.selectedCodexTitle, 'current');
h.applyCodexThreadDetail(oldPage, 'wrong-request');
assert.equal(prepends, 1);
h.applyCodexThreadDetail(oldPage, '');
assert.equal(prepends, 1);
h.applyCodexThreadDetail({ ...oldPage, id: 'another-thread' }, 'older-request');
assert.equal(prepends, 1);
console.log('PASS: paged history cannot overwrite live task status and source metadata parses');
