const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const root = path.resolve(__dirname, '../main/ets');
const page = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const client = fs.readFileSync(path.join(root, 'service/RemoteInputClient.ets'), 'utf8');
const extract = (source, name) => {
  const start = source.indexOf(`  private ${name}(`);
  assert(start >= 0, name);
  const end = source.indexOf('\n  private ', start + 1);
  return source.slice(start, end);
};
const compile = source => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
const context = { exports: {}, Date, console, setTimeout, clearTimeout, CodexUiState: class {
  cachedSnapshotJson = ''; cachedThreadJson = ''; cachedThreads = {};
} };
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexModels.ets'), 'utf8')), context);
const names = ['acceptCodexRevision', 'mergeCodexTaskStatuses', 'codexTimelineRenderKey', 'currentCodexUiState',
  'serializeCodexCacheWindow', 'cloneCodexMessage'];
vm.runInContext(compile(`class Harness {${names.map(name => extract(page, name)).join('\n')}}`) + ';this.Harness=Harness;', context);
const h = new context.Harness();
Object.assign(h, { codexSyncSession: '', codexSyncRevisions: new Map(), codexTasks: [],
  codexResolvedStatuses: new Map(), codexThreadCaches: {}, codexModels: [],
  selectedCodexMessages: [], selectedCodexActivities: [], codexTaskPreview: () => '',
  selectedCodexTaskId: '', restoredCodexTaskId: '' });
assert.equal(h.acceptCodexRevision({ id: 'a', syncSession: 'server-1', revision: 3 }), true);
assert.equal(h.acceptCodexRevision({ id: 'a', syncSession: 'server-1', revision: 2 }), false);
assert.equal(h.acceptCodexRevision({ id: 'a', syncSession: 'server-2', revision: 0 }), true);
assert.equal(h.acceptCodexRevision({ id: 'a', syncSession: '', revision: 0 }), true);
const current = { id: 'a', syncSession: 'server-2', revision: 4, status: 'idle' };
h.codexTasks = [current]; h.acceptCodexRevision(current);
assert.equal(h.mergeCodexTaskStatuses([{ ...current, revision: 2, status: 'active' }])[0].status, 'idle');
const message = { id: 'message', renderKey: 'content-version', deliveryState: '' };
Object.defineProperty(message, 'images', { get() { throw new Error('should not inspect image bytes'); } });
assert.equal(h.codexTimelineRenderKey({ key: 'message-id', items: [message] }), 'message-id');
message.renderKey = 'second-content-version';
assert.equal(h.codexTimelineRenderKey({ key: 'message-id', items: [message] }), 'message-id',
  'streaming and attachment updates must not create a new list item');
assert(page.includes('LazyForEach(this.codexTimelineDataSource,'));
for (let i = 0; i < 8; i++) { h.selectedCodexTaskId = `task-${i}`; h.currentCodexUiState(); }
assert.equal(Object.keys(h.codexThreadCaches).length, 6);
assert.equal(h.codexThreadCaches['task-0'], undefined);
assert(h.codexThreadCaches['task-7']);
{
  const reader = Object.assign(new context.Harness(), {
    codexTasks: [], codexModels: [], selectedCodexTaskId:'large', codexThreadCaches:{},
    codexTaskPreview:()=>'', codexHistoryHasMore:false
  });
  const row = (id,text) => Object.assign(new context.exports.CodexMessage(), {id,role:'assistant',text,turnId:'turn'});
  reader.selectedCodexMessages=[row('old','旧内容')];
  const saved=reader.currentCodexUiState();
  const rows=Array.from({length:15},(_,i)=>row('m'+i,'长文'.repeat(29000)+'#'+i));
  reader.selectedCodexMessages=rows;
  const next=reader.currentCodexUiState();
  const page=JSON.parse(next.cachedThreads.large);
  assert.equal(page.messages.at(-1).id,'m14','a large window must not leave the older task copy behind');
  assert.equal(next.cachedThreadJson,next.cachedThreads.large);
  assert(next.cachedThreadJson.length<=800000 && page.hasMoreBefore);
  assert(page.messages.length>1 && page.messages.length<15);
  assert.deepEqual(page.messages.map(m=>m.text),rows.slice(-page.messages.length).map(m=>m.text));
  assert.equal(JSON.parse(saved.cachedThreads.large).messages[0].id,'old','pending saves are immutable');
  reader.selectedCodexTaskId='other';
  reader.selectedCodexMessages=[row('other','另一份正文')];
  assert.equal(reader.currentCodexUiState().cachedThreads.large,next.cachedThreadJson);
  const photo=Object.assign(row('media','图文📷正文'),{images:Array(4).fill('data:image/png;base64,'+'a'.repeat(240000)),
    resources:[Object.assign(new context.exports.CodexResource(),{kind:'web',url:'https://example.test/'})]});
  reader.selectedCodexMessages=[row('before','保留'),photo];
  const mediaState=reader.currentCodexUiState();
  const body=context.exports.parseCodexThread(JSON.parse(mediaState.cachedThreadJson));
  assert.equal(body.messages.length,2);
  assert.equal(body.messages[1].text,photo.text);
  assert.equal(body.messages[1].resources[0].url,photo.resources[0].url);
  assert.equal(body.messages[1].imageCount,4);
  assert.equal(body.messages[1].images.length,0);
  assert.equal(photo.images.length,4,'saving an oversized preview cannot edit the live conversation');
  reader.selectedCodexMessages=[row('unbounded','超'.repeat(800001))];
  const skipped=reader.currentCodexUiState();
  assert.equal(skipped.cachedThreadJson,'');
  assert.equal(skipped.cachedThreads.other,undefined,'never keep an old snapshot when even the newest body is too large');
  assert.equal(skipped.cachedThreads.large,next.cachedThreadJson);
}
const snapshot = context.exports.parseCodexSnapshot({ type: 'codex_catalog', section: 'catalog',
  available: true, quotaUpdated: false, modelsUpdated: true, models: [] });
assert.equal(snapshot.section, 'catalog'); assert.equal(snapshot.quotaUpdated, false);
vm.runInContext(compile(`class ClientHarness {wireClosedTurns=new Set();wireLatestTurns=new Map();${extract(client, 'acceptWireRevision')}\n${extract(client, 'handlePayload')}}`) + ';this.ClientHarness=ClientHarness;', context);
let notifications = 0;
const c = new context.ClientHarness();
Object.assign(c, { terminalEvents: new Set(), wireActiveTurns: new Map(), wireSession: '', wireRevisions: new Map(),
  listener: { onCodexEvent() { notifications++; } } });
const event = { type: 'codex_event', event: 'turn/completed', params: { threadId: 'a', turn: { id: 'turn-1' } } };
c.handlePayload(event); c.handlePayload(event);
assert.equal(notifications, 1);
c.handlePayload({ ...event, params: { threadId: 'a', turn: { id: 'turn-2' } } });
assert.equal(notifications, 2);
{
  const signal=[];
  c.listener.onCodexEvent=(event,id,turn,live)=>signal.push(live);
  c.handlePayload({...event,params:{threadId:'history',turnId:'previous',updatedAt:123}});
  c.handlePayload({...event,params:{threadId:'history',turnId:'live',liveTurn:true}});
  c.handlePayload({...event,params:{threadId:'other',turn:{id:'silent'},liveTurn:false}});
  assert.deepEqual(signal,[false,true,false], 'old summary replays update state but never notify');
}
{
  const accepted=[];
  const phone=Object.assign(new context.ClientHarness(),{terminalEvents:new Set(),wireSession:'',
    wireRevisions:new Map(),wireActiveTurns:new Map(),listener:{onCodexEvent:(name,id,turn)=>accepted.push([name,turn])}});
  function wire(name,id,revision){
    phone.handlePayload({type:'codex_event',event:name,params:{threadId:'t',turn:{id},syncSession:'s',revision}});
  }
  wire('turn/started','B',11);
  const snapshot=(extra,revision)=>phone.acceptWireRevision({id:'t',syncSession:'s',updateMode:'summary',...extra,revision});
  assert.equal(snapshot({activeTurnId:'',completedTurnId:'A',status:'idle'},99), false);
  assert.equal(phone.wireActiveTurns.get('t'), 'B');
  assert.equal(phone.wireRevisions.get('t'), 11);
  for (const broken of [Number.NaN, Infinity, -1, '42', 1.5, Number.MAX_SAFE_INTEGER+1]) {
    wire('turn/started','invalid',broken);
    assert.equal(phone.wireActiveTurns.get('t'), 'B');
    assert.equal(phone.wireRevisions.get('t'), 11);
  }
  assert.equal(phone.acceptWireRevision({threadId:'t',syncSession:'new',revision:'bad'}),false);
  assert.equal(phone.wireSession,'s');
  for (const event of ['turn/completed','turn/failed','turn/interrupted']) wire(event,'A',30);
  wire('turn/completed','B',12);
  assert.equal(snapshot({activeTurnId:'B',status:'active'},98), false);
  assert.equal(phone.wireRevisions.get('t'), 12);
  wire('turn/started','B',90);
  wire('turn/completed','B',91);
  wire('turn/started','C',13);
  wire('thread/status/changed','B',99);
  wire('turn/completed','C',14);
  assert.deepEqual(accepted,[['turn/started','B'],['turn/completed','B'],
    ['turn/started','C'],['turn/completed','C']]);
  assert.equal(phone.wireRevisions.get('t'),14);
  wire('turn/started','D',15);
  assert.equal(snapshot({completedTurnId:'D',status:'systemError'},16),true);
  assert.equal(phone.wireActiveTurns.has('t'),false);
  wire('turn/started','D',99);
  wire('thread/status/changed','D',99);
  wire('turn/started',{bad:true},99);
  assert.equal(snapshot({activeTurnId:'D',status:'active'},99),false);
  assert.equal(snapshot({activeTurnId:{bad:true},status:'active'},99),false);
  assert.equal(phone.wireRevisions.get('t'),16,'a late start after a completed read cannot hide the notification');
  wire('turn/failed','D',16);
  wire('turn/failed','D',99);
  assert.equal(snapshot({completedTurnId:'E',status:'idle',activeTurnId:''},17),true);
  wire('turn/started','F',18);
  wire('turn/started','E',90);
  assert.equal(phone.wireActiveTurns.get('t'),'F');
  assert.equal(phone.wireRevisions.get('t'),18);
  assert.deepEqual(accepted.slice(4),[['turn/started','D'],['turn/failed','D'],['turn/started','F']]);
  wire('turn/failed','F',19);
  wire('turn/completed','E',100);
  assert.equal(snapshot({completedTurnId:'E',activeTurnId:'',status:'idle'},101),false);
  assert.equal(phone.wireRevisions.get('t'),19,'an earlier read must not mask the newer failure');
  assert.deepEqual(accepted.at(-1),['turn/failed','F']);
  assert.equal(phone.acceptWireRevision({id:'t',syncSession:'next',activeTurnId:'E',revision:1}),true);
  assert.equal(phone.wireClosedTurns.size,0,'read fences are scoped to the Bridge session');
  for(let n=0;n<520;n++) phone.acceptWireRevision({id:'x',syncSession:'next',completedTurnId:'turn-'+n,revision:n});
  assert.equal(phone.wireClosedTurns.size,512);
  for(const extra of [{syncSession:{bad:true}},{activeTurnId:1},{completedTurnId:[]},{threadId:'other'}]) {
    assert.equal(context.exports.canDecodeCodexThread({id:'t',...extra}),false);
  }
}
assert.equal(c.acceptWireRevision({ threadId: 'a', syncSession: 'live', revision: 10 }), true);
c.handlePayload({ ...event, params: { threadId: 'a', syncSession: 'live', revision: 9, turnId: 'old' } });
assert.equal(notifications, 2);
vm.runInContext(compile(`class RequestHarness {readDispatch=new Map();
  ${extract(client, 'dispatchCodexRead')}
  ${extract(client, 'enqueueCodexRequest')}}`) + ';this.RequestHarness=RequestHarness;', context);
(async () => {
  const urgent = new context.RequestHarness();
  Object.assign(urgent, { codexRequestChain: new Promise(() => {}), codexRequestGeneration: 1,
    controlChains: new Map(), controlSentAt: new Map(), sendObject: async () => true });
  const sent = await Promise.race([urgent.enqueueCodexRequest({ type: 'codex_interrupt' }),
    new Promise(resolve => setTimeout(() => resolve(false), 200))]);
  assert.equal(sent, true, 'stop must not wait behind the stalled read queue');
  const sends=[];
  const photos=Object.assign(new context.RequestHarness(),{codexRequestChain:Promise.resolve(),
    codexRequestGeneration:1,resourceRequestIds:new Map([['shown','image']]),lastCodexRequestAt:0,
    sendObject:async m=>{sends.push(m.id);return true}});
  assert.equal(await photos.enqueueCodexRequest({type:'codex_resource_request',id:'gone'}),false);
  assert.equal(await photos.enqueueCodexRequest({type:'codex_resource_request',id:'shown'}),true);
  assert.deepEqual(sends,['shown'],'skip canceled requests before they consume an outbound slot');
  console.log('PASS: stale-state rejection, session recovery, bounded multi-task cache, image-free render keys, independent catalog, terminal deduplication and control priority');
})().catch(error => { console.error(error); process.exitCode = 1; });
