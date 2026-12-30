const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.join(__dirname, '../main/ets');
const compile = text => ts.transpileModule(text, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const context = { exports: {}, Observed: value => value };
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexTimeline.ets'), 'utf8')), context);
const { buildCodexTimeline: project, codexTimelineGroupMembership: memberships, codexTimelineIndexOf,
  reconcileCodexSnapshotOrder, removeShadowedCodexCommands } = context.exports;
// The grouped projection is now exclusively the optional focus reading mode.
const buildCodexTimeline = (data, turn, freeze=false, frozen=new Map()) => project(data, turn, freeze, frozen, true);
const codexTimelineGroupMembership = (data, turn) => memberships(data, turn, true);
const item = (id, role, turnId = '', turnState = '', activityStatus = '') =>
  ({ id, aliases: [], role, turnId, turnState, activityStatus, text: id,
    images: [], resources: [], activityKind: role === 'activity' ? 'command' : '' });
const messages = [item('user', 'user'), item('a', 'activity', 't1', 'completed', 'completed'),
  item('b', 'activity', 't1', 'completed'), item('answer', 'assistant', 't1'),
  item('running', 'activity', 't2', 'active', 'running'),
  item('interrupted', 'activity', 't3', 'interrupted', 'incomplete'),
  item('unknown', 'activity'), item('failed', 'activity', 't4', 'completed', 'failed')];
let rows = buildCodexTimeline(messages, 't2');
assert.deepEqual(Array.from(rows, row => row.kind),
  ['message', 'message', 'process', 'message', 'process', 'message', 'message', 'turn-status', 'message', 'process']);
assert.equal(rows.at(-1).failureCount, 1, 'an archived failure stays visible in the summary');
assert.deepEqual(Array.from(rows[2].items, value => value.id), ['a']);
assert.equal(codexTimelineIndexOf(rows, 'b'), 1, 'unknown state remains visible');
assert.equal(codexTimelineIndexOf(rows, 'answer'), 3);
const frozen = codexTimelineGroupMembership(messages, 't2');
const older = item('older', 'activity', 't1', 'completed', 'completed');
rows = buildCodexTimeline([older, ...messages.slice(1)], 't2', true, frozen);
assert.equal(rows[1].kind, 'process', 'same-turn page grows one existing fold');
assert.equal(rows[1].key, frozen.get('a'));
rows = buildCodexTimeline([older, ...messages.slice(1)], 't2');
assert.equal(rows[1].key, frozen.get('a'), 'releasing the browsing freeze must preserve the expanded group key');
assert.deepEqual(Array.from(rows[1].items, row => row.id), ['older', 'a']);
const splitWhileBrowsing = buildCodexTimeline([messages[1], item('late-narration', 'assistant', 't1'), messages[2]],
  't2', true, frozen);
assert.equal(new Set(Array.from(splitWhileBrowsing, row => row.key)).size, 3,
  'late narration must not give two frozen segments the same list key');
assert.equal(buildCodexTimeline([older, messages[1], messages[3], messages[2],
  item('later', 'activity', 't1', 'completed', 'completed')], 't2').filter(r =>
  r.kind === 'process').length, 1, 'a narration no longer splits one turn into separate tool folds');
const early = item('cached-history', 'assistant', 'prior');
const user = item('instruction', 'user', 't1');
const commentary = item('comment', 'assistant', 't1');
const queued = item('local-later', 'user');
const command = messages[1];
const final = messages[3];
const corrected = reconcileCodexSnapshotOrder([early, user, command, commentary, final, queued],
  [user, commentary, command, final]);
assert.deepEqual(Array.from(corrected, entry => entry.id),
  ['cached-history', 'instruction', 'comment', 'a', 'answer', 'local-later']);
const missingState = [item('old-a', 'activity', 'old-turn'), item('old-b', 'activity', 'old-turn')];
assert.equal(buildCodexTimeline(missingState, '').length, 2, 'legacy/unknown turn state stays visible');
assert.equal(buildCodexTimeline([item('a', 'activity', 't1', 'completed')], 't1')[0].kind,
  'message', 'an unsettled legacy item in the current turn stays visible');

const settled = (id, kind, status = 'completed') =>
  ({ ...item(id, 'activity', 'live-turn', 'active', status), activityKind: kind, imageCount: 0 });
const noteA = item('note-a', 'assistant', 'live-turn');
const noteB = item('note-b', 'assistant', 'live-turn');
const rawEcho = settled('activity-command-wrapper', 'command');
const terminalCommand = { ...settled('activity-item-execution', 'command', 'failed'), aliases: [rawEcho.id] };
const screenshotLike = [noteA, rawEcho, settled('file', 'file'), terminalCommand,
  settled('real-second-command', 'command'), { ...settled('images', 'image'), imageCount: 2,
    resources: [{ resourceId: 'preview' }] }, noteB, settled('running-now', 'command', 'running')];
const compact = buildCodexTimeline(screenshotLike, 'live-turn');
const standard = project(screenshotLike, 'live-turn');
assert.deepEqual(Array.from(standard.flatMap(row=>row.items), m=>m.id),
  ['note-a', 'file', terminalCommand.id, 'real-second-command', 'images', 'note-b', 'running-now']);
assert.equal(codexTimelineIndexOf(standard, rawEcho.id), 1);
assert.equal(standard[1].items[3].resources[0].resourceId, 'preview');
assert.deepEqual(Array.from(standard,row=>row.kind),['message','process','message','message']);
assert.deepEqual(Array.from(compact, row => row.kind), ['message', 'message', 'process', 'message']);
assert.equal(compact[2].summary, '编辑了文件 · 运行了命令 · 查看了 2 张图片');
assert.equal(compact[2].failureCount, 1, 'the failed command is not counted as a successful command');
assert.equal(compact[2].hasFailure, true);
assert.equal(compact[2].items[3].resources[0].resourceId, 'preview', 'grouping must preserve image data');
assert.equal(compact[3].items[0].activityStatus, 'running', 'keep the active command visible');
assert.equal(codexTimelineIndexOf(compact, rawEcho.id), 2, 'previous anchors can follow the canonical grouped ID');
assert.deepEqual(Array.from(removeShadowedCodexCommands(screenshotLike), x => x.id),
  ['note-a', 'file', terminalCommand.id, 'real-second-command', 'images', 'note-b', 'running-now'],
  'only explicitly superseded commands are removed');
assert.equal(buildCodexTimeline([settled('left', 'command'),
  { ...settled('right', 'command'), turnId: 'another-turn' }], 'live-turn').length, 2,
  'tool blocks cannot cross turn boundaries');
console.log('PASS: separate commentary and active rows, compact settled tools, explicit aliases, attachments and frozen reading state');
