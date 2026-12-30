const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.join(__dirname, '../main/ets');
const read = name => fs.readFileSync(path.join(root, name), 'utf8').replace(/\r\n/g, '\n');
const compile = source => ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;

const page = read('pages/Index.ets');
const home = page.slice(page.indexOf('  buildCodexRemoteHome('), page.indexOf('  buildCodexProjectSectionHeader('));
const header = home.indexOf('this.buildCodexProjectSectionHeader()');
const fold = home.indexOf('if (!this.codexHomeProjectsCollapsed)', header);
const projectRows = home.indexOf('ForEach(this.codexHomeProjects()', fold);
const recent = home.indexOf('ForEach(this.codexRemoteHomeTasks()', projectRows);
assert(header > 0 && fold > header && projectRows > fold && recent > projectRows);
assert(home.indexOf("this.selectedCodexProject = '__starly_chats__'") < header,
  'the chat shortcut must stay outside the fold');
assert.match(home.slice(projectRows, recent), /\n\s+\}\n\s+\}\n\s*\n\s*Text\(this\.selectedCodexProject/);
assert.match(page, /aboutToAppear\(\): void \{[\s\S]*?this\.restoreCodexHomeProjects\(\)/);

const stored = new Map();
const writes = [];
const mockPreferences = { getPreferences: async () => ({
  get: async (key, fallback) => stored.has(key) ? stored.get(key) : fallback,
  put: async (key, value) => { writes.push([key, value]); stored.set(key, value); },
  flush: async () => {}
}) };
const ctx = vm.createContext({ exports: {}, require: id =>
  id === '@kit.ArkData' ? { preferences: mockPreferences } : {} });
vm.runInContext(compile(read('service/CodexUiStateStore.ets')), ctx);
const store = ctx.exports.default;
ctx.codexUiStateStore = store;

function method(name) {
  const start = Math.max(page.indexOf('  private ' + name + '('), page.indexOf('  private async ' + name + '('));
  assert(start >= 0, name);
  return page.slice(start, page.indexOf('\n  private ', start + 1));
}
vm.runInContext(compile('class PageHarness {\n' + ['restoreCodexHomeProjects',
  'toggleCodexHomeProjects', 'codexProjectIndex', 'matchesCodexTask', 'codexHomeProjects',
  'isCodexGeneratedChatWorkspace', 'codexRemoteHomeTasks', 'displayedCodexTasks', 'codexProjects',
  'codexDesktopProjects', 'codexTasksForDesktopProject', 'codexProjectName', 'sortCodexTasksWithPinned',
  'toggleArchivedCodexTasks'].map(method).join('\n') + '\n} this.PageHarness=PageHarness;'), ctx);
const finish = () => new Promise(resolve => setImmediate(resolve));
function makePage() {
  return Object.assign(new ctx.PageHarness(), {
    codexProjectPreferenceEpoch: 0,
    codexHomeProjectsCollapsed: false,
    selectedCodexProject: '',
    selectedCodexTaskId: 'current-task',
    codexSearchText: 'kept search term',
    getContext: () => ({})
  });
}

(async () => {
  const catalog = Object.assign(makePage(), {
    showArchivedCodexTasks: false, codexSearchText: '', codexArchivedTasksLoaded: true,
    pinnedCodexThreadIds: ['b', 'a', 'b'], scheduleCodexUiStateSave() { this.saved = true; }
  });
  const task = (id, cwd, updatedAt, archived = false) =>
    ({ id, title: id, preview: '', cwd, updatedAt, archived });
  catalog.codexTasks = [
    task('a', 'disk1/work', 10), task('b', 'disk2/work', 20), task('c', ' disk1/work ', 15),
    task('d', 'disk1/work', 500, true), task('Hidden', 'archive', 900, true),
    task('chat', 'C:/Documents/Codex/2026-12-20/example/', 999)
  ];
  assert.deepEqual([...catalog.codexHomeProjects()], ['disk2/work', 'disk1/work']);
  assert.deepEqual([...catalog.codexDesktopProjects()], ['disk2/work', 'disk1/work']);
  const ids = tasks => Array.from(tasks, item => item.id);
  assert.deepEqual(ids(catalog.codexRemoteHomeTasks()), ['b', 'a', 'chat', 'c']);
  assert.deepEqual(ids(catalog.displayedCodexTasks()), ['b', 'a', 'chat', 'c']);
  catalog.selectedCodexProject = 'disk1/work';
  assert.deepEqual(ids(catalog.codexRemoteHomeTasks()), ['a', 'c']);
  assert.deepEqual(ids(catalog.codexTasksForDesktopProject('disk1/work')), ['a', 'c']);
  catalog.codexSearchText = ' hiDDen ';
  assert.equal(catalog.codexDesktopProjects().length, 0, 'a hidden archive cannot produce empty project rows');
  await catalog.toggleArchivedCodexTasks();
  assert.deepEqual([...catalog.codexDesktopProjects()], ['archive']);
  assert.deepEqual([...catalog.codexHomeProjects()], ['archive', 'disk1/work', 'disk2/work']);
  catalog.selectedCodexProject = 'archive';
  await catalog.toggleArchivedCodexTasks();
  assert.equal(catalog.selectedCodexProject, '');
  assert.equal(catalog.saved, true);
  catalog.codexSearchText = '';
  catalog.selectedCodexProject = '__starly_chats__';
  assert.deepEqual(ids(catalog.codexRemoteHomeTasks()), ['chat']);
  let reads = 0;
  catalog.codexTasks = Array.from({ length: 1200 }, (_, i) => ({
    ...task(String(i), '', i * 223 % 19), get cwd() { reads++; return 'dir-' + i % 180; }
  }));
  assert.equal(catalog.codexHomeProjects().length, 180);
  assert.equal(catalog.codexDesktopProjects().length, 180);
  assert.ok(reads <= catalog.codexTasks.length * 2, 'sort comparisons must not rescan the task list');
  assert.equal(catalog.codexTasks[0].id, '0');

  assert.equal(await store.loadProjectsCollapsed({}), false, 'upgrading preserves the expanded default');
  const first = makePage();
  first.toggleCodexHomeProjects();
  assert.equal(first.codexHomeProjectsCollapsed, true);
  await finish();
  assert.equal(await store.loadProjectsCollapsed({}), true);
  const reopened = makePage();
  reopened.restoreCodexHomeProjects();
  await finish();
  assert.equal(reopened.codexHomeProjectsCollapsed, true, 'persists across opening the page again');
  assert.equal(first.selectedCodexProject, '');
  assert.equal(first.selectedCodexTaskId, 'current-task');
  assert.equal(first.codexSearchText, 'kept search term');

  await Promise.all([store.saveFocusReading({}, true), store.saveProjectsCollapsed({}, false),
    store.saveProjectsCollapsed({}, true), store.saveProjectsCollapsed({}, false)]);
  assert.equal(await store.loadFocusReading({}), true);
  assert.equal(await store.loadProjectsCollapsed({}), false, 'quick toggles persist in order');
  assert(writes.every(([key]) => ['deviceFocusReading', 'deviceCodexProjectsCollapsed'].includes(key)));

  let finishRead;
  ctx.codexUiStateStore = {
    loadProjectsCollapsed: () => new Promise(resolve => { finishRead = resolve; }),
    saveProjectsCollapsed: async () => {}
  };
  const race = makePage();
  race.restoreCodexHomeProjects();
  race.toggleCodexHomeProjects();
  finishRead(false);
  await finish();
  assert.equal(race.codexHomeProjectsCollapsed, true, 'a late load cannot overwrite an explicit tap');
  console.log('PASS: collapse only project rows, keep recents/chat/search, persist and protect preference races');
})().catch(error => { console.error(error); process.exitCode = 1; });
