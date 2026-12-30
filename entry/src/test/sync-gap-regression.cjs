const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const extract = name => {
  const start = source.indexOf(`  private ${name}(`);
  assert(start >= 0, name);
  const offset = source.slice(start + 1).search(/\n  (?:(?:private|public|protected)\s+|(?:async\s+)?[A-Za-z_$][\w$]*\s*\()/);
  const classOffset = source.slice(start).search(/\n}\r?\n/);
  const classEnd = classOffset < 0 ? -1 : start + classOffset;
  const next = offset < 0 ? source.length : start + 1 + offset;
  return source.slice(start, classEnd >= 0 ? Math.min(next, classEnd) : next);
};
const compile = value => ts.transpileModule(value, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const timers = [];
let timerId = 0;
const context = { console, setTimeout: fn => { fn.timerId=++timerId;timers.push(fn);return timerId; },
  clearTimeout(id) {const i=timers.findIndex(fn=>fn.timerId===id);if(i>=0)timers.splice(i,1);}, parseCodexSnapshot: value => value };
context.exports = {};
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.resolve(__dirname, '../main/ets/model/CodexModels.ets'), 'utf8')), context);
Object.assign(context,context.exports);
const names = ['acceptWireRevision', 'acceptSyncStream', 'scheduleSyncRecovery', 'scheduleSnapshotFollowup',
  'resetCodexSnapshotRequest', 'handlePayload', 'recoverWatchedContent', 'retryContentRecovery', 'finishContentRecovery'];
vm.runInContext(compile(`class Harness {wireClosedTurns=new Set();${names.map(extract).join('\n')}}`) + ';this.Harness=Harness;', context);
let snapshots = 0, threads = 0, events = 0;
let watches = 0;
const delivered = [], errors = [];
const h = new context.Harness();
if (process.env.STARLY_TEST_NATIVE === '1') {
  const native=require('./native-host.cjs')(context);
  h.liveTextReducer=new (native.load('NativeLiveTextReducer').NativeLiveTextReducer)();
}
Object.assign(h, { syncStreamId: '', syncStreamSequence: 0, syncRecoveryTimer: -1, retiredSyncStreams:[],
  syncRecoveryAfterSnapshot: false, codexSnapshotInFlight: false, codexSnapshotRequestId: '',
  codexSnapshotIncludesArchived: false, codexSnapshotNeedsArchived: false,
  codexSnapshotTimeoutTimer: -1, connected: true, watchedThreadId: 'thread',
  wireSession: '', wireRevisions: new Map(), terminalEvents: new Set(),
  pendingRequestOperations: new Map(),
  listener: { onCodexSnapshot(data) {delivered.push(data);}, onCodexEvent() { events++; },
    onError(message){ errors.push(message); } },
  requestCodexSnapshot: async () => { snapshots++; return true; },
  requestCodexThread: async () => { threads++; return true; },
  createRequestId: () => 'body-' + (threads + 1),
  watchCodexThread: async () => { watches++;return true; }, recordResponseTiming() {} });

assert.equal(h.acceptSyncStream({ syncStreamId: 'a', syncStreamSeq: 1 }), true);
assert.equal(h.acceptSyncStream({ syncStreamId: 'a', syncStreamSeq: 1 }), false);
assert.equal(h.acceptSyncStream({ syncStreamId: 'a', syncStreamSeq: 3 }), true);
assert.equal(h.acceptSyncStream({ syncStreamId: 'a', syncStreamSeq: 4 }), true);
assert.equal(timers.length, 1, 'repeated gaps share one reconciliation');
timers.shift()();
assert.equal(snapshots, 1);
assert.equal(threads, 1);
h.finishContentRecovery(h.contentRecoveryId);

h.codexSnapshotInFlight = true;
h.codexSnapshotRequestId = 'current';
h.acceptSyncStream({ syncStreamId: 'a', syncStreamSeq: 6 });
timers.shift()();
assert.equal(h.syncRecoveryAfterSnapshot, true);
h.finishContentRecovery(h.contentRecoveryId);
Object.assign(h,{deepSeekHost:'owner',deepSeekProtocol:1,codexMetricsEnabled:true,predictionSupported:true});
h.handlePayload({ type: 'codex_snapshot', id: '', available:true, syncProtocol: 2, threads: [] });
assert.equal(h.deepSeekHost,'owner');
assert.equal(h.deepSeekProtocol,1,'a list-only broadcast must not disconnect Harness');
assert.equal(h.predictionSupported,true);
assert.equal(h.codexMetricsEnabled,true);
assert.equal(h.codexSnapshotInFlight, true, 'an unsolicited snapshot cannot finish a request');
h.handlePayload({ type: 'codex_snapshot', id: 'old', syncProtocol: 2, dshHost:'other', threads: [] });
assert.equal(delivered.length,1,'stale response must not overwrite the UI');
assert.equal(h.deepSeekHost,'owner');
assert.equal(h.codexSnapshotInFlight, true, 'a stale response cannot finish a newer request');
h.handlePayload({ type: 'codex_snapshot', id: 'current', available:true, syncProtocol: 2, threads: [] });
assert.equal(watches,1,'a routine list update must not clear Bridge delta caches again');
assert.equal(h.codexSnapshotInFlight, false);
assert.equal(timers.length, 1, 'a gap during a snapshot triggers another snapshot');
timers.shift()();
assert.equal(snapshots, 2);
Object.assign(h,{codexSnapshotInFlight:true,codexSnapshotRequestId:'next',codexSnapshotIncludesArchived:true});
h.handlePayload({ type:'codex_snapshot', id:'next', available:true, syncProtocol:2, threads:[], dshProtocol:0 });
assert.equal(delivered.at(-1).includesArchived,true,'an empty requested archive is authoritative');
assert.equal(h.deepSeekProtocol,0,'an explicit protocol withdrawal is honored');
h.codexSnapshotInFlight=true;
h.codexSnapshotRequestId='read';
h.pendingRequestOperations.set('read','codex_snapshot_request');
h.handlePayload({type:'error',id:'old',operation:'codex_snapshot_request',message:'outdated'});
assert.equal(h.codexSnapshotInFlight,true);
h.handlePayload({type:'error',id:'read',message:'current'});
assert.equal(h.codexSnapshotInFlight,false,'an explicit error releases the read lock immediately');
assert.deepEqual(errors,['current']);

h.handlePayload({ type: 'codex_event', event: 'turn/started', syncStreamId: 'a',
  syncStreamSeq: 7, params: { threadId: 'thread' } });
h.handlePayload({ type: 'codex_event', event: 'turn/started', syncStreamId: 'a',
  syncStreamSeq: 7, params: { threadId: 'thread' } });
assert.equal(events, 1, 'duplicate push must not be applied twice');
assert.equal(h.acceptSyncStream({ syncStreamId: 'b', syncStreamSeq: 1 }), true);
assert.equal(h.acceptSyncStream({ syncStreamId: 'a', syncStreamSeq: 8 }), false, 'a delayed packet cannot take over again');
assert.equal(h.acceptSyncStream({ syncStreamId: 'b', syncStreamSeq: 1 }), false, 'switching cannot replay the latest event');
assert.equal(timers.length, 1, 'a changed stream requires reconciliation');
console.log('PASS: connection-scoped gap detection, recovery coalescing and snapshot correlation');
