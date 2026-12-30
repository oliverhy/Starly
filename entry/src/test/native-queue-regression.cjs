const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const page = fs.readFileSync(path.resolve(__dirname, '../main/ets/pages/Index.ets'), 'utf8');
const remote = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const storage = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/CodexUiStateStore.ets'), 'utf8');
const models = fs.readFileSync(path.resolve(__dirname, '../main/ets/model/CodexModels.ets'), 'utf8');
const names = ['codexStudioQueueItems','visibleStudioQueueItems','localSteerTargets',
  'openQueueEdit','queueEditSaving','queueEditBlock','saveQueueEdit','queueEditableFromMenu',
  'canControlQueueItem','clearQueueRetryConfirmation','resetQueueControls','finishQueueControl','submitQueueControl',
  'selectCodexDeliveryMode', 'isCodexQueueItemCancelable', 'pendingCodexQueueItems',
  'pendingCodexQueueLabel', 'cancelCodexQueueItemById', 'retryCodexQueueItemById', 'sendCodexCommand',
  'codexMessageDeliveryLabel', 'setCodexComposerFeedback', 'isCodexQueueItemContinuable', 'codexImagePeerOffline',
  'isCodexQueueItemSteerable', 'isCodexQueueItemRestorable', 'isCodexQueueItemRetryable', 'codexQueueMenuNeedsRetry',
  'clearCodexQueueContinueRequest', 'finishCodexQueueContinueRequest', 'continueCodexQueueItemById',
  'confirmCodexQueueReceipt', 'shouldShowStudioComposerFeedback'];
const methods = names.map(name => {
  const at = Math.max(page.indexOf(`  private ${name}(`), page.indexOf(`  private async ${name}(`));
  assert(at >= 0, name);
  return page.slice(at, page.indexOf('\n  private ', at + 1));
}).join('\n');
const actions = [];
let timerCounter = 0;
const timers = new Map();
const context = {
  setTimeout: callback => { timers.set(++timerCounter, callback); return timerCounter; },
  clearTimeout: id => timers.delete(id),
  CodexWireMessage: class {},
  remoteInputClient: {
  setDesktopStreaming: enabled => actions.push(`stream:${enabled}`),
  editCodexQueueItem: async (...args) => { actions.push(`edit:${args.join(':')}`); return true; },
  cancelCodexQueueItem: async id => { actions.push(`cancel:${id}`); return true; },
  retryCodexQueueItem: async id => { actions.push(`retry:${id}`); return true; },
  createRequestId: () => 'action-id',
  stopPendingGatewayRetry() {},
  continueCodexQueueItem: async (...args) => { actions.push(`continue:${args.join(':')}`); return true; },
  steerCodexQueueItem: async (...args) => { actions.push(`steer:${args.join(':')}`); return true; },
  requestCodexQueueSnapshot: async () => { actions.push('snapshot'); return true; },
  sendToCodex: async () => { actions.push('send'); return true; },
  sendImageToCodex: async () => { actions.push('send-image'); return true; }
} };
vm.createContext(context);
vm.runInContext(ts.transpileModule(`class Harness {${methods}}`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText + ';this.Harness=Harness;', context);
const versionAt = remote.indexOf('  private acceptQueueVersion(');
assert(versionAt >= 0);
const versionMethod = remote.slice(versionAt, remote.indexOf('\n  private ', versionAt + 1));
vm.runInContext(ts.transpileModule(`class VersionHarness {${versionMethod}}`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText + ';this.VersionHarness=VersionHarness;', context);
const continueAt = remote.indexOf('  async editCodexQueueItem(');
assert(continueAt >= 0);
const retryAt = remote.indexOf('  async retryCodexQueueItem(');
assert(retryAt > continueAt);
const continueMethod = remote.slice(continueAt, remote.indexOf('\n  async setCodexArchived(', continueAt + 1)) +
  remote.slice(retryAt,remote.indexOf('\n  }',retryAt)+4);
vm.runInContext(ts.transpileModule(`class TransportHarness {${continueMethod}}`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText + ';this.TransportHarness=TransportHarness;', context);
(async () => {
  const edited = {queueId:'key',threadId:'thread',text:'before',textRevision:4,
    state:'native_queued',canEditText:true,deliveryMode:'native_queue'};
  const d = Object.assign(new context.Harness(), {selectedCodexTaskId:'thread',isConnected:true,
    pendingQueueControls:[],codexQueueItems:[edited],codexMetricsComputerKey:()=>'pc',
    resetChatMessageMenu(){},codexComposerText:'unrelated draft'});
  d.openQueueEdit(edited);
  d.selectedCodexTaskId='other';
  d.saveQueueEdit('wrong');
  d.selectedCodexTaskId='thread';
  d.codexQueueItems=[{...edited,textRevision:5}];
  d.saveQueueEdit('stale');
  d.codexQueueItems=[{...edited,canEditText:false,state:'running'}];
  d.saveQueueEdit('too-late');
  assert.deepEqual(actions,[]);
  d.codexQueueItems=[edited];
  d.saveQueueEdit('new');
  d.saveQueueEdit('twice');
  assert.deepEqual(actions,['edit:thread:key:4:new:action-id']);
  assert.equal(d.codexComposerText,'unrelated draft');
  d.finishQueueControl('unrelated','ignored',false);
  assert.equal(d.queueEditSaving(),true);
  d.finishQueueControl('action-id','updated',false);
  assert.equal(d.queueEditing,undefined);
  assert.deepEqual(actions,['edit:thread:key:4:new:action-id','snapshot']);
  actions.length=0;
  const packets=[];
  const editor=Object.assign(new context.TransportHarness(),{connected:true,wireSession:'s',
    watchedThreadId:'thread',canSharePhoneDisplayName:()=>true,enqueueCodexRequest:async m=>{packets.push(m);return true;}});
  assert.equal(await editor.editCodexQueueItem('other','key',4,'new','id'),false);
  assert.equal(await editor.editCodexQueueItem('thread','key',4,' new ','id'),true);
  assert.equal(packets.length,1);
  assert.equal(packets[0].type,'codex_queue_edit');
  assert.equal(packets[0].text,'new');
  assert.equal(packets[0].textRevision,4);
  assert.equal(packets[0].syncSession,'s');
  assert(packets[0].expiresAt>Date.now());
  const h = new context.Harness();
  Object.assign(h, { selectedCodexTaskId: 'thread', selectedCodexActiveTurnId: '', isConnected: true, isCodexConversationOpen: true,
    pendingQueueControls:[],
    useTwoPaneCodexLayout: () => false, scheduleCodexUiStateSave: () => {},
    codexQueuePosition: item => item.position || 1, codexImagePicking: false, codexImages: [],pendingCodexSends:new Map(),
    codexQueueItems: [
      { queueId: 'submitting', threadId: 'thread', state: 'native_submitting', deliveryMode: 'native_queue', error: '' },
      { queueId: 'queued', threadId: 'thread', state: 'native_queued', deliveryMode: 'native_queue', position: 2, error: '' },
      { queueId: 'uncertain', threadId: 'thread', state: 'waiting_user', deliveryMode: 'native_queue', error: '结果不确定' },
      { queueId: 'other', threadId: 'other', state: 'native_queued', deliveryMode: 'native_queue' }
    ] });
  h.nativeSendBlocked=()=>false;
  h.selectCodexDeliveryMode('native_queue');
  assert.equal(h.codexDeliveryMode, 'native_queue');
  assert.deepEqual(Array.from(h.pendingCodexQueueItems(), item => item.queueId), ['submitting', 'queued', 'uncertain']);
  assert.equal(h.isCodexQueueItemCancelable(h.codexQueueItems[0]), true);
  assert.equal(h.pendingCodexQueueLabel(h.codexQueueItems[1]), '已入队 · 等待 Codex 执行 · 第 2 个');
  h.codexQueueItemForMessage = () => h.codexQueueItems[1];
  assert.equal(h.codexMessageDeliveryLabel({}), '已入队 · 等待 Codex 执行 · 第 2 个');
  h.codexQueueItems[1].error = '已入队，电脑正在使用此任务；请等待或在电脑查看';
  assert.equal(h.pendingCodexQueueLabel(h.codexQueueItems[1]), h.codexQueueItems[1].error);
  assert.equal(h.codexMessageDeliveryLabel({}), h.codexQueueItems[1].error);
  await h.cancelCodexQueueItemById('queued');
  await h.cancelCodexQueueItemById('queued');
  h.finishQueueControl('action-id','已取消',false);
  await h.cancelCodexQueueItemById('uncertain');
  h.finishQueueControl('action-id','已取消',false);
  h.codexQueueItems[2].state = 'unconfirmed';
  assert.equal(h.isCodexQueueItemCancelable(h.codexQueueItems[2]), false);
  assert(!h.pendingCodexQueueItems().some(item => item.queueId === 'uncertain'));
  h.codexQueueItemForMessage = () => h.codexQueueItems[2];
  assert.equal(h.codexMessageDeliveryLabel({}), '已关闭待确认 · 是否执行未知');
  await h.cancelCodexQueueItemById('other');
  await h.retryCodexQueueItemById('uncertain');
  h.codexImages = [{data:'data:image/png;base64,AA=='}];
  await h.sendCodexCommand('enter');
  assert.match(h.statusText, /更新 PC Bridge/);
  assert.equal(h.codexImages.length,1,'an old Bridge must leave the draft intact');
  assert.deepEqual(actions, ['stream:false', 'cancel:queued', 'cancel:uncertain']);
  const paused = h.codexQueueItems[2];
  Object.assign(paused, {state: 'waiting_user', startedAt: 0, error: '指令尚未提交'});
  h.codexQueueMenuId = paused.queueId;
  assert.equal(h.codexQueueMenuNeedsRetry(), false, 'no retry on an old/unknown receipt');
  await h.retryCodexQueueItemById(paused.queueId);
  assert.equal(actions.at(-1), 'cancel:uncertain');
  paused.canRetryNative = true;
  assert.equal(h.codexQueueMenuNeedsRetry(), true);
  paused.receiptTurnId='already-running';
  assert.equal(h.codexQueueMenuNeedsRetry(),false);
  assert.match(h.codexMessageDeliveryLabel({}),/不会重发/);
  paused.receiptTurnId='';
  h.nativeSendBlocked=()=>true;
  await h.retryCodexQueueItemById(paused.queueId);
  assert.notEqual(actions.at(-1),'retry:uncertain');
  h.nativeSendBlocked=()=>false;
  assert.match(h.codexMessageDeliveryLabel({}), /尚未提交/);
  await h.retryCodexQueueItemById(paused.queueId);
  assert.equal(actions.pop(), 'retry:uncertain');
  h.finishQueueControl('action-id','已重试',false);
  paused.startedAt = 123;
  assert.equal(h.codexQueueMenuNeedsRetry(), false);
  Object.assign(paused, {state: 'unconfirmed', canRetryNative: false});
  Object.assign(h, { codexQueueContinueItemId: '', codexQueueContinueRequestId: '',
    codexQueueContinueThreadId: '', codexQueueContinueTimer: -1 });
  const queued = h.codexQueueItems[1];
  const other = h.codexQueueItems[3];
  assert.equal(h.isCodexQueueItemContinuable(queued), false); // old Bridge, or not head
  Object.assign(queued, { canContinue: true, position: 1 });
  Object.assign(other, { canContinue: true, position: 1 });
  await h.continueCodexQueueItemById('other');
  await h.continueCodexQueueItemById('queued');
  await h.continueCodexQueueItemById('queued'); // while an action is in flight
  await h.cancelCodexQueueItemById('queued');
  assert.equal(actions.at(-1), 'continue:queued:thread:action-id:false');
  assert.equal(h.codexQueueContinueItemId, 'queued');
  h.finishCodexQueueContinueRequest('old-id', 'late response', false);
  assert.equal(h.codexQueueContinueItemId, 'queued');
  timers.get(h.codexQueueContinueTimer)();
  assert.equal(h.codexQueueContinueItemId, '');
  assert.match(h.codexComposerFeedback, /不会自动重发/);
  assert.deepEqual(actions.slice(3), ['continue:queued:thread:action-id:false', 'snapshot']);
  assert.equal(timers.size, 0);
  Object.assign(queued, { steerTurnId: '', canContinue: false, position: 2 });
  assert.equal(h.isCodexQueueItemSteerable(queued), false, 'older Bridge does not offer the new action');
  queued.steerTurnId = 'current-turn';
  h.selectedCodexActiveTurnId = 'current-turn';
  Object.assign(other, { steerTurnId: 'current-turn' });
  assert(h.isCodexQueueItemSteerable(queued), 'any verified original queue position can steer');
  const clone={...queued, queueId:'second', position:3, enqueuedAt:42, text:'again'};
  h.codexQueueItems.push(clone);
  h.codexComposerReceiptId='second';
  assert.equal(h.visibleStudioQueueItems()[0].queueId,'second');
  assert.equal(h.localSteerTargets({role:'user',id:'remote',text:'again'}).length,0);
  assert.equal(h.localSteerTargets({role:'user',id:'local-second'})[0].queueId,'second');
  h.codexQueueItems.pop();
  h.codexComposerReceiptId='';
  assert.match(page,/引导插队/);
  const beforeSteer = actions.length;
  await h.continueCodexQueueItemById('other', 'steer', 'current-turn');
  h.isSelectedCodexWaitingForAnswer=()=>true;
  await h.continueCodexQueueItemById('queued', 'steer', 'current-turn');
  assert.equal(actions.length,beforeSteer,'a question arriving between draw and tap blocks stale steering');
  h.isSelectedCodexWaitingForAnswer=()=>false;
  await h.continueCodexQueueItemById('queued', 'steer', 'old-turn');
  assert.equal(actions.length, beforeSteer, 'a stale button cannot retarget a new turn or another conversation');
  await h.continueCodexQueueItemById('queued', 'steer', 'current-turn');
  await h.continueCodexQueueItemById('queued', 'steer', 'current-turn');
  await h.cancelCodexQueueItemById('queued');
  assert.deepEqual(actions.slice(beforeSteer), ['steer:queued:thread:current-turn:action-id']);
  assert.equal(h.codexQueueActionKind, 'steer');
  h.finishCodexQueueContinueRequest('action-id', '已引导当前轮', false);
  assert.equal(h.codexQueueActionKind, '');
  Object.assign(queued, { state: 'waiting_user', steerTurnId: '', canRestoreToQueue: true });
  await h.continueCodexQueueItemById('queued', 'restore');
  assert.equal(actions.at(-1), 'continue:queued:thread:action-id:true');
  h.finishCodexQueueContinueRequest('action-id', '已放回队列', false);
  queued.canRestoreToQueue = false;
  await h.continueCodexQueueItemById('queued', 'restore');
  assert.equal(actions.at(-1), 'snapshot', 'an uncertain message offers no restore or automatic retry');
  h.pendingCodexSends = new Map();
  h.codexNewTaskMode = false;
  for (const early of [true,false]) {
    Object.assign(queued,{state:'native_queued',canContinue:true,position:1});
    await h.continueCodexQueueItemById('queued');
    if (!early) h.finishCodexQueueContinueRequest('action-id','已恢复会话，正在核对原指令',false);
    queued.state = 'running';
    h.confirmCodexQueueReceipt(queued);
    if (early) h.finishCodexQueueContinueRequest('action-id','已恢复会话，正在核对原指令',false);
    assert.equal(h.codexComposerFeedback,'');
    assert.equal(h.shouldShowStudioComposerFeedback(),false);
  }
  const tx = new context.TransportHarness();
  const envelopes = [];
  tx.enqueueCodexRequest = async envelope => { envelopes.push(envelope); return true; };
  await tx.continueCodexQueueItem('queued', 'thread', 'action-id');
  assert.deepEqual({ ...envelopes[0], expiresAt: undefined }, {
    type: 'codex_queue_continue', id: 'action-id', queueId: 'queued', threadId: 'thread', expiresAt: undefined
  });
  assert(envelopes[0].expiresAt > Date.now() && envelopes[0].expiresAt <= Date.now() + 45000);
  await tx.continueCodexQueueItem('queued', '', 'action-id');
  assert.equal(envelopes.length, 1);
  await tx.steerCodexQueueItem('queued', 'thread', '', 'steer-id');
  assert.equal(envelopes.length, 1);
  await tx.steerCodexQueueItem('queued', 'thread', 'current-turn', 'steer-id');
  assert.deepEqual({ ...envelopes[1], expiresAt: undefined }, {
    type: 'codex_queue_steer', id: 'steer-id', queueId: 'queued', threadId: 'thread',
    turnId: 'current-turn', expiresAt: undefined
  });
  assert(envelopes[1].expiresAt > Date.now() && envelopes[1].expiresAt <= Date.now() + 45000);
  await tx.continueCodexQueueItem('queued', 'thread', 'restore-id', true);
  assert.equal(envelopes[2].restoreQueuedItem, true);
  await tx.cancelCodexQueueItem(' queued ','cancel-id');
  await tx.retryCodexQueueItem(' paused ','retry-id');
  assert.deepEqual(envelopes.slice(3).map(m=>[m.type,m.id,m.queueId]),[
    ['codex_queue_cancel','cancel-id','queued'],['codex_queue_retry','retry-id','paused']]);
  for(const m of envelopes.slice(3)) assert(m.expiresAt > Date.now() && m.expiresAt <= Date.now()+10000);
  assert.match(models, /item\.canContinue = source\['canContinue'\] === true/);
  assert.match(page, /模型跟随电脑/);
  assert.match(page, /权限跟随电脑/);
  assert.match(remote, /deliveryMode === 'native_queue'/);
  assert.match(storage, /savedDeliveryMode === 'native_queue'/);
  assert.match(models, /deliveryMode = String\(source\['deliveryMode'\]/);
  const version = new context.VersionHarness();
  let recoveries = 0;
  Object.assign(version, { queueEpoch: '', queueRevision: 0, priorQueueEpochs: new Set(),
    requestCodexQueueSnapshot: async () => { recoveries += 1; return true; } });
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'a', queueRevision: 1 }, false), false);
  assert.equal(recoveries, 1); // A new epoch needs a full snapshot first.
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'a', queueRevision: 1 }, true), true);
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'a', queueRevision: 2 }, false), true);
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'a', queueRevision: 1 }, true), false);
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'a', queueRevision: 2 }, false), false);
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'a', queueRevision: 4 }, false), true);
  assert.equal(recoveries, 2); // A missing event triggers reconciliation.
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'b', queueRevision: 0 }, true), true);
  assert.equal(version.acceptQueueVersion({ queueEpoch: 'a', queueRevision: 5 }, true), false);
  for (const queueRevision of [-1, 1.5, 'NaN', undefined, null, Number.MAX_SAFE_INTEGER+1]) {
    assert.equal(version.acceptQueueVersion({queueEpoch:'corrupt',queueRevision},true),false);
    assert.equal(version.queueEpoch,'b','invalid metadata must not replace an established queue epoch');
  }
  assert.equal(version.acceptQueueVersion({},true),false,'a legacy snapshot cannot replace a versioned session');
  assert.equal(version.acceptQueueVersion({queueEpoch:'a',queueRevision:6},false),false);
  assert.equal(recoveries,2,'late events from a retired Bridge do not trigger another read');
  assert.equal(version.acceptQueueVersion({queueEpoch:'b',queueRevision:1},false),true);
  console.log('PASS: native queue, guarded continue/steer/restore, exact turn binding and expiring controls');
})().catch(error => { console.error(error); process.exitCode = 1; });
