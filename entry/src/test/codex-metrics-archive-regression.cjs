const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');
const modules = new Map();
function load(name) {
  if (modules.has(name)) return modules.get(name);
  const exports = {};
  const code = ts.transpileModule(read('model/' + name + '.ets'), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020
  }}).outputText;
  vm.runInNewContext(code, {exports, Observed: item => item, require: id => load(id.slice(2))});
  modules.set(name, exports);
  return exports;
}
const {parseCodexMetrics, codexMetricPercent, codexOutputSpeed, codexTokenCount,
  codexQueueEffortLabel, codexQueueModelLabel, codexQueueSpeedLabel} = load('CodexMetrics');
const metrics = parseCodexMetrics({threadId: 'selected', host: {cpuPercent: 0, memoryPercent: 39.7},
  usage: {totalTokens: 86400, inputTokens: 72800, outputTokens: 13600, outputTokensPerSecond: 42.6},
  queueSettings: {model: 'gpt-5.6-sol', effort: 'xhigh', speedTier: 'ultrafast', source: 'daemon'}});
assert.equal(codexMetricPercent(metrics.cpuPercent), '0%');
assert.equal(codexMetricPercent(metrics.memoryPercent), '40%');
assert.equal(codexTokenCount(metrics.totalTokens), '86,400');
assert.equal(codexOutputSpeed(metrics.tokensPerSecond), '≈42.6 tok/s');
assert.equal(codexQueueModelLabel(metrics.model), '5.6 Sol');
assert.equal(codexQueueEffortLabel(metrics.effort), '超高');
assert.equal(codexQueueSpeedLabel(metrics.speedTier), 'Ultra Fast');
assert.equal(codexQueueSpeedLabel('fast'), 'Fast');
assert.equal(codexQueueSpeedLabel('standard'), '标准');
const modelLine = read('component/CodexMetricsView.ets').split('export struct CodexTaskMetricsFooter')[0];
assert.match(modelLine, /codexQueueModelLabel/);
assert.match(modelLine, /codexQueueEffortLabel/);
assert.match(modelLine, /nativeQueueSpeedText/);
const {nativeQueueSpeedText} = load('CodexMetrics');
assert.equal(nativeQueueSpeedText(metrics), '超快');
assert.equal(nativeQueueSpeedText({...metrics, speedTier:''}), '待同步');
assert.equal(nativeQueueSpeedText({...metrics, settingsSource:'lastTurn', speedTier:'standard'}), '待同步');
assert.equal(nativeQueueSpeedText({...metrics, speedTier:'standard'}), '标准');
const saved = parseCodexMetrics({queueSettings:{model:'sol',effort:'low',speedTier:'fast',source:'saved'}});
assert.equal(nativeQueueSpeedText(saved), '快速');
const withTurn = load('CodexMetrics').parseCodexMetrics({
  queueSettings:{source:'daemon',model:'new',effort:'max',speedTier:'fast'},
  turnSettings:{source:'lastTurn',turnId:'active',model:'prior',effort:'low',speedTier:'standard'}
});
assert.equal(withTurn.model,'new');
assert.equal(withTurn.turnModel,'prior');
assert.equal(withTurn.turnId,'active');
assert.equal(withTurn.turnSpeedTier,'standard');
assert.match(modelLine, /已存 /);
const unavailable = parseCodexMetrics({host: {cpuPercent: '0', memoryPercent: 150},
  usage: {totalTokens: null}, queueSettings: {source: 'wrong', effort: 'high'}});
assert.equal(codexMetricPercent(unavailable.cpuPercent), '—');
assert.equal(codexMetricPercent(unavailable.memoryPercent), '—');
assert.equal(codexTokenCount(unavailable.totalTokens), '—');
assert.equal(codexOutputSpeed(unavailable.tokensPerSecond), '暂无测速');
assert.equal(unavailable.effort, '');

const {CodexMessage} = load('CodexModels');
const {buildCodexTimeline} = load('CodexTimeline');
const archiveModel = load('CodexCommandArchive');
const {CodexCommandArchive, CODEX_COMMAND_HOLD_MS, CODEX_COMMAND_FOLD_MS, CODEX_COMMAND_FOLD_FRAME_MS,
  canPreviewCodexCommand, planCodexCommandFold} = archiveModel;
const now = 1795867201000;
const command = (id, status, delta = 0) => Object.assign(new CodexMessage(), {
  id, turnId: 'turn', role: 'activity', activityKind: 'command',
  activityStatus: status, timestamp: (now + delta) / 1000
});
const past = command('past', 'completed', -30000);
const expected = command('current', 'completed');
const failure = command('failure', 'failed');
{
  // Compare the indexed batch to the single-row matcher, including an alias
  // claimed by two items, an exact ID after an alias, and a reversed alias list.
  const { CodexCommandLookup } = archiveModel;
  const rows = [
    {...past, id: 'a', aliases: ['shared', 'exact']},
    {...past, id: 'b', aliases: ['shared']},
    {...past, id: 'exact', aliases: []}
  ];
  const plain = new CodexCommandLookup(rows, false);
  const batch = new CodexCommandLookup(rows, true);
  for (const id of ['shared', 'exact', 'a', 'b', 'unknown']) {
    for (const aliases of [[], ['b', 'a'], ['shared'], ['exact', 'b']]) {
      const item = {...past, id, aliases};
      assert.equal(batch.slot(id), plain.slot(id));
      assert.equal(batch.previous(item), plain.previous(item));
    }
  }
  assert.equal(batch.slot('shared'), 0);
  assert.equal(batch.slot('exact'), 2);
  assert.equal(batch.previous({...past, id: 'new', aliases: ['b','a']}), rows[0]);
  let reads = 0;
  const long = Array.from({length: 4096}, (_, i) =>
    ({get id() { reads++; return 'key-' + i; }, aliases: []}));
  const lookup = new CodexCommandLookup(long, true);
  for (let i = 0; i < 64; i++) assert.equal(lookup.slot('key-' + (4095 - i)), 4095 - i);
  assert.ok(reads <= 2 * long.length, 'a batch indexes the long transcript once');
}
assert(canPreviewCodexCommand(expected, undefined, true, now));
assert(!canPreviewCodexCommand(expected, undefined, false, now));
assert(!canPreviewCodexCommand(past, undefined, true, now));
assert(canPreviewCodexCommand(failure, undefined, true, now));
assert(canPreviewCodexCommand(failure, command('failure', 'running', -60000), false, now));
assert(!canPreviewCodexCommand(failure, undefined, false, now), 'loading failed history does not replay');
assert(!canPreviewCodexCommand(failure, failure, true, now), 'a repeated failure must not re-arm the hold');
assert(!canPreviewCodexCommand(command('cancelled', 'cancelled'), undefined, true, now));
assert(!canPreviewCodexCommand({...expected, activityKind: 'approval'}, undefined, true, now));
assert(!canPreviewCodexCommand(expected, expected, true, now));
assert(canPreviewCodexCommand(expected, command('current', 'running', -60000), false, now));
const archive = new CodexCommandArchive();
archive.hold('current', now);
archive.hold('current', now + 900); // Replays must not renew the delay.
assert.equal(CODEX_COMMAND_HOLD_MS, 2800);
assert.equal(archive.next(), now + 2800);
assert.equal(archive.due(now + CODEX_COMMAND_HOLD_MS - 1).length, 0);
function project() {
  return buildCodexTimeline([past, failure, expected], 'turn', false, new Map(), true, archive.ids());
}
const held = project();
assert.equal(held.filter(row => row.kind === 'message' && row.items[0].id === 'current').length, 1);
assert.equal(held.find(row => row.kind === 'process').items.length, 2);
archive.release(archive.due(now + CODEX_COMMAND_HOLD_MS));
const folded = project();
assert.equal(folded.find(row => row.kind === 'process').items.length, 3);
assert.equal(folded.find(row => row.kind === 'process').failureCount, 1);
assert.equal(folded.filter(row => row.kind === 'message' && row.items[0].id === 'current').length, 0);
assert.equal(folded.filter(row => row.kind === 'message' && row.items[0].id === 'failure').length, 0);

const page = read('pages/Index.ets');
const executionRow = read('component/CodexExecutionRow.ets');
assert.match(page, /buildCodexRemoteComposer\(\)\s*if[^]*?CodexTaskMetricsFooter/);
assert.match(page, /codexHistoryReady && this\.codexChatPinnedToBottom && !this\.codexChatUserBrowsing/);
const pause = page.match(/private pauseCodexChatFollowing\(\): void \{([^]*?)\n  \}/)[1];
assert.match(pause, /this\.submitFlow\?\.reset\(\)/);
assert.match(pause, /this\.interruptCodexCommandFold\?\.\(\)/);
assert.doesNotMatch(page, /CodexCommandStackMotion|buildCodexCommandStack|codexCommandStackOverlayVisible/);
const foldHeight = /\.height\(this\.isCodexCommandFoldSource\(row\) \? this\.codexCommandFoldHeight :\s*\(this\.isIslandExitRow\(row\) \? this\.islandExitHeight : undefined\)\)/g;
assert.equal(page.match(foldHeight)?.length, 2, 'the clipped source and ListItem reserve the same height with command priority');
assert.match(page, new RegExp(foldHeight.source + /\s*\.clip\(this\.isCodexCommandFoldSource\(row\) \|\| this\.isIslandExitRow\(row\)\)/.source));
assert.match(page, /this\.codexCommandFoldHeight - \(this\.codexCommandFold\?\.slotHeight \?\? 0\)/);
assert.doesNotMatch(page, /codexCommandEdge|playCodexCommandEdge|#FF857BB5/, 'no bar should flash below the process heading');
assert.match(executionRow, /else if \(this\.summary\) \{\s*this\.summaryContent/);
assert.match(executionRow, /Text\(this\.failureCount \+ ' 条失败'\)[^]*?\.fontColor\(EXECUTION_WARNING_INK\)/);
assert.match(page, /metrics\.threadId !== threadId/);

assert.equal(CODEX_COMMAND_FOLD_MS, 398);
assert.equal(planCodexCommandFold('current', 56).slotHeight, 56);
assert.equal(planCodexCommandFold('current', 94).slotHeight, 94);
assert.equal(planCodexCommandFold('current', 0).slotHeight, 56);
assert.equal(planCodexCommandFold('current', NaN).slotHeight, 56);

// Exercise the actual page scheduler against a virtual List and motion clock.
// The real row must outlive the shrink, with no list reset or scroll at landing.
const start = page.indexOf('  private trackCodexCommandArrivals(');
const end = page.indexOf('  private visibleCodexReadingId(', start);
assert(start > 0 && end > start);
const controller = ts.transpileModule('class Harness {\n' + page.slice(start, end) +
  '\n}\nnew Harness();', {compilerOptions: {target: ts.ScriptTarget.ES2020}}).outputText;
const foldTime = 2 * CODEX_COMMAND_FOLD_FRAME_MS + CODEX_COMMAND_FOLD_MS;
function controllerFor(items, { lastVisible = 4, expanded = false, reportFinish = true, reportFrames = true,
  measured = 56, physicallyVisible = false, incomingId = expected.id } = {}) {
  const timers = new Map();
  let timerId = 0, clock = now;
  const later = (callback, delay) => (++timerId, timers.set(timerId, {callback, at: clock + delay}), timerId);
  const harness = vm.runInNewContext(controller, {
    ...load('CodexTimeline'), ...archiveModel, Curve: {},
    Date: {now: () => clock},
    setTimeout: later, clearTimeout: id => timers.delete(id)
  });
  Object.assign(harness, {selectedCodexTaskId: 'selected', selectedCodexActiveTurnId: 'turn', mainSection: 'codex',
    selectedCodexMessages: items, codexFocusReading: true, codexExpandedActivityIds: [], codexCommandFoldSequence: 0,
    codexCommandArchiveTimer: -1, codexCommandFoldTimer: -1,
    codexCommandFoldOpacity: 1,
    codexFirstVisibleSlot: 0, codexLastVisibleSlot: lastVisible, codexCommandViewportHeight: 480,
    codexCommandArchive: new CodexCommandArchive(), browsing: false, follows: 0,
    canAnimateCodexCommandArchive: () => !harness.browsing, isCodexTurnProcessExpanded: () => expanded,
    scrollCodexChatToBottom: (smooth, coalesce) => { assert(smooth && coalesce); harness.follows++; }
  });
  harness.getUIContext = () => ({
    createAnimator(options) {
      assert.equal(options.duration, CODEX_COMMAND_FOLD_MS);
      assert.equal(options.easing, 'cubic-bezier(0.35,0.02,0.2,1)');
      const callbacks = [];
      return {
        play() {
          if (reportFrames) {
            for (const percent of [0.1, 0.25, 0.45, 0.7, 0.91, 1]) {
              callbacks.push(later(() => this.onFrame(percent), Math.round(options.duration * percent)));
            }
          } else {
            callbacks.push(later(() => this.onFrame(1), options.duration));
          }
          if (reportFinish) callbacks.push(later(() => this.onFinish(), options.duration));
        },
        cancel() { callbacks.forEach(id => timers.delete(id)); }
      };
    },
    keyframeAnimateTo() { assert.fail('a fold must finish without any extra edge animation'); }
  });
  harness.syncCodexListRows = () => {
    harness.codexDisplayedRows = buildCodexTimeline(harness.selectedCodexMessages,
      'turn', false, new Map(), harness.codexFocusReading, harness.codexCommandArchive.ids());
  };
  harness.codexChatScroller = {getItemRect: index => ({
    height: measured, y: physicallyVisible || index <= lastVisible ? index * 60 : 560
  })};
  harness.advance = ms => {
    const until = clock + ms;
    while (timers.size > 0) {
      const [id, next] = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (next.at > until) break;
      clock = next.at;
      timers.delete(id);
      next.callback();
    }
    clock = until;
  };
  if (incomingId) harness.codexCommandArchive.hold(incomingId, now);
  harness.syncCodexListRows();
  harness.armCodexCommandArchive();
  return harness;
}

const live = controllerFor([past, expected, failure]);
live.advance(CODEX_COMMAND_HOLD_MS - 1);
assert.equal(live.codexCommandFold, undefined);
live.advance(1);
assert.equal(live.codexCommandFold.id, expected.id);
assert.equal(live.codexCommandFoldHeight, 56);
assert.equal(live.codexCommandFoldOpacity, 1, 'start from the painted command at its original height');
const sampleTime = CODEX_COMMAND_FOLD_FRAME_MS + Math.floor(CODEX_COMMAND_FOLD_MS / 2);
live.advance(sampleTime);
assert(live.codexCommandFoldHeight > 0.5 && live.codexCommandFoldHeight < 56,
  'the visible native row must have an intermediate size, not just a final target');
assert(live.codexCommandFoldOpacity > 0.27 && live.codexCommandFoldOpacity < 1);
live.advance(foldTime - sampleTime - 1);
assert(live.codexCommandArchive.ids().has(expected.id), 'retain identity until clipping finishes');
assert.equal(live.codexCommandFoldHeight, 0.5, 'keep the final clipped frame mounted before archiving');
assert.equal(live.codexCommandFoldOpacity, 0.27);
assert.equal(live.codexDisplayedRows.find(row => row.kind === 'process').items.length, 2);
assert.equal(live.follows, 0);
live.advance(1);
assert.equal(live.codexDisplayedRows.find(row => row.kind === 'process').items.length, 3);
assert(!live.codexDisplayedRows.some(row => row.kind === 'message' && row.items[0].id === expected.id));
assert.equal(live.codexDisplayedRows.find(row => row.kind === 'process').failureCount, 1);
assert.equal(live.codexCommandFold, undefined);
assert.equal(live.codexCommandArchiveTimer, -1, 'no extra landing timer');
assert.equal(live.follows, 0, 'archiving by itself must not snap the viewport to the tail');

const waiting = {...command('needs-approval', 'pending'), activityKind: 'approval'};
const justFailed = controllerFor([past, failure, waiting], {incomingId: failure.id});
justFailed.advance(CODEX_COMMAND_HOLD_MS - 1);
const failedRow = justFailed.codexDisplayedRows.find(row => row.items[0]?.id === failure.id);
assert.equal(failedRow.kind, 'message');
assert(failedRow.hasFailure);
assert.equal(justFailed.codexDisplayedRows.find(row => row.kind === 'process').failureCount, 0);
justFailed.advance(1 + sampleTime);
assert(justFailed.isCodexCommandFoldSource(failedRow), 'the failed row animates in the real list slot');
assert(justFailed.codexCommandFoldHeight > 0.5 && justFailed.codexCommandFoldHeight < 56);
justFailed.advance(foldTime - sampleTime);
const groupedFailure = justFailed.codexDisplayedRows.find(row => row.kind === 'process');
assert.equal(groupedFailure.failureCount, 1, 'the warning count remains after the row collapses');
assert(groupedFailure.items.includes(failure), 'preserve the original ID, detail and attachments');
assert(justFailed.codexDisplayedRows.some(row => row.kind === 'message' && row.items[0].id === waiting.id));

const watching = controllerFor([past, command('failure', 'running')], {incomingId: ''});
watching.browsing = true;
watching.codexChatUserBrowsing = true;
watching.trackCodexCommandArrivals([failure], [past, failure], true);
watching.selectedCodexMessages = [past, failure];
watching.syncCodexListRows();
watching.advance(5000);
assert(watching.codexDisplayedRows.some(row => row.kind === 'message' && row.items[0].id === failure.id),
  'a visible command that fails under the reader stays put until live following resumes');
assert.equal(watching.codexCommandFold, undefined);
watching.browsing = false;
watching.codexChatUserBrowsing = false;
watching.armCodexCommandArchive();
watching.advance(20 + foldTime);
assert.equal(watching.codexDisplayedRows.find(row => row.kind === 'process').failureCount, 1);

const first = controllerFor([expected]);
assert.equal(first.codexDisplayedRows[0].kind, 'process', 'first live command already has a summary');
assert.equal(first.codexDisplayedRows[0].items.length, 0);
first.advance(CODEX_COMMAND_HOLD_MS + foldTime);
assert.equal(first.codexDisplayedRows[0].items.length, 1);

const burst = controllerFor([past, expected, command('second-completed', 'completed')]);
burst.codexCommandArchive.hold('second-completed', now);
burst.syncCodexListRows();
burst.advance(CODEX_COMMAND_HOLD_MS + foldTime);
assert(burst.codexCommandArchive.ids().has('second-completed'), 'a batch must not discard the other visible slots');
burst.advance(20);
assert.equal(burst.codexCommandFold.id, 'second-completed');

const open = controllerFor([past, expected], {expanded: true});
open.advance(CODEX_COMMAND_HOLD_MS);
assert.equal(open.codexCommandFold.id, expected.id);
open.advance(foldTime);
assert.equal(open.codexCommandFold, undefined);
const offscreen = controllerFor([past, expected], {lastVisible: 0});
offscreen.advance(CODEX_COMMAND_HOLD_MS);
assert.equal(offscreen.codexCommandFold, undefined);
assert.equal(offscreen.codexDisplayedRows[0].items.length, 2);
const laggingIndex = controllerFor([past, expected], {lastVisible: 0, physicallyVisible: true});
laggingIndex.advance(CODEX_COMMAND_HOLD_MS);
assert(laggingIndex.codexCommandFold, 'a measured visible row must not skip folding because the index callback lags');

const unmeasured = controllerFor([past, expected], {measured: 0, reportFrames: false, reportFinish: false});
unmeasured.advance(CODEX_COMMAND_HOLD_MS);
assert.equal(unmeasured.codexCommandFoldHeight, 56, 'visible unmeasured row retains a local fold');
unmeasured.advance(CODEX_COMMAND_FOLD_FRAME_MS + CODEX_COMMAND_FOLD_MS + 80);
assert.equal(unmeasured.codexCommandFoldHeight, 56, 'do not accept a final-only native callback as a visible fold');
unmeasured.advance(160);
assert(unmeasured.codexCommandFoldHeight > 0.5 && unmeasured.codexCommandFoldHeight < 56,
  'the fallback clock still paints real intermediate heights');
assert(unmeasured.codexCommandArchive.ids().has(expected.id));
unmeasured.advance(CODEX_COMMAND_FOLD_MS);
assert.equal(unmeasured.codexDisplayedRows[0].items.length, 2, 'a missing native completion callback does not strand it');
const pendingFollow = controllerFor([past, expected]);
pendingFollow.advance(CODEX_COMMAND_HOLD_MS);
pendingFollow.codexCommandFoldNeedsFollow = true;
pendingFollow.advance(foldTime);
assert.equal(pendingFollow.follows, 1, 'incoming content follows once after the fold');

const interrupted = controllerFor([past, expected]);
interrupted.advance(CODEX_COMMAND_HOLD_MS + CODEX_COMMAND_FOLD_FRAME_MS);
interrupted.browsing = true;
interrupted.interruptCodexCommandFold();
interrupted.advance(foldTime);
assert.equal(interrupted.codexCommandFold, undefined);
assert.equal(interrupted.codexCommandFoldOpacity, 1);
assert.equal(interrupted.follows, 0);
assert(interrupted.codexCommandArchive.ids().has(expected.id), 'a swipe cancels the hold release');

const client = read('service/RemoteInputClient.ets');
assert.match(client, /!this\.codexMetricsEnabled \|\| !this\.connected/);
assert.match(client, /String\(message\['id'\] \?\? ''\) === this\.codexMetricsRequestId/);
console.log('Codex telemetry, task isolation and command archive regression passed');
