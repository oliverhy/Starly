// Exercise the queue and status helpers used by the conversation controls.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/pages/Index.ets'), 'utf8');
const names = ['isCodexQueueItemCancelable', 'pendingCodexQueueItems', 'pendingCodexQueueLabel',
  'canControlQueueItem','clearQueueRetryConfirmation','resetQueueControls','finishQueueControl','submitQueueControl',
  'cancelCodexQueueItemById', 'isCodexQueueItemRetryable', 'retryCodexQueueItemById', 'codexDetailStatusLabel'];
const methods = names.map(name => {
  const start = source.indexOf(`  private ${name}(`);
  const asyncStart = source.indexOf(`  private async ${name}(`);
  const at = start >= 0 ? start : asyncStart;
  assert(at >= 0, name);
  return source.slice(at, source.indexOf('\n  private ', at + 1));
}).join('\n');
const actions = [];
let seq = 0;
const timers = new Map(), stopped = [];
const context = { setTimeout(fn){timers.set(++seq,fn);return seq;},clearTimeout(id){timers.delete(id);},
  remoteInputClient: {
  createRequestId:()=> 'control-'+(++seq),
  stopPendingGatewayRetry(id){stopped.push(id);},
  requestCodexQueueSnapshot:async()=>{actions.push('refresh');return true;},
  cancelCodexQueueItem: async id => { actions.push(`cancel:${id}`); return true; },
  retryCodexQueueItem: async id => { actions.push(`retry:${id}`); return true; }
} };
vm.createContext(context);
vm.runInContext(ts.transpileModule(`class Harness {${methods}}`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText + ';this.Harness=Harness;', context);
(async () => {
  const h = new context.Harness();
  Object.assign(h, { selectedCodexTaskId: 'task-1', isConnected: true, codexAvailable: true,
    pendingQueueControls:[], setCodexComposerFeedback(_thread,text){this.feedback=text;},
    codexQueueItems: [
      { queueId: 'a', threadId: 'task-1', state: 'queued', position: 1 },
      { queueId: 'b', threadId: 'task-1', state: 'waiting_user', error: '请解锁' },
      { queueId: 'c', threadId: 'task-2', state: 'queued' },
      { queueId: 'd', threadId: 'task-1', state: 'running' }
    ], codexQueuePosition: item => item.position || 1,
    isSelectedCodexRunning: () => false,
    resolvedCodexStatus: (_id, status) => status,
    selectedCodexStatus: 'interrupted', codexDetailLoading: false, codexHistoryReady: true });
  assert.deepEqual(Array.from(h.pendingCodexQueueItems(), item => item.queueId), ['a', 'b']);
  assert.equal(h.pendingCodexQueueLabel(h.codexQueueItems[1]), '请解锁');
  assert.equal(h.codexDetailStatusLabel(), '已中断');
  h.codexAvailable = false;
  assert.equal(h.codexDetailStatusLabel(), '状态待同步');
  h.codexAvailable = true;
  await h.cancelCodexQueueItemById('a');
  await h.retryCodexQueueItemById('b');
  await h.cancelCodexQueueItemById('c'); // Never operate on another task.
  await h.cancelCodexQueueItemById('d'); // Never cancel a running item as queued.
  await h.retryCodexQueueItemById('a');
  assert.deepEqual(actions, ['cancel:a', 'retry:b']);
  const [cancel,retry]=h.pendingQueueControls;
  await h.cancelCodexQueueItemById('a');
  await h.cancelCodexQueueItemById('b');
  await h.retryCodexQueueItemById('b');
  assert.deepEqual(actions, ['cancel:a', 'retry:b'],'overlapping taps need a receipt, not just a socket callback');
  const stale=timers.get(cancel.timer);
  h.finishQueueControl(cancel.requestId,'已取消',false);
  assert(h.canControlQueueItem('a') && !h.canControlQueueItem('b'));
  h.selectedCodexTaskId='task-2';
  h.statusText='new task';
  timers.get(retry.timer)();
  assert.equal(h.statusText,'new task','late timeouts never alter another task');
  assert.deepEqual(actions, ['cancel:a','retry:b','refresh'],'timeout only reads, never repeats a command');
  h.selectedCodexTaskId='task-1';
  let complete;
  context.remoteInputClient.cancelCodexQueueItem=()=>new Promise(resolve=>{complete=resolve;});
  const original=h.cancelCodexQueueItemById('a');
  const pending=h.pendingQueueControls[0];
  stale();
  assert.equal(h.pendingQueueControls[0],pending);
  h.finishQueueControl(pending.requestId,'已取消',false);
  complete(false);
  await original;
  assert.equal(h.statusText,'已取消','an early receipt beats a late native failure');
  assert.equal(timers.size,0);
  h.activeConnectionTransport='gateway';h.selectedGatewayDeviceOnline=()=>false;
  await h.retryCodexQueueItemById('b');
  assert(!h.pendingQueueControls.length);
  h.selectedGatewayDeviceOnline=()=>true;
  await h.retryCodexQueueItemById('b');
  const last=h.pendingQueueControls[0];
  h.resetQueueControls();
  assert.equal(timers.size,0);
  assert(stopped.includes(last.requestId));
  h.finishQueueControl(last.requestId,'unrelated',false);
  assert.notEqual(h.statusText,'unrelated');
  h.isConnected = false;
  assert.equal(h.codexDetailStatusLabel(), '电脑离线');
  console.log('PASS: selected-task queue isolation, guarded cancel/retry, interrupted and offline labels');
})().catch(error => { console.error(error); process.exitCode = 1; });
