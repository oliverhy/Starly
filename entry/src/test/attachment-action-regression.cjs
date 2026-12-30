// Evaluate the actual ArkUI label/enabled bindings against decoded Bridge records.
// No HDC, live files, network connections or device credentials are needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = file => fs.readFileSync(path.join(__dirname, '../main/ets', file), 'utf8');
const ctx = vm.createContext({ exports: {} });
vm.runInContext(ts.transpileModule(read('model/CodexModels.ets'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
}).outputText, ctx);
Object.assign(ctx, ctx.exports);
const page = read('pages/Index.ets');
const markdown = read('component/CodexMarkdownView.ets');
function card(source, marker) {
  assert.ok(source.includes(marker), marker);
  const body = source.slice(source.indexOf(marker));
  const label = body.match(/\bButton\(([\s\S]*?)\)\s*\.height\(30\)/)[1];
  const enabled = body.match(/\.enabled\(([\s\S]*?)\)\s*\.onClick\(/)[1];
  const render = vm.runInContext('(function(resource) { return [' + label + ', ' + enabled + ']; })', ctx);
  return (resource, active) => Array.from(render.call({
    resourceDownloadingId: active, codexResourceDownloadingId: active
  }, resource));
}
const chip = read('component/CodexAttachmentChip.ets');
assert.match(chip, /Text\(codexResourceAction\(this\.resource, this\.activeId\)\.label\)/);
assert.match(chip, /\.enabled\(codexResourceAction\(this\.resource, this\.activeId\)\.enabled\)/);
assert.match(markdown, /CodexAttachmentChip\(\{\s*resource: resource, activeId: this.resourceDownloadingId/);
assert.match(page, /CodexAttachmentChip\(\{\s*resource: resource, activeId: this.codexResourceDownloadingId/);
const sharedView = (resource, active) => { const action = ctx.codexResourceAction(resource, active); return [action.label, action.enabled]; };
const views = [sharedView, sharedView];
function decode(raw) {
  return ctx.parseCodexThread({ id: 't', messages: [{ id: 'm', role: 'assistant', resources: [raw] }] })
    .messages[0].resources[0];
}
const file = { kind: 'file', resourceId: 'r1', downloadable: true };
const cases = [
  ['missing at rest', { kind: 'file', title: 'demo', unavailableReason: 'missing' }, '', '不可用', false],
  ['requesting original', { ...file, kind: 'image' }, 'r1', '传输中', false],
  ['request finished', file, '', '文件信息', true],
  ['other resource busy', file, 'r2', '文件信息', false],
  ['missing while other busy', { kind: 'image', unavailableReason: 'tooLarge' }, 'r2', '不可用', false],
  ['invalid blank identity', { kind: 'file', resourceId: '  ', downloadable: true }, '', '不可用', false],
  ['unavailable beats stale in-flight ID', { ...file, unavailableReason: 'outsideScope' }, 'r1', '不可用', false],
  ['not downloadable', { ...file, downloadable: false }, '', '不可用', false],
  ['unsupported preview offers file info', { ...file, kind: 'image', previewUnavailableReason: 'unsupported' }, '', '文件信息', true],
  ['image can be opened', { ...file, kind: 'image' }, '', '查看原图', true],
  ['line reference', { ...file, line: 12 }, '', '查看', true],
  ['unanchored source', { ...file, name: 'MonthlyReport.ets' }, '', '查看', true],
  ['patch file', { ...file, name: 'change.patch' }, '', '查看', true],
  ['unknown binary never auto downloads', { ...file, name: 'report.bin' }, '', '文件信息', true],
  ['old plain image link', { ...file, name: 'snapshot.png' }, '', '查看原图', true],
  ['current large movie', { ...file, name: 'movie.mp4', downloadable: false, previewProtocol: 1, version:'v', unavailableReason:'tooLarge' }, '', '播放', true],
  ['old image-style video', { ...file, kind: 'image', name: 'demo.mp4', previewKind:'video',
    previewProtocol:1, version:'v', previewUnavailableReason:'unsupported' }, '', '播放', true],
  ['web does not need a transfer ID', { kind: 'web', url: 'https://example.org/' }, 'r1', '打开', true]
];
for (const [name, view] of [['chat', views[0]], ['full history', views[1]]]) {
  for (const [title, raw, active, label, enabled] of cases) {
    assert.deepEqual(view(decode(raw), active), [label, enabled], name + ': ' + title);
  }
}
assert.equal(decode({ kind: 'file', downloadable: true }), undefined, 'empty metadata without a reason is not presented');
const viz = decode({ ...file, kind: 'visualization' });
const vizCard = card(markdown, 'else if (canTransferCodexResource(resource)) {');
for (const view of [vizCard, views[1]]) {
  assert.deepEqual(view(viz, ''), ['加载预览', true]);
  assert.deepEqual(view(viz, 'r1'), ['加载中', false]);
}
const keyMatch = page.match(/ForEach\(message\.resources,[^]*?this\.buildCodexResourceCard\(resource\)[^]*?=>\s*(`[^`]*-full-resource-[^`]*`)/);
assert.ok(keyMatch, 'full-history attachment key');
const keyFor = vm.runInContext('(message, resource, index) => ' + keyMatch[1], ctx);
const missing = decode({ kind: 'file', unavailableReason: 'missing' });
assert.notEqual(keyFor({ id: 'm' }, missing, 0), keyFor({ id: 'm' }, missing, 1),
  'two unavailable files in the same response must not share a row');

async function checkInlineDispatch() {
  // Inline Markdown links can call the handler without going through a disabled Button.
  const start = page.indexOf('  private async openCodexResource(');
  const end = page.indexOf('\n  private clearCodexResourceRequest(', start);
  assert.ok(start >= 0 && end > start);
  const calls = [];
  ctx.remoteInputClient = {
    createRequestId() { return 'this-request'; },
    async requestCodexResource(id) { calls.push(id); return true; }
  };
  ctx.setTimeout = () => 1;
  const begin = page.indexOf('  private beginCodexFilePreview(');
  const source = page.indexOf('  private showCodexSourcePreview(', begin);
  assert.ok(begin >= 0 && source > begin);
  const code = 'class Host {' + page.slice(start, end) + page.slice(begin, source) + '} globalThis.Host = Host;';
  vm.runInContext(ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText, ctx);
  const host = new ctx.Host();
  host.codexResourceDownloadingId = '';
  host.getUIContext = () => ({ getPromptAction: () => ({ showToast() {} }) });
  for (const raw of [missing, decode({ ...file, unavailableReason: 'outsideScope' }),
    decode({ ...file, resourceId: '  ' })]) await host.openCodexResource(raw);
  assert.deepEqual(calls, [], 'an unavailable inline link must not create a download');
  let opened = 0;
  Object.assign(host, { selectedCodexTaskId:'preview',codexChatPinnedToBottom:true,
    clearCodexResourceRequest(){}, pauseCodexChatFollowing(){}, preserveCodexHistoryReadingPosition(){},
    animateCodexFold(fn){opened++;fn();} });
  await host.openCodexResource(decode(file));
  assert.equal(host.codexViewerFollowThread,'preview','preserve the original task for the return from the reader');
  assert.equal(opened, 1, 'unknown file opens metadata without fetching bytes'); assert.deepEqual(calls, []);
  await host.openCodexResource(decode({...file,name:'code.log'}));
  await host.openCodexResource(decode({ ...file, name:'other.log', resourceId: 'r2' }));
  assert.deepEqual(calls, ['r1'], 'only the available, idle transfer starts');
}
checkInlineDispatch().then(() => console.log('PASS: ' + cases.length +
  ' states in both attachment cards, visualization actions, missing-file keys and inline dispatch')).catch(error => {
  console.error(error); process.exitCode = 1;
});
