// Real UI receipt selectors: queued is not running, and replay is not a new local send.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const page = fs.readFileSync(path.join(__dirname, '../main/ets/pages/Index.ets'), 'utf8');
const names = ['composerMaxHeight', 'pendingCodexQueueItems', 'isCodexQueueItemCancelable', 'codexStudioQueueItems',
  'codexStudioQueueTitle', 'codexStudioReceiptKey', 'codexStudioQueueHint', 'shouldShowStudioComposerFeedback',
  'setCodexComposerFeedback', 'confirmCodexQueueReceipt','isCodexQueueItemRetryable','isCodexQueueItemRestorable'];
const methods = names.map(name => {
  const at = page.indexOf('  private ' + name + '(');
  assert.ok(at >= 0, name);
  return page.slice(at, page.indexOf('\n  private ', at + 1));
});
const ctx = vm.createContext({});
vm.runInContext(ts.transpileModule('class Harness {' + methods.join('\n') + '}', {
  compilerOptions: { target: ts.ScriptTarget.ES2020 }
}).outputText + ';this.Harness=Harness;', ctx);
const h = Object.assign(new ctx.Harness(), { selectedCodexTaskId: 'thread', codexNewTaskMode: false, pendingQueueControls: [],
  codexComposerFeedbackThreadId: 'thread', codexComposerFeedback: '电脑已确认收到指令',
  codexComposerReceiptId: 'local', pendingCodexSends: new Map() });
const make = (id, state, position=0, threadId='thread') => ({ queueId: id, threadId, text: id,
  position, enqueuedAt: 300, canContinue: false, state, deliveryMode: 'native_queue', error: '' });
const running = make('older', 'running'), local = make('local','native_queued',1);
h.codexQueueItems = [make('other','queued',1,'elsewhere'), running, make('canceled','canceled'),
  make('later','native_queued',2), local, make('done','completed')];
assert.deepEqual(Array.from(h.codexStudioQueueItems(), x=>x.queueId), ['local','later','older']);
assert.equal(h.codexStudioQueueTitle(local),'已入队 · 第 1 位');
assert.equal(h.codexStudioQueueTitle({...local,position:0}),'已入队'); // no invented queue position
assert.equal(h.codexStudioQueueTitle(make('pre','native_submitting')),'电脑已接收 · 等待 Codex 入队');
assert.equal(h.codexStudioQueueTitle({...local,verifying:true}),'正在核对');
assert.match(h.codexStudioQueueHint({...local,verifying:true,error:'已入队'}),/核对.*不会重发/);
assert.notEqual(h.codexStudioReceiptKey(local),h.codexStudioReceiptKey({...local,verifying:true}));
assert.equal(h.codexStudioQueueTitle(running),'正在执行');
assert.match(h.codexStudioQueueTitle(make('local-only','queued')), /尚未提交/);
const paused = {...make('ambiguous','waiting_user'), startedAt:0};
assert.match(h.codexStudioQueueTitle(paused), /未知.*不会重发/);
assert.match(h.codexStudioQueueTitle({...paused,canRetryNative:true}), /可安全重试/);
assert.match(h.codexStudioQueueTitle({...paused,canRetryNative:true,startedAt:1}), /未知/);
assert.equal(h.codexStudioQueueHint({...local,error:'桌面会话未加载'}),'桌面会话未加载');
assert.notEqual(h.codexStudioReceiptKey(local),h.codexStudioReceiptKey({...local,canContinue:true}));
assert.equal(h.shouldShowStudioComposerFeedback(),false); // one receipt, not both card and text
h.confirmCodexQueueReceipt(make('old','failed'));
h.confirmCodexQueueReceipt(make('local','completed',0,'elsewhere'));
assert.equal(h.codexComposerFeedback,'电脑已确认收到指令');
h.confirmCodexQueueReceipt(make('local','completed'));
assert.equal(h.codexComposerFeedback,'这条指令已完成');
h.confirmCodexQueueReceipt(make('local','failed')); // replay no longer owns the receipt
assert.equal(h.codexComposerFeedback,'这条指令已完成');
assert.equal(h.shouldShowStudioComposerFeedback(),true);
h.codexComposerReceiptId='local';
h.confirmCodexQueueReceipt(make('local','unconfirmed'));
assert.match(h.codexComposerFeedback,/是否执行仍未知/);
h.selectedCodexTaskId='other';
assert.equal(h.shouldShowStudioComposerFeedback(),false);
const composer = page.slice(page.indexOf('  buildCodexRemoteComposer()'),page.indexOf('  buildCodexAttachmentMenu()'));
assert(composer.indexOf('TextArea(') < composer.indexOf('this.buildStudioDeliveryBadge()'));
// In non-inline ArkUI text areas maxLines clips the document instead of
// limiting the viewport. Keep both long-draft surfaces scrollable.
const deep = fs.readFileSync(path.join(__dirname, '../main/ets/component/DeepSeekWorkspace.ets'), 'utf8');
for (const source of [composer, deep]) {
  const field = source.slice(source.indexOf('TextArea(')).split('.onChange(')[0];
  assert.match(field, /constraintSize\([\s\S]*maxHeight: this\.composerMaxHeight/);
  assert.match(field, /barState\(BarState.Auto\)/);
  assert.match(field, /wordBreak\(WordBreak.BREAK_WORD\)/);
  assert.doesNotMatch(field, /\.(?:maxLines|height|textOverflow)\(/);
}
Object.assign(h, {layoutViewportHeight: 800, keyboardInset: 0});
const closed = h.composerMaxHeight(false);
assert(closed > 112 && closed < 400);
h.keyboardInset = 320;
assert(h.composerMaxHeight(false) < closed);
assert(h.composerMaxHeight(true) < h.composerMaxHeight(false));
h.layoutViewportHeight = 400;
assert(h.composerMaxHeight(true) >= 40);
h.keyboardInset = 0;
h.layoutViewportHeight = 800;
assert.equal(h.composerMaxHeight(false), closed);
for (const token of ['后台创建','原生队列','CDP 桌面','桌面输入','后台发送','模型跟随电脑','权限跟随电脑',
  'sendRemoteCodexComposer()', 'toggleCodexVoiceInput()', 'stopCodexTask()', 'buildCodexAttachmentMenu'])
  assert(composer.includes(token),token);
assert.doesNotMatch(composer,/模拟开始|模拟完成|模拟发送/);
console.log('PASS: studio composer real modes, multi-receipt isolation/ordering, no fabricated execution or stale completion');
