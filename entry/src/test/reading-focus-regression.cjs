// Exercises the real projection and on-device preference implementation with synthetic records.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.join(__dirname, '../main/ets');
const compile = source => ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const load = file => fs.readFileSync(path.join(root, file), 'utf8');
const prefs = new Map();
const mockPreferences = { getPreferences: async () => ({
  get: async (key, fallback) => prefs.has(key) ? prefs.get(key) : fallback,
  put: async (key, value) => { prefs.set(key, value); }, flush: async () => {}
}) };
const ctx = vm.createContext({exports:{}, Observed:value=>value, require: mod =>
  mod === '@kit.ArkData' ? {preferences: mockPreferences} : {}});
vm.runInContext(compile(load('model/CodexTimeline.ets')), ctx);
const {buildCodexTimeline, codexTimelineGroupMembership, decorateCodexReadingRows,
  codexTimelineIndexOf, resolveCodexTimelineProcess} = ctx.exports;
const start = new Date(2025, 6, 8, 23, 58).getTime() / 1000;
const msg = (id, role, kind='', status='', time=start) => ({id, role, text:id, turnId:'t1', turnState:'completed',
  activityKind:kind, activityStatus:status, aliases:[], images:[], resources:[], imageCount:0, timestamp:time});
const data = [msg('prompt','user'), msg('commentary','assistant'), msg('cmd','activity','command','completed'),
  msg('bad','activity','command','failed'), msg('file','activity','file','completed'),
  msg('approval','activity','approval','completed'), msg('q','activity','requestUserInput','completed'),
  msg('new','activity','new-kind','completed'),msg('unknown','activity','command',''),
  msg('active','activity','command','running'),msg('partial','activity','command','incomplete'),
  msg('answer','assistant','','', (start+150)*1000)];
const rows = decorateCodexReadingRows(buildCodexTimeline(data,'',false,new Map(),true));
const processRow = rows.find(row=>row.kind==='process');
assert.deepEqual(Array.from(processRow.items,x=>x.id),['cmd','bad','file']);
assert.equal(processRow.hasFailure, true);
assert.equal(processRow.failureCount, 1, 'focus mode must keep the archived failure badge');
assert.equal(rows[codexTimelineIndexOf(rows,'bad')], processRow, 'failure details remain addressable');
for (const value of ['approval','q','new','unknown','active','partial','answer','commentary']) {
  assert.equal(rows[codexTimelineIndexOf(rows,value)].kind,'message',value+' must stay visible');
}
assert.deepEqual(Array.from(rows.flatMap(x=>x.items), x=>x.id).sort(),data.map(x=>x.id).sort(),
  'one presentation per canonical record');
assert.equal(rows[0].dateLabel,'2025 年 7 月 8 日');
assert.equal(rows[1].dateLabel,'');
assert.equal(rows.at(-1).dateLabel,'2025 年 7 月 9 日','millisecond timestamps must not create a bogus date');
assert.deepEqual(Array.from(rows.filter(x=>x.showByline),x=>x.items[0].id),['commentary']);
const next = msg('reply2','assistant');next.turnId='t2';
assert.equal(decorateCodexReadingRows(buildCodexTimeline([...data,next],'' )).at(-1).showByline,true);
const frozen=codexTimelineGroupMembership(data,'',true);
const reading=buildCodexTimeline([{...msg('older','activity','web','completed'),turnId:'t0'},...data],'',true,frozen,true);
assert.equal(resolveCodexTimelineProcess(reading,processRow).key,processRow.key,'paging while focused retains expanded record');
assert.notEqual(reading[0].key,processRow.key,'newly paged turns cannot steal a frozen group');
const page=load('pages/Index.ets');
const picker = name => {
  const start=page.indexOf('  private '+name+'(');
  assert.notEqual(start,-1,name);
  return page.slice(start,page.indexOf('\n  private ',start+1));
};
vm.runInContext(compile('class Harness {'+['restoreCodexFocusReading','toggleCodexFocusReading',
  'toggleCodexTurnProcess','isCodexTurnProcessExpanded'].map(picker).join('\n')+'} this.Harness=Harness;'),ctx);
vm.runInContext(compile(load('service/CodexUiStateStore.ets')),ctx);
const store=ctx.exports.default;
ctx.codexTimelineGroupMembership=codexTimelineGroupMembership;
(async()=>{
  assert.equal(await store.loadFocusReading({}),false);
  await Promise.all([store.saveFocusReading({},true),store.saveFocusReading({},false),store.saveFocusReading({},true)]);
  assert.equal(await store.loadFocusReading({}),true);
  assert.deepEqual([...prefs.keys()],['deviceFocusReading'],'no thread or paired-PC state writes');
  let finishLoad;
  ctx.codexUiStateStore={loadFocusReading:()=>new Promise(r=>{finishLoad=r}),saveFocusReading:async()=>{}};
  const h=Object.assign(new ctx.Harness(),{codexFocusReading:false,codexFocusPreferenceEpoch:0,
    codexFocusExpandedTurnItemIds:[],codexExpandedTurnItemIds:[],selectedCodexMessages:data,
    selectedCodexActiveTurnId:'',getContext:()=>({}),pauseCodexChatFollowing(){},syncCodexListRows(){},
    animateCodexFold:f=>f()});
  h.restoreCodexFocusReading();h.toggleCodexTurnProcess(processRow);h.toggleCodexFocusReading();
  finishLoad(false);await Promise.resolve(); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(h.codexFocusReading,true,'a delayed load cannot undo a user choice');
  assert.equal(h.isCodexTurnProcessExpanded(processRow),false);
  h.toggleCodexFocusReading();assert.equal(h.isCodexTurnProcessExpanded(processRow),true);
  console.log('PASS: device reading preference, protected events, independent folding, dates, bylines and paged anchors');
})().catch(e=>{console.error(e);process.exitCode=1});
