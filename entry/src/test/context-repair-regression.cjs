// Replay only on the host. Optional --replay reads private fixture data from
// stdin and reports counts, never message bodies or identifiers.
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm'), assert=require('node:assert/strict');
const src=fs.readFileSync(path.join(__dirname,'chat-regression.cjs'),'utf8').split('const event = msg(')[0];
const replayMode=process.argv.includes('--replay');
if(replayMode)process.argv.splice(process.argv.indexOf('--replay'),1);
const {context,compile,Harness,timers}=new Function('require','__dirname',src+
  ';return {context,compile,Harness:context.Harness,timers}')(require,__dirname);
const api=context.exports;
const requests=[];
context.remoteInputClient={
  cancelCodexThreadRead(id){this.cancelled=id;},
  createRequestId:()=>String(requests.length+1),
  requestCodexThread:async(thread,cursor,limit,id)=>{requests.push({thread,cursor,limit,id});return true;}
};
const repairCode=fs.readFileSync(path.join(__dirname,'../main/ets/service/CodexContextRepair.ets'),'utf8');
vm.runInContext(compile(repairCode.replace(/^import .*$/gm,'')),context);
let ready=true;
const tick=()=>{
  const [id,fn]=timers.entries().next().value||[];
  assert(fn,'timer expected');timers.delete(id);fn();
};
const index=n=>'m'+n;
const text=n=>({id:index(n),text:'body'+n,role:'assistant',phase:'final_answer',turnId:index(n),timestamp:n});
const op=n=>({...text(n),role:'activity',activityKind:'command',activityStatus:'completed'});
function replay({opening,pages,expected}, synthetic=false){
  const initial=api.parseCodexThread(opening);
  const h=Object.assign(new Harness(),{selectedCodexMessages:initial.messages, codexChatPinnedToBottom:true,
    codexChatUserBrowsing:false, codexDetailVersion:0, codexHistoryCursor:'manual', codexUnreadMessages:2,
    scrollCodexChatToBottom(smooth,coalesce){assert(!smooth&&coalesce);}});
  const repair=new api.CodexContextRepair(()=>ready,(rows,before)=>h.restoreCodexContext(rows,before));
  repair.observe(initial);repair.observe(initial);
  let cursor=opening.contextCursor||initial.messages.at(-1).id;
  for(const raw of pages){
    tick();
    const req=requests.at(-1);
    assert(req && req.cursor===cursor && req.limit===15,'lost cursor');
    const page=api.parseCodexThread(raw);
    repair.accept(page,'context-stale');
    repair.accept({...page,id:'wrong'},req.id);
    if(synthetic){ready=false;repair.accept(page,req.id);tick();ready=true;}
    else repair.accept(page,req.id);
    tick();
    cursor=page.historyCursor;
  }
  assert.equal(h.codexHistoryCursor,'manual');
  assert.equal(h.codexUnreadMessages,2);
  repair.observe(initial);
  assert.equal(timers.size,0,'same snapshot should not restart background reads');
  const refreshed=api.parseCodexThread({...opening,messages:[...opening.messages,op(9999)]});
  repair.observe(refreshed);
  assert.equal(timers.size,0,'a new command after the known tail must not restart the scan');
  const got=h.selectedCodexMessages.map(x=>x.id);
  const mismatch=expected.filter((key,i)=>key!==got[i]).length;
  const timeline=api.buildCodexTimeline(h.selectedCodexMessages,'');
  const shown=timeline.flatMap(r=>r.items||[]);
  console.log({opening:opening.messages.length, pages:pages.length, actual:got.length,
    expected:expected.length, missing:expected.filter(x=>!got.includes(x)).length, mismatch,
    groups:timeline.filter(r=>r.kind==='process').length,
    failures:new Set(shown.filter(m=>m.activityStatus==='failed').map(m=>m.id)).size,
    bodies:h.selectedCodexMessages.filter(api.isCodexHistoryTextMessage).length});
  assert.equal(mismatch,0,'incorrect ordering');assert.equal(got.length,expected.length);
  repair.reset();
}
if(replayMode){
  replay(JSON.parse(fs.readFileSync(0,'utf8')));
}else{
  const opening={id:'t',updateMode:'latest',contextCursor:'rollout:m8',messages:[text(1),op(4),op(7),text(8)]};
  const page={id:'t',updateMode:'older',hasMoreBefore:true,historyCursor:'rollout:m5',messages:[op(5),op(6),op(7)]};
  replay({opening,pages:[page,{...page,historyCursor:'rollout:m0',messages:[text(0),text(1),op(2),op(3),op(4)]}],
    expected:Array.from({length:8},(_,i)=>index(i+1))},true);
  const repair=new api.CodexContextRepair(()=>true,()=>assert.fail('late page must be ignored'));
  repair.observe(api.parseCodexThread(opening));tick();
  const old=requests.at(-1);repair.reset();repair.accept(api.parseCodexThread(page),old.id);
  assert.equal(timers.size,0);
  repair.observe(api.parseCodexThread(opening));tick();
  const inflight=requests.at(-1);repair.setConnected(false);
  assert.equal(context.remoteInputClient.cancelled,inflight.id);
  repair.accept(api.parseCodexThread(page),inflight.id);
  assert.equal(timers.size,0,'offline: neither retry timers nor stale updates');
  repair.setConnected(true);tick();
  assert.equal(requests.at(-1).cursor,inflight.cursor);
  assert.notEqual(requests.at(-1).id,inflight.id);
  repair.reset();
  const start=requests.length;
  repair.observe(api.parseCodexThread(opening));
  for(let i=0;i<3;i++){tick();tick();}
  assert.equal(requests.length-start,3,'two retries only');assert.equal(timers.size,0);
  repair.observe(api.parseCodexThread(opening));
  assert.equal(timers.size,0,'a periodic refresh must not reset the retry limit');
  repair.setConnected(false);repair.setConnected(true);
  repair.observe(api.parseCodexThread(opening));tick();
  assert.equal(requests.length-start,4,'real reconnection resumes once, even on the same session');
  assert.equal(requests.at(-1).cursor,opening.contextCursor);
  repair.reset();
  repair.setConnected(false);repair.setConnected(true);
  assert.equal(timers.size,0,'no stale retry after closing the conversation');

  const latest=(messages,contextCursor,syncSession='same')=>api.parseCodexThread({
    id:'t',updateMode:'latest',syncSession,contextCursor,messages});
  const commits=[];
  const backfill=new api.CodexContextRepair(()=>true,(rows,before)=>{
    commits.push([before,...rows.map(m=>m.id)]);return true;
  });
  const respond=(messages, more={}, id=requests.at(-1).id)=>{
    backfill.accept(api.parseCodexThread({...page,syncSession:'same',messages,...more}),id);
  };
  const full=[text(1),...Array.from({length:64},(_,k)=>op(k+2))];
  backfill.observe(latest(full,''));
  assert.equal(timers.size,0,'an explicit empty marker overrides the legacy threshold');
  backfill.observe(latest(full,undefined));
  assert.equal(timers.size,1,'older Bridge still has a bounded fallback');
  backfill.reset();
  const firstGap=latest([text(1),op(10)],'rollout:m10');
  backfill.observe(firstGap);
  const obsolete=timers.values().next().value;
  backfill.reset();
  backfill.observe(firstGap);
  const beforeReset=requests.length;
  obsolete();
  assert.equal(requests.length,beforeReset,'an already-dispatched timeout cannot issue a second read after reopen');
  tick();
  assert.equal(requests.length,beforeReset+1);
  backfill.reset();
  for(const browsing of [false,true]){
    const old=latest([{...text(1),aliases:['old1']},op(2),{...text(3),id:'local-queued',role:'user'}],'');
    const reader=Object.assign(new Harness(),{selectedCodexMessages:old.messages,codexHistoryReady:true,
      codexChatPinnedToBottom:!browsing,codexChatUserBrowsing:browsing,codexOpeningRecentWindow:false});
    const fresh=latest(Array.from({length:15},(_,i)=>text(20+i)),'');
    fresh.historyCursor='native:m20';fresh.hasMoreBefore=true;
    const boundary=reader.codexContextBoundary(fresh);
    assert.deepEqual(Array.from(boundary),['m1','old1']);
    let follows=0;
    Object.assign(reader,{selectedCodexMessages:[...old.messages.slice(0,2),...fresh.messages,old.messages[2]],
      selectedCodexTaskId:'t',codexDetailVersion:0,codexUnreadMessages:4,codexHistoryCursor:'manual',
      visibleCodexReadingId:()=>'',scrollCodexChatToBottom(){follows++;}});
    const gap=new api.CodexContextRepair(()=>true,(rows,before)=>reader.restoreCodexContext(rows,before));
    gap.observe(fresh,boundary);tick();
    assert.equal(requests.at(-1).cursor,'native:m20');
    gap.accept(api.parseCodexThread({...page,syncSession:'same',historyCursor:'native:m5',
      messages:Array.from({length:15},(_,i)=>text(i+5))}),requests.at(-1).id);
    tick();tick();
    assert.equal(requests.at(-1).cursor,'native:m5');
    gap.accept(api.parseCodexThread({...page,syncSession:'same',messages:[text(0),{...text(1),id:'old1'},op(2),text(3),text(4)]}),requests.at(-1).id);
    tick();
    assert.equal(timers.size,0,'stop at the old alias without requesting earlier history');
    assert.deepEqual(Array.from(reader.selectedCodexMessages,r=>r.id),[...Array.from({length:34},(_,i)=>index(i+1)),'local-queued']);
    assert.equal(follows,browsing?0:2);
    assert.equal(reader.codexUnreadMessages,4);
    assert.equal(reader.codexHistoryCursor,'manual');
    reader.selectedCodexMessages=old.messages;
    reader.codexOpeningRecentWindow=true;
    assert.equal(reader.codexContextBoundary(fresh).length,browsing?2:0);
    reader.codexOpeningRecentWindow=false;
    fresh.messages[0].aliases=['old1'];
    assert.equal(reader.codexContextBoundary(fresh).length,0,'shared alias prevents a redundant repair');
    gap.reset();
  }
  backfill.observe(firstGap);tick();
  backfill.observe(latest([text(1),op(10),op(99)],'rollout:m99'));
  respond([text(1),op(2)]);tick();tick();
  assert.equal(requests.at(-1).cursor,'rollout:m99','an overlapping second gap must not be lost');
  respond([text(1),op(10),op(90)]);tick();
  assert.deepEqual(commits,[['rollout:m10','m1','m2'],['rollout:m99','m1','m10','m90']]);
  assert.equal(timers.size,0);
  backfill.reset();
  backfill.observe(latest([text(11),op(20)],'rollout:m20'));tick();
  respond(Array.from({length:10},(_,i)=>text(i+1)));tick();
  assert.equal(commits.length,2,'a missing stop must not leak prior bodies into the opening window');
  assert.equal(timers.size,0);
  backfill.reset();
  backfill.observe(latest([text(11),op(20)],'rollout:m20'));tick();
  respond([text(10),op(19)]);tick();
  assert.equal(commits.length,2,'equal body counts are not evidence of a matching boundary');
  assert.equal(timers.size,0);
  backfill.observe(latest([{...text(12),aliases:['m11']},op(21)],'rollout:m21'));tick();
  respond([text(0),text(11),op(18)]);tick();
  assert.deepEqual(commits.at(-1),['rollout:m21','m11','m18'],'boundaries include aliases on both sides');
  backfill.observe(firstGap);tick();
  const oldSession=requests.at(-1).id;
  backfill.observe(latest([text(1)],'','other'));
  respond([text(1)],{},oldSession);
  assert.equal(timers.size,0,'a dense snapshot on a new session invalidates outstanding reads');
  backfill.setConnected(false);backfill.reset();backfill.observe(firstGap);
  assert.equal(timers.size,0,'switching tasks cannot resume reads while disconnected');
  backfill.setConnected(true);tick();respond([text(1)],{syncSession:'other'});
  assert.equal(timers.size,0);
  assert.equal(commits.length,3);
  const gone=new api.CodexContextRepair(()=>true,()=>false);
  gone.observe(firstGap);tick();gone.accept(api.parseCodexThread(page),requests.at(-1).id);tick();
  assert.equal(timers.size,0,'stop when the right anchor disappeared');
  console.log('PASS: automatic backfill preserves boundaries, manual pagination, order, unread state and cancellation');
}
