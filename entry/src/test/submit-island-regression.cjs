// Run the shipping motion and canvas code with a deterministic UI clock.
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = name => fs.readFileSync(path.join(__dirname, '../main/ets',name+'.ets'),'utf8');
const compile = source => ts.transpileModule(source,{compilerOptions:{
  target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS
}}).outputText;
const M = {};
vm.runInNewContext(compile(read('model/CodexSubmitMotion')), {exports:M});
const paint = {};
vm.runInNewContext(compile(read('model/CodexSubmitPaint')), {exports:paint,require:()=>M});
const queue = {};
vm.runInNewContext(compile(read('model/CodexIslandQueue')), {exports:queue,require:()=>M});
const {CodexSubmitMotion: Motion, CodexSubmitFlow: Flow, submitFlight, submitSpring} = M;
let signal;
const flow = new Flow(s => { signal=s; });
const report = (stage,id='a',thread='thread',blocked=false)=>flow.receipt(thread,id,stage,blocked);
report('running');
assert.equal(signal,undefined,'snapshot cannot initiate a local animation');
flow.begin('thread','a');
const opening = new Motion(signal);
for (const ms of [0,650,2500,4800]) {
  opening.advance(ms);
  assert.equal(opening.phase,'submit','time never fabricates a receipt');
}
report('sent');
assert.equal(signal.phase,'accepted');
report('queued');
report('native_submitting');
assert.equal(signal.phase,'accepted','Bridge waiting is not Codex queue membership');
report('native_queued');
assert.equal(signal.phase,'queued');
report('sent');
assert.equal(signal.phase,'queued');
report('running','b');
report('running','a','another');
assert.equal(signal.phase,'queued');
report('running');
const fast=new Motion(signal);
fast.advance(0);
assert.equal(fast.phase,'submit');
fast.advance(1249);
assert.equal(fast.phase,'submit');
fast.advance(1250);
assert.equal(fast.phase,'queued','coalesced events keep the actual queue step');
fast.advance(2299);
assert.equal(fast.phase,'queued');
fast.advance(2300);
assert.equal(fast.phase,'running');
assert.equal(fast.exit(3340),0);
const active=signal;
report('native_queued');
report('running');
assert.equal(signal,active,'duplicate snapshots must not restart a phase');
flow.begin('thread','b');
const newOwner=signal;
report('failed');
flow.reset(active.ticket);
assert.equal(signal,newOwner,'late exit and old errors cannot dismiss another send');
report('running','b');
const skip=new Motion(signal);
skip.advance(1250);
assert.equal(skip.phase,'running','no synthetic queue on a direct start');
for(const status of ['failed','waiting_user','waiting_unlock','unconfirmed','delivered','canceled']){
  flow.begin('thread','a');
  report(status);
  assert.equal(signal.ticket,0,'must allow original feedback for '+status);
}
flow.begin('thread','a');
report('native_queued','a','thread',true);
assert.equal(signal.ticket,0);
flow.begin('','creation');
assert.equal(signal.phase,'creating');
report('created','creation','');
assert.equal(signal.phase,'created');
assert.equal(submitSpring(0),0);
assert(submitSpring(.5)>1);
const peak=Math.max(...Array.from({length:101},(_,i)=>submitSpring(i/100)));
assert(Math.abs(peak-1.0341)<.0002,'use the reference .22,1.32,.36,1 timing; avoid over-stretching the deck');
assert(Math.abs(submitSpring(.25)-.9047)<.0002);
assert.equal(M.submitSoft(0),0);
assert.equal(M.submitSoft(1),1);
assert.equal(submitSpring(1),1);
const anchor={x:107,y:-103};
assert.equal(submitFlight(anchor,0).x,0);
assert(submitFlight(anchor,411).x>anchor.x*.5+18);
assert(Math.abs(submitFlight(anchor,612).x-anchor.x)<.001);
assert(Math.abs(submitFlight(anchor,612).y-anchor.y)<.001);

function canvas(){
  const stack=[];
  return {
    globalAlpha:1, clearRect(){this.labels=[];this.marks=[];this.arcs=[];this.alpha={};},
    save(){stack.push(this.globalAlpha)},restore(){this.globalAlpha=stack.pop()},
    beginPath(){},closePath(){},clip(){},rect(){},moveTo(){},lineTo(){},quadraticCurveTo(){},rotate(){},scale(){},translate(){},
    arc(x,y,r){this.arcs.push([x,y,r])},
    fill(){this.marks.push(this.globalAlpha)},stroke(){this.marks.push(this.globalAlpha)},
    fillText(label){this.alpha[label]=this.globalAlpha;if(this.globalAlpha>0)this.labels.push(label)},
    check(){assert.equal(stack.length,0);assert.equal(this.globalAlpha,1);
      for(const a of this.marks) assert(a>=0&&a<=1)}
  };
}
const ctx=canvas();
const frame=(ms,flying=true)=>{
  paint.paintSubmitIsland(ctx,fast,ms,flying);
  ctx.check();
  return ctx;
};
const leave=3340;
assert.equal(frame(308).marks.length,0,'island follows the bubble, never precedes it');
assert.deepEqual(frame(leave).labels,['正在执行']);
assert.equal(frame(leave).arcs[0][2],19);
assert.deepEqual(frame(leave+190).labels,[]);
assert.equal(frame(leave+370).arcs[0][2],7);
assert.equal(frame(leave+720).marks.length,0,'the traveling layer must not carry the landing wave');
assert.doesNotMatch(read('model/CodexSubmitPaint'), /globalAlpha\s*\*=|=\s*c\.globalAlpha/,
  'buffered canvas alpha must always be passed explicitly');
assert.equal(frame(leave+875).marks.length,0,'no residual dot or shadow');
assert.equal(frame(leave+350,false).marks.length,0,'offscreen fallback is an in-place dissolve');
for(let ms=0;ms<4300;ms+=8) frame(ms);

const page=read('pages/Index');
const view=read('component/CodexSubmitIsland');
const methods=(source,names)=>names.map(name=>{
  const i=Math.max(source.indexOf('  private '+name+'('),source.indexOf('  private async '+name+'('));
  assert(i>=0,name);
  return source.slice(i,source.indexOf('\n  }',i)+4);
}).join('\n');
const scope={...M,...paint,...queue};
vm.runInNewContext(compile('class View {\n'+methods(view,['sync','startClock','stop','destination','tick','showTray'])+
  '\n} this.View=View;\nclass Page {\n'+methods(page,['showSubmitIsland','holdSubmitReceipt','hideSubmitBadge',
    'submitReplacesPanel','confirmCodexQueueReceipt','setCodexComposerFeedback','clearAcknowledgedCodexComposer',
    'submitPresentation','handleIslandAction','isCodexQueueItemCancelable','finishCodexQueueContinueRequest',
    'retainIslandExit','isIslandExitRow','probeIsland'])+
  '\n} this.Page=Page;'),scope);
const driver=()=>({play(){},finish(){this.onFinish()}});
let markY=810,calibrations=0;
const ui={createAnimator:driver,px2vp:n=>n/2,getComponentUtils:()=>({
  getRectangleById(id){
    if (id==='starly-submit-origin') return {windowOffset:{x:300,y:900},size:{width:400,height:156}};
    if (id==='starly-submit-viewport') return {windowOffset:{x:0,y:100},size:{width:1000,height:956}};
    assert.equal(id,'starly-receipt-a');
    calibrations++;
    return {windowOffset:{x:700,y:markY},size:{width:28,height:28}};
  }
})};
let land=[],dismiss=[];
const viewHarness=()=>Object.assign(new scope.View(),{
  ticket:0,ready:true,ctx:canvas(),signal:active,getUIContext:()=>ui,
  onLand:id=>land.push(id),onDismiss:id=>dismiss.push(id)
});
const v=viewHarness();
v.sync();
const expired=v.driver.onFrame;
for(const t of [0,1250,2300,leave+1]) expired(t);
markY=750; // real time content moved the user bubble before launch
expired(leave+460);
assert(v.halo>0 && v.halo<1);
assert.equal(v.target.y,-107);
assert.notEqual(v.dy,v.target.y,'the wave is anchored before the bead arrives');
for(let t=leave+465;t<leave+900;t+=10) expired(t);
assert.equal(calibrations,2);
assert.equal(v.dx,107);
assert.equal(v.dy,-107);
assert.deepEqual(land,[active.ticket]);
assert.deepEqual(dismiss,[active.ticket]);
expired(3900);
assert.equal(dismiss.length,1);
markY=-40;
const hidden=viewHarness();
hidden.sync();
for(const t of [0,1250,2300,leave+5,leave+250,leave+355]) hidden.driver.onFrame(t);
assert.equal(hidden.dx,0);
assert.equal(hidden.dy,0);
assert.equal(hidden.driver,undefined);
const switched=viewHarness();
switched.sync();
const oldFrame=switched.driver.onFrame;
switched.signal=newOwner;
switched.sync();
oldFrame(9999);
assert.equal(switched.ticket,newOwner.ticket);
assert.equal(dismiss.length,2);
switched.stop();

flow.begin('','create');
const creating=signal;
flow.reset();
flow.created(creating,'create','opened');
assert.equal(signal.thread,'opened');
assert.equal(signal.phase,'created');
flow.begin('thread','newer');
flow.reset();
flow.created(creating,'create','opened');
assert.equal(signal.ticket,0,'a late creation cannot be replayed');

// Exercise actual page selectors, not just the phase model. The text is
// intentionally identical; ownership follows the original request ID.
const p=Object.assign(new scope.Page(),{
  selectedCodexTaskId:'thread',codexNewTaskMode:false,isCodexConversationOpen:true,
  readingForeground:true,mainSection:'codex',taskEngine:'codex',codexReplayRows:[],
  isConnected:true,pendingQueueControls:[],pendingCodexSends:new Map(),codexQueueItems:[],
  receiptChannelOnline:()=>true, isSelectedCodexWaitingForAnswer:()=>false,canControlQueueItem:()=>true,
  codexStudioQueueItems(){return this.codexQueueItems;},
  isCodexQueueItemSteerable:i=>!!i.steerTurnId,isCodexQueueItemContinuable:i=>!!i.canContinue,
  clearPendingCodexAcknowledgement(id){this.pendingCodexSends.delete(id)},
  codexDrafts:{acknowledge(){}},codexCommand:'new draft'
});
scope.remoteInputClient={};
p.submitFlow=new Flow(s=>{p.submitNotice=s;});
p.submitFlow.begin('thread','a');
p.pendingCodexSends.set('a',{requestId:'a',threadId:'thread',text:'same'});
p.clearAcknowledgedCodexComposer('a');
assert.equal(p.submitNotice.phase,'accepted');
const slowAck=new Motion(p.submitNotice);
slowAck.advance(2100);
assert.equal(slowAck.phase,'submit','do not insert a fourth step between submit and queue');
assert.equal(p.codexComposerFeedback,'','the legacy confirmation strip must not return after exit');
const a={queueId:'a',threadId:'thread',text:'same',state:'native_queued'};
p.codexQueueItems=[a];
p.confirmCodexQueueReceipt(a);
assert(p.submitReplacesPanel());
assert(p.holdSubmitReceipt(),'a thread-level thinking label cannot appear behind the queue step');
for(const extra of [{steerTurnId:'active'},{canContinue:true},{error:'check'},
    {error:'原生队列暂时断开，正在等待恢复',verifying:true}]) {
  p.codexQueueItems=[{...a,...extra}];
  assert(!p.submitReplacesPanel());
}
const originalTicket=p.submitNotice.ticket;
for(const item of [{...a,error:'已入队，正在确认任务状态'},
    {...a,error:'已入队，Codex 已接受启动，正在同步执行记录'},
    {...a,verifying:true,error:'已入队，Codex 已接受启动，正在同步执行记录'}]){
  p.codexQueueItems=[item];
  p.confirmCodexQueueReceipt(item);
  assert.equal(p.submitNotice.ticket,originalTicket);
  assert.equal(p.submitNotice.phase,'queued','checking must not fabricate a start');
  assert(p.submitReplacesPanel());
  assert(p.hideSubmitBadge({id:'local-a'},item));
}
p.codexQueueItems=[a,{...a,queueId:'other'}];
assert(!p.submitReplacesPanel());
const started={...a,state:'running'};
p.confirmCodexQueueReceipt(started);
assert(p.holdSubmitReceipt());
assert(p.hideSubmitBadge({id:'canonical'},started));
assert(!p.hideSubmitBadge({id:'another'}, {...started,queueId:'other'}));
p.submitLanded=p.submitNotice.ticket;
assert(!p.hideSubmitBadge({id:'canonical'},started));
assert(!p.holdSubmitReceipt());
p.submitLandedRequest = 'a';
p.submitFlow.reset();
p.confirmCodexQueueReceipt({...a,state:'completed'});
assert.equal(p.codexComposerFeedback,'','an already landed receipt does not need a second panel');
p.codexComposerReceiptId='a';
p.submitFlow.begin('thread','a');
p.confirmCodexQueueReceipt({...a,state:'failed',error:'not available'});
assert.equal(p.codexComposerFeedbackError,true);
assert.equal(p.showSubmitIsland(),false);
const native={...a, deliveryMode:'native_queue',position:1,steerTurnId:'turn'};
const make=(rows,extra={})=>queue.projectIsland('thread',new M.CodexSubmitSignal(),rows,
  Object.assign(new queue.IslandQueueContext(),{turn:'turn'},extra));
const awake={...native,steerTurnId:'',canContinue:true};
const activateTransition=new Motion({...make([awake]),sawQueue:true});
activateTransition.advance(1250);
activateTransition.advance(2300);
paint.paintSubmitIsland(ctx,activateTransition,2377,false);
assert(!ctx.labels.includes('激活执行'),'button starts after the 78 ms stagger');
paint.paintSubmitIsland(ctx,activateTransition,2420,false);
ctx.check();
assert(Math.abs(ctx.alpha['激活执行']-M.submitSpring(42/295))<.001,'action opacity is independent of label');
assert(Math.abs(ctx.alpha['待激活']-M.submitSoft(104/292))<.001);
paint.paintSubmitIsland(ctx,activateTransition,2526,false);
assert(!ctx.labels.includes('已加入队列'),'no previous label after its exit');
assert.doesNotMatch(read('component/CodexHistoryShelf'),/driver\.onFrame/,'scroll must not drive per-frame JS transforms');
const busy={...awake,error:'已入队，电脑正在使用此任务；请等待或在电脑查看'};
const verify={...awake,error:'已恢复会话，正在核对原指令是否开始；不会重发'};
const unsure={...awake,canContinue:false,error:'已入队，启动结果待核对；不会重发或再次启动'};
p.codexComposerFeedbackError=false;
p.codexComposerFeedback='';
p.submitFlow.begin('thread','a');
p.codexComposerReceiptId='a';
p.codexComposerFeedbackThreadId='thread';
p.codexQueueItems=[unsure];
p.confirmCodexQueueReceipt(unsure);
assert(p.submitNotice.ticket>0,'the lookup phase must preserve the original animation owner');
assert.equal(p.submitPresentation().phase,'lookup');
p.submitFlow.reset();
const more=[native,{...native,queueId:'b',position:2},{...native,queueId:'c',position:3}];
for(const [rows,phase,button,width] of [[[native],'steer','引导插队',196],[[awake],'activate','激活执行',192],
    [[busy],'occupied','重新检查',204],[[verify],'lookup','查回执',196],[more,'multi:3','引导插队',253]]){
  const notice=make(rows), anim=new Motion(notice);
  assert.equal(notice.phase,phase);
  assert.equal(M.islandWidth(phase),width);
  for(const t of [200,620,915,18000,90000]){
    anim.advance(t);
    assert(anim.exit(t)<0,'actionable islands do not time out');
    paint.paintSubmitIsland(ctx,anim,t,false,0,0,true);
    ctx.check();
  }
  assert(ctx.labels.includes(button),phase);
  assert(ctx.labels.includes(M.submitLabel(phase)));
}
assert.equal(make([native],{turn:'later'}).ticket,0);
for(const row of [{...native,hasImage:true},{...awake,position:2},{...native,canRestoreToQueue:true},
  {...native,deliveryMode:'desktop'},{...native,threadId:'other'}]) assert.equal(make([row]).ticket,0);
assert.equal(make([native],{checkId:'a'}).phase,'checking');
assert.equal(make([native],{cancelId:'a'}).phase,'canceling');
assert.equal(make([awake],{controlId:'a',controlKind:'continue'}).phase,'waking');
assert.equal(make([native],{controlId:'a',controlKind:'steer'}).phase,'steering');
assert.equal(make([],{pendingReview:'id'}).phase,'lookup');
assert.equal(make([],{pendingReview:'id'}).entries[0].cancelable,false);
const quick=new Motion(make([native]));
quick.press(1300);
quick.receive(make([native],{controlId:'a',controlKind:'steer'}));
quick.receive(new M.CodexSubmitSignal(34,'thread','a','steered'));
quick.advance(1479);
assert.equal(quick.phase,'steer','a fast reply preserves press feedback');
quick.advance(1480);
assert.equal(quick.phase,'steering');
quick.advance(2669);
assert.equal(quick.phase,'steering','the spinner cannot disappear in one frame');
quick.advance(2670);
assert.equal(quick.phase,'steered');
assert.equal(quick.exit(3710),0);
const deck=viewHarness();
deck.signal=make(more);
deck.sync();
deck.driver.onFrame(950);
assert.equal(deck.driver,undefined,'static queue stops drawing');
assert(deck.ctx.labels.includes('引导插队'));
deck.signal=make([awake,...more.slice(1)]);
deck.sync();
deck.driver.onFrame(35);
assert(deck.ctx.labels.includes('查看队列'),'same count but different head action needs a fresh frame');
deck.stop();
assert.equal(make([busy],{checkId:'foreign'}).phase,'occupied');
assert.equal(make([native,{...a,queueId:'b',deliveryMode:'native_queue',error:'unknown'}],
  {controlId:'a'}).ticket,0,'unknown notices must stay accessible');
p.codexQueueItems=more;
p.codexComposerFeedbackError=false;
p.selectedCodexActiveTurnId='turn';
const calls=[];
p.continueCodexQueueItemById=(...args)=>calls.push(args);
p.cancelCodexQueueItemById=id=>calls.push(['cancel',id]);
const second=p.submitPresentation().entries[1];
p.handleIslandAction(second,'steer');
p.handleIslandAction(second,'cancel');
assert.deepEqual(calls,[['b','steer','turn'],['cancel','b']],'select by id, never by duplicate text');
p.codexQueueContinueItemId='b';
p.handleIslandAction(second,'steer');
p.codexQueueContinueItemId='';
p.selectedCodexActiveTurnId='changed';
p.handleIslandAction(second,'steer');
assert.equal(calls.length,2,'reject stale and double taps');
p.codexQueueItems=[awake];
p.codexComposerReceiptId='a';
p.codexQueueContinueRequestId='action';
p.codexQueueContinueItemId='a';
p.codexQueueContinueThreadId='thread';
p.clearCodexQueueContinueRequest=()=>{p.codexQueueContinueItemId='';};
scope.remoteInputClient.requestCodexQueueSnapshot=async()=>true;
p.submitFlow.control('thread','a','waking');
const activationTicket=p.submitNotice.ticket;
p.finishCodexQueueContinueRequest('action',verify.error,false);
assert.equal(p.submitPresentation().phase,'lookup','control ACK is not an execution receipt');
p.codexQueueItems=[started];
p.confirmCodexQueueReceipt(started);
assert.equal(p.submitPresentation().phase,'running');
assert.equal(p.submitNotice.ticket,activationTicket);
p.submitFlow.control('thread','a','steering');
const steered={...started,error:'已引导当前轮，等待同步执行记录'};
p.confirmCodexQueueReceipt(steered);
assert.equal(p.submitNotice.phase,'steered');
assert(p.hideSubmitBadge({},steered));
const ghost={kind:'message',key:'old-key',items:[{id:'local-b'}]}, exitTimers=[];
scope.Curve={EaseOut:1,EaseInOut:2};
scope.setTimeout=(fn,delay)=>exitTimers.push({fn,delay});
let refreshes=0;
Object.assign(p,{codexDisplayedRows:[ghost],islandCancelTarget:'b',islandExitRow:'',
  codexCommandRowHeight:()=>72,canAnimateCodexCommandArchive:()=>true,
  getUIContext:()=>({keyframeAnimateTo(_,steps){
    assert.deepEqual(Array.from(steps,s=>s.duration),[280,250]);
    for(const s of steps)s.event();
  }}),syncCodexListRows(){refreshes++}});
for(const state of ['native_queued','failed','running','canceled','canceled']){
  p.codexQueueItems=[{...more[1],state}];
  const out=[];
  p.retainIslandExit(p.codexDisplayedRows,out);
  assert.equal(out.length,state==='canceled'?1:0);
}
assert.equal(exitTimers.length,1,'a repeated cancellation event cannot restart the animation');
assert(p.isIslandExitRow(ghost));
assert.equal(p.islandExitHeight,0.5);
assert.equal(p.islandExitOpacity,0);
exitTimers[0].fn();
exitTimers[0].fn();
assert.equal(refreshes,1);
assert(!p.isIslandExitRow(ghost));
async function verifyReads(){
  const reads=[],resolved=[];
  scope.remoteInputClient.requestCodexQueueReceipt=(...args)=>{
    reads.push(args);
    return new Promise(resolve=>resolved.push(resolve));
  };
  p.submitFlow.reset();
  Object.assign(p,{codexQueueItems:[busy],islandReadGeneration:0,islandCheck:'',codexComposerReceiptId:'a',
    codexComposerFeedback:'电脑正在使用此会话；不会抢占',codexComposerFeedbackError:true,codexReceiptForReview:()=>undefined});
  const check=p.submitPresentation().entries[0];
  const first=p.probeIsland(check);
  p.handleIslandAction(check,'occupied');
  assert.equal(p.submitPresentation().phase,'checking');
  assert.deepEqual(reads,[['thread','a']]);
  p.codexQueueItems=[awake];
  resolved.shift()(true);
  await first;
  exitTimers.at(-1).fn();
  assert.equal(p.submitPresentation().phase,'activate','occupancy check never starts execution by itself');
  const later=p.probeIsland(check);
  p.selectedCodexTaskId='elsewhere';
  p.islandReadGeneration++;
  const count=exitTimers.length;
  resolved.shift()(true);
  await later;
  assert.equal(exitTimers.length,count,'a late reply cannot schedule an effect on the next thread');
  assert.equal(calls.length,2,'read-only recovery did not reissue a queue control');
}
verifyReads().then(()=>console.log('PASS: receipt ownership, actions, read-only recovery, cancellation and flight geometry'))
  .catch(e=>{console.error(e);process.exitCode=1});
