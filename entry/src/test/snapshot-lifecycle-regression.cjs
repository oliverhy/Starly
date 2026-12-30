const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const ts=require(path.join(process.env.DEVECO_STUDIO_HOME||'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read=file=>fs.readFileSync(path.join(__dirname,'../main/ets',file),'utf8');
const client=read('service/RemoteInputClient.ets'), page=read('pages/Index.ets');
function methods(source,names){
  return names.map(name=>{
    const a=source.search(new RegExp('^  (?:private )?(?:async )?'+name+'\\(','m'));
    const b=source.indexOf('\n  }',a);
    assert(a>=0 && b>a,name);
    return source.slice(a,b+4);
  }).join('\n');
}
function callback(signature){
  const a=page.indexOf(signature+': void => {');
  const b=page.indexOf('\n      },',a);
  assert(a>=0&&b>a,signature);
  return page.slice(a,b)+'\n};';
}
let seq=0;
const timers=new Map();
const ctx=vm.createContext({exports:{},console,Observed:x=>x,
  setTimeout(fn,ms){timers.set(++seq,{fn,ms});return seq;},clearTimeout(id){timers.delete(id);}});
const run=code=>vm.runInContext(ts.transpileModule(code,{compilerOptions:{
  target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText,ctx);
run(read('model/CodexModels.ets'));
Object.assign(ctx,ctx.exports,{CodexWireMessage:class{}});
run('class Client{wireClosedTurns=new Set();'+methods(client,['requestCodexSnapshot','resetCodexSnapshotRequest','handlePayload',
  'acceptWireRevision','applyCatalogOrder','scheduleSnapshotFollowup','canSendNativeImages'])+'}\nglobalThis.Client=Client;');
run('class Page{pendingQueueControls=[];'+methods(page,['clearFinishedCodexActivity','isCodexSendOperation','sameCodexTasks',
  'applyCodexTaskDelta','cloneCodexTask','rememberCodexTaskStatus','sameCodexTaskMetadata',
  'startCodexAutoRefresh','requestSelectedCodexThread','clearCodexDetailTimers','clearCodexDetailWatchdog',
  'sendDraft','finishDraftSend','editVoiceDraft','shouldPollSelectedCodexDetail','showInlineStudio','resolvedCodexStatus',
  'mergeCodexTaskStatuses','acceptCodexRevision','refreshImageProgress','resumeCodexLanReads',
  'requestOlderCodexHistoryPage','requestCurrentCodexResource'])+
  '\nconnect='+callback('(isConnected: boolean, message: string)')+
  '\nshow='+callback('(snapshot: CodexSnapshot)')+
  '\nack='+callback('(messageId: string, operation: string, message: string)')+
  '\nerror='+callback('(message: string, messageId?: string, operation?: string)')+
  '}\nglobalThis.Page=Page;');
{
  const seen=[];
  const page=new ctx.Page();
  Object.assign(page,{selectedCodexTaskId:'open',pendingCodexSends:new Map(),
    statusText:'正在等待回答',statusIsError:true,lastAction:'等待回答',
    updatePendingCodexMessage(id,state){seen.push([id,state]);},
    clearAcknowledgedCodexComposer(id){seen.push([id,'confirmed']);this.pendingCodexSends.delete(id);},
    markCodexSendRetryable(id){seen.push([id,'retry']);}});
  for(const operation of ['codex_send','codex_image_send']){
    page.ack('settled',operation,'late');
    page.error('late failure','settled',operation);
    assert.equal(page.statusText,'正在等待回答');
    assert.equal(page.lastAction,'等待回答');
    assert.equal(page.statusIsError,true);
    page.pendingCodexSends.set('other',{threadId:'closed'});
    page.error('offline','other',operation);
    page.ack('other',operation,'confirmed');
    assert.deepEqual(seen.splice(0),[['other','retry'],['other','confirmed']]);
    assert.equal(page.statusText,'正在等待回答');
    assert.equal(page.statusIsError,true);
  }
  page.pendingCodexSends.set('normal',{threadId:'open'});
  page.ack('normal','codex_send','received');
  assert.deepEqual(seen,[['normal','sent'],['normal','confirmed']]);
  assert.match(page.statusText,/收到/);
  assert.doesNotMatch(page.statusText,/已执行|已完成/);
  assert(!page.statusIsError);
}
{
  const h=Object.assign(new ctx.Page(),{codexSyncRevisions:new Map(),codexSyncSession:'',
    codexResolvedStatuses:new Map(),selectedCodexTaskId:'task-250',selectedCodexActiveTurnId:'turn'});
  let tasks=Array.from({length:300},(_,i)=>Object.assign(new ctx.CodexTask(),{
    id:'task-'+i,syncSession:'bridge',status:'active',title:'title-'+i,updatedAt:100,
    cwd:'project',preview:'query',statusSource:'app-server',statusObservedAt:100
  }));
  let writes=0;
  Object.defineProperty(h,'codexTasks',{configurable:true,get:()=>tasks,set:v=>{writes++;tasks=v;}});
  const original=tasks[250], other=tasks[251];
  const push=detail=>{
    if(!h.acceptCodexRevision(detail))return;
    h.applyCodexTaskDelta(detail);
    h.rememberCodexTaskStatus(detail.id,detail.status,true);
  };
  for(let revision=1;revision<=500;revision++){
    const stamp=100+Math.floor((revision-1)/10);
    push({...original,revision,updatedAt:stamp,statusObservedAt:stamp,messages:[{id:'m',text:'文'.repeat(revision)}]});
  }
  assert.equal(writes,49,'text-only frames do not replace the task list');
  assert.equal(h.codexSyncRevisions.get(original.id),500,'skip painting, not the revision check');
  assert.equal(tasks[250].updatedAt,149);
  assert.equal(tasks[251],other);
  assert.equal(original.updatedAt,100);
  push({...original,revision:499,status:'idle'});
  assert.equal(tasks[250].status,'active','revision-only updates still fence stale responses');
  let revision=501;
  for(const change of [{status:'idle'},{archived:true},{title:'renamed'},{preview:'new query'},
    {cwd:'another'},{statusSource:'local-history'},{statusEvent:'task_complete'},{statusObservedAt:150}]){
    const expected={...tasks[250],...change,revision:revision++};
    push(expected);
    assert.deepEqual({...tasks[250]},expected);
  }
  assert.equal(h.selectedCodexActiveTurnId,'');
  assert.equal(writes,57);
  push({...tasks[250],id:'added',revision:1});
  assert.equal(tasks.length,301);
  h.rememberCodexTaskStatus('added','active');
  assert.equal(tasks[300].status,'active','standalone events still update the catalog');
  let accesses=0;
  const cached=tasks;
  Object.defineProperty(h,'codexTasks',{get:()=>{accesses++;return cached;}});
  const merged=h.mergeCodexTaskStatuses(cached.map(t=>({...t,revision:-1})).reverse());
  assert(merged.every((t,index)=>t===cached[cached.length-1-index]));
  assert(accesses<=1,'build a single lookup for the entire stale page');
}
const screen=Object.assign(new ctx.Page(),{selectedCodexTaskId:'A',selectedCodexProject:'',
  selectedCodexUpdatedAt:1,pendingCodexThreadId:'B',codexSyncSession:'',codexSyncRevisions:new Map(),
  codexImages:[],imageUploads:{progress:()=>-1},
  codexResolvedStatuses:new Map(),codexTasks:[],showArchivedCodexTasks:true,codexInitialSyncPending:true,
  mainSection:'codex',taskEngine:'codex',isCodexConversationOpen:false,useTwoPaneCodexLayout:()=>true,
  scheduleCodexUiStateSave(){},detailReads:0,requestSelectedCodexThread(){this.detailReads++;},
  pendingCodexSends:new Map(),pendingDraftSendId:'',pendingDraftTimer:-1});
const requests=[];
const peer=Object.assign(new ctx.Client(),{connected:true,activeTransport:'lan',codexSnapshotTimeoutTimer:-1,
  codexSnapshotRequestId:'',codexSnapshotInFlight:false,watchedThreadId:'A',wireSession:'',
  pendingRequestOperations:new Map(),requestSentAt:new Map(),
  listener:{onCodexSnapshot:screen.show,onError:screen.error},recordResponseTiming(){},
  createRequestId:()=>String(++seq),async watchCodexThread(){}, recoverGatewayConnection(){return false;},
  async enqueueCodexRequest(req){requests.push(req.id);this.pendingRequestOperations.set(req.id,req.type);return true;}});
ctx.remoteInputClient=peer;
const list=(id,threads,extra={})=>peer.handlePayload({type:'codex_snapshot',id,threads,available:true,
  syncProtocol:2,quotaUpdated:false,modelsUpdated:false,...extra});
(async()=>{
  const active={id:'A',updatedAt:2,status:'idle'},done={id:'B',status:'idle'},archive={id:'C',archived:true};
  {
    const frames=[],replies=[],errors=[];
    const race=Object.assign(new ctx.Client(),peer,{wireRevisions:new Map(),retiredWireSessions:new Set(),
      contentCursors:new Map(),pendingRequestOperations:new Map(),incrementalSync:true,routeGeneration:1,
      listener:{onCodexSnapshot(s){replies.push(s);},onError(err){errors.push(err);}},
      async enqueueCodexRequest(m){frames.push(m);return true;}});
    const send=(n,id='',threads=[active])=>race.handlePayload({type:'codex_snapshot',id,available:true,
      syncProtocol:2,syncSession:'race',listSequence:n,threads});
    const follow=()=>{
      assert.equal(timers.size,1);
      const [id,t]=Array.from(timers)[0];
      assert.equal(t.ms,80);timers.delete(id);t.fn();
    };
    await race.requestCodexSnapshot();
    await race.requestCodexSnapshot(true);
    race.syncRecoveryAfterSnapshot=true;
    send(2);send(1,frames.at(-1).id);
    assert.equal(race.syncRecoveryAfterSnapshot,false);
    follow();
    assert.equal(frames.length,2);
    assert.equal(frames[1].includeArchived,true);
    send(3,frames[1].id,[active,archive]);
    assert(replies.at(-1).includesArchived && replies.at(-1).threads.length===2);
    assert.equal(replies.at(-1).threads[0].syncSession,'race');
    assert(!('syncSession' in active) && !('syncSession' in archive),'header inheritance must not mutate the input');
    assert.equal(errors.length,0);
    assert.equal(timers.size,0);
    await race.requestCodexSnapshot(true);
    send(2,frames.at(-1).id);
    follow();
    send(2,frames.at(-1).id);
    assert.equal(timers.size,0,'repeatedly stale archives cannot loop');
    assert.equal(errors.length,1);
    await race.requestCodexSnapshot();
    send(2,frames.at(-1).id);
    const sent=frames.length;
    race.routeGeneration++;
    follow();
    assert.equal(frames.length,sent,'old followup cannot query another PC');
    assert(frames.every(f=>f.type==='codex_snapshot_request'));
  }
  Object.assign(peer,{wireRevisions:new Map(),retiredWireSessions:new Set(),contentCursors:new Map()});
  const incoming=(session,n,rows,extra={})=>list('',rows.map(t=>({...t,syncSession:session})),
    {syncSession:session,listSequence:n,...extra});
  Object.assign(screen,{sameCodexQuota:()=>false,codexModels:[],selectedCodexModel:''});
  const catalog=(session,n,extra)=>peer.handlePayload({type:'codex_catalog',syncSession:session,
    catalogSequence:n,...extra});
  incoming('old',17,[done],{readLanes:1,catalogSequence:7,quotaUpdated:true,quota:{remainingPercent:20}});
  assert.equal(peer.parallelReads,true,'capable relay snapshot enables independent read lanes');
  catalog('old',9,{quota:{remainingPercent:43}});
  catalog('old',8,{models:[{id:'current-model'}],quota:{remainingPercent:21}});
  assert.equal(screen.codexQuota.remainingPercent,43);
  assert.equal(screen.codexModels[0].id,'current-model','a quota-only update does not consume the model update');
  incoming('old',18,[active],{catalogSequence:7,modelsUpdated:true,models:[{id:'old-model'}],
    quotaUpdated:true,quota:{remainingPercent:20}});
  assert.equal(screen.codexTasks[0].id,'A','valid tasks update independently of stale metadata');
  assert.equal(peer.parallelReads,true,'partial pushes keep negotiated capabilities on the same Bridge');
  assert.equal(screen.codexQuota.remainingPercent,43);
  assert.equal(screen.codexModels[0].id,'current-model');
  catalog('old','bad',{quota:{remainingPercent:12}});
  assert.equal(screen.codexQuota.remainingPercent,43);
  incoming('new',2,[{...active,updatedAt:1},archive]);
  assert.equal(peer.parallelReads,false,'a different Bridge must negotiate its own read lanes');
  catalog('new',1,{quota:{remainingPercent:63},models:[{id:'next-model'}]});
  catalog('old',10,{quota:{remainingPercent:1},models:[{id:'retired-model'}]});
  assert.equal(screen.codexQuota.remainingPercent,63);
  assert.equal(screen.codexModels[0].id,'next-model');
  peer.contentCursors.set('A',12);
  const stable=screen.codexTasks;
  for(const rows of [undefined,{},[null],[{id:' '}],[done,done],[{...done,revision:-1}],
    [{...done,syncSession:'broken'},null],[{...done,syncSession:'mixed'}, {...active,syncSession:'other'}]]){
    list('',rows,{dshHost:'wrong'});
    assert.equal(screen.codexTasks,stable,'bad list is atomic');
    assert.equal(peer.contentCursors.get('A'),12);
    assert.equal(peer.wireSession,'new');
    assert.notEqual(peer.deepSeekHost,'wrong');
  }
  incoming('old',18,[done]);
  incoming('old',19,[],{readLanes:1});
  assert.equal(peer.parallelReads,false,'a delayed push cannot restore retired capabilities');
  list('',[{...done,syncSession:'old'}]);
  incoming('new',1,[]);
  assert.equal(screen.codexTasks,stable,'old session or older empty snapshot cannot erase tasks');
  await peer.requestCodexSnapshot(true);
  list('',[{...active,updatedAt:1}],{syncProtocol:undefined});
  assert.equal(peer.codexSnapshotInFlight,true,'a partial broadcast is not a legacy request reply');
  assert.equal(screen.codexTasks.length,2);
  screen.codexLoading=true;
  list(requests.at(-1),[null]);
  assert.equal(screen.codexLoading,false);
  assert.match(screen.codexError,/列表/);
  assert.equal(peer.codexSnapshotInFlight,false);
  assert.equal(peer.pendingRequestOperations.size,0);
  assert.equal(screen.codexTasks.length,2);
  peer.handlePayload({type:'codex_catalog',available:true,models:[{id:'a',serviceTiers:'bad'}]});
  assert.equal(screen.codexTasks.length,2,'metadata cannot overwrite the list');
  incoming('new',3,[done],{modelsUpdated:true,models:{},quotaUpdated:true,quota:null});
  assert.equal(screen.codexTasks[0].id,'B','bad optional metadata must not suppress valid tasks');
  await peer.requestCodexSnapshot(true);
  list(requests.at(-1),[],{syncSession:'new',listSequence:4});
  assert.equal(screen.codexTasks.length,0,'new explicit empty result still clears the list');
  Object.assign(screen,{selectedCodexUpdatedAt:1,detailReads:0,pendingCodexThreadId:'B'});
  await peer.requestCodexSnapshot(true);
  list(requests.at(-1),[active,done,archive],{imageChunkUpload:true,imageBatchLimit:9,nativeQueueImages:true});
  assert.equal(screen.nativeQueueImages,true);
  screen.codexImages=[{key:77}];
  assert.equal(screen.pendingCodexThreadId,'','completed tasks after the selection are also reconciled');
  assert.equal(screen.detailReads,1,'the visible two-pane task must receive updates');
  assert.equal(screen.shouldPollSelectedCodexDetail(),true);
  list('',[active,done]);
  assert.equal(screen.nativeQueueImages,true,'partial catalog update preserves capability');
  assert.equal(screen.uploadProgress['77'],-1,'a replacement upload epoch refreshes the existing draft');
  screen.codexImages=[];
  assert.deepEqual(Array.from(screen.codexTasks,t=>t.id),['A','B','C'],'regular pushes do not erase archives');
  list('',[active,{id:'C',archived:false}],{imageChunkUpload:true,imageBatchLimit:9});
  assert.equal(screen.nativeQueueImages,false,'older peers support batches but not native images');
  assert.equal(screen.codexTasks.length,2,'unarchived items are not duplicated');
  await peer.requestCodexSnapshot(true); list(requests.at(-1),[active,archive]);
  await peer.requestCodexSnapshot(true); list(requests.at(-1),[active]);
  assert.equal(screen.codexTasks.length,1,'an empty full archive supersedes cached rows');
  screen.codexLoading=true;
  screen.codexInitialSyncPending=true;
  await peer.requestCodexSnapshot();
  const expired=requests.at(-1),timeout=timers.get(peer.codexSnapshotTimeoutTimer);
  assert.equal(timeout.ms,35000);
  timeout.fn();
  assert.equal(screen.codexLoading,false);
  assert.equal(screen.codexInitialSyncPending,false);
  assert.equal(peer.pendingRequestOperations.has(expired),false);
  await peer.requestCodexSnapshot();
  timeout.fn(); list(expired,[done]);
  assert.equal(screen.codexTasks[0].id,'A');
  assert.equal(peer.codexSnapshotInFlight,true);
  list(requests.at(-1),[active]);
  assert.equal(peer.codexSnapshotInFlight,false);
  peer.enqueueCodexRequest=async()=>false;
  assert.equal(await peer.requestCodexSnapshot(),false);
  assert.equal(peer.codexSnapshotInFlight,false);
  assert.equal(timers.size,0);

  const opened=[];
  ctx.CodexResourcePayload=class {};
  peer.listener.onCodexResource=r=>opened.push(r.resourceId);
  peer.resourceRequestIds=new Map([['open','current']]);
  peer.resourceChunks={cancel(){}};
  const receive=(id,resourceId)=>peer.handlePayload({type:'codex_resource',id,resourceId,data:'AA=='});
  receive('closed','old');
  receive('open','wrong-file');
  assert.equal(peer.resourceRequestIds.get('open'),'current');
  receive('open','current');
  receive('open','current');
  assert.deepEqual(opened,['current'],'ignore late, mismatched or duplicate single-packet resources');

  const sends=[];
  peer.sendText=async(text,mode,id)=>{sends.push(id);return true;};
  screen.draft='first';
  await Promise.all([screen.sendDraft(),screen.sendDraft()]);
  assert.equal(sends.length,1);
  screen.editVoiceDraft('second');
  screen.ack(sends[0],'input','sent');
  assert.equal(screen.draft,'second');
  await screen.sendDraft();
  screen.ack(sends[0],'input','duplicate');
  assert.equal(screen.pendingDraftSendId,sends[1]);
  screen.ack(sends[1],'input','sent');
  assert.equal(screen.draft,'');
  screen.editVoiceDraft('identical');
  await screen.sendDraft();
  screen.editVoiceDraft('');
  screen.editVoiceDraft('identical');
  screen.ack(sends[2],'input','sent');
  assert.equal(screen.draft,'identical','a new draft may contain the same words');
  peer.sendText=async(text,mode,id)=>{screen.ack(id,'input','early');return true;};
  screen.draft='third';
  await screen.sendDraft();
  assert.equal(screen.draft,'');
  assert(!screen.statusText.includes('等待'));
  assert.equal(timers.size,0);
  // A stalled goal read cannot accumulate additional requests on subsequent
  // ticks. Reconciliation owns tick six, including in a two-pane workspace.
  let tick, reconciled=0;
  const reads=[],cancelled=[];
  ctx.setInterval=(fn,ms)=>{assert.equal(ms,5000);tick=fn;return 1;};
  peer.requestCodexThread=async(...args)=>{reads.push(args);return true;};
  peer.cancelCodexThreadRead=id=>cancelled.push(id);
  const goal=Object.assign(new ctx.Page(),{isConnected:true,mainSection:'codex',taskEngine:'codex',
    selectedCodexTaskId:'A',selectedCodexGoal:{goalId:'g'},selectedCodexMessages:[{}],
    isCodexConversationOpen:false,showInlineStudio:()=>true,codexAutoRefreshTimer:-1,
    codexDetailRequestToken:0,refreshCodexAutomatically(){reconciled++;}});
  goal.startCodexAutoRefresh();
  for(let i=0;i<6;i++)tick();
  assert.equal(reads.length,1);
  assert.equal(reconciled,1);
  assert(reads[0][3] && reads[0][3]===goal.codexDetailPendingRequestId);
  goal.clearCodexDetailTimers();
  assert.deepEqual(cancelled,[reads[0][3]]);
  assert.equal(timers.size,0);
  goal.taskEngine='deepseek';
  tick();
  assert.equal(reads.length,1);
  const previousDate=ctx.Date;
  function simulate(extra={},healthy=true,live=false) {
    let now=500000,metrics=0,goalReads=0;
    const refreshes=[];
    ctx.Date={now:()=>now};
    peer.canResumeCodexThread=()=>healthy;
    const app=Object.assign(new ctx.Page(),{isConnected:true,mainSection:'codex',taskEngine:'codex',
      selectedCodexTaskId:'A',selectedCodexGoal:{goalId:''},selectedCodexStatus:'idle',readingForeground:true,
      isCodexConversationOpen:true,codexAutoRefreshTimer:-1,useTwoPaneCodexLayout:()=>false,
      codexLastLiveUpdate:now,codexMetricsReceivedAt:now,refreshCodexMetrics(){metrics++;},
      requestSelectedCodexThread(){goalReads++;},refreshCodexAutomatically(resume){refreshes.push(resume);}},extra);
    app.startCodexAutoRefresh();
    for(let i=0;i<24;i++){now+=5000;if(live)app.codexLastLiveUpdate=now;tick();}
    return {metrics,goalReads,refreshes};
  }
  assert.deepEqual(simulate(),{metrics:12,goalReads:0,refreshes:[true,false]});
  assert.deepEqual(simulate({codexLastLiveUpdate:1}).refreshes,[false]);
  assert.deepEqual(simulate({},false).refreshes,[false,false,false,false]);
  assert.deepEqual(simulate({selectedCodexStatus:'active'},true,true).refreshes,[true,true,true,false]);
  assert.deepEqual(simulate({selectedCodexStatus:'active'}).refreshes,[false,false,false,false]);
  assert.equal(simulate({readingForeground:false}).metrics,0);
  assert.equal(simulate({selectedCodexGoal:{goalId:'g'}}).goalReads,4);
  assert.equal(simulate({selectedCodexGoal:{goalId:'g'}},false).goalReads,20);
  delete peer.canResumeCodexThread;
  if(previousDate)ctx.Date=previousDate;else delete ctx.Date;
  const resources=[];
  Object.assign(peer,{getActiveTransport:()=>'lan',getConnectionPhase:()=>'ready',
    cancelCodexResource:id=>cancelled.push(id),
    async requestCodexResource(id,requestId,version){resources.push([id,requestId,version]);return true;}});
  const until=Date.now()+12000;
  const receiptLinks=[];
  Object.assign(goal,{taskEngine:'codex',activeConnectionTransport:'gateway',readingForeground:true,
    syncCodexReceiptClocks(online,change){receiptLinks.push([online,change]);},
    clearQueueRetryConfirmation(){},codexImages:[],suspendApprovalInteraction(){},codexQuestionCards:[],
    openPendingNotificationTask(){},codexContextRepair:{setConnected(){}},
    codexDetailRequestPending:true,codexDetailPendingRequestId:'wan-detail',codexDetailLoading:true,
    codexHistoryLoadingOlder:true,codexHistoryRequestId:'wan-page',codexHistoryRequestedCursors:['page-1','page-2'],
    codexHistoryBufferedMessages:[{id:'history'}],codexHistoryDeadline:until,
    planOlderCodexMessages(rows){return {additions:rows};},
    codexResourceRequestThreadId:'A',codexResourceRequestId:'wan-photo',codexResourceRequestVersion:'original-1',
    codexResourceDownloadingId:'photo'});
  ctx.isCodexHistoryTextMessage = () => true;
  goal.connect(true,'lan');
  assert.deepEqual(receiptLinks,[[true,true]],'handoff resumes pending receipt clocks on the new transport');
  assert.deepEqual(cancelled.slice(-3),['wan-detail','wan-page','wan-photo']);
  assert.equal(goal.codexDetailRequestPending,false,'do not wait 12 seconds for a retired read');
  assert.deepEqual(reads.at(-1).slice(0,3),['A','page-2',14]);
  assert.deepEqual([...goal.codexHistoryRequestedCursors],['page-1','page-2']);
  assert.equal(goal.codexHistoryDeadline,until);
  assert.equal(resources.length,1);
  assert.equal(resources[0][0],'photo');
  assert.equal(resources[0][2],'original-1','handoff keeps the revision selected from the thumbnail');
  assert.notEqual(resources[0][1],'wan-photo');
  const next=[...timers.values()].filter(t=>t.ms===350);
  assert.equal(next.length,1);
  next[0].fn();
  assert.deepEqual(reads.at(-1).slice(0,3),['A','',15]);
  assert.equal(reads.length,3);
  goal.connect(true,'lan');
  assert.equal(resources.length,1,'another online notification is not a handover');
  assert.equal(reads.length,3);
  goal.activeConnectionTransport='gateway';
  goal.selectedGatewayDeviceOnline=()=>false;
  for(let i=0;i<18;i++)tick();
  assert.equal(reconciled,1,'the heartbeat, not a list poll, monitors a PC that is known offline');
  assert.equal(reads.length,3,'no goal polling for offline peers');
  const offlineWatches=[];
  peer.watchCodexThread=async id=>{offlineWatches.push(id);return false;};
  peer.getActiveTransport=()=>'gateway';
  Object.assign(goal,{stopCodexAutoRefresh(){},commitPartialCodexHistory:()=>false,clearCodexHistoryRequest(){},
    clearCodexResourceRequest(){},codexLoading:true,codexInitialSyncPending:true,codexDetailLoading:true});
  goal.connect(true,'relay only');
  assert.equal(goal.isConnected,true);
  assert(!goal.codexLoading && !goal.codexInitialSyncPending && !goal.codexDetailLoading);
  goal.selectedCodexTaskId='B';
  await goal.requestSelectedCodexThread(true);
  assert.deepEqual(offlineWatches,['B']);
  assert.equal(reads.length,3);
  console.log('PASS: list timeouts, stale responses, archived rows, inline updates and voice input acknowledgements');
})().catch(e=>{console.error(e);process.exitCode=1;});
