// Exercise the real delayed keyboard callback and paged-list restore; no OS or device calls.
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const src=fs.readFileSync(path.join(__dirname,'../main/ets/pages/Index.ets'),'utf8');
const model=fs.readFileSync(path.join(__dirname,'../main/ets/model/CodexTimeline.ets'),'utf8');
const method=name=>{const i=src.indexOf('  private '+name+'(');assert(i>=0,name);return src.slice(i,src.indexOf('\n  }',i+1)+4)};
let id=0, scrolls=[], bottoms=0;
const timers=new Map();
const vmctx=vm.createContext({exports:{}, Observed:value=>value, ScrollAlign:{START:'start'},px2vp:v=>v,
  window:{getLastWindow:async()=>({on(){}})}, setTimeout:fn=>{timers.set(++id,fn);return id},
  clearTimeout:id=>timers.delete(id)});
const compile=s=>ts.transpileModule(s,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
vm.runInContext(compile(model),vmctx);
vmctx.codexTimelineIndexOf=vmctx.exports.codexTimelineIndexOf;
vmctx.CodexHistoryWindow=vmctx.exports.CodexHistoryWindow;
vmctx.CodexMessageIndex=vmctx.exports.CodexMessageIndex;
vmctx.removeShadowedCodexCommands=vmctx.exports.removeShadowedCodexCommands;
vmctx.isSettledCodexTurn=vmctx.exports.isSettledCodexTurn;
const names=['mayFollowCodexKeyboard','registerKeyboardHeightListener','rememberCodexHistoryReadTarget',
  'deduplicateCodexMessages','resolveCodexMessageIdentity','equivalentCodexMessage','cloneCodexMessage',
  'preserveCodexHistoryReadingPosition','visibleCodexReadingId','planOlderCodexMessages','prependOlderCodexMessages','insertCodexHistoryWindow',
  'clearCodexHistoryRequest','resetCodexHistoryPull','scheduleCodexScrollFrame','scheduleCodexChatAnchorRestore','pauseCodexChatFollowing',
  'resetCodexMessageArrival','scrollCodexChatToBottom','scheduleInitialCodexChatScroll'];
vm.runInContext(compile('class H {'+names.map(method).join('\n')+'} this.H=H;'),vmctx);
const item=(id,aliases=[])=>({id,aliases,role:'assistant',turnId:'',activityStatus:'',timestamp:10});
const h=Object.assign(new vmctx.H(),{keyboardHeightListener:null,getContext:()=>({}),
  selectedCodexTaskId:'A',codexChatPinnedToBottom:true,codexChatUserBrowsing:false,
  isCodexConversationOpen:true,keyboardInset:0,keyboardChatScrollTimer:-1,codexHistoryReady:true,
  codexHistoryRequestTimer:-1,codexChatScrollTimer:-1,selectedCodexActiveTurnId:'',
  codexMessageArrivalEpoch:0,codexMessageArrivalTimer:-1,codexMessageArrivalExpiry:-1,
  codexMessageArrivalVisible:new Set(),codexArrivingMessageIds:[],
  scrollCodexChatToBottom(){bottoms++},codexChatScroller:{scrollToIndex:(...a)=>scrolls.push(a[0])},
  codexHistoryAnchorY(){return undefined;},showCodexHistoryFeedback(){},cancelCodexChatJump(){},
  codexTimelineRows(){return this.selectedCodexMessages.map(m=>({items:[m],kind:'message'}))},
  codexMessageIndexById:(list,id)=>list.findIndex(m=>m.id===id),
  equivalentCodexMessageIndex:(list,m)=>list.findIndex(o=>o.id===m.id)});
vmctx.codexTimelineGroupMembership=()=>new Map();
Object.defineProperty(h,'codexDisplayedRows',{get(){return this.codexTimelineRows();}});
const run=()=>{for(const [key,fn] of [...timers]){timers.delete(key);fn()}};
h.registerKeyboardHeightListener();
for(const flag of ['codexChatUserBrowsing','codexFilePanelOpen','codexStudioDrawer','codexGoalEditing','codexChatViewerKind',
  'codexChatJumping','codexHistoryRestoring']){
  h[flag]=flag==='codexChatViewerKind'?'image':true;
  h.keyboardHeightListener(330);run();assert.equal(bottoms,0,flag+' must block delayed auto-follow');
  h.keyboardHeightListener(0);h[flag]=flag==='codexChatViewerKind'?'':false;
}
h.keyboardHeightListener(330);assert.equal(timers.size,1);
h.codexFilePanelOpen=true;run();assert.equal(bottoms,0,'preview opened after scheduling');
h.codexFilePanelOpen=false;h.keyboardHeightListener(0);h.keyboardHeightListener(330);run();
assert.equal(bottoms,1,'ordinary bottom-pinned keyboard opening still works');
h.keyboardHeightListener(0);h.keyboardHeightListener(330);
const staleIme=timers.get(h.keyboardChatScrollTimer);
h.keyboardHeightListener(0);h.keyboardHeightListener(330);
const freshIme=h.keyboardChatScrollTimer;
staleIme();
assert.equal(h.keyboardChatScrollTimer,freshIme,'an old IME callback must not consume a reopened keyboard timer');
assert.equal(bottoms,1);
h.selectedCodexTaskId='B';run();
assert.equal(bottoms,1,'a delayed keyboard follow cannot jump a different chat');
for(const firstPaint of [false,true]){
  const opening=Object.assign(new vmctx.H(),{selectedCodexTaskId:'first',isCodexConversationOpen:true,
    keyboardHeightListener:null,getContext:()=>({}),keyboardInset:0,keyboardChatScrollTimer:-1,
    codexChatPinnedToBottom:true,codexChatScrollTimer:-1,codexChatUserBrowsing:false,
    performCodexChatBottomScroll(){},markSelectedCodexRead(){this.marked=true;}});
  opening.registerKeyboardHeightListener();
  opening.scheduleInitialCodexChatScroll();
  if(firstPaint)run();
  opening.keyboardHeightListener(300);
  const timer=opening.keyboardChatScrollTimer;
  if(timers.has(timer)){const fn=timers.get(timer);timers.delete(timer);fn();}
  run();run();
  assert.equal(opening.codexHistoryReady,true,'showing the IME during first layout must not disable paging and gap repair');
  assert(opening.marked);
}
const reset=()=>Object.assign(h,{selectedCodexTaskId:'A',selectedCodexMessages:[item('first'),item('middle'),item('canonical',['old-picture'])],
codexHistoryReadTarget:'',codexHistoryLoadingOlder:true,codexChatPinnedToBottom:false,codexFirstVisibleSlot:0,
 codexHistoryHasMore:true,codexChatUserBrowsing:true});
reset();h.rememberCodexHistoryReadTarget('old-picture');h.preserveCodexHistoryReadingPosition();
h.prependOlderCodexMessages([item('pre')],false);run();assert.deepEqual(scrolls,[3],'latest sidebar alias beats the old first row');
reset();h.codexFirstVisibleSlot=1;h.preserveCodexHistoryReadingPosition();h.codexFirstVisibleSlot=0;
h.prependOlderCodexMessages([item('pre')],true);run();assert.equal(scrolls.at(-1),2,'open viewer preserves middle row with no header offset');
reset();h.codexFirstVisibleSlot=1;h.prependOlderCodexMessages([item('pre')],false);run();
assert.equal(scrolls.at(-1),2,'a manual scroll during the in-flight request is honored');
reset();h.prependOlderCodexMessages([item('pre')],false);
h.codexArrivingMessageIds=['fresh'];
h.codexMessageArrivalTimer=++id;
timers.set(id,()=>assert.fail('reading gesture must cancel an unplayed entrance'));
h.pauseCodexChatFollowing();run();
assert.equal(h.codexArrivingMessageIds.length,0);
assert.equal(scrolls.length,3,'a later touch or navigation cancels an already scheduled restore');
reset();h.prependOlderCodexMessages([item('pre')],false);h.selectedCodexTaskId='B';run();
assert.equal(scrolls.length,3,'a late callback cannot scroll another task');
assert.equal(h.codexHistoryReadTarget,'');
reset();h.prependOlderCodexMessages([item('pre')],false);
const late=timers.get(h.codexChatScrollTimer);
h.pauseCodexChatFollowing();
reset();h.codexFirstVisibleSlot=1;h.prependOlderCodexMessages([item('pre-2')],false);
const currentTimer=h.codexChatScrollTimer;
late(); // already posted to the UI queue before cancel; same thread reopened
assert.equal(scrolls.length,3,'a superseded restore cannot steal the new reading position');
assert.equal(h.codexChatScrollTimer,currentTimer);
assert.equal(h.codexHistoryRestoring,true);
run();
assert.equal(scrolls.at(-1),2);
reset();
const command=id=>({...item(id),turnId:'turn',role:'activity',activityStatus:'completed',
  activityKind:'command',resources:[],images:[],text:'run'});
h.selectedCodexMessages=[command('cmd2'),command('cmd3')];
h.codexTimelineRows=()=>vmctx.exports.buildCodexTimeline(h.selectedCodexMessages,'');
assert.equal(h.codexDisplayedRows[0].key,'stage-cmd2');
h.prependOlderCodexMessages([{...item('prior'),images:[],resources:[]},command('cmd1')],false);
assert.equal(h.codexDisplayedRows[1].key,'stage-cmd1');
run();
assert.equal(scrolls.at(-1),1,'a longer group must stay anchored to the previously visible command');
console.log('PASS: delayed IME cannot steal navigation or previews; paged history follows latest reader identity and task');
