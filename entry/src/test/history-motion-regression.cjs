const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const ets = path.resolve(__dirname, '../main/ets');
const read = name => fs.readFileSync(path.join(ets, name), 'utf8');
const source = read('pages/Index.ets');
let timerId = 0, scrolls = [], effects = [];
let requestId = 0, reads = [], offsetY = 0;
const timers = new Map();
const ctx = vm.createContext({
  exports: {}, setTimeout(fn, delay) { timers.set(++timerId, {fn, delay}); return timerId; },
  clearTimeout(id) { timers.delete(id); }, ScrollAlign: {START: 'start'}, LengthMetrics: {vp: x => x},
  Curve:{EaseOut:'out'}, codexHistoryRevealTiming: () => ({duration:210}),
  TouchType:{Down:0,Move:1,Up:2,Cancel:3},
  remoteInputClient:{createRequestId:()=>'read-older-'+(++requestId),
    cancelCodexThreadRead(id){this.ended=id;},
    requestCodexThread:async(...args)=>{reads.push(args);return true}},
  codexTimelineIndexOf(rows,id){return rows.findIndex(r=>r.items.some(m=>m.id===id));}
});
function run(s) {
  vm.runInContext(ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText,ctx);
}
function method(name) {
  const i = source.search(new RegExp('^  private (?:async )?'+name+'\\(','m'));
  assert(i>=0,name);
  return source.slice(i,source.indexOf('\n  }',i+1)+4);
}
run(read('model/CodexHistoryMotion.ets'));Object.assign(ctx,ctx.exports);
run(read('model/CodexModels.ets'));Object.assign(ctx,ctx.exports);
ctx.Observed=value=>value;
run(read('model/CodexTimeline.ets'));ctx.CodexHistoryWindow=ctx.exports.CodexHistoryWindow;
ctx.CodexMessageIndex=ctx.exports.CodexMessageIndex;
ctx.removeShadowedCodexCommands=ctx.exports.removeShadowedCodexCommands;
ctx.isSettledCodexTurn=ctx.exports.isSettledCodexTurn;
run('class Harness{'+ ['visibleCodexReadingId','codexHistoryAnchorY','showCodexHistoryFeedback',
  'deduplicateCodexMessages','resolveCodexMessageIdentity','equivalentCodexMessage','cloneCodexMessage',
  'dismissCodexHistoryFeedback','openCodexHistorySeam','planOlderCodexMessages','prependOlderCodexMessages','insertCodexHistoryWindow',
  'loadOlderCodexMessages','requestOlderCodexHistoryPage',
  'clearCodexHistoryRequest','scheduleCodexScrollFrame','scheduleCodexChatAnchorRestore','maybeRevealCodexHistoryShelf',
  'isCodexHistoryAtStart','canPullOlderCodexHistory','resetCodexHistoryPull','handleCodexHistoryTouch',
  'updateCodexHistoryShelfVisibility',
  'acceptOlderCodexHistory','continueOlderCodexHistory','commitPartialCodexHistory','reportCodexHistoryReadFailure']
  .map(method).join('\n')+'};globalThis.Harness=Harness');
const fire = delay => {
  const item = [...timers].find(([,t])=>t.delay===delay);
  assert(item,'expected '+delay+'ms timer');
  timers.delete(item[0]); item[1].fn();
};
const message=(id,timestamp,overrides={})=>({id,aliases:[],role:'assistant',phase:'final_answer',
  text:'对话正文',resources:[],images:[],timestamp,...overrides});
const recent = message('recent',+new Date(2026,10,27,9,42)/1000);
const early = message('early',+new Date(2026,10,26,20,30)/1000);
const other = message('other',+new Date(2026,10,27,9,45)/1000);
let isAfter = false, newY = -27, rectMissing = false;
if (process.env.STARLY_TEST_NATIVE === '1') require('./native-host.cjs')(ctx, ctx.Harness);
const h = new ctx.Harness();
function reset() {
  timers.clear(); scrolls=[]; effects=[]; isAfter=false; newY=-27; rectMissing=false; reads=[]; offsetY=0;
  Object.assign(h,{selectedCodexTaskId:'t',selectedCodexMessages:[recent,other],codexHistoryHasMore:true,
    codexHistoryReady:true,codexHistoryLoadingOlder:false,codexHistoryTopVisible:false,codexHistoryFeedbackDay:'',
    codexHistoryFeedbackCount:0,codexHistoryFeedbackTarget:'',codexHistoryReadTarget:'',codexHistoryGestureAt:0,
    codexHistoryRequestTimer:-1,codexHistoryFeedbackTimer:-1,codexHistoryReadError:'',
    codexHistoryCursor:'',codexHistoryRequestedCursors:[],codexHistoryBufferedMessages:[],codexHistoryDeadline:0,
    codexHistoryRestoring:false,codexHistoryTouchStartY:0,codexHistoryTouchStartX:0,codexHistoryTouchId:-1,
    codexHistoryPullEligible:false,codexHistoryPullArmed:false,codexHistoryExhausted:false,
    codexChatJumping:false,codexNewTaskMode:false,
    codexChatPinnedToBottom:false,codexChatScrollTimer:-1,codexFirstVisibleSlot:0,codexDetailVersion:0,isConnected:true,
    cancelCodexChatJump(){},
    codexTimelineRows(){return this.selectedCodexMessages.map(m=>({items:[m]}));},
    codexMessageIndexById:(ms,id)=>ms.findIndex(m=>m.id===id),
    equivalentCodexMessageIndex:(ms,message)=>ms.findIndex(m=>m.id===message.id),
    getUIContext(){return {animateTo:(o,fn)=>{effects.push(o.duration);fn();}};},
    pauseCodexChatFollowing(){if(this.codexChatScrollTimer>=0)clearTimeoutLocal(this.codexChatScrollTimer);},
    codexChatScroller:{
      currentOffset(){return {yOffset:offsetY};},
      getItemRect(slot){scrolls.push(['rect',slot]);return {height:isAfter&&rectMissing?0:90,y:isAfter?newY:-27};},
      scrollBy(x,y){scrolls.push(['by',x,y]);},
      scrollToIndex(slot,smooth,align,options){scrolls.push(['index',slot,smooth,align,options?.extraOffset]);}
    }
  });
  Object.defineProperty(h,'codexDisplayedRows',{configurable:true,get(){return this.codexTimelineRows();}});
}
function clearTimeoutLocal(id){timers.delete(id);}
async function checks() {
  reset();
  h.showCodexHistoryFeedback([early],recent.timestamp);
  const old=timers.get(h.codexHistoryFeedbackTimer).fn;
  h.showCodexHistoryFeedback([recent,other],other.timestamp);
  const activeNotice=h.codexHistoryFeedbackTimer;
  old();
  assert.equal(h.codexHistoryFeedbackTimer,activeNotice,'a stale expiry cannot release the newer page notice');
  assert.equal(h.codexHistoryFeedbackCount,2);
  assert.equal(h.codexHistoryFeedbackTarget,'other');
  reset(); await h.loadOlderCodexMessages();
  assert.equal(h.codexHistoryLoadingOlder,true);
  const firstRead=h.codexHistoryRequestId;
  h.prependOlderCodexMessages([early,early],false); isAfter=true;
  assert.equal(ctx.remoteInputClient.ended,firstRead);
  assert.equal(h.codexHistoryLoadingOlder,false);assert.equal(h.selectedCodexMessages.length,3);
  fire(32); assert.deepEqual(scrolls,[['rect',0],['rect',1]],'native anchor already correct: leave it alone');
  assert.equal(h.codexHistoryFeedbackCount,1);assert.match(h.codexHistoryFeedbackDay,/11 月 26 日$/);
  assert.deepEqual(effects, [], 'no implicit row animations on slow load or history insertion');
  assert.equal(scrolls.length,2,'cross-date label must not navigate automatically');
  h.openCodexHistorySeam();assert.deepEqual(scrolls.at(-1),['index',0,true,'start',undefined]);

  reset(); await h.loadOlderCodexMessages();
  h.prependOlderCodexMessages([early],true); isAfter=true;
  assert(![...timers.values()].some(t=>t.delay>8000),'fast response cancels the request timeout');
  newY=8; fire(32); assert.deepEqual(scrolls.at(-1),['by',0,35],'correct only the residual offset');
  assert(h.codexHistoryRestoring,'keep unread and browse mode during native layout');
  newY=-27; fire(72); assert(!h.codexHistoryRestoring,'read protection ends after the second frame');

  reset();h.prependOlderCodexMessages([early],false);isAfter=true;rectMissing=true;
  fire(32); assert.deepEqual(scrolls.at(-1),['index',1,false,'start',27]);
  rectMissing=false;newY=-27;fire(72);assert.equal(scrolls.at(-1)[0],'rect');

  reset();h.prependOlderCodexMessages([early],false);isAfter=true;
  h.selectedCodexTaskId='new';h.clearCodexHistoryRequest();fire(32);
  assert.equal(scrolls.length,1);assert.equal(h.codexHistoryFeedbackCount,0);

  reset();h.prependOlderCodexMessages([recent],true);
  assert.equal(h.codexHistoryFeedbackCount,0);assert.equal(timers.size,0,'duplicate page has neither movement nor feedback');
  reset();h.maybeRevealCodexHistoryShelf();
  assert.equal(h.codexHistoryTopVisible,false,'initial layout must not show history');
  h.codexHistoryGestureAt=Date.now()-2000;h.maybeRevealCodexHistoryShelf();
  assert.equal(h.codexHistoryTopVisible,false,'discard stale drag events');
  const {Down,Move,Up,Cancel}=ctx.TouchType;
  const touch=(type,windowY,windowX=100,id=1)=>{
    const point={id,windowX,windowY};
    return h.handleCodexHistoryTouch({type,touches:type===Up||type===Cancel?[]:[point],changedTouches:[point]});
  };
  const pull=(distance)=>{touch(Down,100);touch(Move,100+distance);touch(Up,100+distance);};
  offsetY=90;touch(Down,100);touch(Move,145);
  assert.equal(h.codexHistoryTopVisible,false,'pulling in the middle is not at the history boundary');
  offsetY=0;h.updateCodexHistoryShelfVisibility();
  assert.equal(h.codexHistoryTopVisible,true,'a fresh drag at the top reveals the history action');
  assert.equal(h.codexHistoryGestureAt,0,'the drag is consumed');
  touch(Move,185);touch(Up,185);
  assert.equal(h.codexHistoryLoadingOlder,false,'even a long first drag only reveals the hint');
  assert.equal(reads.length,0);
  offsetY=60;h.updateCodexHistoryShelfVisibility();
  assert.equal(h.codexHistoryTopVisible,false,'leaving the edge hides the action');
  offsetY=0;pull(23);
  assert.equal(h.codexHistoryTopVisible,true,'a short list already at its edge can reveal history by pull');
  assert.equal(reads.length,0);
  pull(23);
  assert.equal(reads.length,0,'a short second pull does not trigger');
  touch(Down,100);touch(Move,143,150);touch(Up,143,150);
  assert.equal(reads.length,0,'a sideways gesture does not trigger');
  touch(Down,100);touch(Move,144);
  assert.equal(h.codexHistoryPullArmed,true,'the second downward swipe displays release-to-load');
  assert.equal(reads.length,0,'do not insert rows while the user is holding the List');
  touch(Up,144);
  assert.equal(h.codexHistoryPullArmed,false);
  assert.equal(h.codexHistoryLoadingOlder,true);
  assert.equal(reads.length,1,'releasing the second pull loads without a tap');
  assert.equal(reads[0][2],15,'the gesture keeps the existing text-only page quota');
  touch(Up,160);pull(44);
  assert.equal(reads.length,1,'duplicate release and an in-flight pull cannot start a second request');
  h.acceptOlderCodexHistory({messages:[early],hasMoreBefore:false,historyCursor:''});
  assert.equal(h.selectedCodexMessages[0].id,early.id);
  assert.equal(h.codexHistoryFeedbackCount,1);
  pull(45);
  assert.equal(reads.length,1,'exhausted history does not request again');

  reset();pull(48);
  touch(Down,100);touch(Move,144);touch(Move,125);touch(Up,125);
  assert.equal(reads.length,0,'retracting before release cancels the load');
  touch(Down,100);touch(Move,144);touch(Cancel,144);touch(Up,144);
  assert.equal(reads.length,0,'canceled gesture cannot load');
  touch(Down,100);touch(Move,144);
  h.handleCodexHistoryTouch({type:Move,touches:[
    {id:1,windowX:100,windowY:144},{id:2,windowX:104,windowY:100}],changedTouches:[]});
  touch(Up,144);
  assert.equal(reads.length,0,'two fingers cannot load history');
  touch(Down,100);touch(Move,144);
  offsetY=44;h.updateCodexHistoryShelfVisibility();
  offsetY=0;touch(Up,144);
  assert.equal(reads.length,0,'leaving the top invalidates the second pull');
  h.isConnected=false;pull(44);pull(44);
  assert.equal(reads.length,0,'offline never starts a pull request');
  h.isConnected=true;touch(Down,100);touch(Move,144);
  h.clearCodexHistoryRequest();touch(Up,144);
  assert.equal(reads.length,0,'a page reset invalidates a finger already down');

  reset();h.codexHistoryCursor='rollout:first';
  await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({messages:[recent],hasMoreBefore:true,historyCursor:'rollout:next'});
  assert.deepEqual(reads.map(r=>r[1]),['rollout:first','rollout:next'],'duplicate page advances over overlap without marking success');
  assert.notEqual(reads[0][3],reads[1][3],'the follow-up has a new correlated request id');
  assert.equal(h.codexHistoryFeedbackCount,0);
  const sameDay=message('same-day',recent.timestamp-120);
  h.acceptOlderCodexHistory({messages:[sameDay],hasMoreBefore:false,historyCursor:''});
  assert.equal(h.codexHistoryLoadingOlder,false);assert.equal(h.codexHistoryFeedbackCount,1);
  assert.equal(h.codexHistoryFeedbackDay,'');
  assert.equal(h.codexHistoryFeedbackTarget,sameDay.id,'the loaded page stays inspectable even within the same day');
  h.openCodexHistorySeam();assert.deepEqual(scrolls.at(-1),['index',0,true,'start',undefined]);

  reset();h.codexHistoryCursor='rollout:old';
  await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({historyCursorStale:true,messages:[],hasMoreBefore:false,historyCursor:'rollout:recovered'});
  assert.deepEqual(reads.map(r=>r[1]),['rollout:old','rollout:recovered']);
  h.acceptOlderCodexHistory({messages:[recent],hasMoreBefore:true,historyCursor:'rollout:recovered'});
  assert.equal(reads.length,2,'a repeated cursor is bounded');
  assert.equal(h.codexHistoryLoadingOlder,false);assert.match(h.codexHistoryReadError,/分页位置没有前进/);

  reset();h.codexHistoryCursor='rollout:m-last';
  const bodies=Array.from({length:15},(_,i)=>message('body-'+i,early.timestamp+i,
    i%2===0?{role:'user',phase:'',text:'问题'}:{text:'回复'}));
  const operations=Array.from({length:22},(_,i)=>message('op-'+i,early.timestamp+i,
    {role:'activity',phase:'',text:'已运行命令'}));
  const note=message('process',early.timestamp+99,{phase:'commentary',text:'折叠过程说明'});
  const attachment=message('attachment',early.timestamp+100,{phase:'',text:'🖼截图',resources:[
    {kind:'image',inlineRanges:[{kind:'link',start:0,length:4}]}]});
  assert.equal(ctx.isCodexHistoryTextMessage(attachment),false,'UTF-16 attachment labels alone are not bodies');
  assert.equal(ctx.isCodexHistoryTextMessage({...attachment,text:'🖼截图\n这里是结果'}),true);
  const dense=Array.from({length:260},(_,i)=>({...operations[0],id:'dense-'+i}));
  const cache=ctx.recentCodexConversationMessages([early,...bodies,...dense,note,attachment,
    {...recent,id:'local-closed',deliveryState:'canceled'}]);
  assert.equal(cache.filter(ctx.isCodexHistoryTextMessage).length,15,'cached opening also counts 15 bodies');
  assert.equal(cache[0].id,'body-0','operations do not take the oldest visible body slot');
  assert.equal(cache.at(-1).id,attachment.id,'context may be present without taking a slot');
  assert(cache.length<=79,'large tool-only tails cannot inflate the cache window');
  await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({messages:[...operations.slice(10),...bodies.slice(8),note,attachment],
    hasMoreBefore:true,historyCursor:'rollout:op-10'});
  assert.deepEqual(reads.map(r=>r.slice(1,3)),[['rollout:m-last',15],['rollout:op-10',8]]);
  assert.equal(h.selectedCodexMessages.length,2,'a partial page does not relayout or scroll');
  assert.equal(h.codexHistoryFeedbackCount,0);
  h.acceptOlderCodexHistory({messages:[...bodies.slice(0,8),...operations.slice(0,10)],
    hasMoreBefore:true,historyCursor:'rollout:body-0'});
  assert.equal(reads.length,2);
  assert.equal(h.codexDetailVersion,1,'history is inserted once after the quota is filled');
  assert.equal(h.selectedCodexMessages.length,41,'operations and attachments survive as context');
  assert.equal(h.codexHistoryFeedbackCount,15);
  assert.equal(h.codexHistoryFeedbackTarget,'body-14','查看 jumps to a real conversation message');
  assert.equal(h.codexHistoryCursor,'rollout:body-0');

  // Keep a page with usable conversation bodies if a later sub-request
  // times out. A new live arrival must not be duplicated or moved.
  reset();h.codexHistoryCursor='rollout:recent';
  await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({messages:[operations[0],...bodies.slice(4)],hasMoreBefore:true,
    historyCursor:'rollout:op-0'});
  assert.equal(reads.at(-1)[2],4);
  const timeout=timers.get(h.codexHistoryRequestTimer).fn;
  const live=message('live',other.timestamp+1);
  h.selectedCodexMessages=[...h.selectedCodexMessages,live];
  timeout();
  assert.equal(h.codexHistoryFeedbackCount,11,'do not lose confirmed text waiting for four more bodies');
  assert.equal(h.codexHistoryFeedbackTarget,'body-14');
  assert.equal(h.codexHistoryCursor,'rollout:op-0','resume from the failed sub-request');
  assert.equal(h.codexHistoryLoadingOlder,false);
  assert.equal(h.codexHistoryReadError,'');
  assert.equal(h.selectedCodexMessages.at(-1),live);
  assert.equal(h.selectedCodexMessages.length,15);
  await h.loadOlderCodexMessages();
  const resumed=h.codexHistoryRequestId;
  timeout();
  assert.equal(h.codexHistoryRequestId,resumed,'ignore the timeout from the old page');
  assert.equal(reads.at(-1)[1],'rollout:op-0');
  h.acceptOlderCodexHistory({messages:bodies.slice(0,4),historyCursor:'',hasMoreBefore:false});
  assert.deepEqual(Array.from(h.selectedCodexMessages,m=>m.id),[...bodies.slice(0,4),operations[0],
    ...bodies.slice(4),recent,other,live].map(m=>m.id));

  reset();await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({messages:[early],hasMoreBefore:true,historyCursor:'rollout:early'});
  const canceled=timers.get(h.codexHistoryRequestTimer).fn;
  h.clearCodexHistoryRequest();
  canceled();
  assert.equal(h.selectedCodexMessages.length,2,'canceling a load on navigation must not apply its old buffer');

  for(const invalid of [false,true]){
    reset();await h.loadOlderCodexMessages();
    h.acceptOlderCodexHistory({messages:[early],hasMoreBefore:true,historyCursor:'rollout:early'});
    h.isConnected=false;
    if(invalid) h.acceptOlderCodexHistory({messages:[],hasMoreBefore:true,historyCursorStale:true});
    else assert(h.commitPartialCodexHistory());
    assert.equal(h.codexHistoryFeedbackCount,1);
    assert.equal(h.codexHistoryCursor,invalid?early.id:'rollout:early');
    assert.equal(h.codexHistoryLoadingOlder,false);
    assert.equal(h.codexHistoryHasMore,true);
    assert.deepEqual(Array.from(h.selectedCodexMessages,m=>m.id),[early.id,recent.id,other.id]);
  }
  reset();await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({messages:[early],hasMoreBefore:true,historyCursor:'rollout:early'});
  h.selectedCodexMessages=[early,recent,other];
  h.reportCodexHistoryReadFailure('二次补读失败');
  assert.equal(h.codexHistoryFeedbackCount,0,'a concurrent refresh already supplied the old row');
  assert.equal(h.codexHistoryReadError,'二次补读失败');
  assert.equal(h.selectedCodexMessages.length,3);
  reset();
  const partial={...recent,turnId:'same',turnState:'active',text:'半句'};
  const complete={...partial,text:'半句到完整',images:['screen'],turnState:'completed'};
  h.selectedCodexMessages=[partial,other];
  await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({messages:[complete],hasMoreBefore:true,historyCursor:'rollout:overlap'});
  assert.equal(reads.at(-1)[2],15,'fixing an existing reply is not an additional body');
  h.reportCodexHistoryReadFailure('下一页失败');
  assert.equal(h.selectedCodexMessages[0].text,complete.text);
  assert.equal(h.selectedCodexMessages[0].images[0],'screen');
  assert.equal(h.codexHistoryFeedbackCount,0,'a corrected overlap is not a new message');
  assert.equal(h.codexHistoryCursor,'rollout:overlap');
  assert(h.codexHistoryRestoring,'restore the reading position after the body grows');

  reset();h.codexHistoryCursor='rollout:newer';
  await h.loadOlderCodexMessages();
  h.acceptOlderCodexHistory({messages:[operations[0]],hasMoreBefore:true,historyCursor:'rollout:op-0'});
  assert.equal(reads.at(-1)[2],15,'operation-only data cannot reduce the next body quota');
  assert.equal(h.codexHistoryCursor,'rollout:newer','do not advance the visible cursor until commit');
  h.reportCodexHistoryReadFailure('发送中断');
  assert.equal(h.selectedCodexMessages.length,2);
  assert.equal(h.codexHistoryBufferedMessages.length,0);
  await h.loadOlderCodexMessages();
  assert.equal(reads.at(-1)[1],'rollout:newer','retry reads from the last committed cursor without a gap');
  h.acceptOlderCodexHistory({messages:[operations[0]],hasMoreBefore:false,historyCursor:''});
  assert.equal(h.codexHistoryFeedbackCount,0,'no false success for an action-only final page');
  assert.equal(h.codexHistoryExhausted,true);

  reset();
  h.prependOlderCodexMessages([other,early],true);
  const feedback=h.codexHistoryFeedbackCount;
  h.prependOlderCodexMessages([recent],true);
  assert.equal(h.codexHistoryFeedbackCount,feedback,'duplicate response does not flash away the prior notice');
  assert.equal(ctx.codexHistorySeam(recent.timestamp,other.timestamp),'');
  assert.match(source,/LazyForEach\(this\.codexTimelineDataSource,/);
  assert.match(source,/\.stackFromEnd\(false\)/,'short conversations must lay out from the top');
  assert.match(source,/this\.codexHistoryTopVisible && this\.codexHistoryReady/);
  assert.match(source,/\.maintainVisibleContentPosition\(true\)/,
    'preserve the native reader anchor during both pagination and pinned live row updates');
  assert(!source.includes('isCodexHistoryEntering'));
  assert.match(source,/CodexNewMessagePill\(\{ count: this.codexUnreadMessages/);
  assert(!source.includes('↑ 已载入'));
  const shelf=read('component/CodexHistoryShelf.ets');
  assert(shelf.includes('codex_history_loaded') && shelf.includes('codexNavigationTransition(true)'));
  assert(shelf.includes("this.count + ' 条对话'"));
  assert(shelf.includes('再下拉加载更早记录') && shelf.includes('松手加载'));
  assert(!shelf.includes('LoadingProgress()'), 'fast request cannot swap out the loading control');
  console.log('PASS: first pull shows the hint, release of second pull loads once; text-only quota, history recovery and exact anchors');
}
checks().catch(e=>{console.error(e);process.exitCode=1;});
