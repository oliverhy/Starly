const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const root = path.resolve(__dirname, '../main/ets');
const page = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const client = fs.readFileSync(path.join(root, 'service/RemoteInputClient.ets'), 'utf8');
const store = fs.readFileSync(path.join(root, 'service/CodexUiStateStore.ets'), 'utf8');
const bridge = fs.readFileSync(path.resolve(__dirname, '../../../pc/codex_cdp.py'), 'utf8');
const extract = (name, isAsync = false) => {
  const start = page.indexOf(`  private ${isAsync ? 'async ' : ''}${name}(`);
  assert(start >= 0, name);
  const end = page.indexOf('\n  private ', start + 1);
  return page.slice(start, end);
};
const compile = source => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
let enabled = false;
let retryCount = 0;
const context = { console, exports: {}, Observed: value => value, remoteInputClient: {
  createRequestId: () => 'control-id', stopPendingGatewayRetry(){},
  setDesktopStreaming(value) { enabled = value; },
  async retryCodexQueueItem() { retryCount++; return true; }
} };
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexTimeline.ets'), 'utf8')), context);
const { buildCodexTimeline, applyCodexDesktopPreview } = context.exports;
const timers = new Map();
let timerId = 0;
Object.assign(context,{setTimeout(fn,ms){fn.ms=ms;timers.set(++timerId,fn);return timerId;},clearTimeout(id){timers.delete(id);}});
vm.runInContext(compile(`class Harness {
  ${extract('applyCodexThreadDetail')}
  ${extract('holdCodexDesktopPreview')}
  ${extract('selectCodexDeliveryMode')}
  ${extract('isCodexQueueItemRetryable')}
  ${extract('canControlQueueItem')}
  ${extract('clearQueueRetryConfirmation')}
  ${extract('finishQueueControl')}
  ${extract('submitQueueControl',true)}
  ${extract('retryCodexQueueItemById', true)}
}`) + ';this.Harness=Harness;', context);
const h = new context.Harness();
{
  const screen = Object.assign(new context.Harness(), {selectedCodexTaskId:'t',isCodexConversationOpen:true,
    codexDeliveryMode:'cdp',codexDesktopStreamText:'',codexDesktopPreviewExpiry:-1});
  const show = (text,id='t')=>screen.applyCodexThreadDetail({id,updateMode:'desktop_stream',messages:[{text}]});
  show('进行中');
  show('');
  show('');
  assert.equal(screen.codexDesktopStreamText,'进行中');
  assert.equal(timers.size,1);
  const missed = timers.get(screen.codexDesktopPreviewExpiry);
  assert(missed.ms>2000 && missed.ms<4000,'an empty desktop poll must survive Bridge error backoff');
  show('进行中','other');
  assert.equal(timers.size,1);
  show('进行中');
  assert.equal(timers.size,0,'an identical preview after a missed poll cancels expiry');
  show('');
  screen.holdCodexDesktopPreview(true);
  assert.equal(timers.size,1);
  const completed = timers.get(screen.codexDesktopPreviewExpiry);
  assert.equal(completed.ms,1200,'an actual turn completion keeps the short handoff');
  missed();
  assert.equal(screen.codexDesktopStreamText,'进行中','an obsolete timeout cannot clear a resumed preview');
  for (const fn of timers.values()) fn();
  assert.equal(screen.codexDesktopStreamText,'','a lost preview cannot become permanent history');
}
Object.assign(h, { codexImages: [], codexDesktopStreamText: '', codexDeliveryMode: 'background',
  selectedCodexMessages: [], selectedCodexTaskId: 'a', isCodexConversationOpen: true,
  isConnected:true,pendingQueueControls:[],
  codexQueueRetryConfirmId: '', codexQueueItems: [], useTwoPaneCodexLayout: () => false,
  scheduleCodexUiStateSave() {} });
h.selectCodexDeliveryMode('cdp');
assert.equal(h.codexDeliveryMode, 'cdp');
assert.equal(enabled, true);
const saved = { id: 'm1', role: 'assistant', images: [], resources: [],
  text: '检查文件' };
h.selectedCodexMessages = [{ id: 'u', role: 'user', text: '问题' }, saved];
const project = live => applyCodexDesktopPreview(buildCodexTimeline(h.selectedCodexMessages, ''), live);
let rows = project(saved.text + ' 后续内容');
assert.equal(rows.length, 2, 'a short native reply and desktop preview must not appear twice');
assert.equal(rows[1].key, 'message-m1');
assert.equal(rows[1].previewText, saved.text + ' 后续内容');
assert.equal(saved.text, '检查文件', 'preview must not alter cached body');
assert.equal(project('检查')[1].previewText, '');
assert.equal(project('与正式消息不匹配').length, 2);
saved.resources.push({ kind: 'file' });
assert.equal(project(saved.text + ' 后续内容')[1].previewText, '', 'keep attached source content authoritative');
h.selectedCodexMessages.push({ id: 'local-queued', role: 'user', text: '排队消息' });
assert.equal(project(saved.text).length, 3, 'an optimistic local row is not a new authoritative turn');
h.selectedCodexMessages = [{ id: 'u2', role: 'user', text: '新的已确认问题' }];
assert.equal(project('仍未收到正式消息')[1].kind, 'preview');
h.selectedCodexMessages.push({id:'local-queued',role:'user',deliveryState:'native_queued',text:'稍后处理'});
assert.deepEqual(Array.from(project('流式预览'),row=>row.key),['message-u2','desktop-live-preview','message-local-queued'],
  'the preview stays above explicitly queued prompts');
h.selectedCodexMessages.at(-1).deliveryState='sending';
assert.equal(project('新一轮')[2].kind,'preview','a newly sent prompt is not a confirmed queue entry');
h.codexDesktopStreamText = 'pending desktop preview';
h.selectCodexDeliveryMode('background');
assert.equal(enabled, false);
assert.equal(h.codexDesktopStreamText, '');
assert(client.includes("type === 'codex_desktop_stream'"));
assert(client.includes("threadId !== this.watchedThreadId"));
assert(store.includes("savedDeliveryMode === 'cdp'"));
assert(!bridge.includes('codex://'));
assert(!bridge.includes('Page.navigate'));
(async () => {
  h.codexQueueItems = [{ queueId: 'q', threadId: 'a', state: 'waiting_user', error: '发送结果不确定' }];
  await h.retryCodexQueueItemById('q');
  assert.equal(retryCount, 0);
  assert.equal(h.codexQueueRetryConfirmId, 'q');
  timers.get(h.codexQueueRetryConfirmTimer)();
  assert.equal(h.codexQueueRetryConfirmId,'');
  await h.retryCodexQueueItemById('q');
  h.codexQueueItems[0].error='发送结果不确定，电脑端可能已点击';
  await h.retryCodexQueueItemById('q');
  assert.equal(retryCount,0,'changed warning needs fresh confirmation');
  await h.retryCodexQueueItemById('q');
  assert.equal(retryCount, 1);
  await h.retryCodexQueueItemById('q');
  assert.equal(retryCount,1);
  console.log('PASS: CDP mode persistence, opted-in stream, duplicate suppression and uncertain-send confirmation');
})().catch(error => { console.error(error); process.exitCode = 1; });
