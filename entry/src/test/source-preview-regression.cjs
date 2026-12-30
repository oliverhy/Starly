// Exercise the actual source preview and response correlation logic.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.join(__dirname, '../main/ets');
const source = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const compile = text => ts.transpileModule(text, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
function method(name) {
  const start = source.indexOf(`  private ${name}(`);
  assert(start >= 0, name);
  const end = source.indexOf('\n  private ', start + 1);
  return source.slice(start, end);
}
let opened = 0;
let saved = 0;
const context = { exports: {}, clearTimeout() {},
  remoteInputClient: { cancelCodexResource() {} },
  codexResourceService: { decodeSource: value => value } };
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexSourcePreview.ets'), 'utf8')), context);
Object.assign(context, context.exports);
const longLine = 'x'.repeat(4001);
const preview = context.makeCodexSourcePreview(Array.from({ length: 200 }, (_, i) => i === 99 ? longLine : `line${i + 1}`).join('\r\n'), 100);
assert.equal(preview.found, true);
assert.equal(preview.lines.length, 81);
assert.equal(preview.lines[40].number, 100);
assert.equal(preview.lines[40].truncated, true);
assert.equal(preview.hasBefore, true);
assert.equal(preview.hasAfter, true);
assert.equal(context.makeCodexSourcePreview('only one line', 10).found, false);
assert.equal(context.makeCodexSourcePreview('one\r\ntwo', 2).lines[0].text, 'one');
vm.runInContext(compile(`class Harness {${['clearCodexResourceRequest','receiveCodexResource','beginCodexFilePreview',
  'preserveCodexHistoryReadingPosition','showCodexSourcePreview','pageCodexFile','closeCodexFilePanel'].map(method).join('\n')}}; this.Harness=Harness;`), context);
const h = new context.Harness();
const tapped = { x: '59%', y: '77%' };
Object.assign(h, { codexResourceRequestId: 'request-1', codexResourceDownloadingId: 'resource-1',
  codexResourceRequestThreadId: 'thread-1', codexResourceRequestLine: 2, codexResourceRequestTimer: -1,
  codexResourceMotionOrigin: tapped,
  selectedCodexTaskId: 'thread-1', pauseCodexChatFollowing() {}, saveCodexResource() { saved++; },
  animateCodexFold(fn) { opened++; fn(); } });
const payload = { requestId: 'request-1', resourceId: 'resource-1', name: 'file.ets', data: 'first\nsecond' };
h.receiveCodexResource({ ...payload, requestId: 'old' });
assert.equal(opened, 0);
h.receiveCodexResource(payload);
assert.equal(opened, 1);
assert.equal(h.codexFilePanelOrigin, tapped, 'preview transition uses the matched request tap');
assert.equal(h.codexFilePanelOpen, true);
assert.equal(h.codexFilePanelPreview.found, true);
assert.equal(h.codexFilePanelPreview.targetLine, 2);
assert.equal(h.codexResourceRequestId, '');
assert.match(source, /onSave: [^\n]*this\.saveCodexResource\(this\.codexFilePanelPayload\)/);
assert.equal(h.codexFilePanelPayload, payload, 'save uses original bytes, never preview text');
h.saveCodexResource(h.codexFilePanelPayload);
assert.equal(saved, 1);
Object.assign(h, { codexResourceRequestId: 'request-2', codexResourceDownloadingId: 'resource-2',
  codexResourceRequestThreadId: 'old-thread', codexResourceRequestLine: 2 });
h.receiveCodexResource({ ...payload, requestId: 'request-2', resourceId: 'resource-2' });
assert.equal(opened, 1); // A reply for a different conversation cannot open.
Object.assign(h, { codexResourceRequestId: 'request-3', codexResourceDownloadingId: 'resource-3',
  codexResourceRequestThreadId: 'thread-1', codexResourceRequestLine: 0 });
h.receiveCodexResource({ ...payload, requestId: 'request-3', resourceId: 'resource-3' });
assert.equal(saved, 1, 'an attachment reply alone never invokes the save picker');
assert.match(h.codexFilePanelPreview.error,/另存原件/);
Object.assign(h, {codexResourceExplicitSave:true, codexResourceRequestId:'explicit', codexResourceDownloadingId:'r',
  codexResourceRequestThreadId:'thread-1', codexResourceRequestLine:0});
h.receiveCodexResource({...payload,requestId:'explicit',resourceId:'r'});
assert.equal(saved,2,'explicit Save original retains the original bytes');
h.closeCodexFilePanel();
assert.equal(h.codexFilePanelOpen, false);
assert.equal(h.codexFilePanelPayload, undefined);
assert.equal(h.codexFilePanelText, '');
const raw = '--- a/file\n+++ b/file\n@@ -3,2 +3,2 @@\n-old\n+new\n rest\n+not a hunk line';
const patch = context.makeCodexSourcePreview(raw, 1, 'actual.patch');
assert.equal(patch.unifiedDiff, true);
assert.equal(Array.from(patch.lines, line=>line.change).join(','), ',,,remove,add,,');
assert.equal(context.makeCodexSourcePreview(raw, 1, 'source.ets').unifiedDiff, false);
assert.equal(context.makeCodexSourcePreview('-not diff\n+plain', 1, 'bad.diff').unifiedDiff, false);
const many = Array.from({length: 88}, (_, i)=>'line '+(i+1)).join('\n');
h.showCodexSourcePreview(payload, context.makeCodexSourcePreview(many,1), many);
h.pageCodexFile(82);
assert.equal(h.codexFilePanelPreview.lines[0].number,42);
assert.equal(h.codexFilePanelPreview.lines.at(-1).number,88);
h.pageCodexFile(1);
assert.equal(h.codexFilePanelPreview.lines[0].number,1);
console.log('PASS: bounded line preview, long lines, missing lines and request/thread correlation');
