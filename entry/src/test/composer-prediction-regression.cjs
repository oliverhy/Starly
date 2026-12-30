const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = file => fs.readFileSync(path.resolve(__dirname, '../main/ets/', file + '.ets'), 'utf8');
const page = read('pages/Index');
const remote = read('service/RemoteInputClient');
const storage = read('service/CodexUiStateStore');
function method(text, name) {
  const at = text.search(new RegExp('^  (private )?(async )?' + name + '\\(', 'm'));
  assert(at >= 0, name);
  return text.slice(at, text.indexOf('\n  }', at) + 4);
}
const timers = new Map();
let seq = 0;
const context = vm.createContext({
  clearTimeout: id => timers.delete(id),
  setTimeout: (fn, delay) => { timers.set(++seq, {fn, delay}); return seq; },
  CodexWireMessage: class {}, CodexGoal: class {}, ConnectionEvent: {Prediction:'composer.prediction'},
  codexUiStateStore: { async saveComposerPredictions() {}, async loadComposerPredictions() { return true; } },
  parseCodexThread: value => value
});
function makeHarness(text, names) {
  const src = 'class Harness {\n' + names.map(n => method(text, n)).join('\n') + '\n}';
  return vm.runInContext('(() => {' + ts.transpileModule(src, {
    compilerOptions: {target: ts.ScriptTarget.ES2020}
  }).outputText + ';return Harness;})()', context);
}
context.exports={};
vm.runInContext(ts.transpileModule(read('model/CodexComposerDrafts'),{compilerOptions:{
  target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText,context);
Object.assign(context,context.exports);
const Page = makeHarness(page, ['clearCodexPrediction', 'observeCodexPredictionDetail', 'observeCodexPredictionTurn', 'codexPredictionSource',
  'switchCodexDraft','clearCodexImage','cancelCodexVoiceInput',
  'visibleCodexPrediction', 'acceptCodexPrediction', 'onCodexForegroundChange',
  'showInlineStudio', 'resetCodexImmersion', 'openRemoteCodexTask', 'openDesktopCodexTask', 'selectCodexTask', 'showCachedCodexThread',
  'handleNotificationTaskOpen', 'preparePendingNotificationTask', 'openPendingNotificationTask',
  'setCodexPredictionPreference', 'restoreCodexPredictionPreference', 'armCodexPredictionCheck']);
const Remote = makeHarness(remote, ['requestCodexPrediction', 'cancelCodexPrediction', 'handlePayload']);
const flush = () => new Promise(done => setImmediate(done));
function tick(delay) {
  for (const [id, timer] of [...timers]) {
    if (timer.delay !== delay) continue;
    timers.delete(id);
    timer.fn();
  }
}
assert.match(storage, /get\('deviceCodexPredictions', false\)/);
assert.match(page, /codexPredictionEnabled: boolean = false/);
assert.match(page, /placeholder: this\.visibleCodexPrediction\(\)/);
assert.doesNotMatch(method(page, 'acceptCodexPrediction'), /sendCodex|submit|enqueue/);
const sent = [];
const traces = [];
const link = context.remoteInputClient = Object.assign(new Remote(), {
  setDesktopStreaming() {}, requestCodexSnapshot() {}, requestCodexQueueSnapshot() {},
  predictionSupported:false, traceConnection:(event, transport, code) => traces.push(code),
  connected: true, watchedThreadId: 'a', routeGeneration: 3, wireSession: 's', activeTransport: 'lan',
  createRequestId: () => 'request-' + (++seq),
  async sendObject(request) { sent.push(request); return true; }
});
const msg = {turnId:'t', role:'assistant', text:'完成', turnState:'completed', phase:'final_answer'};
const fresh = () => Object.assign(new Page(), {
  predictionAttempts:new Map(), predictionPending:'', predictionRecoverThread:'',
  predictionGeneration:0, predictionTimer:-1, predictionTurn:'', predictionKey:'', codexPredictionText:'',
  codexPredictionEnabled:true, codexDeliveryMode:'native_queue', taskEngine:'codex', mainSection:'codex',
  selectedCodexTaskId:'a', isConnected:true, readingForeground:true, isCodexConversationOpen:true,
  selectedCodexStatus:'idle', selectedCodexMessages:[msg], codexCommand:'', codexImages:[], pendingCodexSends:new Map(),
  isSelectedCodexWaitingForAnswer:()=>false, studioPendingApprovals:()=>[], codexStudioQueueItems:()=>[],
  hasRunningCodexQueueItem:()=>false
});
// Exercise the actual navigation handlers. A cached page is painted synchronously;
// the caller delivers the computer's response separately, as the app listener does.
function navigation(wide=false) {
  const h = Object.assign(fresh(), {
    refreshImageProgress(){},codexDrafts:new context.CodexComposerDrafts(),codexDraftKey:'thread:other',codexImageGeneration:0,
    predictionPreferenceEpoch:0, isCodexConversationOpen:false, codexStudioBrowseTasks:true,
    codexContextRepair:{reset(){}},
    codexUnreadCounts:{}, codexThreadCaches:{}, reads:[], getContext:()=>({}),
    useTwoPaneCodexLayout:()=>wide, isCodexProjectExpanded:()=>true,
    applyCodexThreadDetail(d) { this.selectedCodexMessages = d.messages; },
    async requestSelectedCodexThread() {
      link.watchedThreadId = this.selectedCodexTaskId;
      this.reads.push(this.selectedCodexTaskId);
    }
  });
  for (const fn of ['resetChatMessageMenu','closeCodexFilePanel','closeCodexChatViewer','resetCodexComposerMotion',
    'clearCodexResourceRequest','closeCodexVisualization','pauseCodexChatFollowing','clearCodexDetailTimers',
    'clearCodexHistoryRequest','rememberCodexTaskStatus','prepareSelectedCodexTask','reconcileSelectedCodexQueueMessages',
    'scheduleCodexUiStateSave','currentCodexUiState','startCodexAutoRefresh','scrollCodexChatToBottom',
    'performCodexChatBottomScroll','isCodexChatAtLatest','focusRequestedCodexQuestion']) {
    h[fn] = () => {};
  }
  let selected = 'other';
  Object.defineProperty(h,'selectedCodexTaskId',{get:()=>selected,set(id) {
    if (id !== selected) { selected = id; h.resetCodexImmersion(); }
  }});
  return h;
}
const response = (request, change={}) => link.handlePayload({
  type:'codex_prediction', id:request.id, threadId:request.threadId, turnId:request.turnId,
  text:'换一种表述。', ...change
}, 'lan');
(async () => {
  let h = fresh();
  h.observeCodexPredictionTurn(''); // history alone
  tick(650);
  assert.equal(sent.length, 0);
  h.observeCodexPredictionTurn('t');
  tick(650);
  assert.equal(sent.length, 0, 'no request on older bridge');
  link.predictionSupported = true;
  for (const blocked of [
    {codexPredictionEnabled:false}, {readingForeground:false}, {codexDeliveryMode:'desktop'},
    {isConnected:false}, {selectedCodexStatus:'active'}, {selectedCodexActiveTurnId:'t'},
    {codexCommand:'草稿'}, {codexImages:[{uri:'image'}]}, {codexVoiceListening:true},
    {isSelectedCodexWaitingForAnswer:()=>true}, {studioPendingApprovals:()=>[{}]},
    {codexStudioQueueItems:()=>[{}]}, {hasRunningCodexQueueItem:()=>true},
    {pendingCodexSends:new Map([['r',{threadId:'a'}]])},
    {selectedCodexMessages:[{...msg,phase:'commentary'}]}, {selectedCodexMessages:[msg,{role:'user'}]},
    {selectedCodexMessages:[{...msg,turnState:'interrupted'}]}
  ]) {
    Object.assign(fresh(), blocked).observeCodexPredictionTurn('t');
    tick(650);
    assert.equal(sent.length,0, Object.keys(blocked)[0]);
  }
  h = fresh();
  h.selectedCodexStatus = 'active';
  h.selectedCodexActiveTurnId = 't';
  h.observeCodexPredictionTurn('t');
  h.selectedCodexStatus = 'idle';
  h.selectedCodexActiveTurnId = '';
  h.observeCodexPredictionTurn('');
  h.observeCodexPredictionTurn('t');
  tick(650);
  assert.equal(sent.length,1);
  assert.equal(sent[0].type,'codex_prediction_request');
  assert.equal(sent[0].text,undefined);
  response(sent[0],{id:'wrong'});
  await flush();
  assert.equal(h.visibleCodexPrediction(),'');
  response(sent[0]);
  await flush();
  assert.equal(h.visibleCodexPrediction(),'换一种表述。');
  assert.equal(h.codexCommand,'');
  h.acceptCodexPrediction();
  assert.equal(h.codexCommand,'换一种表述。');
  assert.equal(h.visibleCodexPrediction(),'');
  h.codexCommand = '';
  h.observeCodexPredictionTurn('t');
  tick(650);
  assert.equal(sent.length,1,'accepting is not sending or a retry');
  for (const scenario of ['draft','switch','disconnect','new turn','wrong turn','expired','dismiss','route','timeout']) {
    h = fresh();
    h.observeCodexPredictionTurn('t');
    tick(650);
    const req = sent.at(-1);
    if (scenario==='draft') h.codexCommand = '我在写';
    if (scenario==='switch') h.selectedCodexTaskId = 'b';
    if (scenario==='disconnect') h.isConnected = false;
    if (scenario==='new turn') h.selectedCodexActiveTurnId = 'next';
    if (scenario==='expired') req.expiresAt = 0;
    if (scenario==='dismiss') h.clearCodexPrediction();
    if (scenario==='route') link.routeGeneration++;
    if (scenario==='timeout') tick(25000);
    response(req, scenario==='wrong turn'?{turnId:'old'}:{});
    await flush();
    assert.equal(h.visibleCodexPrediction(),'',scenario);
    h.acceptCodexPrediction();
    assert.equal(h.codexCommand,scenario==='draft'?'我在写':'',scenario);
    assert.equal(link.predictionId,'');
  }
  const recent = {...msg, timestamp:Math.floor(Date.now()/1000)};
  const detail = {id:'a',updateMode:'latest',messages:[recent]};
  let n = sent.length;
  h = fresh();
  h.observeCodexPredictionDetail(detail);
  tick(650);
  assert.equal(sent.length,n,'opening old history is not a completion');
  h.clearCodexPrediction(true);
  for (const change of [{id:'b'}, {updateMode:'older'}, {completedTurnId:'different'}, {revision:-1},
    {messages:[{...recent,turnState:'interrupted'}]}, {messages:[{...recent,text:'  '}]},
    {messages:[{...recent,timestamp:0}]}, {messages:[{...recent,timestamp:recent.timestamp+120}]},
    {messages:[{...recent,timestamp:recent.timestamp-2000}]}, {messages:[{...recent,phase:'commentary'}]},
    {messages:[{...recent,role:'user'}]}]) {
    h.observeCodexPredictionDetail({...detail,...change});
    tick(650);
    assert.equal(sent.length,n);
  }
  h.observeCodexPredictionDetail(detail); // no completion event or turn id in header
  tick(650);
  h.observeCodexPredictionDetail({...detail,completedTurnId:'t'});
  h.observeCodexPredictionTurn('t');
  tick(650);
  assert.equal(sent.length,n+1,'one catch-up only');
  response(sent.at(-1),{status:'ready',mode:'isolated'});
  await flush();
  assert.equal(h.visibleCodexPrediction(),'换一种表述。');
  assert.equal(traces.at(-1),2);
  h.clearCodexPrediction(true);
  h.observeCodexPredictionDetail(detail);
  tick(650);
  assert.equal(sent.length,n+1,'terminal result survives reconnect');
  h = fresh();
  h.selectedCodexMessages = [recent];
  h.syncCodexReadingBars = () => {};
  let reads = 0;
  h.requestSelectedCodexThread = (force,resume) => { assert(force && resume); reads++; };
  h.readingForeground = false;
  h.onCodexForegroundChange();
  h.observeCodexPredictionDetail(detail);
  tick(650);
  assert.equal(sent.length,n+1,'no prediction in background');
  h.readingForeground = true;
  h.onCodexForegroundChange();
  assert.equal(reads,1);
  h.observeCodexPredictionDetail({id:'a',updateMode:'caught_up',messages:[]});
  tick(650);
  assert.equal(sent.length,n+2,'verified replay with no new body');
  response(sent.at(-1),{text:'',status:'empty'});
  await flush();
  const old = fresh();
  old.selectedCodexMessages = [{...recent,timestamp:recent.timestamp-1900}];
  old.observeCodexPredictionTurn('t');
  tick(650);
  assert.equal(sent.length,n+2,'no stale turn replay');
  for (const status of ['failed','timeout','busy','queued','empty','stale','goal','unsafe','duplicate','no_context']) {
    h = fresh();
    n = sent.length;
    h.observeCodexPredictionTurn('t');
    tick(650);
    const req = sent.at(-1);
    response(req,{text:'',status});
    await flush();
    h.observeCodexPredictionTurn('t');
    tick(650);
    assert.equal(sent.length,n+1);
    tick(8500);
    if (['failed','timeout','busy','queued'].includes(status)) {
      assert.equal(sent.length,n+2,status);
      assert.notEqual(sent.at(-1).id,req.id);
      assert.equal(traces.at(-1),15);
      response(req);
      tick(25000);
      await flush();
      assert.equal(h.visibleCodexPrediction(),'');
      h.observeCodexPredictionTurn('t');
      tick(8500);
      assert.equal(sent.length,n+2,'at most one retry');
    } else assert.equal(sent.length,n+1,status);
  }
  h = fresh();
  h.observeCodexPredictionTurn('t');
  tick(650);
  n = sent.length;
  response(sent.at(-1),{text:'',status:'failed'});
  await flush();
  h.codexCommand = '保留我的草稿';
  tick(8500);
  assert.equal(sent.length,n,'no retry over a draft');
  assert.equal(timers.size,0);
  // On the phone the completion for 'a' had been delivered while viewing a
  // different conversation. There is no new turn/completed after opening 'a'.
  for (const route of ['tap','notification','same-notification','wide','enable','late-preference']) {
    h = navigation(route === 'wide');
    n = sent.length;
    h.codexThreadCaches.a = JSON.stringify(detail);
    if (route === 'notification') h.handleNotificationTaskOpen('a');
    else if (route === 'wide') await h.openDesktopCodexTask('a','project');
    else if (route === 'same-notification') {
      h.selectedCodexTaskId = 'a';
      h.isCodexConversationOpen = true;
      h.handleNotificationTaskOpen('a');
    } else if (route === 'tap') h.openRemoteCodexTask('a');
    else {
      h.codexPredictionEnabled = false;
      h.openRemoteCodexTask('a');
      h.observeCodexPredictionDetail(detail);
      if (route === 'enable') h.setCodexPredictionPreference(true);
      else h.restoreCodexPredictionPreference();
    }
    await flush();
    assert.equal(h.reads.at(-1),'a',route+' should refresh the selected task');
    tick(320); tick(520); tick(650);
    assert.equal(sent.length,n,route+' must not use only the cache');
    h.observeCodexPredictionDetail({...detail,completedTurnId:'t'});
    tick(650);
    assert.equal(sent.length,n+1,route+' must catch up without a live completion event');
    assert.equal(sent[n].threadId,'a');
    assert.equal(sent[n].turnId,'t');
    response(sent[n],{status:'ready',mode:'isolated'});
    await flush();
    assert.equal(h.visibleCodexPrediction(),'换一种表述。',route);
    assert.equal(h.codexCommand,'');
    h.clearCodexPrediction();
    h.openRemoteCodexTask('other');
    h.openRemoteCodexTask('a');
    h.observeCodexPredictionDetail(detail);
    tick(320); tick(520); tick(650); tick(8500);
    assert.equal(sent.length,n+1,route+' must not predict a second time');
  }
  n = sent.length;
  for (const blocked of [
    {codexCommand:'已有草稿'}, {codexVoiceListening:true}, {codexImages:[{data:'image'}]},
    {codexDeliveryMode:'desktop'}, {codexPredictionEnabled:false}, {taskEngine:'deepseek'},
    {selectedCodexArchived:true}, {studioPendingApprovals:()=>[{}]}, {isSelectedCodexWaitingForAnswer:()=>true},
    {codexStudioQueueItems:()=>[{}]}, {pendingCodexSends:new Map([['r',{threadId:'a'}]])}
  ]) {
    h = Object.assign(navigation(),{selectedCodexTaskId:'a',codexDraftKey:'thread:a'},blocked);
    h.openRemoteCodexTask('a');
    h.observeCodexPredictionDetail(detail);
    tick(520); tick(650);
    assert.equal(sent.length,n,Object.keys(blocked)[0]);
    assert.equal(h.codexCommand,blocked.codexCommand ?? '');
  }
  let canceledVoice=0;
  context.speechService={async release(){canceledVoice++}};
  h = Object.assign(navigation(),{codexVoiceTarget:true,codexVoiceListening:true,voicePressSequence:10,
    codexCommand:'draft-a',codexImages:[{uri:'a.jpg',
    data:'fixture'},{uri:'b.jpg',data:'another'}]});
  h.openRemoteCodexTask('b');
  assert.equal(canceledVoice,1);
  assert.equal(h.codexVoiceTarget,false);
  assert.equal(h.codexVoiceListening,false);
  assert.equal(h.voicePressSequence,11);
  assert.equal(h.codexCommand,'');
  assert.equal(h.codexImages.length,0);
  assert.equal(h.codexImagePicking,false);
  h.codexCommand='draft-b';
  h.openRemoteCodexTask('other');
  assert.equal(h.codexCommand,'draft-a');
  assert.equal(h.codexImages.map(i=>i.data).join(','),'fixture,another');
  assert.equal(h.codexImages[0].uri,'a.jpg');
  h.openRemoteCodexTask('b');
  assert.equal(h.codexCommand,'draft-b');
  h.clearCodexPrediction();
  h = navigation();
  h.handleNotificationTaskOpen('a','waiting-for-answer');
  h.observeCodexPredictionDetail(detail);
  h.observeCodexPredictionTurn('t');
  tick(520); tick(650);
  assert.equal(sent.length,n,'question notification is not a completion');
  h = navigation();
  await h.selectCodexTask('a'); // task list prefetch, no visible chat
  h.observeCodexPredictionDetail(detail);
  tick(650);
  assert.equal(sent.length,n,'list prefetch is not opening the task');
  h.openRemoteCodexTask('a');
  h.observeCodexPredictionDetail({...detail,messages:[{...recent,timestamp:recent.timestamp-1802}]});
  tick(520); tick(650);
  assert.equal(sent.length,n,'do not predict an old reply');
  h.observeCodexPredictionDetail(detail);
  h.openRemoteCodexTask('other');
  h.observeCodexPredictionDetail(detail);
  tick(520); tick(650);
  assert.equal(sent.length,n,'switching tasks cancels the timer and ignores the late detail');
  h.openRemoteCodexTask('a');
  h.observeCodexPredictionDetail(detail);
  h.setCodexPredictionPreference(false);
  tick(520); tick(650);
  assert.equal(sent.length,n,'disabling cancels the scheduled catch-up');
  assert.equal(timers.size,0);
  assert(sent.every(r=>r.type==='codex_prediction_request'));
  console.log('composer prediction regression passed');
})().catch(e => { console.error(e); process.exitCode = 1; });
