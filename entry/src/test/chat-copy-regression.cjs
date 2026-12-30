// Run the native page and selection callbacks with a deterministic clipboard.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = name => fs.readFileSync(path.join(__dirname, '../main/ets', name + '.ets'), 'utf8');
const page = source('pages/Index');
const panel = source('component/ChatCopySelection');
const dsh = source('component/DeepSeekWorkspace');
const detail = source('component/CodexActivityDetailPanel');
const compile = input => ts.transpileModule(input, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const models = { exports: {} };
vm.runInNewContext(compile(source('model/CodexModels')), models);
const markdown = { exports: {}, require: () => models.exports };
vm.runInNewContext(compile(source('model/CodexMarkdown')), markdown);
function extract(file, names) {
  return names.map(name => {
    const start = file.search(new RegExp('^  (?:private )?(?:async )?' + name + '\\(', 'm'));
    assert(start >= 0, name);
    return file.slice(start, file.indexOf('\n  }', start) + 4);
  }).join('\n');
}
const actions = [], clipboard = [], timers = new Map();
let timerId = 0;
const context = {
  ...models.exports, ...markdown.exports,
  setTimeout(fn) { timers.set(++timerId, fn); return timerId; },
  clearTimeout(id) { timers.delete(id); },
  MenuPolicy: { HIDE: 1 },
  pasteboard: {
    MIMETYPE_TEXT_PLAIN: 'text/plain', ShareOption: { LOCALDEVICE: 'local' },
    createData(mime, text) {
      return { text, mime, getProperty: () => ({}), setProperty(p) { this.scope = p.shareOption; } };
    },
    getSystemPasteboard() { return { setData: async data => { clipboard.push(data); } }; }
  }
};
function tick() {
  for (const [id, fn] of [...timers]) { timers.delete(id); fn(); }
}
const pageMethods = extract(page, ['openCodexQueueMenu', 'openChatMessageMenu', 'resetChatMessageMenu',
  'closeCodexQueueMenu', 'copyChatMenuMessage', 'selectChatMenuMessage', 'copyCodexMessage',
  'codexMenuCanCancel', 'codexQueueItemForMessage', 'isCodexQueueItemCancelable',
  'codexQueueMenuNeedsRetry', 'isCodexQueueItemRetryable', 'normalizedCodexQueueTimestamp',
  'isCodexQueueItemVisible', 'codexQueueMatchesMessage', 'codexQueueMessageIndex',
  'clearQueueRetryConfirmation', 'cancelCodexQueueFromMenu', 'retryCodexQueueFromMenu', 'onBackPress']);
const selectionMethods = extract(panel, ['updateSelection','insidePair','selectAll','copySelected']);
vm.runInNewContext(compile('class Page {' + pageMethods + '}\nclass Selection {' + selectionMethods +
  '}\nthis.Page=Page;this.Selection=Selection;'), context);
const h = Object.assign(new context.Page(), {
  selectedCodexTaskId: 'task', codexQueueItems: [], keyboardInset: 0,
  layoutViewportWidth: 360, layoutViewportHeight: 780,
  triggerCodexTaskMenuHaptic() {},
  getUIContext: () => ({ getPromptAction: () => ({ showToast() {} }) }),
  retryCodexQueueItemById: id => actions.push('retry:' + id),
  cancelCodexQueueItemById: id => actions.push('cancel:' + id)
});
const finger = { fingerList: [{globalX: 350, globalY: 760}] };
const message = (role, text) => Object.assign(new models.exports.CodexMessage(), { id: 'm', role, text });
const selection = (text, onConfirm) => Object.assign(new context.Selection(), {
  text, start: 0, end: 0, copying: false, visible: true,
  controller: { setTextSelection: (start, end) => { assert.equal(start, 0); assert.equal(end, text.length); } },
  onConfirm, onDismiss() { this.visible = false; }
});

(async () => {
  const raw = '  这是我的指令\n\n    print(4)  ';
  h.openCodexQueueMenu(message('user', raw), finger);
  tick();
  assert.equal(h.chatMenuText, raw);
  assert(!h.codexMenuCanCancel());
  assert(!h.codexQueueMenuNeedsRetry());
  assert(h.codexQueueMenuX + 154 <= 360 && h.codexQueueMenuY + 106 <= 780);
  h.copyChatMenuMessage();
  assert.equal(clipboard[0].text, raw);
  assert.equal(clipboard[0].scope, 'local');
  assert.equal(clipboard[0].mime, 'text/plain');
  const stream = { text: '一段🧪:codex-annotation{index="1"}\n\n    两段' };
  const reply = message('assistant', '旧内容');
  h.openCodexQueueMenu(reply, finger, '桌面旧预览', stream);
  tick(); // Reopening supersedes the old close timer.
  assert.equal(h.chatMenuText, '一段🧪\n\n    两段');
  h.selectChatMenuMessage();
  stream.text += ' 此时有新的增量';
  assert(h.chatSelectionOpen);
  assert.equal(h.chatMenuText, '一段🧪\n\n    两段');
  assert(!h.codexMenuCanCancel());
  const panelCopy = selection(h.chatMenuText, value => h.copyCodexMessage(value));
  panelCopy.updateSelection(-1, -1);
  await panelCopy.copySelected();
  assert.equal(clipboard.length, 1, 'empty selection never falls back to copying the whole message');
  panelCopy.updateSelection(h.chatMenuText.length, 3);
  await panelCopy.copySelected();
  assert.equal(clipboard.at(-1).text, '🧪\n\n    两段');
  assert(!panelCopy.visible);
  assert(h.onBackPress());
  assert(!h.chatSelectionOpen && !h.chatMenuText);
  h.openCodexQueueMenu(reply, finger, '正在预览');
  tick();
  assert.equal(h.chatMenuText, '正在预览');
  assert(h.onBackPress());
  tick();
  assert.equal(h.chatMenuText, '');
  const asset = message('assistant', '');
  asset.resources = [{ title: '附件标题', url: 'not-shown', resourceId: 'not-shown' }];
  h.openCodexQueueMenu(asset, finger);
  assert.equal(h.chatMenuText, '附件标题');
  h.resetChatMessageMenu();
  h.openChatMessageMenu(' \n ', finger);
  assert.equal(timers.size, 0);

  const item = { queueId: 'a', threadId: 'task', state: 'waiting_user', text: raw,
    deliveryMode: 'native_queue', startedAt: 0, canRetryNative: true };
  h.codexQueueItems = [{...item, queueId: 'other'}, item];
  const echo = {...message('user',raw),id:'local-a'};
  h.openCodexQueueMenu(echo, finger);
  tick();
  assert(h.codexMenuCanCancel() && h.codexQueueMenuNeedsRetry());
  assert.equal(h.codexQueueMenuId,'a');
  h.selectChatMenuMessage();
  assert.equal(h.codexQueueMenuId, '');
  assert.equal(h.chatMenuText, raw);
  h.resetChatMessageMenu();
  h.openCodexQueueMenu(echo, finger);
  tick();
  h.copyChatMenuMessage();
  tick();
  assert.deepEqual(actions, [], 'copy never cancels or retries');
  h.openCodexQueueMenu(echo, finger);
  tick();
  await h.retryCodexQueueFromMenu();
  tick();
  h.openCodexQueueMenu(echo, finger);
  tick();
  await h.cancelCodexQueueFromMenu();
  tick();
  assert.deepEqual(actions, ['retry:a', 'cancel:a']);
  h.openCodexQueueMenu(echo, finger);
  tick();
  item.state = 'running';
  assert(!h.codexMenuCanCancel(), 'a live queue update must remove stale cancellation');
  assert.equal(h.chatMenuText, raw);
  h.resetChatMessageMenu();
  assert.equal(timers.size, 0);

  const copied = [];
  const choose = selection('🙂甲 乙\n\t丙', async value => { copied.push(value); return true; });
  choose.updateSelection(0, 1);
  await choose.copySelected();
  assert.deepEqual(copied, ['🙂']);
  const failed = selection(' a\n  b  ', async () => false);
  failed.selectAll();
  assert.equal(failed.start, 0);
  assert.equal(failed.end, failed.text.length);
  await failed.copySelected();
  assert(failed.visible && !failed.copying, 'a clipboard error should not dismiss the selection');
  const huge = '段落\n'.repeat(40000) + '结尾';
  const all = selection(huge, async value => { copied.push(value); return true; });
  all.selectAll();
  await all.copySelected();
  assert.equal(copied.at(-1), huge);
  assert(page.includes("buildChatMenuAction('复制'") && page.includes("buildChatMenuAction('选择性复制'"));
  assert.equal((page.match(/this\.buildChatMessageOverlay\(\)/g)||[]).length, 2, 'wide and phone layouts');
  assert(page.includes('this.openCodexQueueMenu(message, event, previewText, stream)'));
  assert(page.includes('this.openChatMessageMenu(item.text, event, item)'));
  assert(page.includes("this.openChatMessageMenu(formatCodexMessageForDisplay('assistant', row.liveText?.text"));
  assert(dsh.includes('this.onMessageHold(this.live, event)') && dsh.includes('this.onMessageHold(formatCodexMessageForDisplay'));
  assert(detail.includes("this.lines.join('\\n')"));
  assert(panel.includes('.onTextSelectionChange(') && panel.includes('.copyOption(CopyOptions.LocalDevice)'));
  assert(!/TextArea\(|TextInput\(|remoteInputClient/.test(panel));
  console.log('PASS: long-press, snapshot, local copy, native range, stream, queue and dismissal');
})().catch(error => { console.error(error); process.exitCode = 1; });
