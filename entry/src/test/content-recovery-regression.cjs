const assert=require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm');
const ts=require(path.join(process.env.DEVECO_STUDIO_HOME||'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read=p=>fs.readFileSync(path.resolve(__dirname,'../main/ets',p),'utf8');
const compile=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
function method(s,n){
  const a=s.search(new RegExp('^  (?:private )?(?:async )?'+n+'\\(','m'));
  const b=s.indexOf('\n  }',a);assert(a>=0&&b>a,n);return s.slice(a,b+4);
}
const timers=[];
const ctx=vm.createContext({exports:{},console,Observed:target=>target,setTimeout:(fn,delay)=>{timers.push({fn,delay});return timers.length;},
  clearTimeout(id){if(timers[id-1])timers[id-1].canceled=true;}});
const run=s=>vm.runInContext(compile(s),ctx);
run(read('model/CodexModels.ets'));Object.assign(ctx,ctx.exports);
run(read('model/CodexTimeline.ets'));Object.assign(ctx,ctx.exports);
run(read('service/LiveTextReducer.ets'));Object.assign(ctx,ctx.exports);
const wire=read('service/RemoteInputClient.ets'), page=read('pages/Index.ets');
run('class Peer{wireClosedTurns=new Set();threadReadTargets=new Map();readDispatch=new Map();controlChains=new Map();controlSentAt=new Map();'+['acceptWireRevision','deliverCodexThread','deliverCodexReplay','recoverWatchedContent',
  'dispatchCodexRead','resetRequestDispatch',
  'cancelCodexThreadRead','canResumeCodexThread','cancelInactiveThreadReads','enqueueCodexRequest','scheduleSyncRecovery',
  'resetCodexContentIdentity','selectGatewayDevice','retryContentRecovery',
  'finishContentRecovery','resumeIfConnected','requestCodexThread','watchCodexThread','acceptSyncStream','handlePayload',
  'acceptQueueVersion']
  .map(n=>method(wire,n)).join('\n')+'};globalThis.Peer=Peer');
ctx.CodexResumeRequest=class { constructor(){this.afterContentSequence=0;this.contentSession='';} };
run('class Screen{'+['applyCodexThreadDetail','acceptCodexRevision','requestSelectedCodexThread','refreshCodexAutomatically',
  'applySyncedCodexGoal','cloneCodexGoal','applyCodexTaskDelta','cloneCodexTask','sameCodexTaskMetadata',
  'clearCodexDetailTimers','clearCodexDetailWatchdog','measureCodexVisible','scheduleCodexDetailRetry','matchPendingCodexMessage',
  'showCachedCodexThread','deduplicateCodexMessages','equivalentCodexMessage','resolveCodexMessageIdentity','cloneCodexMessage']
  .map(n=>method(page,n)).join('\n')+'};globalThis.Screen=Screen');
if (process.env.STARLY_TEST_NATIVE === '1') {
  const native=require('./native-host.cjs')(ctx,ctx.Screen);
  ctx.LiveTextReducer=native.load('NativeLiveTextReducer').NativeLiveTextReducer;
}
const seen=[], resends=[], meta=[], messages=[];
let recoveries=0, req=0;
const screen=Object.assign(new ctx.Screen(),{
  selectedCodexTaskId:'t',selectedCodexStatus:'idle',selectedCodexActiveTurnId:'',selectedCodexGoal:{goalId:''},
  codexSyncSession:'',codexSyncRevisions:new Map(),codexHistoryReady:true,codexChatUserBrowsing:true,
  codexDetailPendingRequestId:'',codexDetailRequestPending:false,codexDetailRequestToken:0,
  selectedCodexMessages:[{id:'existing'}],mainSection:'codex',isConnected:true,
  clearCodexDetailTimers(){this.codexDetailRequestPending=false;this.codexDetailPendingRequestId='';},
  clearCodexDetailWatchdog(){},applyCodexTaskDelta(d){meta.push(d.status);},rememberCodexTaskStatus(){},
  applySyncedCodexGoal(){},reconcileCodexTimelineSnapshot(){},scheduleCodexUiStateSave(){},
  mergeLatestCodexMessages(ms){messages.push(...ms.map(m=>m.text));},
  reconcileSelectedCodexQueueMessages(){},scheduleCodexDetailRetry(id,ms,resume){resends.push([id,ms,resume]);}
});
const peer=Object.assign(new ctx.Peer(),{
  watchedThreadId:'t',wireSession:'',wireRevisions:new Map(),retiredWireSessions:new Set(),
  contentCursors:new Map(),contentNeeded:new Map(),contentLegacyRevisions:new Map(),contentRecoveryId:'',
  contentRecoveryTimer:-1,retiredSyncStreams:[],
  pendingRequestOperations:new Map(),syncStreamId:'',syncStreamSequence:0,
  liveTextReducer:new ctx.LiveTextReducer(),connected:true,recordResponseTiming(){},
  listener:{onCodexThread(d,r){seen.push([d.updateMode,r]);screen.applyCodexThreadDetail(d,r);}},
  scheduleSyncRecovery(){recoveries++;},notifyNetworkChanged(){this.didCheckNetwork=true;},
  createRequestId(){return 'req-'+(++req);},async requestCodexThread(...args){this.lastRead=args;return true;}
});
function deliver(body, id=''){
  peer.handlePayload({type:body.updateMode==='summary'?'codex_task_delta':'codex_thread',id,thread:body});
}
const thread=(rest)=>({id:'t',syncSession:'bridge-one',revision:4,title:'task',status:'idle',activeTurnId:'',...rest});
const msg=text=>({id:'m',role:'assistant',text});
function track(id){peer.threadReadTargets.set(id,'t');screen.codexDetailPendingRequestId=id;screen.codexDetailRequestPending=true;}

// Neither a late page for another task nor a disconnected patch should
// materialize attachments / parse the text of rows we won't deliver.
{
  const updates=[];
  const q=Object.assign(new ctx.Peer(),{watchedThreadId:'t',wireSession:'bridge-one',
    wireRevisions:new Map(),retiredWireSessions:new Set(),contentCursors:new Map([['t',10]]),
    contentNeeded:new Map(),contentLegacyRevisions:new Map(),scheduleSyncRecovery(){},
    listener:{onCodexThread(d){updates.push(d);}}});
  const resource={get name(){throw Error('summary parsed a discarded attachment');}};
  const body=[{...msg('正文'),resources:[resource]}];
  q.deliverCodexThread(thread({id:'b',title:undefined,updateMode:'latest',messages:body}),'');
  q.deliverCodexThread(thread({updateMode:'delta',contentBase:11,contentSequence:12,messages:body}),'');
  assert.deepEqual(updates.map(d=>[d.updateMode,d.title,d.status,d.messages.length,d.archivedKnown]),
    [['summary','','idle',0,false],['summary','task','idle',0,false]]);
  assert.equal(q.contentCursors.get('t'),10);
  assert.equal(q.contentNeeded.get('t'),12);
}

// Reproduce .54: status/completion beats a slow body carrying the prior revision.
deliver(thread({updateMode:'summary',revision:5}));
track('old-read');
deliver(thread({id:'other',updateMode:'latest',revision:9,contentSequence:10,messages:[msg('wrong thread')]}),'old-read');
assert.equal(screen.codexDetailRequestPending,true);
assert.equal(peer.threadReadTargets.get('old-read'),'t','a mismatched reply cannot consume the request');
assert.deepEqual(meta,['idle']);
deliver(thread({updateMode:'latest',status:'active',activeTurnId:'ended-turn',contentSequence:12,messages:[msg('answer')]}),'old-read');
assert.deepEqual(meta,['idle']);assert.deepEqual(messages,['answer']);
assert.equal(screen.selectedCodexStatus,'idle');assert.equal(screen.selectedCodexActiveTurnId,'');
assert.equal(screen.codexDetailRequestPending,false);assert.equal(peer.contentCursors.get('t'),12);
const streamBeforeLateReply=peer.syncStreamId;
peer.handlePayload({type:'codex_thread',id:'old-read',syncStreamId:'obsolete',syncStreamSeq:1,thread:thread({
  updateMode:'latest',revision:80,contentSequence:81,messages:[msg('duplicate late body')]})});
assert.equal(peer.syncStreamId,streamBeforeLateReply,'a retired reply must not reset the live stream');
assert.equal(peer.contentCursors.get('t'),12,'a completed read must not advance a newer subscription');
assert.deepEqual(messages,['answer']);

// A missing delta is not applied out of order or treated as synchronized.
const future=thread({updateMode:'delta',contentBase:14,contentSequence:16,messages:[msg('last')]});
deliver(future);assert.equal(recoveries,1);assert.deepEqual(messages,['answer']);
peer.threadReadTargets.set('recover','t');
peer.handlePayload({type:'codex_thread',id:'recover',thread:thread({updateMode:'replay',contentSequence:16}),contentReplay:[
  thread({updateMode:'delta',contentBase:12,contentSequence:14,messages:[msg('middle')]}),future]});
assert.deepEqual(messages,['answer','middle','last']);assert.equal(peer.contentCursors.get('t'),16);
assert.deepEqual(seen.at(-1),['caught_up','recover']);
deliver(future);assert.deepEqual(messages,['answer','middle','last'],'live/replay duplicate not delivered twice');

track('stale-snapshot');
deliver(thread({updateMode:'latest',contentSequence:12,messages:[msg('must not overwrite')]}),'stale-snapshot');
assert.deepEqual(resends.at(-1),['t',200,true]);
assert.equal(screen.codexDetailSyncNotice,'正在补读对话…');
assert.equal(messages.at(-1),'last');

// Replacing the Bridge session invalidates its old replay/snapshots.
deliver(thread({syncSession:'bridge-two',updateMode:'latest',revision:0,contentSequence:1,messages:[msg('new bridge')]}));
deliver(thread({updateMode:'latest',revision:99,contentSequence:999,messages:[msg('retired')]}));
assert.equal(messages.at(-1),'new bridge');
assert.equal(peer.contentCursors.get('t'),1);

// A pre-protocol Bridge still accepts older body after a newer summary.
deliver(thread({syncSession:'bridge-legacy',revision:8,updateMode:'summary'}));
deliver(thread({syncSession:'bridge-legacy',revision:7,updateMode:'latest',messages:[msg('legacy body')]}));
assert.equal(messages.at(-1),'legacy body');

// On reopening, a full reply may already be the base of the next live patch.
const parse=ctx.parseCodexThread;
let parses=0;
ctx.parseCodexThread=value=>{parses++;return parse(value);};
const prior='首屏🖼'.repeat(90);
const beforeRecovery=recoveries;
deliver(thread({syncSession:'current',updateMode:'latest',contentSequence:31,messages:[msg(prior)]}));
// An unchanged watch (e.g. refreshing the streaming preference) keeps its cursor and base.
peer.watchCodexThread('t');
deliver(thread({syncSession:'current',updateMode:'delta',contentBase:31,contentSequence:32,
  messages:[{...msg(''),textAppend:'新增',textBaseLength:prior.length,textBaseTail:Array.from(prior).slice(-24).join('')}]}));
assert.equal(messages.at(-1),prior+'新增','a complete snapshot supplies a missing stream baseline');
assert.equal(parses,2,'decode each accepted page or reconstructed delta exactly once');
assert.equal(recoveries,beforeRecovery,'no additional snapshot for the first matching patch');
ctx.parseCodexThread=parse;

function checkSparseUpdates(){
  const first=ctx.parseCodexThread(thread({title:'新任务',archived:true,serviceTier:'fast',updatedAt:100,
    goal:{goalId:'current',updatedAt:200,objective:'当前目标'},status:'active',activeTurnId:'a'}));
  const s=Object.assign(new ctx.Screen(),{selectedCodexTaskId:'t',selectedCodexGoal:first.goal,
    codexGoalExpanded:true,codexGoalEditing:true,codexGoalObjectiveDraft:'还在编辑',
    selectedCodexTitle:first.title,selectedCodexServiceTier:first.serviceTier,selectedCodexUpdatedAt:first.updatedAt,
    selectedCodexArchived:true,selectedCodexStatus:'active',selectedCodexActiveTurnId:'a',codexTasks:[first],
    acceptCodexRevision:()=>true,rememberCodexTaskStatus(){},reconcileCodexTimelineSnapshot(){},
    scheduleCodexUiStateSave(){},mergeLatestCodexMessages(){},reconcileSelectedCodexQueueMessages(){}});
  const push=extra=>s.applyCodexThreadDetail(ctx.parseCodexThread({id:'t',updateMode:'delta',
    activeTurnId:'a',status:'active',messages:[msg('文字继续')],...extra}),'');
  push({goal:{goalId:'old',updatedAt:150}});
  assert.equal(s.codexGoalExpanded,true,'a stale goal must not collapse the current panel');
  push({});
  assert.equal(s.selectedCodexGoal,first.goal);
  assert.equal(s.codexGoalEditing,true);
  assert.equal(s.codexGoalObjectiveDraft,'还在编辑');
  assert.equal(s.selectedCodexTitle,'新任务');
  assert.equal(s.selectedCodexArchived,true);
  assert.equal(s.selectedCodexUpdatedAt,100);
  assert.equal(s.selectedCodexServiceTier,'fast');
  assert.equal(s.codexTasks[0],first,'an omitted field is not an instruction to clear it');
  push({activeTurnId:undefined,status:undefined});
  assert.equal(s.selectedCodexActiveTurnId,'a','a text-only delta does not end the turn');
  assert.equal(s.selectedCodexStatus,'active');
  assert.equal(s.codexTasks[0],first);
  push({goal:null,archived:false,serviceTier:'',updatedAt:101,title:'改名'});
  assert.equal(s.selectedCodexGoal.goalId,'');
  assert.equal(s.codexGoalEditing,false);
  assert.equal(s.codexGoalExpanded,false);
  assert.equal(s.selectedCodexArchived,false);
  assert.equal(s.selectedCodexUpdatedAt,101);
  assert.equal(s.selectedCodexServiceTier,'');
  assert.equal(s.codexTasks[0].title,'改名');
  assert.equal(s.codexTasks[0].archived,false);
  push({activeTurnId:'',status:undefined,completedTurnId:'a'});
  assert.equal(s.selectedCodexStatus,'idle');
  assert.equal(s.selectedCodexActiveTurnId,'');
  assert.equal(s.codexTasks[0].status,'idle');
  push({activeTurnId:'',status:'interrupted'});
  assert.equal(s.selectedCodexStatus,'interrupted');
}
checkSparseUpdates();

function checkFirstSnapshot(){
  const cache=[{id:'cached-old',role:'assistant',text:'缓存旧答复'},
    {id:'local-draft',role:'user',text:'等待确认'}];
  const latest=ctx.parseCodexThread(thread({updateMode:'latest',historyCursor:'rollout:newest-start',
    hasMoreBefore:true,messages:[{id:'newest-start',role:'user',text:'最近对话'}]}));
  const prepared=(browsing,loading=false)=>Object.assign(new ctx.Screen(),{
    selectedCodexTaskId:'t',selectedCodexGoal:{goalId:''},codexHistoryReady:true,codexOpeningRecentWindow:true,
    codexChatUserBrowsing:browsing,codexHistoryLoadingOlder:loading,codexDetailPendingRequestId:'first',
    codexDetailRequestPending:true,selectedCodexMessages:cache.slice(),pendingCodexSends:new Map([['draft',{}]]),
    codexDetailVersion:0,accepted:0,merged:0,
    acceptCodexRevision:()=>false,reconcileCodexTimelineSnapshot(){},scheduleCodexUiStateSave(){},
    clearCodexDetailTimers(){this.codexDetailRequestPending=false;this.codexDetailPendingRequestId='';},
    reconcileRestoredCodexUnread(){},matchPendingCodexMessage:()=>-1,deduplicateCodexMessages:ms=>ms,
    scheduleInitialCodexChatScroll(){this.accepted++;},
    mergeLatestCodexMessages(ms,full,opening){this.merged++;this.restoring=full && opening;},
    reconcileSelectedCodexQueueMessages(){}
  });
  const opening=prepared(false);
  opening.applyCodexThreadDetail(latest,'');
  assert.equal(opening.codexOpeningRecentWindow,true,'background updates cannot consume the opening reply');
  opening.applyCodexThreadDetail(latest,'first');
  assert.deepEqual(Array.from(opening.selectedCodexMessages,m=>m.id),['newest-start','local-draft']);
  assert.equal(opening.codexHistoryCursor,'rollout:newest-start');
  assert.equal(opening.accepted,1,'the opening snapshot replaces a stale cache instead of growing it past the quota');
  assert.equal(opening.codexOpeningRecentWindow,false);
  for (const h of [prepared(true),prepared(false,true)]) {
    h.applyCodexThreadDetail(latest,'first');
    assert.equal(h.selectedCodexMessages[0].id,'cached-old','do not erase cached history under the reader');
    assert.equal(h.merged,1);
    assert.equal(h.restoring,true,'the pending opening response reconciles against the read cursor');
    assert.equal(h.accepted,0);
  }
}
checkFirstSnapshot();

async function checkDetailRetries(){
  const s=Object.assign(new ctx.Screen(),{selectedCodexTaskId:'t',mainSection:'codex',taskEngine:'codex',
    isConnected:true,codexDetailRequestToken:0,codexDetailRetryCount:0,codexDetailRetryTimer:-1,
    codexDetailWatchdogTimer:-1,codexDetailPendingRequestId:'',selectedCodexMessages:[{id:'cached'}]});
  const client=ctx.remoteInputClient,reads=[];
  ctx.remoteInputClient={createRequestId:()=>String(reads.length+1),cancelCodexThreadRead(){},
    async requestCodexThread(...args){reads.push(args);return true;}};
  const stale=()=>s.applyCodexThreadDetail({id:'t',updateMode:'stale'},'recover-old');
  stale();
  const pending=timers[s.codexDetailRetryTimer-1];
  s.applyCodexThreadDetail({id:'t',updateMode:'caught_up'},'recover-new');
  assert(pending.canceled,'a successful replay must retire any pending page retry');
  pending.fn();
  assert.equal(reads.length,0,'a queued callback cannot read again after catch-up');
  for(let n=0;n<3;n++){
    stale();
    timers[s.codexDetailRetryTimer-1].fn();
    s.applyCodexThreadDetail({id:'t',updateMode:'stale'},reads.at(-1)[3]);
  }
  assert.equal(reads.length,3);
  assert.equal(s.codexDetailRetryTimer,-1);
  assert.match(s.codexDetailSyncNotice,/刷新任务/,'exhausted retries should not claim work is ongoing');
  s.codexDetailRetryCount=0;
  stale();
  const old=timers[s.codexDetailRetryTimer-1];
  s.codexOpeningRecentWindow=true;
  await s.requestSelectedCodexThread(true,true);
  assert(old.canceled,'a fresh read replaces a queued retry');
  assert.equal(reads.at(-1)[4],false,'reopening from cache needs a recent page, not only a replay');
  s.clearCodexDetailTimers();
  stale();
  s.taskEngine='deepseek';
  timers[s.codexDetailRetryTimer-1].fn();
  assert.equal(reads.length,4,'do not restart a Codex read over DeepSeek');
  ctx.remoteInputClient=client;
}

async function checkBurstRecovery(){
  const reads=[];
  const q=Object.assign(new ctx.Peer(),{
    connected:true,watchedThreadId:'t',wireSession:'bridge-one',wireRevisions:new Map(),retiredWireSessions:new Set(),
    contentCursors:new Map(),contentNeeded:new Map(),contentLegacyRevisions:new Map(),syncRecoveryTimer:-1,
    async requestCodexSnapshot(){reads.push('list');return true;},
    recoverWatchedContent(){reads.push(this.watchedThreadId);}
  });
  const push=(seq,base)=>q.deliverCodexThread(thread({updateMode:base?'delta':'latest',
    contentBase:base||0,contentSequence:seq,messages:[msg(String(seq))]}),'');
  const flush=()=>{const t=timers[q.syncRecoveryTimer-1];if(t&&!t.canceled)t.fn();};
  push(1);push(3,2);push(2,1);push(3,2);flush();
  assert.deepEqual(reads,[],'a live burst caught up before debounce; no read needed');
  push(5,4);flush();
  assert.deepEqual(reads,['t'],'a body-only gap does not need a full task list');
  push(5);push(7,6);q.scheduleSyncRecovery();push(7);flush();
  assert.deepEqual(reads,['t','list'],'a full page heals content, not missing list events');
  push(9,8);
  await q.watchCodexThread('other');
  await q.watchCodexThread('t');
  flush();
  assert.deepEqual(reads,['t','list'],'a scheduled read belongs to the original visit');
}

function checkReplayChain(){
  const shown=[];
  const q=Object.assign(new ctx.Peer(),{watchedThreadId:'t',wireSession:'bridge-one',
    wireRevisions:new Map(),retiredWireSessions:new Set(),contentCursors:new Map([['t',10]]),
    contentNeeded:new Map(),contentLegacyRevisions:new Map(),pendingRequestOperations:new Map(),
    recordResponseTiming(){},listener:{onCodexThread(d,id){shown.push([d.updateMode,id]);}}});
  const delta=(base,seq)=>thread({updateMode:'delta',contentBase:base,contentSequence:seq,messages:[msg('update')]});
  const replay=(id,items,end,session='bridge-one')=>{
    q.threadReadTargets.set(id,'t');
    q.handlePayload({type:'codex_thread',id,thread:thread({updateMode:'replay',syncSession:session,
      contentBase:10,contentSequence:end}),contentReplay:items});
  };
  replay('broken',[delta(10,14),delta(15,18)],18);
  assert.equal(q.contentCursors.get('t'),10,'do not apply the prefix of a broken replay');
  assert.deepEqual(shown,[['stale','broken']]);
  q.contentForceSnapshot=false;
  q.liveTextReducer=new ctx.LiveTextReducer();
  const invalid={...delta(14,18),messages:[{...msg(''),textAppend:'tail',textBaseLength:6,textBaseTail:'wrong'}]};
  replay('invalid-tail',[delta(10,14),invalid],18);
  assert.equal(q.contentCursors.get('t'),10,'a failed text join cannot commit earlier replay entries');
  assert.deepEqual(shown.slice(1),[['stale','invalid-tail']],'a partial reply may not reach the screen');
  for(const [name,bad] of [['resources',{resources:{}}],['aliases',{aliases:'old'}],
    ['images',{images:[{}]}],['inline',{resources:[{inlineRanges:{}}]}]]) {
    q.contentForceSnapshot=false;
    const count=shown.length;
    replay(name,[delta(10,14),{...delta(14,18),messages:[{...msg('bad field'),...bad}]}],18);
    assert.equal(q.contentCursors.get('t'),10,'invalid '+name+' must not advance the read cursor');
    assert.deepEqual(shown.slice(count),[['stale',name]]);
  }
  replay('empty',[],10);
  assert.deepEqual(shown.at(-1),['stale','empty'],'empty replay cannot repair a missing text base');
  q.deliverCodexThread(thread({updateMode:'latest',contentSequence:14,messages:[msg('authoritative')]}),'');
  replay('overlap',[delta(10,14),delta(14,18)],18);
  assert.equal(q.contentCursors.get('t'),18);
  assert.deepEqual(shown.slice(-2),[['delta',''],['caught_up','overlap']]);
  q.deliverCodexThread(thread({revision:7,updateMode:'latest',contentSequence:18,messages:[msg('correction')]}),'corrected');
  q.deliverCodexThread(thread({revision:9,updateMode:'summary'}),'');
  q.deliverCodexThread(thread({revision:6,updateMode:'latest',contentSequence:18,messages:[msg('old')]}),'late-read');
  assert.deepEqual(shown.at(-1),['stale','late-read'],'old body at the same cursor must not undo a correction');
  assert.equal(q.contentLegacyRevisions.get('t'),7);
  q.deliverCodexThread(thread({revision:8,updateMode:'latest',contentSequence:18,messages:[msg('valid')]}),'new-body');
  assert.deepEqual(shown.at(-1),['latest','new-body'],'newer status alone cannot suppress a valid body');
  for(const bad of [{},{messages:[msg(42)]},{messages:[{...msg('body'),id:{}}]},
    {messages:[{...msg('body'),aliases:[{}]}]},{messages:[],activities:[null]},
    {messages:[{...msg('body'),resources:[{inlineRanges:[null]}]}]}]) {
    q.contentForceSnapshot=false;
    const currentRevision=q.wireRevisions.get('t');
    assert.equal(q.deliverCodexThread(thread({updateMode:'latest',revision:100,contentSequence:19,...bad}),'bad-page'),false);
    assert.deepEqual(shown.at(-1),['stale','bad-page']);
    assert.equal(q.contentCursors.get('t'),18);
    assert.equal(q.wireRevisions.get('t'),currentRevision);
    assert.equal(q.contentForceSnapshot,true);
  }
  assert(ctx.canDecodeCodexThread(thread({contentSequence:19,updateMode:'latest',messages:[]}),true));
  for(const seq of [18.5,-1,Number.MAX_SAFE_INTEGER+1,'19',null,true]) {
    q.contentForceSnapshot=false;
    const currentRevision=q.wireRevisions.get('t');
    q.deliverCodexThread(thread({revision:100,updateMode:'latest',contentSequence:seq,messages:[msg('bad')]}),'bad-seq');
    assert.equal(q.contentCursors.get('t'),18,'a malformed page cannot advance the cursor');
    assert.equal(q.wireRevisions.get('t'),currentRevision,'invalid page cannot supersede valid status');
    assert.deepEqual(shown.at(-1),['stale','bad-seq']);
    assert.equal(q.contentForceSnapshot,true);
  }
  for (const override of [{contentBase:19},{contentBase:40},{contentBase:-1},{contentBase:18.5},
    {contentBase:'18'},{contentBase:undefined},{contentBase:null},{contentBase:false},
    {contentSequence:0},{contentSequence:undefined},{contentBase:undefined,contentSequence:undefined},
    {revision:'bad'},{revision:Number.MAX_SAFE_INTEGER+1},{revision:-1}]) {
    q.contentForceSnapshot=false;
    q.deliverCodexThread({...delta(18,19),revision:800,status:'active',...override},'bad-link');
    assert.deepEqual(shown.at(-1),['stale','bad-link']);
    assert.equal(q.contentForceSnapshot,true);
    assert.equal(q.wireRevisions.get('t'),9,'an impossible link cannot suppress a later completion');
    assert.equal(q.contentLegacyRevisions.get('t'),8);
    assert.equal(q.contentCursors.get('t'),18);
    assert.equal(q.contentNeeded.size,0,'do not chase nonexistent future bodies');
  }
  q.contentForceSnapshot=false;
  q.deliverCodexReplay(thread({updateMode:'replay',contentBase:18,contentSequence:21}),
    [delta(18,19),delta('19',21)],'bad-chain');
  assert.deepEqual(shown.at(-1),['stale','bad-chain']);
  assert.equal(q.contentCursors.get('t'),18,'the entire chain is checked before delivery');
  q.contentForceSnapshot=false;
  replay('previous',[],10,'old-session');
  assert.deepEqual(shown.at(-1),['stale','previous'],'session mismatch releases the pending read immediately');
  q.retiredWireSessions.add('old-session');
  const ended=[];
  q.listener.onError=(_,id,op)=>ended.push([id,op]);
  for(const mode of ['older','latest']){
    q.threadReadTargets.set(mode,'t');
    const body=thread({syncSession:'old-session',updateMode:mode,messages:[msg('obsolete')]});
    q.handlePayload({type:'codex_thread',id:mode,thread:body});
    q.handlePayload({type:'codex_thread',id:mode,thread:body});
    q.handlePayload({type:'codex_thread',thread:body});
  }
  assert.deepEqual(ended,[['older','codex_thread_request'],['latest','codex_thread_request']],
    'retired sessions release pending reads without waiting for the page timeout');
  assert.equal(q.contentCursors.get('t'),18);
}

function checkRecoveredText(){
  const shown=[];
  const q=Object.assign(new ctx.Peer(),{watchedThreadId:'t',wireSession:'bridge-one',
    wireRevisions:new Map(),retiredWireSessions:new Set(),contentCursors:new Map(),
    contentNeeded:new Map(),contentLegacyRevisions:new Map(),pendingRequestOperations:new Map(),
    liveTextReducer:new ctx.LiveTextReducer(),recordResponseTiming(){},scheduleSyncRecovery(){},
    listener:{onCodexThread(detail){shown.push(detail);}}});
  const frame=(seq,body,extra={})=>thread({updateMode:'delta',revision:seq,contentBase:seq-1,contentSequence:seq,
    activeTurnId:'turn',status:'active',messages:[{...msg(body),turnId:'turn',turnState:'active'}],...extra});
  q.deliverCodexThread(frame(1,'a',{updateMode:'latest'}),'');
  const patch={...msg(''),turnId:'turn',turnState:'active',textAppend:'b',textBaseLength:1,textBaseTail:'a'};
  q.deliverCodexThread(frame(2,'',{revision:20,messages:[{...patch,textBaseTail:'wrong'}]}),'');
  assert.equal(q.wireRevisions.get('t'),1,'a rejected append must not raise the task status watermark');
  q.deliverCodexThread(frame(2,'ab',{updateMode:'latest',activeTurnId:'',status:'idle'}),'read');
  assert.equal(shown.at(-1).revision,2,'the repair can still finish the task');
  q.deliverCodexThread(frame(2,'old',{revision:19}),'');
  assert.equal(q.wireRevisions.get('t'),2,'an obsolete delta cannot mask a later completion');
  const replay=items=>{
    shown.length=0;
    q.deliverCodexReplay(thread({updateMode:'replay',contentBase:items[0].contentBase,
      contentSequence:items.at(-1).contentSequence}),items,'recovery');
    assert.equal(shown.pop().updateMode,'caught_up');
    assert.equal(q.contentCursors.get('t'),items.at(-1).contentSequence);
    return shown.map(d=>d.messages[0]?.text);
  };
  const burst=Array.from({length:64},(_,i)=>frame(i+3,'ab'+'🙂'.repeat(i+1)));
  const end=burst.at(-1).messages[0].text;
  assert.deepEqual(replay(burst),[end],'replay one visible update per contiguous text-only reply');
  q.deliverCodexThread(frame(67,'',{messages:[{...patch,textBaseTail:'🙂',textBaseLength:end.length}]}),'');
  assert.equal(shown.at(-1).messages[0].text,end+'b','the reducer retained the real last baseline');
  const cmd={id:'tool',role:'activity',turnId:'turn',activityKind:'command',text:'run'};
  assert.deepEqual(replay([frame(68,'one'),frame(69,'one!'),frame(70,'',{messages:[cmd]}),
    frame(71,'second'),frame(72,'second!'),frame(73,'second!?',{activeTurnId:'',status:'idle'})]),
    ['one!','run','second!','second!?'],'activities and completion stay in order');
  const base=frame(74,'plain').messages[0];
  for(const change of [{images:['img']},{resources:[{resourceId:'file'}]},{aliases:['formerly']},
    {phase:'commentary'},{role:'user'},{id:'other'},{turnState:'completed'}]){
    const n=q.contentCursors.get('t')+1;
    assert.deepEqual(replay([frame(n,'',{messages:[{...base,...change}]}),frame(n+1,'plain text')]),
      ['plain','plain text'],'do not hide '+JSON.stringify(change));
  }
  const n=q.contentCursors.get('t')+1;
  const append=(seq,before,text)=>frame(seq,'',{messages:[{...patch,textBaseLength:before.length,
    textBaseTail:before,textAppend:text}]});
  assert.deepEqual(replay([frame(n,'中'),append(n+1,'中','🙂'),append(n+2,'中🙂','文')]),
    ['中🙂文'],'chained appends still apply each UTF-16 base before the one UI refresh');
  assert.deepEqual(replay([frame(n+3,'old'),frame(n+4,'changed'),frame(n+5,'changed!',{model:'different'})]),
    ['old','changed','changed!'],'corrections and changed task metadata cannot be skipped');
  shown.length=0;
  for(let i=1;i<=12;i++) q.deliverCodexThread(frame(n+5+i,'online'+'字'.repeat(i)),'');
  assert.equal(shown.length,12,'ordinary live frames must not wait for more input');
  for(const extra of [{preview:'任务摘要'},{updatedAt:1234}]){
    const start=q.contentCursors.get('t')+1;
    assert.deepEqual(replay([frame(start,'first',extra),frame(start+1,'first!')]),['first','first!'],
      'sparse continuations must not discard the only copy of '+JSON.stringify(extra));
  }
  const start=q.contentCursors.get('t')+1;
  assert.deepEqual(replay([frame(start,'one',{preview:'a',updatedAt:1}),
    frame(start+1,'one!',{preview:'b',updatedAt:2})]),['one!'],'a newer preview can supersede the earlier one');
  assert.equal(shown[0].preview,'b');
  assert.equal(shown[0].updatedAt,2);
  const marker='::browser-complete{title="验证了预览🙂"}';
  const before=marker.slice(0,-2);
  const head=frame(start+2,before),tail=append(start+3,before,marker.slice(-2));
  head.messages[0].phase=tail.messages[0].phase='commentary';
  shown.length=0;
  q.deliverCodexThread(head,'');
  assert.equal(shown.at(-1).messages.length,0);
  q.deliverCodexThread(tail,'');
  assert.equal(shown.at(-1).messages[0].role,'activity');
  assert.equal(shown.at(-1).messages[0].text,'验证了预览🙂','the invisible prefix remains a valid wire text base');
  assert.equal(q.contentCursors.get('t'),start+3);
}

function checkQueueRecovery(){
  const received=[],errors=[];
  const q=Object.assign(new ctx.Peer(),{ queueEpoch:'',queueRevision:0,priorQueueEpochs:new Set(),
    recordResponseTiming(){},pendingRequestOperations:new Map(),
    requestCodexQueueSnapshot(){assert.fail('invalid queue data must not create retry loops');},
    listener:{onCodexQueueSnapshot:items=>received.push(items.length),
      onCodexQueueEvent:item=>received.push(item.state),onError:e=>errors.push(e)}});
  const row={queueId:'item',threadId:'t',state:'native_queued',text:'继续'};
  const snapshot={type:'codex_queue_snapshot',queueEpoch:'active',queueRevision:1,items:[row]};
  q.handlePayload(snapshot);
  for(const items of [undefined,null,{},[{}],[row,{}],[row,row],[{...row,threadId:''}],[{...row,state:''}],
    [{...row,state:'invalid'}]]){
    q.handlePayload({...snapshot,queueRevision:8,items});
  }
  q.handlePayload({...snapshot,queueRevision:7,error:'unavailable',items:[]});
  q.handlePayload({...snapshot,type:'codex_queue_event',queueRevision:2,item:{}});
  assert.deepEqual(received,[1],'a partial queue is not an empty queue');
  assert.equal(q.queueRevision,1,'incomplete packets cannot consume a valid revision');
  q.handlePayload({...snapshot,type:'codex_queue_event',queueRevision:2,item:{...row,state:'completed'}});
  q.handlePayload({...snapshot,items:[]});
  q.handlePayload({...snapshot,queueRevision:2,items:[]});
  assert.deepEqual(received,[1,'completed',0]);
  assert(errors.includes('unavailable'));
  const acks=[];
  q.listener.onAcknowledged=(id,operation)=>acks.push([id,operation]);
  for(const operation of ['codex_send','codex_image_send']){
    const ack={type:'ack',id:'item',queueId:'item',threadId:'t',operation,duplicate:true,
      queueItem:{...row,state:'unconfirmed',deliveryConfirmed:true}};
    q.pendingRequestOperations.set('item',operation);
    for(const invalid of [{threadId:'wrong'},{queueId:'wrong'},{operation:'other'},
      {queueItem:{...row,state:'unknown'}},{queueItem:{...row,queueId:'wrong'}}]){
      q.handlePayload({...ack,...invalid});
      assert.equal(q.pendingRequestOperations.get('item'),operation);
    }
    const before=received.length;
    q.handlePayload(ack);
    q.handlePayload(ack);
    assert.deepEqual(received.slice(before),['delivered'],'only restore the correlated compacted receipt once');
    assert.equal(q.queueRevision,2,'a receipt is not a queue revision');
    q.pendingRequestOperations.set('item',operation);
    q.handlePayload({...ack,queueItem:row});
    assert.equal(received.length,before+1,'a stale non-terminal acknowledgement is not a queue event');
  }
  assert.equal(acks.length,6,'legacy transport acknowledgements remain independent from final receipts');
}
checkQueueRecovery();
function checkCachedPreview(){
  for(const status of ['idle','active']){
    const request='pending',local=Object.assign(new ctx.CodexMessage(),msg('继续'),
      {id:'local-pending',role:'user',timestamp:110});
    const saved={...msg('继续'),id:'old',role:'user',timestamp:90};
    const live=Object.assign(new ctx.Screen(),{
      selectedCodexTaskId:'t',selectedCodexStatus:status,selectedCodexActiveTurnId:status==='active'?'live':'',
      selectedCodexTitle:'新名字',selectedCodexUpdatedAt:300,selectedCodexModel:'model',
      codexPermissionMode:'default',selectedCodexMessages:[local],codexHistoryReady:false,codexOpeningRecentWindow:true,
      codexSyncSession:'online',codexSyncRevisions:new Map([['t',7]]),pendingCodexSends:new Map([[request,{threadId:'t'}]]),
      applyCodexTaskDelta(){},rememberCodexTaskStatus(){},applySyncedCodexGoal(){},reconcileSelectedCodexQueueMessages(){},
      scheduleInitialCodexChatScroll(){},reconcileRestoredCodexUnread(){},
      codexDetailPendingRequestId:'real',codexDetailRequestPending:true,
      clearCodexDetailTimers(){this.codexDetailRequestPending=false;},
      scheduleCodexUiStateSave(){},reconcileCodexTimelineSnapshot(){},clearAcknowledgedCodexComposer(id){this.pendingCodexSends.delete(id);}
    });
    const prev={id:'t',title:'旧名字',status:status==='idle'?'active':'idle',activeTurnId:status==='idle'?'oldturn':'',
      updatedAt:90,permissionMode:'full',model:'old',messages:[saved]};
    live.showCachedCodexThread('t','{bad');
    live.showCachedCodexThread('t',JSON.stringify({...prev,id:'wrong'}));
    assert.equal(live.selectedCodexMessages.length,1);
    live.showCachedCodexThread('t',JSON.stringify(prev));
    assert(live.codexOpeningRecentWindow && live.codexDetailRequestPending);
    assert(live.pendingCodexSends.has(request),'cached history cannot acknowledge a new send with the same text');
    assert.equal(live.selectedCodexStatus,status);
    assert.equal(live.selectedCodexTitle,'新名字');
    assert.equal(live.selectedCodexUpdatedAt,300);
    assert.equal(live.selectedCodexActiveTurnId,status==='active'?'live':'');
    assert.equal(live.codexPermissionMode,'default');
    assert.equal(live.selectedCodexModel,'model');
    assert.deepEqual(Array.from(live.selectedCodexMessages,x=>x.id),['old','local-pending']);
    live.applyCodexThreadDetail(ctx.parseCodexThread({...prev,revision:-1}),'real');
    assert.deepEqual(Array.from(live.selectedCodexMessages,x=>x.id),['old','local-pending']);
    assert(live.pendingCodexSends.has(request),'a repeated read of the same saved user message is not a receipt');
    live.codexHistoryReady=false;
    live.applyCodexThreadDetail(ctx.parseCodexThread({...prev,revision:-1,messages:[saved,{...saved,id:'new',timestamp:111}]}));
    assert(live.pendingCodexSends.has(request),'a new matching message from another device is not a receipt');
    assert.deepEqual(Array.from(live.selectedCodexMessages,x=>x.id),['old','new','local-pending']);
    assert.doesNotMatch(live.statusText??'',/收到|执行|完成/);
    live.statusText='当前状态';
    live.pendingCodexSends.set('other',{threadId:'other-task'});
    live.selectedCodexMessages=[local];
    live.codexHistoryReady=false;
    live.applyCodexThreadDetail(ctx.parseCodexThread({...prev,revision:-1,messages:[{...saved,id:'fresh',timestamp:111}]}));
    assert.equal(live.statusText,'当前状态','unrelated acknowledgements cannot announce success');
    assert(live.pendingCodexSends.has('other'));
  }
}
async function checkOpeningDuringStream(){
  const previousClient=ctx.remoteInputClient;
  try {
    for(const lateTimer of [false,true]) for(const browsing of [false,true])
    for(const flow of ['replay','push','behind','repeated','switch']){
      const reads=[],cache=msg('cached'),shown=[];
      const q=Object.assign(new ctx.Peer(),{
        watchedThreadId:'t',wireSession:'bridge-one',wireRevisions:new Map(),retiredWireSessions:new Set(),
        contentCursors:new Map(),contentNeeded:new Map(),contentLegacyRevisions:new Map(),syncRecoveryTimer:-1,
        contentRecoveryId:'',contentRecoveryTimer:-1,connected:true,liveTextReducer:new ctx.LiveTextReducer(),
        pendingRequestOperations:new Map(),requestSentAt:new Map(),createRequestId:()=>'r'+(reads.length+1),
        recordResponseTiming(){},async enqueueCodexRequest(packet){reads.push(packet);return true;}
      });
      const view=Object.assign(new ctx.Screen(),{
        mainSection:'codex',taskEngine:'codex',isConnected:true,selectedCodexTaskId:'t',codexHistoryReady:true,
        codexChatUserBrowsing:browsing,codexOpeningRecentWindow:true,selectedCodexMessages:[cache],
        codexDetailRetryTimer:-1,codexDetailRetryCount:0,codexDetailWatchdogTimer:-1,codexDetailVersion:0,
        codexDetailRequestToken:0,pendingCodexSends:new Map(),acceptCodexRevision:()=>false,
        reconcileCodexTimelineSnapshot(){},scheduleCodexUiStateSave(){},scheduleInitialCodexChatScroll(){},
        deduplicateCodexMessages:xs=>xs,reconcileRestoredCodexUnread(){},reconcileSelectedCodexQueueMessages(){},
        mergeLatestCodexMessages(xs){this.selectedCodexMessages.push(...xs);}
      });
      q.listener={onCodexThread(d,id){shown.push([d.updateMode,id]);view.applyCodexThreadDetail(d,id);}};
      ctx.remoteInputClient=q;
      const frame=(n,base=n-1)=>thread({revision:n,contentBase:base,contentSequence:n,
        updateMode:'delta',messages:[{...msg('step'+n),id:'m'+n}]});
      const reply=(packet,body,events)=>q.handlePayload({type:'codex_thread',id:packet.id,thread:body,contentReplay:events});
      const snapshot=n=>thread({revision:n,contentSequence:n,updateMode:'latest',messages:[msg('page'+n)]});
      const fire=i=>{const timer=timers[i-1];if(timer&&!timer.canceled)timer.fn();};
      await view.requestSelectedCodexThread(true);
      q.deliverCodexThread(frame(11),'');
      const recovery=q.syncRecoveryTimer;
      if(!lateTimer)fire(recovery);
      assert.equal(reads.length,1,'a slow first window already has a read in flight');
      reply(reads[0],snapshot(10));
      if(lateTimer)fire(recovery);
      assert.equal(reads.length,1,'a late gap timer cannot race the foreground resume');
      assert.equal(view.codexOpeningRecentWindow,false,'the opening page has been received even if it trails a live event');
      assert.equal(view.codexDetailRequestPending,false);
      assert.deepEqual(Array.from(view.selectedCodexMessages,x=>x.text),browsing?['cached','page10']:['page10']);
      assert.equal(view.codexDetailRetryCount,1);
      const retry=view.codexDetailRetryTimer;
      if(flow==='push'){
        q.deliverCodexThread(frame(11),'');
        assert.equal(view.codexDetailSyncNotice,'');
        fire(retry);
        assert.equal(reads.length,1,'a live update already supplied everything');
      }else if(flow==='switch'){
        view.clearCodexDetailTimers();view.selectedCodexTaskId='other';await q.watchCodexThread('other');
        fire(retry);reply(reads[0],snapshot(13));
        assert.equal(reads.length,1);
        assert.equal(q.contentCursors.size,0);
        continue;
      }else{
        fire(retry);
        assert.equal(reads[1].afterContentSequence,10,'resume after the usable window instead of reloading it');
        if(flow==='repeated'){
          for(let i=1;i<=3;i++){
            reply(reads[i],snapshot(10));
            fire(view.codexDetailRetryTimer);
          }
          assert.equal(reads.length,4,'identical partial pages do not reset the retry budget');
          assert.match(view.codexDetailSyncNotice,/刷新任务/);
          continue;
        }
        if(flow==='behind') q.deliverCodexThread(frame(12),'');
        reply(reads[1],thread({updateMode:'replay',contentBase:10,contentSequence:11}),[frame(11)]);
        if(flow==='behind'){
          fire(view.codexDetailRetryTimer);
          assert.equal(reads[2].afterContentSequence,11,'a valid but overtaken replay is still a usable base');
          reply(reads[2],thread({updateMode:'replay',contentBase:11,contentSequence:12}),[frame(12)]);
        }
      }
      assert.equal(view.codexDetailSyncNotice,'');
      assert.equal(view.codexDetailRetryCount,0);
      assert.equal(q.contentNeeded.size,0);
      assert.equal(q.threadReadTargets.size,0);
      assert.equal(view.selectedCodexMessages.filter(x=>x.text==='step11').length,1);
      assert.equal(view.selectedCodexMessages.at(-1).text,flow==='behind'?'step12':'step11');
    }
  } finally {ctx.remoteInputClient=previousClient;}
}

async function checkSilentGap(){
  const reads=[], shown=[];
  const q=Object.assign(new ctx.Peer(),{
    watchedThreadId:'t',wireSession:'live',wireRevisions:new Map(),retiredWireSessions:new Set(),
    contentCursors:new Map([['t',1]]),contentNeeded:new Map([['t',3]]),contentLegacyRevisions:new Map(),
    pendingRequestOperations:new Map(),requestSentAt:new Map(),connected:true,contentRecoveryId:'',
    contentRecoveryTimer:-1,createRequestId:()=>String(reads.length+1),recordResponseTiming(){},
    listener:{onCodexThread(d){shown.push(d.updateMode);},onError(){assert.fail('unrelated send error');}},
    async requestCodexThread(t,before,limit,id,resume){
      assert.equal(t,'t');assert.equal(before,'');assert.equal(limit,15);
      this.pendingRequestOperations.set(id,'codex_thread_request');
      this.threadReadTargets.set(id,t);
      reads.push({id,resume});return true;
    }
  });
  const fire=delay=>{
    const timer=timers[q.contentRecoveryTimer-1];
    assert(timer&&!timer.canceled);assert.equal(timer.delay,delay);timer.fn();
  };
  const reply=(id,s=3)=>q.handlePayload({type:'codex_thread',id,thread:thread({
    syncSession:'live',updateMode:'latest',contentSequence:s,messages:[msg('complete')]})});
  q.recoverWatchedContent();
  fire(12000);q.recoverWatchedContent();assert.equal(reads.length,1);
  fire(600);
  reply(reads[0].id,4);assert.deepEqual(shown,[],'late response from expired attempt');
  q.handlePayload({type:'error',id:reads[1].id,operation:'codex_thread_request'});
  fire(1800);
  assert.deepEqual(reads.map(x=>x.resume),[true,true,false]);
  fire(12000);
  assert.equal(q.contentRecoveryTimer,-1);assert.equal(q.contentRecoveryId,'');
  assert.equal(q.pendingRequestOperations.size,0,'do not retain lost request ids');
  q.recoverWatchedContent();fire(12000);
  const old=timers[q.contentRecoveryTimer-1];
  reply('');assert.deepEqual(shown,['latest']);assert(old.canceled);
  old.fn();assert.equal(reads.length,4,'a full snapshot cancels the pending retry');
  q.recoverWatchedContent();
  q.handlePayload({type:'error',id:reads[4].id});
  const switched=timers[q.contentRecoveryTimer-1];
  await q.watchCodexThread('other');
  switched.fn();reply(reads[4].id,6);
  assert.equal(reads.length,5);assert.deepEqual(shown,['latest']);
}

async function checkDraftGuards(){
  const start=page.indexOf('(message: string, messageId?: string, operation?: string): void => {');
  const end=page.indexOf('\n      },',start);
  assert(start>=0&&end>start);
  run('class Edit{'+['isCodexSendOperation','chooseCodexImage','removeCodexImage','clearCodexImage','createCodexTask',
    'finishCodexCreate','codexCreateFeedback','codexImagePeerOffline'].map(n=>method(page,n)).join('\n')+
    '\nnotify='+page.slice(start,end)+'\n};};globalThis.Edit=Edit;');
  const q=Object.assign(new ctx.Edit(),{pendingCodexThreadId:'live',pendingQueueControls:[],
    selectedCodexMessages:[{id:'local-item',deliveryState:'sent'}],pendingCodexSends:new Map(),
    codexDetailVersion:0,codexDetailLoading:true,codexDetailRequestPending:true,isConnected:true,
    getUIContext(){return{animateTo:(_,fn)=>fn()}},imageUploads:{start(){},references:()=>[],remove(){}},refreshImageProgress(){},
    codexImageGeneration:0,codexImages:[],pendingCodexCreateId:'',
    pendingCodexCreateTimer:-1,selectedCodexCwd:'work',codexDraftKey:'new:work',codexNewTaskMode:true,codexCommand:'draft'});
  q.notify('Codex snapshot failed','query','codex_snapshot_request');
  assert.equal(q.pendingCodexThreadId,'live');
  assert.equal(q.selectedCodexMessages[0].deliveryState,'sent');
  assert.equal(q.codexDetailLoading,true);
  let done;
  ctx.codexFoldTiming=()=>({});
  run(read('model/CodexComposerDrafts.ets'));
  Object.assign(ctx,ctx.exports);
  const client=ctx.remoteInputClient;
  ctx.remoteInputClient={canStageFiles:()=>true, fileUploadLimit:()=>200*1024*1024};
  ctx.imageTransferService={pickImages:async()=>['mock.jpg'],encodeImage:()=>new Promise(r=>done=r)};
  const wait=q.chooseCodexImage();
  await new Promise(r=>setImmediate(r));
  q.clearCodexImage();
  done({dataUrl:'fixture',mimeType:'image/jpeg',byteLength:12});
  await wait;
  assert.equal(q.codexImages.length,0);
  assert.equal(q.codexCommand,'draft');
  assert.equal(q.codexImagePicking,false);
  const select=async uris=>{
    ctx.imageTransferService.pickImages=async limit=>{
      assert.equal(limit,9-q.codexImages.length);
      return uris;
    };
    await q.chooseCodexImage();
  };
  ctx.imageTransferService.encodeImage=async uri=>{
    if (uri==='bad') throw new Error('decode failed');
    return {dataUrl:'data:'+uri,byteLength:uri==='huge'?ctx.CODEX_IMAGE_BYTES:10};
  };
  await select(['A','B','B']);
  await select(['C','A']);
  const order=()=>q.codexImages.map(x=>x.uri).join('');
  assert.equal(order(),'ABC');
  q.removeCodexImage('B');
  assert.equal(order(),'AC');
  await select(['D','bad']);
  assert.equal(order(),'AC','no partial addition on decode error');
  await select(['huge']);
  assert.equal(order(),'AC','oversize batch preserves draft');
  await select([]);
  assert.equal(order(),'AC','picker cancel preserves draft');
  ctx.imageTransferService.prepareFile = async uri => Object.assign(new ctx.CodexComposerImage(uri,'',50000000),
    {fileName:uri,transferId:'file-v1-mixed-selection',isVideo:true});
  await select(['clip.mp4','E']);
  assert.equal(order(),'ACclip.mp4E','video and photos preserve selection order and separate size limits');
  assert.equal(q.codexImages[2].data,'');
  ctx.remoteInputClient.canStageFiles=()=>false;
  await select(['F','unsupported.mp4']);
  assert.equal(order(),'ACclip.mp4E','do not silently drop a video when capability is lost');
  q.clearCodexImage();
  let creates=0,refresh=0;
  ctx.remoteInputClient={createRequestId:()=> 'new-id',createCodexTask:async()=>{creates++;return true},
    requestCodexSnapshot(){refresh++}};
  await q.createCodexTask();
  await q.createCodexTask();
  assert.equal(creates,1);
  const timeout=timers[q.pendingCodexCreateTimer-1];
  assert.equal(timeout.delay,120000);
  timeout.fn();
  assert.equal(q.pendingCodexCreateId,'');
  assert.equal(q.codexCommand,'draft');
  assert.equal(creates,1,'lost create receipt must not cause duplicate submission');
  assert.equal(refresh,1);
  ctx.remoteInputClient=client;
}
async function checkReadLanes(){
  const tick=()=>new Promise(resolve=>setImmediate(resolve));
  const client=ctx.remoteInputClient;
  try {
    for(const parallel of [false,true]){
      const sent=[], start=timers.length;
      const h=ctx.remoteInputClient=Object.assign(new ctx.Peer(),{
        codexRequestGeneration:1,routeGeneration:1,gatewayReadEpoch:0,parallelReads:parallel,
        codexRequestChain:Promise.resolve(true),codexReadChains:new Map(),codexReadSentAt:new Map(),
        lastCodexRequestAt:0,codexMetricsRequestId:'stats',codexSnapshotRequestId:'catalog',watchedThreadId:'t',
        resourceRequestIds:new Map([['p1','image'],['p2','image']]),
        cancelCodexResource(id){this.resourceRequestIds.delete(id);},
        dispatchCodexRead(message){sent.push(message.id);return Promise.resolve(true);},
        requestCodexSnapshot(){return enqueue('snapshot','catalog');}
      });
      const enqueue=(kind,id)=>h.enqueueCodexRequest({type:'codex_'+kind+'_request',id,threadId:'t'});
      const view=Object.assign(new ctx.Screen(),{
        isConnected:true,mainSection:'codex',shouldPollSelectedCodexDetail:()=>true,
        requestSelectedCodexThread(force,resume){
          assert.equal(resume,true);
          h.threadReadTargets.set('page','t');
          return enqueue('thread','page');
        }
      });
      const pending=[enqueue('metrics','stats'),enqueue('resource','p1'),enqueue('resource','p2'),
        view.refreshCodexAutomatically(true)];
      await tick();
      assert.deepEqual(sent,parallel?['stats','p1','page','catalog']:['stats']);
      const fire=async()=>{
        const t=timers.slice(start).find(t=>!t.canceled);
        assert(t && t.delay>0 && t.delay<=180);
        t.canceled=true;t.fn();await tick();
      };
      for(let i=0;i<(parallel?1:4);i++) await fire();
      await Promise.all(pending);
      assert.deepEqual(sent,parallel?['stats','p1','page','catalog','p2']:['stats','p1','p2','page','catalog']);
      assert.equal(view.codexAutoRefreshInFlight,false);
      const stale=enqueue('thread','page');
      await tick();
      h.gatewayReadEpoch++;
      await fire();
      assert.equal(await stale,false);
      assert.equal(sent.length,5,'never revive a retired page on a replacement route');
      if (parallel) {
        const pendingImage=enqueue('resource','p1');
        await tick();
        h.parallelReads=false;
        const fallbackImage=enqueue('resource','p2');
        await tick();
        assert.equal(timers.slice(start).filter(t=>!t.canceled).length,1,
          'downgrade must not give two image reads the same send slot');
        await fire();
        await fire();
        await Promise.all([pendingImage,fallbackImage]);
        assert.deepEqual(sent.slice(5),['p1','p2']);
      }
      h.resetRequestDispatch();
      assert.equal(h.parallelReads,false);
      assert.equal(h.resourceRequestIds.size,0);
      assert.equal(h.codexReadChains.size+h.codexReadSentAt.size,0);
    }
  }finally{ctx.remoteInputClient=client;}
}
async function checkLostReadCallbacks(){
  const tick=()=>new Promise(resolve=>setImmediate(resolve));
  const flushGap=async start=>{
    await tick();
    for(const t of timers.slice(start))if(!t.canceled&&t.delay<=180){t.canceled=true;t.fn();}
    await tick();
  };
  for(const scenario of ['cancel','pending','watch','route','timeout']){
    const start=timers.length, sent=[];
    let oldResult, complete;
    const h=Object.assign(new ctx.Peer(),{
      codexRequestGeneration:1,routeGeneration:2,codexRequestChain:Promise.resolve(true),
      sendAttempts:new Map(),
      pendingRequestOperations:new Map(),requestSentAt:new Map(),lastCodexRequestAt:0,
      watchedThreadId:scenario==='watch'?'old':'one',incrementalSync:scenario==='watch',
      createRequestId:()=> 'watch-id',
      sendObject(m){sent.push(m.type==='codex_watch'?'watch':m.id);
        if(m.type==='codex_thread_request')this.sendAttempts.set(m.id,1);
        if(sent.length===1)return new Promise(resolve=>{complete=resolve;});
        return Promise.resolve(true);}
    });
    ctx.CodexWireMessage=class {};
    const first=h.requestCodexThread('one','',15,'A').then(ok=>{oldResult=ok;});
    await tick();
    if(scenario==='cancel')h.cancelCodexThreadRead('A');
    if(scenario==='timeout'){
      for(const t of timers.slice(start))if(!t.canceled&&t.delay===8000)t.fn();
      await tick();
      assert.equal(oldResult,false,'transport timeout releases the original caller');
      assert.equal(h.threadReadTargets.has('A'),false);
    }
    const next=h.requestCodexThread('one','',15,'B');
    if(scenario==='route')h.routeGeneration++;
    await flushGap(start);
    assert.deepEqual(sent,scenario==='watch'?['watch','A','B']:scenario==='route'?['A']:['A','B'],
      scenario+': only throttle dispatch, not the completion callback');
    if(scenario==='cancel')assert.equal(oldResult,false,'cancel releases the live read immediately');
    if(['cancel','timeout'].includes(scenario))assert(!h.sendAttempts.has('A'),'do not retain a hung native read');
    assert.equal(await next,scenario!=='route');
    complete(true);
    await first;
    await tick();
    if(['cancel','timeout','route'].includes(scenario))assert.equal(oldResult,false);
    assert.equal(h.threadReadTargets.has('B'),scenario!=='route');
    h.cancelCodexThreadRead('B');
    h.cancelCodexThreadRead('A');
    assert(timers.slice(start).every(t=>t.canceled),'do not leave a dispatch timer behind');
  }
}
async function checkRecovery(){
  await checkReadLanes();
  await checkLostReadCallbacks();
  checkCachedPreview();
  checkReplayChain();
  checkRecoveredText();
  await checkBurstRecovery();
  await checkDetailRetries();
  await checkOpeningDuringStream();
  await checkSilentGap();
  await checkDraftGuards();
  assert.equal(peer.resumeIfConnected(),true);
  assert.equal(peer.didCheckNetwork,true);
  assert.equal(peer.lastRead[4],true);
  peer.resumeIfConnected();
  assert.equal(req,1,'rapid foreground events share one recovery');
  peer.finishContentRecovery(peer.contentRecoveryId);
  deliver(thread({syncSession:'current',updateMode:'delta',contentBase:32,contentSequence:33,
    messages:[{...msg(''),textAppend:'坏片段',textBaseLength:3,textBaseTail:'不匹配'}]}));
  assert.equal(messages.at(-1),prior+'新增','an invalid base cannot overwrite the visible reply');
  peer.recoverWatchedContent();
  assert.equal(peer.lastRead[4],false,'a missing base requires a full page, not a replay of the same patch');
  deliver(thread({syncSession:'current',updateMode:'latest',contentSequence:33,messages:[msg('已恢复')]}));
  assert.equal(peer.contentForceSnapshot,false);
  assert.equal(messages.at(-1),'已恢复');
  // Re-enter A before the serial read queue drains. Matching the thread alone
  // would incorrectly revive the first page request from the old view.
  let release;
  const sent=[];
  const switching=Object.assign(new ctx.Peer(),{watchedThreadId:'A',pendingRequestOperations:new Map(),
    lastCodexRequestAt:0,codexRequestChain:new Promise(resolve=>{release=resolve;}),
    async sendObject(packet){sent.push(packet.id);return true;}});
  const older=switching.requestCodexThread('A','cursor',15,'abandoned-A');
  const abandoned=switching.requestCodexThread('B','',15,'initial-B');
  await switching.watchCodexThread('A');
  const reopened=switching.requestCodexThread('A','',15,'new-A');
  release(true);
  assert.deepEqual(await Promise.all([older,abandoned,reopened]),[false,false,true]);
  assert.deepEqual(sent,['new-A']);
  assert.equal(switching.threadReadTargets.size,1);
  switching.cancelCodexThreadRead('new-A');
  assert.equal(switching.threadReadTargets.size,0);
  const packets=[];
  const route=Object.assign(new ctx.Peer(),{watchedThreadId:'t',wireSession:'same-pc',
    contentCursors:new Map([['t',42]]),async enqueueCodexRequest(p){packets.push(p);return true;}});
  await route.requestCodexThread('t','',15,'route-change',true);
  await route.requestCodexThread('t','',15,'manual');
  await route.requestCodexThread('t','older-cursor',15,'history',true);
  route.contentForceSnapshot=true;
  await route.requestCodexThread('t','',15,'fallback',true);
  assert.deepEqual(packets.map(p=>[p.id,p.contentSession,p.afterContentSequence]),
    [['route-change','same-pc',42],['manual','',0],['history','',0],['fallback','',0]]);
  assert.deepEqual(packets.map(p=>p.historyMode),['text','text','text','text']);
  assert(packets.every(p=>p.acceptInlineFrames===true),'latest, history and reconnect use lazy previews');
  const peeks=[], retired=[], measured=[];
  ctx.CodexWireMessage=class {};
  const opening=Object.assign(new ctx.Peer(),{connected:true,threadReadControl:true,incrementalSync:true,
    watchedThreadId:'t',wireSession:'pc',contentCursors:new Map([['t',42]]),contentNeeded:new Set(),
    pendingRequestOperations:new Map(),listener:{onCodexThread:(page,id)=>peeks.push([page,id])},
    createRequestId:()=> 'cancel',async sendObject(p){retired.push(p);return true;},
    async enqueueCodexRequest(p){packets.push(p);this.pendingRequestOperations.set(p.id,p.type);return true;}});
  assert.equal(opening.canResumeCodexThread('t'),true);
  for(const k of ['watchNeedsRetry','contentForceSnapshot','contentRecoveryId']) {
    opening[k]=true;assert.equal(opening.canResumeCodexThread('t'),false);opening[k]=false;
  }
  opening.contentNeeded.add('t');assert.equal(opening.canResumeCodexThread('t'),false);
  opening.contentNeeded.clear();
  await opening.requestCodexThread('t','',15,'op',false,true);
  assert.equal(packets.at(-1).acceptFirstPreview,true);
  const peek={type:'codex_thread_preview',threadId:'t',previewFor:'op',role:'assistant',text:'opening'};
  for(const extra of [{threadId:'wrong'},{previewFor:'wrong'},{role:'tool'},{text:1}]) opening.handlePayload({...peek,...extra});
  assert.equal(peeks.length,0);
  opening.handlePayload(peek);
  assert.equal(peeks.length,1);
  assert.equal(peeks[0][0].updateMode,'preview');
  assert.equal(opening.contentCursors.get('t'),42);
  assert.equal(opening.pendingRequestOperations.has('op'),true);
  const fresh=Object.assign(new ctx.Screen(),{selectedCodexTaskId:'t',codexDetailPendingRequestId:'op',
    codexDetailLoading:true,codexOpeningRecentWindow:true,selectedCodexMessages:[],mainSection:'codex'});
  fresh.applyCodexThreadDetail(...peeks[0]);
  assert.equal(fresh.codexFirstPreview,'opening');
  assert.equal(fresh.selectedCodexMessages.length,0);
  fresh.selectedCodexMessages.push({id:'received'});
  fresh.applyCodexThreadDetail({...peeks[0][0],preview:'late'},'op');
  assert.equal(fresh.codexFirstPreview,'opening');
  const fullPeek={...peek,page:{id:'t',updateMode:'latest',status:'idle',messages:[
    {role:'assistant',id:'local-log',text:'本地正文',timestamp:123}]}};
  opening.handlePayload({...fullPeek,page:{...fullPeek.page,id:'other'}});
  assert.equal(peeks.length,1);
  opening.handlePayload(fullPeek);
  assert.equal(peeks.length,2);
  const [localPage,owner]=peeks.pop();
  assert.equal(localPage.updateMode,'local_preview');
  assert.equal(opening.contentCursors.get('t'),42);
  assert(opening.pendingRequestOperations.has('op'));
  fresh.applyCodexThreadDetail(localPage,owner);
  assert.equal(fresh.selectedCodexMessages[0].id,'received','a late preview cannot replace live data');
  Object.assign(fresh,{selectedCodexMessages:[],selectedCodexStatus:'active',pendingCodexSends:new Map(),
    codexHistoryReady:false,codexDetailRequestPending:true,reconcileCodexTimelineSnapshot(){},scheduleCodexUiStateSave(){},
    reconcileRestoredCodexUnread(){},scheduleInitialCodexChatScroll(){},reconcileSelectedCodexQueueMessages(){}});
  fresh.applyCodexThreadDetail(localPage,owner);
  assert.equal(fresh.selectedCodexMessages[0].text,'本地正文');
  assert.equal(fresh.selectedCodexStatus,'active');
  assert.equal(fresh.codexLocalPreviewId,'op');
  assert(fresh.codexDetailRequestPending);
  assert(fresh.codexOpeningRecentWindow);
  opening.cancelCodexThreadRead('op');opening.cancelCodexThreadRead('op');
  opening.handlePayload(fullPeek);
  opening.handlePayload(peek);
  assert.equal(peeks.length,1);
  assert.equal(retired.length,1);
  assert.equal(retired[0].originalRequestId,'op');
  assert.equal(retired[0].type,'codex_thread_read_cancel');
  await opening.requestCodexThread('t','',15,'never-left');
  opening.pendingGatewayMessages=new Map([['never-left',{attempted:false}]]);
  opening.cancelCodexThreadRead('never-left');
  assert.equal(retired.length,1,'do not send cancellation for a read still in the local FIFO');
  await opening.requestCodexThread('t','',15,'complete',true,true);
  assert.equal(packets.at(-1).acceptFirstPreview,false);
  opening.cancelCodexThreadRead('complete',false);
  opening.threadReadControl=false;
  await opening.requestCodexThread('t','',15,'legacy',false,true);
  assert.equal(packets.at(-1).acceptFirstPreview,false);
  opening.cancelCodexThreadRead('legacy');
  assert.equal(retired.length,1,'no cancel on completion or old Bridge');
  ctx.remoteInputClient={recordCodexVisible:(ms,preview)=>measured.push(preview)};
  fresh.codexOpenStartedAt=Date.now();
  for(const flag of [true,true,false,false,true]) fresh.measureCodexVisible(flag);
  assert.deepEqual(measured,[true,false]);
  ctx.remoteInputClient={createRequestId:()=> 'slow',requestCodexThread:async()=>true,
    cancelCodexThreadRead(id){this.cancelled=id;},
    recoverGatewayConnection(){throw new Error('slow detail must not reconnect');}};
  await screen.requestSelectedCodexThread(true);
  const watchdog=timers[screen.codexDetailWatchdogTimer-1];
  assert.equal(watchdog.delay,12000);
  assert(watchdog);watchdog.fn();
  assert.equal(ctx.remoteInputClient.cancelled,'slow');
  assert.equal(screen.codexDetailSyncNotice,'电脑读取较慢，保留已加载内容');
  assert.deepEqual(resends.at(-1).slice(0,2),['t',500]);
  assert.equal(screen.codexChatUserBrowsing,true);
  // A valid provisional page buys one bounded calibration interval; a
  // normal read without a preview keeps the original 12 s deadline.
  ctx.remoteInputClient.createRequestId=()=> 'calibrating';
  await screen.requestSelectedCodexThread(true);
  screen.codexLocalPreviewId='calibrating';
  const originalTimeout=timers[screen.codexDetailWatchdogTimer-1];
  assert.equal(originalTimeout.delay,12000);
  originalTimeout.fn();
  assert.equal(ctx.remoteInputClient.cancelled,'slow');
  assert.equal(screen.codexDetailPendingRequestId,'calibrating');
  assert.equal(screen.codexLocalPreviewId,'');
  const extension=timers[screen.codexDetailWatchdogTimer-1];
  assert.equal(extension.delay,22000);
  extension.fn();
  assert.equal(ctx.remoteInputClient.cancelled,'calibrating');
  assert.equal(screen.codexDetailRequestPending,false);
  assert.equal(screen.codexChatUserBrowsing,true);
  // Make a second selection before the first computer's async save returns.
  const start=page.indexOf('(devices: GatewayPeerDevice[], selectedDeviceId: string): void => {');
  const end=page.indexOf('\n      },',start);
  run('class Switcher{'+['activateCodexComputer','gatewayCodexUiComputerKey','canShowCodexTaskStatus'].map(n=>method(page,n)).join('\n')+
    '\nnotify='+page.slice(start,end)+'\n};};globalThis.Switcher=Switcher');
  let finish;
  ctx.codexUiStateStore={save:()=>new Promise(r=>finish=r),load:async(_,key)=>({key})};
  ctx.pairingStore={save:async()=>{}};
  const p=Object.assign(new ctx.Switcher(),{codexUiComputerKey:'gateway:A',codexComputerSwitchGeneration:1,codexUiStateSaveTimer:-1,selectedGatewayBridgeId:'A',getContext(){},currentCodexUiState(){return{}},readConfigFromForm(){return{}},resetCodexComputerView(){},applyCodexUiState(x){this.applied=x.key}});
  p.notify([],'B');p.notify([],'A');finish();

  await new Promise(r=>setImmediate(r));
  assert.equal(p.applied,'gateway:A');
  assert.equal(p.selectedGatewayBridgeId,'A');
  assert.equal(p.codexUiComputerKey,'gateway:A');
  let starts=0, queries=0;
  const repairTransitions=[];
  ctx.codexUiStateStore.save=async()=>{};
  ctx.remoteInputClient.requestCodexSnapshot=async()=>{queries++;return false;};
  Object.assign(p,{isConnected:true,mainSection:'codex',activeConnectionTransport:'gateway',
    codexAvailable:true,codexContextRepair:{setConnected(value){repairTransitions.push(value);}},
    codexLoading:true,codexInitialSyncPending:true,selectedGatewayDeviceOnline:()=>false,
    startCodexAutoRefresh(){starts++;}});
  await p.activateCodexComputer('gateway:offline');
  assert(!p.codexLoading && !p.codexInitialSyncPending && starts===0 && queries===0);
  assert(!p.canShowCodexTaskStatus(),'cached task activity is not live when only the relay is online');
  p.selectedGatewayDeviceOnline=()=>true;
  await p.activateCodexComputer('gateway:online');
  assert.deepEqual(repairTransitions,[false,true],'switching PCs without reconnecting the gateway resumes context repair');
  assert(p.canShowCodexTaskStatus());
  p.codexInitialSyncPending=true;
  assert(!p.canShowCodexTaskStatus());
  p.codexInitialSyncPending=false;
  assert.equal(starts,1,'a same-route PC change re-arms reconciliation after clearing the old timer');
  assert(!p.codexLoading && queries===1,'a refused warm-up request does not leave a spinner');

  ctx.gatewayCryptoService={clearKeyCache(){}};
  ctx.CodexWireMessage=class {};
  const watches=[];
  Object.assign(peer,{currentConfig:{hasGateway:()=>true,targetDeviceId:'A'},gatewayDevices:[{deviceId:'B',online:true}],
  watchedThreadId:'old-thread-A',activeTransport:'gateway',resourceChunks:new Map(),resourceRequestIds:new Map(),priorApprovalEpochs:new Set(),codexRequestGeneration:1,clearImageReadyWaiters(){},clearPendingGatewayMessages(){},resetCodexSnapshotRequest(){},resetNativeQuestionVersion(){},listener:{onGatewayDevices(){},onCodexSnapshot(){}},async requestCodexSnapshot(){},async requestCodexQueueSnapshot(){},async sendObject(w){watches.push([this.currentConfig.targetDeviceId,w.type,w.threadId]);return true;}});
  peer.selectGatewayDevice('B');
  peer.handlePayload({type:'codex_snapshot',available:true,syncProtocol:2,threads:[]},'gateway');

  assert.equal(peer.watchedThreadId,'');
  assert.equal(peer.codexRequestGeneration,2);
  assert(watches.length>0,'a new connection can watch its own selection');
  assert.equal(watches.some(x=>x[2]==='old-thread-A'),false,'do not send old task IDs to another computer');
  assert.equal(await ctx.Peer.prototype.requestCodexThread.call(peer,'old-thread-A','rollout:old',15,'stale'),false);
  console.log('PASS: text-window opening, unchanged reader history, ordered replay, stale session rejection and slow-read recovery');
}
checkRecovery().catch(e=>{console.error(e);process.exitCode=1;});
