const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const page = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const remote = fs.readFileSync(path.join(root, 'service/RemoteInputClient.ets'), 'utf8');
const read = (source, name) => {
  const i = Math.max(source.indexOf(`  private ${name}(`), source.indexOf(`  private async ${name}(`));
  assert(i >= 0, name);
  return source.slice(i, source.indexOf('\n  private ', i + 1));
};
const compile = source => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
function loadModel(name, models) {
  const exports = {};
  vm.runInNewContext(compile(fs.readFileSync(path.join(root, 'model', name + '.ets'), 'utf8')),
    { exports, Observed: value => value, require: id => { assert.equal(id, './CodexModels'); return models; } });
  return exports;
}
const models = loadModel('CodexModels');
let clock = 100000;
let timerId = 0;
const timers = new Map();
const actions = [];
let requestId = 0;
let deliver = () => Promise.resolve(false);
const connection = {
  createRequestId: () => `request-${++requestId}`,
  sendToCodex: (...args) => { actions.push(args); return deliver(...args); }
};
const context = {
  Date: class extends Date { static now(){return clock;} },
  setTimeout(fn, delay) { timers.set(++timerId, [clock + delay, fn]); return timerId; },
  clearTimeout(id) { timers.delete(id); },
  remoteInputClient: connection,
  ...loadModel('CodexComposerDrafts'),
  ...models, ...loadModel('CodexTimeline', models)
};
const pageMethods = [
  'refreshImageProgress', 'canSendRemoteCodexComposer', 'codexImagePeerOffline', 'imageProgressText',
  'sendCodexCommand', 'clearCodexImage', 'pendingCodexComposerDraft', 'setCodexComposerFeedback', 'markCodexSendRetryable',
  'focusCodexSendFeedback', 'scheduleCodexAcknowledgementCheck', 'receiptChannelOnline', 'syncCodexReceiptClocks',
  'reviewCodexReceipt', 'codexReceiptForReview',
  'clearAcknowledgedCodexComposer', 'clearPendingCodexAcknowledgement', 'confirmCodexQueueReceipt',
  'reconcileSelectedCodexQueueMessages', 'normalizedCodexQueueTimestamp', 'queueMessageFromItem',
  'codexQueueMatchesMessage', 'codexQueueMessageIndex',
  'isCodexQueueItemVisible', 'codexQueueItemForMessage', 'codexTimelineRows', 'showStudioQueuePrompt',
  'applyCodexQueueSnapshot', 'applyCodexQueueEvent', 'hasRunningCodexQueueItem', 'codexAttentionQueueItems',
  'pendingCodexQueueItems', 'codexStudioQueueItems', 'isCodexQueueItemCancelable'
];
const pendingClass = page.slice(page.indexOf('class PendingCodexSend'), page.indexOf('class PageRemoteListener'));
vm.createContext(context);
vm.runInContext(compile(`${pendingClass}
this.Page = class { ${pageMethods.map(name => read(page, name)).join('\n')} };
this.Remote = class { ${read(remote, 'enqueueCodexRequest')} };`), context);

function makePage() {
  return Object.assign(new context.Page(), {
    selectedCodexTaskId: 'thread-a', codexCommand: '请检查', nativeSendBlocked:()=>false,
    imageUploads:{references:()=>[],remove(){}},codexDrafts:new context.CodexComposerDrafts(),
    isConnected: true, codexNewTaskMode: false, codexImagePicking: false,
    codexImages: [], codexDeliveryMode: 'native_queue',
    selectedCodexModel: 'model-a', pendingCodexSends: new Map(), selectedCodexMessages: [],
    codexQueueItems: [], codexDetailVersion: 0, codexDesktopStreamText: '', cloneCodexMessage: item => ({ ...item }),
    arrivalIds: [],
    prepareCodexMessageArrival(ids) { this.arrivalIds.push(...ids); },
    appendPendingCodexMessage(text, image, id) {
      this.selectedCodexMessages.push({ id: `local-${id}`, text, deliveryState: 'sending', image });
    },
    updatePendingCodexMessage(id, state) {
      const item = this.selectedCodexMessages.find(x => x.id === `local-${id}`);
      if (item) item.deliveryState = state;
    },
    confirmPulses: 0,
    showCodexComposerConfirmation() { this.confirmPulses++; },
    async saveOpenCodexReceipts() { return true; },
    scheduleCodexAcknowledgementCheck(id) { this.scheduled = id; }
  });
}
function makeRemote(sendObject) {
  return Object.assign(new context.Remote(), {
    codexRequestGeneration: 1, routeGeneration: 1, controlChains: new Map(),
    controlSentAt: new Map(), sendObject
  });
}
function advance(ms) {
  clock += ms;
  for (const [id, [at, fn]] of timers) {
    if (at <= clock) { timers.delete(id); fn(); }
  }
}
const tick = () => new Promise(resolve => setImmediate(resolve));

(async () => {
  const desktop = makePage();
  desktop.codexDeliveryMode = 'desktop';
  const img = data => ({uri:data+'.jpg',data,size:1});
  desktop.codexImages = [img('one'), img('two')];
  const calls = [];
  connection.sendImageToCodex = async (...args) => {calls.push(args); return true;};
  await Promise.all([desktop.sendCodexCommand('enter'),desktop.sendCodexCommand('enter')]);
  assert.equal(calls.length,1);
  assert.equal(calls[0][2].join(','),'one,two');
  const original = calls[0].at(-2);
  assert.equal(calls[0].at(-1).length,0);
  desktop.codexImages = [...desktop.codexImages, img('three')];
  desktop.clearAcknowledgedCodexComposer(original);
  assert.equal(desktop.codexImages.length,3,'late receipt cannot clear a new selection');
  assert.equal(desktop.pendingCodexSends.size,0);
  const native=makePage();
  native.nativeQueueImages=true;
  native.codexImages=[img('red'),img('blue')];
  native.imageUploads.references=()=>undefined;
  await native.sendCodexCommand('enter');
  assert.equal(native.pendingCodexSends.size,0,'no partial image submit');
  calls.length=0;
  native.imageUploads.references=()=>['red-id','blue-id'];
  native.nativeSendBlocked=()=>true;
  await native.sendCodexCommand('enter');
  assert.equal(calls.length,0,'pending next-turn choice gates staged images and text');
  assert.equal(native.codexImages.length,2);
  assert.equal(native.codexCommand,'请检查');
  native.nativeSendBlocked=()=>false;
  await Promise.all([native.sendCodexCommand('enter'),native.sendCodexCommand('enter')]);
  assert.equal(calls.length,1);
  assert.equal(calls[0].at(-3),'native_queue');
  assert.equal(calls[0].at(-1).join(','),'red-id,blue-id');
  const nativeKey=calls[0].at(-2);
  const diskFull=makePage();
  diskFull.saveOpenCodexReceipts=async()=>false;
  await diskFull.sendCodexCommand('enter');
  assert.equal(diskFull.pendingCodexSends.size,0);
  assert.match(diskFull.codexComposerFeedback,/未发送/);
  assert.equal(actions.length,0,'do not send without a durable recovery ID');
  let checks=0;
  connection.requestCodexQueueReceipt=async(thread,id)=>{assert.equal(thread,'thread-a');assert(id);checks++;return false;};
  native.markCodexSendRetryable(nativeKey,'回执丢失');
  native.imageUploads.references=()=>['red-retry','blue-retry'];
  await native.sendCodexCommand('enter');
  assert.equal(calls.length,1,'lost native ACK must not resend, even with new upload IDs');
  assert.equal(checks,1);
  assert.match(native.codexComposerFeedback,/核对原指令.*不会重发/);
  assert.equal(native.codexImages.length,2);
  native.clearAcknowledgedCodexComposer(nativeKey);
  assert.equal(native.codexImages.length,0);
  assert.equal(native.pendingCodexSends.size,0);
  const reselect = makePage();
  const batch = () => ['red','blue'].map(name=>new context.CodexComposerImage(name,name,1));
  reselect.nativeQueueImages=true;
  reselect.codexImages=batch();
  await reselect.sendCodexCommand('enter');
  const firstPhotoKey=calls.at(-1).at(-2);
  reselect.codexImages=batch();
  await reselect.sendCodexCommand('enter');
  assert.equal(calls.at(-1).at(-2),firstPhotoKey,'same content is still deduplicated');
  reselect.clearAcknowledgedCodexComposer(firstPhotoKey);
  assert.equal(reselect.codexImages.length,2,'an old receipt cannot discard a re-selection of identical photos');
  reselect.imageUploads.progress=im=>im.uri==='red'?100:-2;
  reselect.refreshImageProgress();
  assert.equal(reselect.uploadProgress[reselect.codexImages[1].key],-1);
  assert.equal(reselect.canSendRemoteCodexComposer(),false,'no mixed reference and raw commit');
  requestId = 0;
  const h = makePage();
  const first = h.sendCodexCommand('enter');
  assert.match(h.codexComposerFeedback, /正在提交/, 'show feedback before network resolves');
  await h.sendCodexCommand('enter');
  assert.equal(actions.length, 1, 'double tap while in flight must not create another request');
  await first;
  assert.equal(h.scheduled,'request-1','uncertain transport result uses the same online clock');
  assert.equal(h.codexCommand, '请检查', 'socket rejection must preserve the draft');
  assert.equal(h.confirmPulses, 0, 'the success animation never follows an unconfirmed write');
  assert.match(h.codexComposerFeedback, /未确认提交成功.*不会重发/);
  h.markCodexSendRetryable('request-1','电脑尚未确认收到指令');
  deliver = () => Promise.resolve(true);
  h.selectedCodexModel = 'model-b'; // Remote settings may have changed while disconnected.
  await h.sendCodexCommand('enter');
  assert.equal(actions.length,1,'a missing receipt only schedules verification');
  assert.equal(checks,2);
  h.codexComposerFeedback = '';
  await h.sendCodexCommand('enter');
  assert.match(h.codexComposerFeedback, /未收到电脑回执.*不会重发/);
  assert.equal(actions.length, 1);
  h.confirmCodexQueueReceipt({ threadId: 'thread-b', queueId: 'request-1', state: 'queued' });
  assert.equal(h.codexCommand, '请检查', 'receipt for another thread must not consume the draft');
  h.codexCommand = '新的草稿';
  h.confirmCodexQueueReceipt({ threadId: 'thread-a', queueId: 'request-1', state: 'queued' });
  assert.equal(h.codexCommand, '新的草稿', 'late receipt must preserve edited drafts');
  assert.equal(h.confirmPulses, 0, 'confirmation cannot animate over a newer draft');
  assert.equal(h.pendingCodexSends.size, 0);

  const overlap = makePage();
  await overlap.sendCodexCommand('enter');
  const earlier = overlap.scheduled;
  overlap.codexCommand = '第二条';
  await overlap.sendCodexCommand('enter');
  const laterRequest = overlap.scheduled;
  overlap.markCodexSendRetryable(earlier, '旧消息超时');
  assert.match(overlap.codexComposerFeedback, /正在提交/);
  assert.equal(overlap.selectedCodexMessages[0].deliveryState, 'receipt_unknown');
  overlap.confirmCodexQueueReceipt({ threadId: 'thread-a', queueId: laterRequest, state: 'queued' });
  overlap.confirmCodexQueueReceipt({ threadId: 'thread-a', queueId: earlier, state: 'failed', error: '旧错误' });
  assert.equal(overlap.codexComposerReceiptId, laterRequest);
  assert.equal(overlap.codexComposerFeedbackError, false);
  assert.equal(overlap.pendingCodexSends.size, 0);

  const fast = makePage();
  let immediateReceipt;
  deliver = (...args) => {
    immediateReceipt = { threadId: 'thread-a', queueId: args.at(-1), state: 'queued',
      text: '请检查', enqueuedAt: Math.floor(clock / 1000) };
    fast.applyCodexQueueEvent(immediateReceipt);
    return Promise.resolve(true);
  };
  await fast.sendCodexCommand('enter');
  assert.equal(fast.codexCommand, '');
  assert.equal(fast.confirmPulses, 1, 'play the success feedback only for the matched receipt');
  assert.equal(fast.scheduled, undefined, 'early receipt cannot be overwritten by a later send result');
  assert.equal(fast.selectedCodexMessages.length, 1, 'only the receipt projects a bubble when it wins the race');
  assert.deepEqual(fast.arrivalIds, ['local-' + immediateReceipt.queueId]);
  fast.applyCodexQueueSnapshot([{ ...immediateReceipt }]);
  assert.deepEqual(fast.arrivalIds, ['local-' + immediateReceipt.queueId], 'a replay cannot play the entrance again');
  fast.statusText='当前任务正在等待回答';
  for (const state of ['failed','canceled','unconfirmed','delivered','waiting_user']) {
    fast.applyCodexQueueEvent({...immediateReceipt,queueId:'foreign',threadId:'thread-b',state,error:'other'});
    assert.equal(fast.statusText,'当前任务正在等待回答');
    assert.equal(fast.codexQueueItems.find(q=>q.queueId==='foreign').state,state,'keep the offscreen queue up to date');
  }

  const conversation = makePage();
  const canceled = [1, 2, 3].map(i => ({
    queueId: `old-${i}`, threadId: 'thread-a', state: 'canceled', text: '旧内容', enqueuedAt: 100 + i
  }));
  const actual = { id: 'codex-actual', role: 'user', text: '旧内容', timestamp: 101, deliveryState: '' };
  conversation.codexQueueItems = [...canceled, {
    queueId: 'new', threadId: 'thread-a', state: 'queued', text: '新指令', enqueuedAt: 500
  }];
  conversation.selectedCodexMessages = [
    actual, { id: 'local-old-1', deliveryState: 'queued' },
    { id: 'local-cache', deliveryState: 'canceled' }
  ];
  conversation.reconcileSelectedCodexQueueMessages();
  assert.deepEqual(Array.from(conversation.selectedCodexMessages, item => item.id), ['codex-actual', 'local-new']);
  assert.equal(conversation.codexQueueItemForMessage(actual), undefined,
    'a canceled send must not mark a real message with the same text as canceled');
  const edit = makePage();
  const queuedText = {queueId:'edit-a',threadId:'thread-a',state:'native_queued',text:'same',enqueuedAt:110};
  edit.codexQueueItems=[queuedText,{...queuedText,queueId:'edit-b'}];
  edit.reconcileSelectedCodexQueueMessages();
  edit.applyCodexQueueEvent({...queuedText,text:'updated',textRevision:1});
  assert.deepEqual(Array.from(edit.selectedCodexMessages,m=>[m.id,m.text]),
    [['local-edit-a','updated'],['local-edit-b','same']],'edit changes only the original echo with the exact ID');

  // Closing the confirmation UI is terminal for the receipt, not evidence the command ran.
  const thread = makePage();
  const old = { queueId: 'closed', threadId: 'thread-a', state: 'unconfirmed',
    deliveryMode: 'native_queue', text: '相同指令', enqueuedAt: 1700000000 };
  const waiting = { ...old, state: 'waiting_user' };
  const latest = Object.assign(new models.CodexMessage(), { id: 'latest', role: 'assistant',
    text: '最新回复', timestamp: old.enqueuedAt + 7 * 86400 });
  const ids = rows => Array.from(rows, m => m.id);
  // WAN: local echo 21:29:02 -> original client receipt -> history 21:29:11.
  const sentAt = 1797946142;
  const phone = { queueId:'phone-one',threadId:'thread-a',enqueuedAt:sentAt,
    text:'Orca 和 T3 Code 怎么改模型？',deliveryMode:'native_queue',state:'running',error:'' };
  const real = Object.assign(new models.CodexMessage(), {id:'real',turnId:'turn-a',role:'user',
    text:phone.text,timestamp:sentAt+9,aliases:['incoming-id']});
  const paintedUsers = p => Array.from(p.codexTimelineRows())
    .filter(row => row.kind === 'message' && row.items[0]?.role === 'user')
    .map(row => row.items[0].id);
  for (const state of ['queued','native_submitting','native_queued']) {
    const h = makePage();
    const item = models.parseCodexQueueItem({...phone,state});
    h.applyCodexQueueEvent(item);
    assert.deepEqual(paintedUsers(h),['local-phone-one']);
    h.codexChatPinnedToBottom = true;
    assert.equal(h.showStudioQueuePrompt(item),false,'a single visible prompt needs only controls');
    h.codexChatUserBrowsing = true;
    assert.equal(h.showStudioQueuePrompt(item),true);
    h.codexChatUserBrowsing = false;
    h.codexChatPinnedToBottom = false;
    h.selectedCodexMessages = [...h.selectedCodexMessages, real];
    assert.deepEqual(paintedUsers(h),['real'],state + ': never paint the echo on the first history frame');
    h.reconcileSelectedCodexQueueMessages();
    assert.deepEqual(paintedUsers(h),['real']);
    assert.deepEqual(ids(h.selectedCodexMessages),['local-phone-one','real'],'pending identity must survive');
    assert.equal(h.codexQueueItemForMessage(real),undefined,'never transfer a cancellation by text');
    assert.equal(h.codexStudioQueueItems()[0].queueId,item.queueId);
    h.applyCodexQueueSnapshot([{...item,state:'waiting_user'}]);
    assert.deepEqual(paintedUsers(h),['local-phone-one','real'],'an actionable problem must remain visible');
  }
  const beforeAck = makePage();
  const echo = {...real,id:'local-phone-one',turnId:'local-phone-one',deliveryState:'sending',timestamp:sentAt};
  beforeAck.selectedCodexMessages = [echo,real];
  beforeAck.pendingCodexSends.set(phone.queueId,{threadId:phone.threadId});
  assert.deepEqual(paintedUsers(beforeAck),['real']);
  assert(beforeAck.pendingCodexSends.has(phone.queueId),'the UI cannot acknowledge a pending send');
  for (const deliveryState of ['failed','receipt_unknown','checking_receipt','waiting_unlock']) {
    beforeAck.selectedCodexMessages = [{...echo,deliveryState},real];
    assert.deepEqual(paintedUsers(beforeAck),[echo.id,real.id]);
  }
  beforeAck.selectedCodexMessages = [echo,real,{...real,id:'second',turnId:'turn-b'}];
  assert.deepEqual(paintedUsers(beforeAck),[echo.id,real.id,'second']);
  beforeAck.selectedCodexMessages = [echo,{...real,timestamp:sentAt-5}];
  assert.deepEqual(paintedUsers(beforeAck),[echo.id,real.id]);
  const projected = (rows,queue) => {
    const swapped = new Set();
    const messages = models.codexVisibleTranscript(rows, 'thread-a', queue, swapped);
    return [ids(messages),[...swapped]];
  };
  const queued = {...phone,state:'native_queued'};
  const another = {...queued,queueId:'another'};
  assert.deepEqual(projected([echo,real],[queued,{...another,state:'completed'}]),[['real'],['real']]);
  assert.deepEqual(projected([echo,real],[queued,another]),[[echo.id,'real'],[]]);
  assert.deepEqual(projected([echo,real],[{...queued,receiptTurnId:'different-turn'}]),[[echo.id,'real'],[]]);
  assert.deepEqual(projected([echo,{...real,timestamp:sentAt+181}],[queued]),[[echo.id,'real'],[]]);
  assert.deepEqual(projected([echo,real],[{...queued,hasImage:true,imageCount:2}]),[[echo.id,'real'],[]]);
  const images = {...real,imageCount:2,images:['a','b']};
  assert.deepEqual(projected([echo,images],[{...queued,hasImage:true,imageCount:2}]),[['real'],['real']]);
  const secondEcho = {...echo,id:'local-another'};
  assert.deepEqual(projected([echo,real,secondEcho],[queued,another]),[[echo.id,'real',secondEcho.id],[]]);
  assert.deepEqual(projected([echo,real,secondEcho],[{...queued,receiptTurnId:'turn-a'},another]),
    [['real',secondEcho.id],['real']]);
  for (const withId of [false,true]) {
    const h = makePage();
    h.rememberCodexTaskStatus = () => {};
    const item = models.parseCodexQueueItem({...phone,deliveryConfirmed:true,receiptTurnId:withId?'turn-a':''});
    h.applyCodexQueueEvent({...item,state:'native_queued',receiptTurnId:''});
    h.selectedCodexMessages.push(real);
    h.applyCodexQueueEvent(item);
    h.applyCodexQueueSnapshot([item]);
    assert.deepEqual(ids(h.selectedCodexMessages),['real']);
    assert.equal(h.selectedCodexMessages[0].deliveryState,'running');
    assert.deepEqual(Array.from(h.selectedCodexMessages[0].aliases),['incoming-id']);
    assert.equal(h.codexStudioQueueItems().length,0);
    h.applyCodexQueueSnapshot([{...item,state:'completed'}]);
    assert.deepEqual(ids(h.selectedCodexMessages),['real']);
    assert.equal(h.selectedCodexMessages[0].deliveryState,'');
  }
  const delayed=makePage();
  delayed.applyCodexQueueSnapshot([{...phone,receiptTurnId:'turn-a'}]);
  delayed.selectedCodexMessages.push({...real,id:'other',turnId:'turn-b'});
  delayed.reconcileSelectedCodexQueueMessages();
  assert.deepEqual(ids(delayed.selectedCodexMessages),['local-phone-one','other']);
  delayed.selectedCodexMessages.push({...real,timestamp:sentAt+900});
  delayed.reconcileSelectedCodexQueueMessages();
  assert.deepEqual(ids(delayed.selectedCodexMessages),['other','real']);
  assert.equal(delayed.selectedCodexMessages[0].deliveryState,'');
  assert.equal(delayed.selectedCodexMessages[1].deliveryState,'running');
  thread.selectedCodexMessages = [latest];
  thread.applyCodexQueueSnapshot([waiting]);
  assert.deepEqual(ids(thread.selectedCodexMessages), ['latest', 'local-closed']);
  assert.equal(thread.isCodexQueueItemCancelable(thread.codexStudioQueueItems()[0]), true);
  thread.applyCodexQueueEvent(old);
  assert.deepEqual(ids(thread.selectedCodexMessages), ['latest'], 'close removes the existing local bubble');
  assert.equal(thread.codexStudioQueueItems().length, 0);
  assert.equal(thread.codexQueueItems[0].state, 'unconfirmed', 'do not rewrite the execution outcome');
  const closedVersion = thread.codexDetailVersion;
  const callsBeforeReplay = actions.length;
  thread.applyCodexQueueSnapshot([]);
  thread.applyCodexQueueSnapshot([old]);
  thread.applyCodexQueueSnapshot([old]);
  assert.deepEqual(ids(thread.selectedCodexMessages), ['latest'], 'reconnect and secondEcho snapshots must not resurrect it');
  assert.equal(thread.codexDetailVersion, closedVersion, 'a replay with no visible change does not refresh the thread');
  assert.equal(thread.codexComposerFeedback, undefined, 'replaying an old receipt must not open a fresh feedback card');
  assert.equal(actions.length, callsBeforeReplay, 'reconciliation never resends');

  const cachedLocal = thread.queueMessageFromItem(old);
  const actualSend = Object.assign(new models.CodexMessage(), { id: 'real-user', role: 'user',
    text: old.text, timestamp: old.enqueuedAt, deliveryState: 'unconfirmed', images: ['preview'] });
  const cached = [actualSend, latest, cachedLocal];
  // Even the first offline render must not append the old date/turn, before a queue snapshot arrives.
  thread.selectedCodexMessages = cached;
  assert.deepEqual(Array.from(thread.codexTimelineRows(), row => row.items[0].id), ['real-user', 'latest']);
  const restored = models.parseCodexThread(JSON.parse(JSON.stringify({ id: 'thread-a', messages: cached })));
  assert.deepEqual(ids(restored.messages), ['real-user', 'latest']);
  assert.equal(restored.messages[0].deliveryState, '');
  assert.deepEqual(Array.from(restored.messages[0].images), ['preview']);
  thread.codexQueueItems = [];
  thread.reconcileSelectedCodexQueueMessages();
  assert.deepEqual(ids(thread.selectedCodexMessages), ['real-user', 'latest']);
  assert.equal(thread.selectedCodexMessages[0].deliveryState, '', 'strip only the obsolete receipt from a real user message');
  thread.applyCodexQueueSnapshot([old, { ...waiting, threadId: 'other', queueId: 'foreign' }]);
  assert.equal(thread.codexQueueItemForMessage(actualSend), undefined, 'no badge or cancel menu by matching closed text');
  const current = { ...waiting, queueId: 'active-again', hasImage:true, imageCount:1 };
  thread.applyCodexQueueSnapshot([old, current]);
  assert.deepEqual(ids(thread.selectedCodexMessages), ['real-user', 'latest']);
  assert.equal(thread.selectedCodexMessages[0].deliveryState, 'waiting_user', 'closed snapshot cannot claim a real row ahead of an active receipt');
  assert.equal(thread.codexQueueItemForMessage(cachedLocal), undefined, 'a closed local ID cannot target a newer same-text send');
  assert.deepEqual(Array.from(thread.codexStudioQueueItems(), x => x.queueId), ['active-again']);
  assert.equal(thread.codexQueueItemForMessage(thread.selectedCodexMessages[0]).queueId, 'active-again');
  const offlinePending = { ...cachedLocal, id: 'local-unresolved', deliveryState: 'receipt_unknown' };
  const mixedCache = models.parseCodexThread({ messages: [cachedLocal, offlinePending, latest] });
  assert.deepEqual(ids(mixedCache.messages), ['local-unresolved', 'latest'], 'a missing acknowledgement is not a closed receipt');
  assert.equal(mixedCache.messages[0].deliveryState, 'receipt_unknown');
  // A fresh closure of the current send still has an honest receipt outside chat.
  thread.codexComposerReceiptId = current.queueId;
  thread.codexComposerFeedbackThreadId = 'thread-a';
  thread.applyCodexQueueEvent({ ...current, state: 'unconfirmed' });
  assert.match(thread.codexComposerFeedback, /已关闭待确认.*是否执行仍未知.*不会重发/);
  assert.deepEqual(ids(thread.selectedCodexMessages), ['real-user', 'latest']);

  const delivered = models.parseCodexQueueItem({...current, state:'unconfirmed', deliveryConfirmed:true});
  assert.equal(delivered.state, 'delivered');
  assert.equal(models.parseCodexQueueItem({...current, state:'unconfirmed'}).state, 'unconfirmed');
  const beforeReceipt = actions.length;
  thread.applyCodexQueueSnapshot([current]);
  assert.equal(thread.codexAttentionQueueItems().length, 1);
  thread.codexComposerReceiptId = current.queueId;
  thread.codexComposerFeedbackThreadId = 'thread-a';
  thread.applyCodexQueueEvent(delivered);
  assert.match(thread.codexComposerFeedback,/电脑已收到，未确认本轮完成/);
  thread.applyCodexQueueSnapshot([delivered]);
  assert.equal(thread.codexAttentionQueueItems().length, 0);
  assert.deepEqual(ids(thread.selectedCodexMessages), ['real-user', 'latest']);
  assert.equal(thread.selectedCodexMessages[0].deliveryState,'');
  assert.equal(thread.codexStudioQueueItems().length,0);
  assert.equal(actions.length, beforeReceipt, 'delivered does not trigger send, cancel, retry, or completion');

  const paired = makePage();
  const userRow = Object.assign(new models.CodexMessage(),{id:'two-pics',role:'user',text:'同文',
    timestamp:700,imageCount:2,images:[]});
  const imageItem = {threadId:'thread-a',queueId:'two',text:'同文',hasImage:true,imageCount:2,
    state:'native_queued',enqueuedAt:702};
  const textItem = {...imageItem,queueId:'zero',hasImage:false,imageCount:0,state:'waiting_user',enqueuedAt:700};
  paired.selectedCodexMessages = [latest,userRow];
  paired.applyCodexQueueSnapshot([textItem,imageItem]);
  assert.equal(paired.codexQueueItemForMessage(userRow)?.queueId,'two',
    'a nearer text-only receipt must not claim the image message');
  assert.equal(paired.queueMessageFromItem(imageItem).imageCount,2);
  assert.deepEqual(ids(paired.selectedCodexMessages),['latest','two-pics','local-zero']);
  assert.equal(paired.selectedCodexMessages[1].deliveryState,'native_queued');
  assert.equal(userRow.deliveryState,'','badge updates must not change the cached input');
  assert.equal(paired.selectedCodexMessages[0],latest,'streamed history is not cloned for queue badge changes');
  paired.codexQueueItems=[imageItem,{...imageItem,queueId:'two-again'}];
  assert.equal(paired.codexQueueItemForMessage(userRow),undefined,'ambiguous image sends have no guessed cancel target');

  const sameText = (id, timestamp) => Object.assign(new models.CodexMessage(),
    { id, role:'user', text:textItem.text, timestamp });
  const prior = sameText('prior',640);
  const recent = sameText('recent',701);
  const repeat = {...textItem,queueId:'repeat'};
  const later = makePage();
  later.selectedCodexMessages = [prior,recent];
  later.applyCodexQueueSnapshot([repeat]);
  assert.equal(later.codexQueueItemForMessage(prior),undefined,'old history must not expose cancel or steer');
  assert.equal(later.codexQueueItemForMessage(recent)?.queueId,'repeat');
  assert.deepEqual(Array.from(later.selectedCodexMessages, m => m.deliveryState),['','waiting_user']);
  const ambiguous = makePage();
  const sameSecond = sameText('second',700);
  ambiguous.selectedCodexMessages = [sameSecond,recent];
  ambiguous.applyCodexQueueSnapshot([repeat]);
  assert.deepEqual(ids(ambiguous.selectedCodexMessages),['second','recent','local-repeat']);
  assert.equal(ambiguous.codexQueueItemForMessage(sameSecond),undefined);
  assert.equal(ambiguous.codexQueueItemForMessage(recent),undefined);
  assert.equal(ambiguous.codexQueueItemForMessage(ambiguous.selectedCodexMessages[2])?.queueId,'repeat');
  ambiguous.applyCodexQueueSnapshot([repeat]);
  assert.deepEqual(ids(ambiguous.selectedCodexMessages),['second','recent','local-repeat']);
  const repeated = makePage();
  repeated.selectedCodexMessages = [recent];
  repeated.applyCodexQueueSnapshot([repeat,{...repeat,queueId:'again'}]);
  assert.deepEqual(ids(repeated.selectedCodexMessages),['recent','local-repeat','local-again']);
  assert.equal(repeated.codexQueueItemForMessage(recent),undefined);
  assert.equal(repeated.selectedCodexMessages[0].deliveryState,'');
  const recovered = makePage();
  recovered.selectedCodexMessages = [recent];
  recovered.applyCodexQueueSnapshot([{...repeat,state:'failed'}]);
  assert.equal(recovered.selectedCodexMessages[0].deliveryState,'failed');
  recovered.applyCodexQueueSnapshot([{...repeat,state:'completed'}]);
  assert.equal(recovered.selectedCodexMessages[0].deliveryState,'','successful retry clears the stale failure badge');
  for (const status of ['failed','native_queued','waiting_user','running']) {
    const reconnect = makePage();
    const stale = reconnect.queueMessageFromItem({...repeat,state:status});
    const uncertain = {...stale,id:'local-unknown',deliveryState:'receipt_unknown'};
    const sending = {...stale,id:'local-inflight',deliveryState:'sending'};
    reconnect.selectedCodexMessages = [stale,uncertain,sending];
    reconnect.reconcileSelectedCodexQueueMessages();
    assert.equal(reconnect.selectedCodexMessages.length,3,'offline preview cannot infer a missing queue item');
    reconnect.applyCodexQueueSnapshot([]);
    assert.deepEqual(ids(reconnect.selectedCodexMessages),['local-unknown','local-inflight']);
    reconnect.selectedCodexMessages = [stale,recent];
    reconnect.reconcileSelectedCodexQueueMessages();
    assert.deepEqual(ids(reconnect.selectedCodexMessages),['recent'],'opening another cached task cannot restore phantom queue items');
  }

  const offline = Object.assign(makePage(),{activeConnectionTransport:'gateway',selectedGatewayDeviceOnline:()=>false,
    codexImages:[{key:1,data:'small'}],uploadProgress:{1:100},nativeQueueImages:true});
  assert.equal(offline.canSendRemoteCodexComposer(),false);
  assert.equal(offline.imageProgressText(100),'等待电脑上线');
  assert.equal(offline.imageProgressText(-2),'等待电脑上线');
  await offline.sendCodexCommand('enter');
  assert.match(offline.codexComposerFeedback,/离线/);
  assert.equal(offline.pendingCodexSends.size,0);
  assert.equal(offline.codexImages.length,1);
  offline.codexImages=[];
  assert(offline.canSendRemoteCodexComposer(),'offline relay text queue must remain usable');
  {
    const original=deliver;
    const p=makePage();
    delete p.scheduleCodexAcknowledgementCheck; // exercise the real online grace window
    deliver=async()=>false;
    for(let i=0;i<32;i++) {
      p.codexCommand='uncertain '+i;
      await p.sendCodexCommand('enter');
    }
    assert.equal([...p.pendingCodexSends.values()].filter(x=>x.retryable).length,0);
    advance(4000);
    advance(16000);
    await tick();
    assert.equal([...p.pendingCodexSends.values()].filter(x=>x.retryable).length,32);
    advance(65*60000);
    p.applyCodexQueueSnapshot([]);
    const before=actions.length;
    deliver=async()=>true;
    p.selectedCodexTaskId='thread-b';
    p.codexCommand='new';
    await p.sendCodexCommand('enter');
    assert.equal(actions.length,before+1,'old uncertain sends do not consume active slots');
    p.confirmCodexQueueReceipt({queueId:actions.at(-1).at(-1),threadId:'thread-b',state:'queued'});
    p.selectedCodexTaskId='thread-a';
    p.codexCommand='uncertain 0';
    await p.sendCodexCommand('enter');
    assert.equal(actions.length,before+1,'no automatic replay of an old ambiguity');
    p.codexTasks=[];
    p.scheduleCodexUiStateSave=()=>{};
    const id=p.codexReceiptForReview().requestId;
    let choice=0;
    p.getUIContext=()=>({getPromptAction:()=>({showDialog:async()=>({index:choice})})});
    await p.reviewCodexReceipt();
    assert(p.pendingCodexSends.has(id));
    choice=1;
    await p.reviewCodexReceipt();
    assert(!p.pendingCodexSends.has(id));
    assert.equal(p.codexCommand,'uncertain 0');
    assert.equal(actions.length,before+1);
    const q=makePage();
    let tracked='';
    connection.trackUnsentCommand=k=>{tracked=k;};
    connection.takeUnsentCommand=k=>tracked===k;
    deliver=async()=>false;
    await q.sendCodexCommand('enter');
    assert.equal(q.pendingCodexSends.size,0,'a pre-dispatch rejection releases its slot');
    assert.equal(q.codexCommand,'请检查');
    deliver=async()=>{
      q.markCodexSendRetryable(tracked,'图片预上传失败');
      return false;
    };
    await q.sendCodexCommand('enter');
    assert.equal(q.pendingCodexSends.size,0);
    assert.match(q.codexComposerFeedback,/图片预上传失败.*尚未提交/);
    assert(!q.codexComposerFeedback.includes('沿用原编号'));
    const full=makePage();
    full.codexTasks=[];
    for (let i=0;i<128;i++) {
      full.pendingCodexSends.set('r'+i,{threadId:'other',requestId:'r'+i,retryable:true,
        startedAt:clock,attempt:1,text:String(i),images:[],timer:-1});
    }
    assert.equal(full.codexReceiptForReview(),undefined,'an unrelated error cannot point to a different task');
    const count=actions.length;
    await full.sendCodexCommand('enter');
    assert.equal(actions.length,count);
    assert.equal(full.codexReceiptForReview().requestId,'r0');
    const originalReceipt=full.pendingCodexSends.get('r0');
    full.getUIContext=()=>({getPromptAction:()=>({showDialog:async()=>{
      originalReceipt.attempt++;
      return {index:1};
    }})});
    await full.reviewCodexReceipt();
    assert.equal(full.pendingCodexSends.size,128,'dialog cannot drop a receipt for a newer attempt');
    assert.equal(full.codexCommand,'请检查');
    assert.equal(actions.length,count);
    delete connection.trackUnsentCommand;
    delete connection.takeUnsentCommand;
    deliver=original;
  }
  const bound=Object.assign(makeRemote(async()=>true),{stageEpoch:1,activeTransport:'gateway'});
  const image=bound.enqueueCodexRequest({type:'codex_image_send',imageStageIds:['a']});
  const create=bound.enqueueCodexRequest({type:'codex_create',imageTransferId:'a'});
  const text=bound.enqueueCodexRequest({type:'codex_send'});
  bound.stageEpoch++;
  assert.deepEqual(await Promise.all([image,create,text]),[false,false,true]);
  let wireCalls = 0;
  const withSwitch = makeRemote(async () => { wireCalls++; return true; });
  const crossing = withSwitch.enqueueCodexRequest({ type: 'codex_send' });
  withSwitch.routeGeneration++;
  assert.equal(await crossing, false);
  assert.equal(wireCalls, 0, 'a pending send must not run through a switched connection');
  const stalled = makeRemote(async () => {
    wireCalls++;
    return wireCalls === 1 ? new Promise(() => {}) : true;
  });
  const stalledSend = stalled.enqueueCodexRequest({ type: 'codex_send' });
  await tick();
  advance(8000);
  assert.equal(await stalledSend, false);
  assert.equal(await stalled.enqueueCodexRequest({ type: 'codex_send' }), true,
    'an unresolved socket send must not block later submissions');
  for (const type of ['codex_queue_cancel','codex_queue_retry','codex_interrupt','codex_archive','codex_rename','codex_goal_update']) {
    const log=[];
    const peer=makeRemote(async m=>{log.push(m.id);return m.id==='old'?new Promise(()=>{}):true;});
    const pending=peer.enqueueCodexRequest({type,id:'old'});
    await tick();
    const abandoned=peer.enqueueCodexRequest({type,id:'abandoned'});
    peer.routeGeneration++;
    advance(8000);
    await tick();
    const retry=peer.enqueueCodexRequest({type,id:'fresh'});
    await tick();
    assert.deepEqual(log,['old','fresh'],type+': do not revive a queued action on a replacement connection');
    assert.deepEqual(await Promise.all([pending,abandoned,retry]),[false,false,true]);
  }
  assert.match(page, /Image\(\$r\('app.media.codex_composer_send'\)\)[\s\S]{0,190}hitTestBehavior\(HitTestMode.None\)/);
  console.log('PASS: composer delivery and retries; closed confirmations stay out of live, replayed and cached history');
})().catch(error => { console.error(error); process.exitCode = 1; });
