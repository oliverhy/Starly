const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.join(__dirname, '../main/ets/pages/Index.ets'), 'utf8');
function method(name) {
  const start = source.search(new RegExp(`^  private (?:async )?${name}\\(`, 'm'));
  assert(start >= 0, name);
  return source.slice(start, source.indexOf('\n  private ', start + 1));
}
const timers = new Map();
let timerId = 0;
let requestedCursor = '';
const cancelledReads = [];
const context = { isCodexHistoryTextMessage: message => message.role === 'user' || message.role === 'assistant',
  remoteInputClient: { createRequestId: () => 'older-1',
  cancelCodexThreadRead: id => cancelledReads.push(id),
  requestCodexThread: (_, cursor) => { requestedCursor = cursor; return new Promise(() => {}); } },
  setTimeout: fn => { timers.set(++timerId, fn); return timerId; },
  clearTimeout: id => timers.delete(id) };
vm.createContext(context);
vm.runInContext(ts.transpileModule(`class Harness {${method('reconcileCodexTimelineSnapshot')}}; this.Harness=Harness;`,
  { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText, context);
const h = new context.Harness();
Object.assign(h, { codexTimelineCacheLegacy: true, codexChatUserBrowsing: false,
  codexHistoryReady: true, selectedCodexTimelineVersion: 0, codexHistoryExhausted: false,
  codexHistoryHasMore: false, codexHistoryCursor: '',
  clearCodexHistoryRequest() { this.codexHistoryRequestId = ''; } });
const latest = { updateMode: 'latest', timelineVersion: 2, hasMoreBefore: true, historyCursor: 'rollout:older' };
h.reconcileCodexTimelineSnapshot(latest);
assert.equal(h.codexHistoryReady, false); // replace the stale cached page, rather than leave gaps
assert.equal(h.codexTimelineCacheLegacy, false);
assert.equal(h.codexHistoryHasMore, true);
assert.equal(h.selectedCodexTimelineVersion, 2);
assert.equal(h.codexHistoryCursor, 'rollout:older');
Object.assign(h, { codexTimelineCacheLegacy: true, codexChatUserBrowsing: true,
  codexHistoryReady: true, selectedCodexTimelineVersion: 0 });
h.reconcileCodexTimelineSnapshot(latest);
assert.equal(h.codexHistoryReady, true); // do not displace a reader in older history
assert.equal(h.codexTimelineCacheLegacy, true);
assert.equal(h.selectedCodexTimelineVersion, 0);
Object.assign(h, { codexTimelineCacheLegacy: false, codexHistoryExhausted: true, codexHistoryHasMore: false });
h.reconcileCodexTimelineSnapshot(latest);
assert.equal(h.codexHistoryHasMore, false); // avoid re-enabling an exhausted history on every refresh
const compact = { ...latest, timelineVersion: 3, historyCursor: 'rollout:canonical' };
Object.assign(h, { codexChatUserBrowsing: true, codexHistoryReady: true,
  selectedCodexTimelineVersion: 2, codexHistoryCursor: 'rollout:obsolete',
  codexHistoryRequestId: 'stale-older' });
h.reconcileCodexTimelineSnapshot(compact);
assert.equal(h.codexHistoryReady, true, 'a version upgrade must not jump away from a history reader');
assert.equal(h.selectedCodexTimelineVersion, 2, 'defer replacing already paged v2 content');
h.codexChatUserBrowsing = false;
h.reconcileCodexTimelineSnapshot(compact);
assert.equal(h.codexHistoryReady, false);
assert.equal(h.selectedCodexTimelineVersion, 3);
assert.equal(h.codexHistoryCursor, 'rollout:canonical');
assert.equal(h.codexHistoryExhausted, false);
assert.equal(h.codexHistoryRequestId, '', 'late older responses cannot reinsert the old window');
vm.runInContext(ts.transpileModule(`class HistoryHarness {${method('loadOlderCodexMessages')}\n${method('requestOlderCodexHistoryPage')}\n${method('commitPartialCodexHistory')}\n${method('reportCodexHistoryReadFailure')}\n${method('clearCodexHistoryRequest')}\n${method('resetCodexHistoryPull')}}; this.HistoryHarness=HistoryHarness;`,
  { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText, context);
const history = new context.HistoryHarness();
Object.assign(history, { codexHistoryReady: true, codexHistoryHasMore: true,
  codexHistoryLoadingOlder: false, codexHistoryRequestTimer: -1, isConnected: true,
  selectedCodexTaskId: 'thread-1', selectedCodexMessages: [{ id: 'live-only' }],
  codexHistoryCursor: 'rollout:older', codexHistoryRequestedCursors: [], codexHistoryBufferedMessages: [],
  cancelCodexChatJump() {},
  pauseCodexChatFollowing() { this.codexChatPinnedToBottom = false; },
  getUIContext() { return { getPromptAction() { return { showToast() {} }; } }; } });
history.loadOlderCodexMessages();
assert.equal(history.codexHistoryLoadingOlder, true);
assert.equal(history.codexHistoryRequestId, 'older-1');
assert.equal(requestedCursor, 'rollout:older');
Array.from(timers.values()).at(-1)(); // a hung transport must not leave the button disabled
assert.equal(history.codexHistoryLoadingOlder, false);
assert.equal(history.codexHistoryRequestId, '');
assert.deepEqual(cancelledReads, ['older-1'], 'timeout retires just the stalled history read');
assert.equal(history.codexHistoryHasMore, true);
assert(source.includes("requestId !== this.codexHistoryRequestId || detail.id !== this.selectedCodexTaskId) return"));
console.log('PASS: legacy-cache migration, scroll preservation and exhausted history');
