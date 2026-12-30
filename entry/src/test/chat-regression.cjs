// Host-side execution of the actual ArkTS chat helpers (no device required).
// node entry/src/test/chat-regression.cjs [path/to/typescript.js]
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'main/ets/pages/Index.ets'), 'utf8');
const names = ['cloneCodexMessage', 'codexMessageIndexById', 'equivalentCodexMessageIndex', 'matchPendingCodexMessage',
  'acceptOlderCodexHistory', 'prependOlderCodexMessages','planOlderCodexMessages',
  'insertCodexHistoryWindow', 'continueOlderCodexHistory', 'reconcileCodexTimelineSnapshot',
  'codexContextBoundary', 'restoreCodexContext', 'showChatImage', 'closeCodexChatViewer', 'releaseCodexChatViewer',
  'beginCodexFilePreview', 'preserveCodexHistoryReadingPosition', 'closeCodexFilePanel',
  'presentCodexChatViewer', 'canAnimateCodexCommandArchive',
  'resetCodexComputerView','restoreCodexDataCache','showCachedCodexThread','serializeCodexCacheWindow','currentCodexUiState','finishCodexCreate','switchCodexDraft','clearCodexImage',
  'equivalentCodexMessage', 'resolveCodexMessageIdentity', 'deduplicateCodexMessages', 'pauseCodexChatFollowing',
  'handleCodexHistoryTouch', 'resetCodexHistoryPull',
  'finishCodexChatUserScroll', 'scheduleCodexScrollFrame', 'scheduleInitialCodexChatScroll',
  'updateCodexChatEdge', 'reconcileRestoredCodexUnread', 'latestPersistedCodexMessageId',
  'markSelectedCodexRead', 'setSelectedCodexUnread',
  'clearCodexHistoryRequest', 'isCodexHistoryAtStart', 'closeRemoteCodexConversation',
  'clearCodexDetailTimers', 'clearCodexDetailWatchdog',
  'scrollCodexChatToBottom', 'performCodexChatBottomScroll', 'codexChatLastSlot',
  'jumpToLatestCodexMessage', 'startCodexChatLanding', 'isCodexChatAtLatest', 'cancelCodexChatJump',
  'finishCodexChatJumpIfLanded', 'syncCodexListRows', 'codexTimelineRows', 'sameCodexMessage',
  'mergeLatestCodexMessages', 'mergeCodexTextContinuation',
  'prepareCodexMessageArrival', 'canAnimateCodexMessageArrival', 'isCodexMessageArriving',
  'rekeyCodexMessageArrival', 'codexMessageArrivalKey', 'onCodexMessageArrivalVisibility',
  'resetCodexMessageArrival', 'appendPendingCodexMessage',
  'isCodexTurnProcessExpanded', 'toggleCodexTurnProcess', 'activateCodexTurnProcess',
  'canExpandCodexInlineActivity', 'isCodexActivityOpen', 'activateCodexInlineActivity', 'animateCodexFold',
  'updatePendingCodexMessage', 'clearPendingCodexAcknowledgement',
  'scheduleCodexAcknowledgementCheck', 'receiptChannelOnline', 'setCodexComposerFeedback', 'markCodexSendRetryable'];
const methods = names.map(name => {
  const start = Math.max(source.indexOf(`  private ${name}(`), source.indexOf(`  private async ${name}(`));
  assert(start >= 0, name);
  const end = source.indexOf('\n  }', start + 1) + 4;
  return source.slice(start, end);
}).join('\n');
let nextTimer = 0;
const timers = new Map();
const context = { exports: {}, Observed: value => value, Edge: { Bottom: 1 }, ScrollAlign: { END: 1 }, Curve: { EaseOut: 1 },
  TouchType: { Down: 'down', Move: 'move', Up: 'up', Cancel: 'cancel' },
  codexFoldTiming: () => ({ duration: 225 }),
  codexMessageArrivalTiming: () => ({ duration: 300 }),
  CODEX_MESSAGE_ARRIVAL_PAINT_MS: 34, CODEX_MESSAGE_ARRIVAL_MAX_WAIT_MS: 1050,
  codexTimelineGroupMembership: () => new Map(),
  speechService: { stop: async()=>{} },
  remoteInputClient: {
    cancelled:[],cancelCodexThreadRead(id){this.cancelled.push(id);},
    watchCodexThread: async()=>true, setDesktopStreaming(){},
    threadRequests: 0, queueRequests: 0, snapshotRequests: 0,
    requestCodexThread() { this.threadRequests++; },
    probes: 0,
    requestCodexQueueReceipt(thread,key) {
      assert.equal(thread,'thread-1');
      assert.equal(key,'request-1');
      this.probes++;
      return {then(done){done(false);}};
    },
    requestCodexQueueSnapshot() { this.queueRequests++; },
    requestCodexSnapshot() { this.snapshotRequests++; }
  },
  setTimeout: fn => { timers.set(++nextTimer, fn); return nextTimer; },
  clearTimeout: id => timers.delete(id) };
const compile = text => ts.transpileModule(text, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root,'main/ets/model/CodexComposerDrafts.ets'),'utf8')),context);
Object.assign(context,context.exports);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'main/ets/model/CodexModels.ets'), 'utf8')), context);
context.CodexMessage = context.exports.CodexMessage;
context.codexMessageImageCount = context.exports.codexMessageImageCount;
context.Builder = ()=>{};
context.isCodexHistoryTextMessage = context.exports.isCodexHistoryTextMessage;
context.codexThumbnails = {unwatch(){},remember(){}};
context.CodexImagePresentation = class {};
context.isCodexTranscriptMessage = context.exports.isCodexTranscriptMessage;
context.codexVisibleTranscript = context.exports.codexVisibleTranscript;
assert.equal(context.exports.isCodexTerminalStatus('interrupted'), true);
assert.equal(context.exports.resolveCodexDisplayStatus('interrupted', true), 'interrupted');
vm.runInContext(compile(fs.readFileSync(path.join(root, 'main/ets/model/CodexTimeline.ets'), 'utf8')), context);
context.codexTimelineItemIndex = context.exports.codexTimelineItemIndex;
context.CodexHistoryWindow = context.exports.CodexHistoryWindow;
context.CodexMessageIndex = context.exports.CodexMessageIndex;
context.isQueuedCodexPrompt = context.exports.isQueuedCodexPrompt;
context.reconcileCodexSnapshotOrder = context.exports.reconcileCodexSnapshotOrder;
context.removeShadowedCodexCommands = context.exports.removeShadowedCodexCommands;
context.resolveCodexTimelineProcess = context.exports.resolveCodexTimelineProcess;
context.isCodexArchivableCommand = context.exports.isCodexArchivableCommand;
context.isSettledCodexTurn = context.exports.isSettledCodexTurn;
context.updateCodexTimelineLiveText = context.exports.updateCodexTimelineLiveText;
context.codexTimelineLiveReplyVisible = context.exports.codexTimelineLiveReplyVisible;
context.codexBetweenSteps = context.exports.codexBetweenSteps;
context.CodexTimelineRow = context.exports.CodexTimelineRow;
context.CodexArchiveWindow = context.exports.CodexArchiveWindow;
context.buildCodexTimeline = context.exports.buildCodexTimeline;
context.applyCodexDesktopPreview = context.exports.applyCodexDesktopPreview;
context.decorateCodexReadingRows = context.exports.decorateCodexReadingRows;
vm.runInContext(compile(`class Harness {${methods}}`) + ';this.Harness=Harness;', context);
const entranceState = () => ({
  codexContextRepair: { reset(){} },
  codexMessageArrivalThreadId: '', codexMessageArrivalTimer: -1, codexMessageArrivalExpiry: -1,
  codexMessageArrivalEpoch: 0, codexMessageArrivalVisible: new Set(), codexArrivingMessageIds: []
});
if (process.env.STARLY_TEST_NATIVE === '1') require('./native-host.cjs')(context, context.Harness);
const h = Object.assign(new context.Harness(), entranceState());
const msg = (id, turnId, timestamp) => Object.assign(new context.CodexMessage(),
  { id, turnId, timestamp, text: 'same reply', role: 'assistant' });
const event = msg('0123456789abcdef01234567', 'timestamp-fallback', 100);
{
  const mine = Object.assign(msg('local-r1','',100), {role:'user',text:'继续',deliveryState:'sending'});
  const other = Object.assign(msg('another-phone','different-turn',110), {role:'user',text:'继续'});
  const phone = Object.assign(new context.Harness(),entranceState(),{
    selectedCodexTaskId:'t',selectedCodexMessages:[mine],codexCommand:'继续',codexDetailVersion:0,
    pendingCodexSends:new Map([['r1',{threadId:'t',startedAt:100000}]]),
    clearAcknowledgedCodexComposer(){assert.fail('shared history is not a receipt');}
  });
  phone.mergeLatestCodexMessages([other]);
  assert(phone.pendingCodexSends.has('r1'));
  assert.equal(phone.codexCommand,'继续');
  assert.deepEqual(Array.from(phone.selectedCodexMessages,x=>x.id).sort(),['another-phone','local-r1']);
}
for (const full of [false,true]) {
  const local=Object.assign(msg('local-r2','local-r2',100),{role:'user',deliveryState:'native_queued'});
  const actual=Object.assign(msg('official','new-turn',104),{role:'user'});
  const phone=Object.assign(new context.Harness(),entranceState(),{
    selectedCodexTaskId:'t',selectedCodexMessages:[local],pendingCodexSends:new Map(),codexDetailVersion:0,
    codexQueueItems:[{threadId:'t',queueId:'r2',text:local.text,enqueuedAt:100,state:'native_queued'}],
    selectedCodexActiveTurnId:'new-turn',codexChatPinnedToBottom:true,mainSection:'codex',
    codexHistoryReady:true,isCodexConversationOpen:true,codexDesktopStreamText:'',
    scrollCodexChatToBottom(){}, prepareCodexMessageArrival(){assert.fail('a handoff is not a new arrival');}
  });
  phone.mergeLatestCodexMessages([actual], full);
  assert.deepEqual(Array.from(phone.codexTimelineRows(),r=>r.items[0]?.id),['official']);
}
{
  const phone=Object.assign(new context.Harness(),entranceState(),{
    codexChatPinnedToBottom:false,codexChatUserBrowsing:true,selectedCodexMessages:[],codexUnreadMessages:0,
    codexDetailVersion:0,selectedCodexActiveTurnId:'a',selectedCodexTaskId:'t',pendingCodexSends:new Map(),
    setSelectedCodexUnread(n){this.codexUnreadMessages=n;},scrollCodexChatToBottom(){assert.fail('reader moved');}
  });
  const caption='::browser-complete{title="核对页面：完成 ✅"}';
  const incoming=(text,extra={})=>context.exports.parseCodexThread({id:'t',activeTurnId:'a',status:'active',
    updateMode:'delta',messages:[{...msg('a','a',102),aliases:['z'],phase:'commentary',turnState:'active',text,...extra}]}).messages;
  for(let cut=1;cut<caption.length;cut++){
    const partial=caption.slice(0,cut);
    for (const pad of ['', ' \n  ']) {
      const batch=incoming(pad+partial);
      phone.mergeLatestCodexMessages(batch);
      assert.equal(phone.codexUnreadMessages,0,'a partial browser caption is not a reply: '+partial);
      assert.equal(phone.selectedCodexMessages.length,0,'no blank row for a partial tool caption');
    }
  }
  phone.mergeLatestCodexMessages(incoming(caption,{id:'z',aliases:['a']}));
  phone.mergeLatestCodexMessages(incoming(caption.slice(0,-2)));
  assert.equal(phone.codexUnreadMessages,0);
  assert.equal(phone.selectedCodexMessages.length,1);
  assert.equal(phone.selectedCodexMessages[0].role,'activity');
  assert.equal(phone.selectedCodexMessages[0].text,'核对页面：完成 ✅');
  const example=caption.slice(0,-4);
  for(const extra of [{role:'user'},{phase:'final_answer'},{turnState:'completed'},{images:['image']},
    {resources:[{kind:'web',url:'https://example.test/'}]},{turnState:'',turnId:'older'}]) {
    assert.equal(incoming(example,extra)[0]?.text,example,JSON.stringify(extra));
  }
  assert.equal(incoming(example,{turnState:''}).length,0);
  assert.equal(incoming('::browser-complete 是一种标记')[0].role,'assistant');
  assert.equal(incoming('示例：'+example)[0].text,'示例：'+example);
  assert.equal(incoming('    '+caption)[0].role,'assistant','indented code is a literal');
  assert.equal(incoming('\t'+example)[0].text,'\t'+example);
}
const canonical = msg('msg-a', 'turn-a', 101);
canonical.aliases = [event.id];
assert.equal(h.deduplicateCodexMessages([event, canonical]).length, 1);
assert.equal(h.deduplicateCodexMessages([canonical, event])[0].id, 'msg-a');
assert.equal(h.deduplicateCodexMessages([canonical, msg('msg-b', 'turn-a', 101)]).length, 2);
assert.equal(h.deduplicateCodexMessages([canonical, msg('msg-c', 'turn-b', 101)]).length, 2);
const comment = msg('comment', 'run', 108);
{
  const echo = msg('b'.repeat(24),'turn-one',818);
  const official = msg('msg-real','turn-one',818);
  for (const pair of [[official, echo], [echo, official]]) {
    const projected = h.deduplicateCodexMessages(pair);
    assert.equal(projected.length,1);
    assert.equal(projected[0].id,official.id,'a late temporary echo cannot demote the canonical item');
    assert(projected[0].aliases.includes(echo.id),'keep the old id for reconnect and history anchors');
  }
  assert.equal(official.aliases.length,0,'merging should not edit a cached history row');
  const reader=Object.assign(new context.Harness(), entranceState(), {
    selectedCodexMessages:[official],codexChatPinnedToBottom:false,codexDetailVersion:0,
    pendingCodexSends:new Map(),setSelectedCodexUnread(){assert.fail('an echo is not a new message');}
  });
  reader.mergeLatestCodexMessages([echo]);
  reader.mergeLatestCodexMessages([{...official,text:'最终完整回复'}]);
  reader.mergeLatestCodexMessages([echo]);
  assert.equal(reader.selectedCodexMessages.length,1);
  assert.equal(reader.selectedCodexMessages[0].text,'最终完整回复');
  const stage=Object.assign(msg('commentary','turn-one',818),{phase:'commentary'});
  const final=Object.assign(msg('c'.repeat(24),'turn-one',818),{phase:'final_answer'});
  assert.equal(h.deduplicateCodexMessages([stage,final]).length,2,'a final answer may repeat a progress note');
}
const command = Object.assign(msg('command', 'run', 100), { role: 'activity' });
const answer = msg('final', 'run', 108);
assert.deepEqual(Array.from(h.deduplicateCodexMessages([comment, command, answer]), item => item.id),
  ['comment', 'command', 'final'], 'do not sort a turn by display timestamps');
Object.assign(h, { selectedCodexMessages: [command, comment, answer], pendingCodexSends: new Map(),
  codexChatPinnedToBottom: false, sameCodexMessage: () => true, codexDetailVersion: 0 });
h.mergeLatestCodexMessages([comment, command, answer], true);
assert.deepEqual(Array.from(h.selectedCodexMessages, item => item.id), ['comment', 'command', 'final']);
const lateUser = Object.assign(msg('prompt', 'run', 110), { role: 'user' });
h.matchPendingCodexMessage = () => -1;
h.mergeLatestCodexMessages([lateUser]);
assert.equal(h.selectedCodexMessages[0].id, 'prompt', 'a late user prompt goes before its own turn');

const visible = (message, kind = 'message') => ({ kind, items: [message] });
const incoming = (id, text = id) => Object.assign(msg(id, 'live', 114), { text });
{
  const alias = 'd'.repeat(24);
  const first = {...incoming('native-a','开始'),aliases:[alias],turnState:'active'};
  const reader = Object.assign(new context.Harness(), entranceState(), {
    selectedCodexMessages:[first], selectedCodexActiveTurnId:'live', codexChatPinnedToBottom:false,
    pendingCodexSends:new Map(), codexDetailVersion:0, codexChatUserBrowsing:true,
    setSelectedCodexUnread(){assert.fail('a continuation of an aliased reply is not a new arrival');}
  });
  const patch = {...incoming(alias,'开始继续'),turnState:'active'};
  reader.mergeLatestCodexMessages([patch]);
  assert.equal(reader.selectedCodexMessages[0].text,'开始继续','an append via the known alias must not freeze the reply');
  assert.equal(reader.selectedCodexMessages[0].id,first.id);
  assert.equal(patch.id,alias);
  assert.equal(first.text,'开始');
  const projected = {...incoming('native-b','开始继续写'),aliases:[alias],turnState:'active'};
  reader.mergeLatestCodexMessages([projected],true);
  assert.equal(reader.selectedCodexMessages.length,1,'both snapshots link the reply to the same original event');
  const latest = reader.selectedCodexMessages[0];
  assert.equal(latest.text,projected.text);
  assert([first.id,alias,projected.id].every(id=>latest.id===id || latest.aliases.includes(id)));
  reader.mergeLatestCodexMessages([patch]);
  assert.equal(reader.selectedCodexMessages[0].text,projected.text,'a shorter alias cannot roll back the stream');
  const final = {...patch,text:'开始继续写完',phase:'final_answer',turnState:'completed',images:['image'],imageCount:1};
  reader.mergeLatestCodexMessages([final]);
  assert.equal(reader.selectedCodexMessages[0].turnState,'completed');
  assert.equal(reader.selectedCodexMessages[0].text,final.text);
  assert.equal(reader.selectedCodexMessages[0].images[0],'image');
  reader.mergeLatestCodexMessages([patch]);
  assert.equal(reader.selectedCodexMessages[0].images[0],'image');
  assert.equal(reader.deduplicateCodexMessages([first,projected]).length,1);
  for (const change of [{turnId:'other'},{text:'不同回复'},{role:'user'},{aliases:['another-event']}]) {
    assert.equal(reader.deduplicateCodexMessages([first,{...projected,...change}]).length,2,
      'a weak alias does not conflate different replies');
  }
  assert.equal(reader.deduplicateCodexMessages([{...first,phase:'commentary'},
    {...projected,phase:'final_answer'}]).length,2,'progress and final reply stay separate');
  // There can be more than one owner for a legacy alias. A longer draft
  // can belong to the second one, even across a page and second boundary.
  const unrelated = {...first,id:'other-reply',text:'另一条内容',aliases:['old-shared']};
  const partial = {...first,id:'short',text:'后续',aliases:['old-shared'],timestamp:105,turnState:'active'};
  const complete = {...partial,id:'long',text:'后续补全',timestamp:106,turnState:'completed',images:['picture']};
  for (const [initial,repeat] of [[partial,complete],[complete,partial]]) {
    const rows = [unrelated,initial,repeat];
    const merged = reader.deduplicateCodexMessages(rows);
    assert.deepEqual(Array.from(merged,v=>v.text),[unrelated.text,complete.text]);
    assert.equal(merged[1].images[0],'picture');
    reader.selectedCodexMessages = [unrelated,initial];
    const overlap = reader.planOlderCodexMessages([repeat]);
    assert.equal(overlap.additions.length,0,'an overlap with the second alias owner is not new');
    assert.equal(overlap.positions.get(repeat.id),1);
    reader.selectedCodexMessages = [];
    assert.equal(reader.planOlderCodexMessages(rows).additions.length,2);
  }
  for(const reverse of [false,true]) for(const aliasFirst of [false,true]) {
    const left={...first,id:'first',text:'开始',aliases:['shared']};
    const right={...first,id:'second',text:'旧草稿',aliases:[]};
    const revised={...first,id:'third',text:'开始写新版本',
      aliases:aliasFirst?['shared','second']:['second','shared']};
    const prior=reverse?[right,left]:[left,right];
    const expected=reverse?[revised.text,left.text]:[left.text,revised.text];
    const opened=reader.deduplicateCodexMessages([...prior,revised]);
    assert.deepEqual(Array.from(opened,x=>x.text),expected);
    assert.deepEqual(Array.from(reader.deduplicateCodexMessages(opened),x=>x.text),expected,
      'a new alias must not steal a different live row on the next pass');
    reader.selectedCodexMessages=prior;
    assert.equal(reader.planOlderCodexMessages([revised]).positions.get('third'),prior.indexOf(right));
    for(const frame of [revised,revised,{...revised,aliases:['shared']}]){
      reader.mergeLatestCodexMessages([frame]);
      assert.deepEqual(Array.from(reader.selectedCodexMessages,x=>x.text),expected);
    }
    assert(left.aliases.includes('shared') && revised.aliases.includes('shared'),'never edit wire aliases');
  }
}
{
  const reading = rows => Object.assign(new context.Harness(), entranceState(), {
    selectedCodexMessages:rows, selectedCodexActiveTurnId:'live', codexChatPinnedToBottom:false,
    pendingCodexSends:new Map(), codexDetailVersion:0, codexChatUserBrowsing:true,
    setSelectedCodexUnread(){assert.fail('replacing an existing reply is not a new message');}
  });
  const link = Object.assign(new context.exports.CodexResource(), {
    kind:'web',url:'https://example.test/result',inlineRanges:[{kind:'link',start:0,length:2,imageIndex:-1}]
  });
  const draft = {...incoming('stable','正在读取'),aliases:['wire'],turnState:'active'};
  const final = {...incoming('wire','结果已生成'),phase:'final_answer',turnState:'completed',
    images:['original'],imageCount:1,resources:[link]};
  for (const snapshot of [false,true]) {
    for (const content of [final,{...final,text:'',resources:[]},{...final,images:[],imageCount:0}]) {
      const reader = reading([{...draft,images:['preview'],imageCount:1}]);
      reader.mergeLatestCodexMessages([content],snapshot);
      const row = reader.selectedCodexMessages[0];
      assert.equal(row.turnState,'completed','an explicit alias must deliver the terminal correction');
      assert.equal(row.id,draft.id);
      assert.equal(row.text,content.text);
      assert.deepEqual([...row.images],content.images);
      assert.equal(row.resources[0]?.url,content.resources[0]?.url);
      assert.equal(row.resources[0]?.inlineRanges[0]?.length,content.resources[0]?.inlineRanges[0]?.length);
      assert.equal(row.phase,'final_answer');
      reader.mergeLatestCodexMessages([{...draft,id:'wire',aliases:[]}]);
      reader.mergeLatestCodexMessages([draft]);
      assert.equal(reader.selectedCodexMessages[0],row,'a late active frame must not undo completion');
      assert.equal(reader.selectedCodexMessages.length,1);
    }
  }
  assert.equal(final.id,'wire');
  assert.equal(draft.text,'正在读取');
  const bare = {...draft,text:final.text,phase:'final_answer',turnState:'completed'};
  for (const [first,second] of [[bare,final],[final,bare],
    [{...final,turnState:'active'},bare],[{...bare,turnState:'active'},final]]) {
    const reader = reading([first]);
    reader.mergeLatestCodexMessages([second], true);
    const item = reader.selectedCodexMessages[0];
    assert.equal(item.id,bare.id);
    assert.equal(item.turnState,'completed');
    assert.equal(item.images[0],'original','a text-only twin cannot erase a matching attachment');
    assert.equal(item.resources[0].url,link.url);
  }
  const mixed = reading([{...draft,text:'结果',images:['preview'],imageCount:1,resources:[link]}]);
  mixed.mergeLatestCodexMessages([{...incoming('wire','结果接着说'),turnState:'active'}]);
  assert.equal(mixed.selectedCodexMessages[0].text,'结果接着说','do not freeze while text follows an image');
  assert.equal(mixed.selectedCodexMessages[0].images[0],'preview');
  mixed.mergeLatestCodexMessages([{...incoming('wire','最终替换了开头'),turnState:'completed'}]);
  assert.equal(mixed.selectedCodexMessages[0].resources.length,0,'do not transplant offsets after a rewrite');
  assert.equal(mixed.selectedCodexMessages[0].images.length,0);
  for (const idMode of ['same','wire','renamed','shared']) for (const state of ['active','completed']) {
    const start={...draft,text:'图文',images:['first'],imageCount:1,resources:[link],
      aliases:idMode==='wire'?['second']:idMode==='shared'?['event']:[]};
    const next={...incoming(idMode==='same'?start.id:'second','图文继续'),
      aliases:idMode==='renamed'?[start.id]:idMode==='shared'?['event']:[],turnState:state};
    for(const text of [start.text,next.text]){
      const changed={...next,text,imageCount:2};
      const changing=reading([start]);
      changing.mergeLatestCodexMessages([changed]);
      const checkCount=row=>{
        assert.equal(row.imageCount,2,'a new picture count cannot revert to the old thumbnail set: '+idMode);
        assert.equal(row.images.length,0);
        assert.equal(row.resources.length,0);
      };
      checkCount(changing.selectedCodexMessages[0]);
      if(state==='completed')checkCount(reading([start]).planOlderCodexMessages([changed]).linked.get(0));
      const caption=state==='active'?text+'补充说明':text;
      if(state==='active'){
        const continued={...next,text:caption,turnState:'completed',imageCount:0};
        const overlap=changing.planOlderCodexMessages([continued]);
        checkCount(overlap.linked.get(0));
        changing.mergeLatestCodexMessages([continued]);
        changing.mergeLatestCodexMessages([continued],true);
        checkCount(changing.selectedCodexMessages[0]);
      }
      changing.mergeLatestCodexMessages([{...changed,text:caption,turnState:'completed',images:['new1','new2']}]);
      assert.deepEqual([...changing.selectedCodexMessages[0].images],['new1','new2']);
      assert.equal(changing.selectedCodexMessages[0].text,caption);
    }
    const reader=reading([start]);
    reader.mergeLatestCodexMessages([next]);
    const joined=reader.selectedCodexMessages[0];
    assert.equal(joined.text,next.text);
    assert.equal(joined.turnState,state);
    assert.equal(joined.images[0],'first',idMode+' text-only extension must keep the prior image');
    assert.equal(joined.resources[0].inlineRanges[0].length,2);
    assert.equal(next.images.length,0,'a join cannot modify a wire frame');
    const version=reader.codexDetailVersion;
    reader.mergeLatestCodexMessages([next]);
    reader.mergeLatestCodexMessages([next],true);
    assert.equal(reader.selectedCodexMessages[0].images[0],'first',idMode+' repeated text frame must not remove media');
    assert.equal(reader.codexDetailVersion,version,'duplicate final frames must not trigger an extra render');
    reader.selectedCodexMessages=context.exports.parseCodexThread(JSON.parse(JSON.stringify({
      id:'t',messages:reader.selectedCodexMessages}))).messages;
    reader.mergeLatestCodexMessages([next]);
    assert.equal(reader.selectedCodexMessages[0].images[0],'first','cache roundtrip keeps continued attachments');
    reader.mergeLatestCodexMessages([{...next,images:['replacement'],imageCount:1}]);
    assert.equal(reader.selectedCodexMessages[0].images[0],'replacement');
    assert.equal(reader.selectedCodexMessages[0].resources.length,0,'updated media replaces the entire range set');
    reader.mergeLatestCodexMessages([{...next,text:'从头改写'}]);
    assert.equal(reader.selectedCodexMessages[0].images.length,0,'rewritten text cannot inherit previous pictures');
    assert.equal(reader.selectedCodexMessages.length,1);
  }
  for (const mode of ['same','shared','direct']) for (const state of ['active','']) {
    const done={...final,aliases:mode==='shared'?['event']:[]};
    const old={...incoming(mode==='same'?done.id:'later','结果'),turnState:state,
      aliases:mode==='shared'?['event']:mode==='direct'?[done.id]:[],images:['stale-picture']};
    const reader=reading([done]);
    reader.mergeLatestCodexMessages([old]);
    const saved=reader.selectedCodexMessages[0];
    assert.equal(saved.text,done.text,'a delayed prefix cannot truncate completed text: '+mode);
    assert.equal(saved.images[0],'original');
    assert.equal(saved.turnState,'completed');
  }
  const clearMedia=reading([final]);
  clearMedia.mergeLatestCodexMessages([{...final,images:[],imageCount:0,resources:[]}],true);
  assert.equal(clearMedia.selectedCodexMessages[0].images.length,0,'an explicit settled replacement can remove an image');
  assert.equal(clearMedia.selectedCodexMessages[0].resources.length,0);
  const command = {...incoming('activity-item-7','进行中 · 运行命令'),aliases:['activity-command-8'],
    role:'activity',activityKind:'command',activityStatus:'running',activityDetailVersion:1,turnState:'active'};
  for (const kind of ['command','file','image','tool','web','browser']) {
    const live = {...command,aliases:[],activityKind:kind};
    const completed = {...live,activityStatus:'completed',text:'结束',activityDetail:'结果',images:['thumb'],imageCount:1};
    const reader=reading([completed]);
    reader.mergeLatestCodexMessages([live]);
    assert.equal(reader.selectedCodexMessages[0],completed,kind+' must not return to running');
    reader.mergeLatestCodexMessages([{...live,id:'new-'+kind,turnId:'next'}]);
    assert.equal(reader.selectedCodexMessages.at(-1).activityStatus,'running');
    const recovery=reading([...Array.from({length:65},(_,i)=>msg('prev-'+i,'old-'+i,5)),live]);
    const older=recovery.planOlderCodexMessages([completed]);
    assert.equal(older.repairedBody,true,kind+' missing result must be repaired on page overlap');
    const result=older.linked.get(65);
    assert.equal(result.activityStatus,'completed');
    assert.equal(result.activityDetail,'结果');
    assert.equal(result.images[0],'thumb');
    assert.equal(live.activityStatus,'running');
    assert.equal(reader.planOlderCodexMessages([live]).linked.size,0);
  }
  for (const status of ['completed','failed','incomplete']) {
    const end = {...command,id:command.aliases[0],aliases:[],activityStatus:status,activityDetailVersion:0,
      activityDetail:status==='failed'?'退出码：1':'',text:'结果：'+status};
    for (const reverse of [false,true]) {
      const reader = reading([reverse ? end : command]);
      reader.mergeLatestCodexMessages([reverse ? command : end]);
      reader.mergeLatestCodexMessages([command]);
      assert.equal(reader.selectedCodexMessages.length,1);
      const item = reader.selectedCodexMessages[0];
      assert.equal(item.activityStatus,status,'a structured command must not stay running');
      assert.equal(item.activityDetail,end.activityDetail);
      assert.equal(item.activityDetailVersion,1,'detail requests use the stable command ID');
      assert.equal(item.id,command.id);
      const note = incoming('note');
      const batch = reader.deduplicateCodexMessages(reverse ? [end,note,command] : [command,note,end]);
      assert.deepEqual(Array.from(batch,item=>item.id),reverse ? [note.id,command.id] : [command.id,note.id]);
      assert.equal(batch[reverse ? 1 : 0].activityStatus,status,'same-page wrapper result must survive cleanup');
      assert.equal(command.activityStatus,'running','a cached command is immutable');
    }
  }
}
{
  const reader = Object.assign(new context.Harness(), {
    selectedCodexActiveTurnId: 'live', codexDetailVersion: 0, codexChatUserBrowsing: true,
    codexChatPinnedToBottom: false, codexUnreadMessages: 0,
    sameCodexMessage: (a,b) => JSON.stringify(a) === JSON.stringify(b),
    scrollCodexChatToBottom() { assert.fail('stream moved a history reader'); }
  });
  const queued = Object.assign(incoming('local-next'), {role:'user'});
  const history = Array.from({length:512},(_,i)=>msg('history-'+i,'previous',i+1));
  reader.selectedCodexMessages = [...history, incoming('active','开头'), queued];
  for (let i=1;i<=64;i++) {
    assert.equal(reader.mergeLatestCodexMessages([incoming('active','开头'+'🙂'.repeat(i))]),true);
  }
  assert.equal(reader.selectedCodexMessages.at(-2).text,'开头'+'🙂'.repeat(64));
  assert.equal(reader.selectedCodexMessages.at(-1),queued);
  assert.equal(reader.codexUnreadMessages,0);
  assert.equal(reader.codexDetailVersion,64);
  const last = reader.selectedCodexMessages.at(-2);
  for (const update of [{phase:'final_answer'},{turnId:'another'},{resources:[{}]},{images:['x']},
    {aliases:['old']},{text:'修订内容'},{turnState:'completed'}]) {
    assert.equal(reader.mergeCodexTextContinuation({...last,text:last.text+'!',...update}),false);
  }
}
{
  // Simulate @Watch as well as the merge. Skipping dedup alone still used to
  // rebuild hundreds of rows, dates and groups on every token burst.
  const reader = Object.assign(new context.Harness(), {
    selectedCodexActiveTurnId:'live', codexDisplayedRows:[], codexDetailVersion:0,
    codexTimelineDataSource:{update(){}}, codexDesktopStreamText:'',
    codexChatPinnedToBottom:false, codexChatUserBrowsing:true, pendingCodexSends:new Map()
  });
  const queued=Object.assign(incoming('local-2'),{role:'user'});
  let rows=[...Array.from({length:512},(_,i)=>msg('old-'+i,'past-'+i,i+1)),incoming('now','开头'),queued];
  let rebuilds=0;
  const build=reader.codexTimelineRows.bind(reader);
  reader.codexTimelineRows=()=>{rebuilds++;return build();};
  Object.defineProperty(reader,'selectedCodexMessages',{get(){return rows;},
    set(value){rows=value;reader.syncCodexListRows('selectedCodexMessages');}});
  reader.syncCodexListRows();
  const active=reader.codexDisplayedRows.at(-3), live=active.liveText;
  for (let i=1;i<=64;i++) reader.mergeLatestCodexMessages([incoming('now','开头'+'🙂'.repeat(i))]);
  assert.equal(live.text,rows.at(-2).text);
  assert.equal(active.items[0].text,live.text);
  assert.equal(rows.at(-1),queued);
  assert.equal(rebuilds,1,'text-only updates must not reproject history');
  assert.deepEqual(JSON.parse(JSON.stringify(reader.codexDisplayedRows.slice(0,-1))),
    JSON.parse(JSON.stringify(build())),'in-place projection must match a full render');
  reader.mergeLatestCodexMessages([incoming('now','修正')]);
  assert.equal(rebuilds,2,'corrections still take the structural path');
  assert.equal(live.text,'修正');
  const alias = 'a'.repeat(24);
  reader.mergeLatestCodexMessages([{...incoming('now','修正'),aliases:[alias]}]);
  const withAlias = rebuilds;
  const withAliasRevision = reader.codexDisplayedRows.at(-3).renderRevision;
  for (let i=1;i<=64;i++) {
    const part = incoming(i%4===0 ? alias : 'now','修正'+'🖼'.repeat(i));
    if (i%2) part.aliases=[alias];
    reader.mergeLatestCodexMessages([part]);
    assert.equal(rows.at(-2).id,'now');
    assert.deepEqual(Array.from(rows.at(-2).aliases),[alias]);
  }
  assert.equal(rebuilds,withAlias,'stable message aliases do not force full history rebuilds');
  assert.equal(reader.codexDisplayedRows.at(-3).liveText.text,'修正'+'🖼'.repeat(64));
  assert.equal(reader.codexDisplayedRows.at(-3).renderRevision,withAliasRevision);
  const rebuilt = build();
  rebuilt.at(-2).renderRevision = withAliasRevision;
  assert.deepEqual(JSON.parse(JSON.stringify(reader.codexDisplayedRows.slice(0,-1))),
    JSON.parse(JSON.stringify(rebuilt)),'alias-aware updates must match a full render');
  reader.mergeLatestCodexMessages([incoming('now','修正')]);
  reader.codexDesktopStreamText='修正更长预览';
  reader.syncCodexListRows();
  reader.mergeLatestCodexMessages([incoming('now','修正更长')]);
  assert.equal(reader.codexDisplayedRows.at(-3).liveText.text,'修正更长预览');
  reader.mergeLatestCodexMessages([Object.assign(incoming('now','已完成'),{images:['img'],turnState:'completed'})]);
  assert.equal(reader.codexDisplayedRows.at(-3).liveText,undefined);
  assert.deepEqual(Array.from(reader.codexDisplayedRows.at(-3).items[0].images),['img']);
}
let motionRuns = 0;
let bottomFollows = 0;
const arrival = Object.assign(new context.Harness(), entranceState(), {
  selectedCodexMessages: [answer], selectedCodexTaskId: 'thread', codexHistoryReady: true,
  codexChatPinnedToBottom: true, codexChatUserBrowsing: false, mainSection: 'codex',
  isCodexConversationOpen: true, codexMessageArrivalThreadId: '', codexMessageArrivalTimer: -1,
  codexArrivingMessageIds: [], codexDesktopStreamText: '', codexDetailVersion: 0, codexUnreadMessages: 0,
  sameCodexMessage: (left, right) => left.text === right.text,
  scrollCodexChatToBottom() { bottomFollows++; },
  setSelectedCodexUnread(count) { this.codexUnreadMessages = count; },
  getUIContext: () => ({ animateTo(options, change) {
    assert.equal(options.duration, 300); motionRuns++; change();
  } })
});
function settleArrival() {
  const id = arrival.codexMessageArrivalTimer;
  const action = timers.get(id);
  assert(action, 'arrival should have one settle callback');
  timers.delete(id);
  action();
}
const firstLive = incoming('live-1');
const secondLive = incoming('live-2');
arrival.mergeLatestCodexMessages([firstLive]);
assert.equal(arrival.codexMessageArrivalTimer, -1, 'an offscreen row does not spend its entrance');
arrival.onCodexMessageArrivalVisibility(visible(firstLive), true);
const firstTimer = arrival.codexMessageArrivalTimer;
arrival.mergeLatestCodexMessages([secondLive]);
arrival.onCodexMessageArrivalVisibility(visible(secondLive), true);
assert.equal(arrival.codexMessageArrivalTimer, firstTimer, 'adjacent pushes share one layout pass');
assert.equal(arrival.isCodexMessageArriving(visible(firstLive)), true);
assert.equal(arrival.isCodexMessageArriving(visible(secondLive)), true);
assert.equal(arrival.isCodexMessageArriving(visible(answer)), false);
assert.equal(arrival.isCodexMessageArriving(visible(secondLive, 'process')), false);
settleArrival();
assert.equal(arrival.isCodexMessageArriving(visible(firstLive)), false);
arrival.onCodexMessageArrivalVisibility(visible(firstLive), true);
assert.equal(arrival.codexMessageArrivalTimer, -1, 'scrolling past a settled bubble cannot replay its entrance');
arrival.mergeLatestCodexMessages([incoming('live-1', 'longer streamed text')]);
assert.equal(arrival.codexMessageArrivalTimer, -1, 'same ID never re-enters');
arrival.codexDesktopStreamText = 'preview body';
arrival.mergeLatestCodexMessages([incoming('cdp-1', 'preview body')]);
assert.equal(arrival.codexMessageArrivalTimer, -1, 'already displayed desktop preview never re-enters');
arrival.codexDesktopStreamText = '';
arrival.mergeLatestCodexMessages(['r1', 'r2', 'r3', 'r4'].map(id => incoming(id)), true);
assert.equal(arrival.codexMessageArrivalTimer, -1, 'large catch-up batches skip animation');
assert.equal(arrival.codexArrivingMessageIds.length, 0);
arrival.appendPendingCodexMessage('首条发送', '', 'my-request');
const optimistic = arrival.selectedCodexMessages.at(-1);
assert.equal(optimistic.id, 'local-my-request');
assert(arrival.isCodexMessageArriving(visible(optimistic)), 'arm the sending bubble before adding it to the list');
arrival.updatePendingCodexMessage('my-request', 'sent');
assert.equal(arrival.codexArrivingMessageIds.length, 1, 'delivery badges do not enqueue another entrance');
arrival.onCodexMessageArrivalVisibility(visible(optimistic), true);
arrival.rekeyCodexMessageArrival(optimistic.id, 'persisted-request');
const canonicalSend = { ...optimistic, id: 'persisted-request' };
settleArrival();
assert(arrival.isCodexMessageArriving(visible(canonicalSend)), 'forward the entrance when a receipt replaces its ID before paint');
arrival.onCodexMessageArrivalVisibility(visible(canonicalSend), true);
settleArrival();
assert.equal(arrival.isCodexMessageArriving(visible(canonicalSend)), false);
const preview = { kind: 'preview', key: 'desktop-live-preview', items: [] };
arrival.prepareCodexMessageArrival([preview.key]);
arrival.onCodexMessageArrivalVisibility(preview, true);
settleArrival();
arrival.onCodexMessageArrivalVisibility(preview, true);
assert.equal(arrival.codexMessageArrivalTimer, -1, 'the same live preview does not replay during streaming');
const bundledReply = incoming('first-reply-with-commands');
arrival.mergeLatestCodexMessages([...Array.from({length: 4}, (_, i) => (
  { ...incoming('simultaneous-tool-' + i), role: 'activity' }
)), bundledReply]);
assert(arrival.isCodexMessageArriving(visible(bundledReply)), 'execution records do not crowd out a first reply');
arrival.onCodexMessageArrivalVisibility(visible(bundledReply), true);
settleArrival();
const unpainted = visible(incoming('not-visible'));
arrival.prepareCodexMessageArrival(['not-visible']);
const expire = timers.get(arrival.codexMessageArrivalExpiry);
assert(expire);
expire();
assert.equal(arrival.isCodexMessageArriving(unpainted), false, 'offscreen effects expire without replaying on history scroll');
assert.equal(motionRuns, 4);
const priorFollows = bottomFollows;
arrival.codexChatPinnedToBottom = false;
arrival.codexChatUserBrowsing = true;
arrival.mergeLatestCodexMessages([incoming('while-reading')]);
assert.equal(bottomFollows, priorFollows, 'reading old messages must not trigger scrolling');
assert.equal(arrival.codexUnreadMessages, 1);
assert.equal(arrival.codexMessageArrivalTimer, -1);
{
  const reader=Object.assign(new context.Harness(),entranceState(),{
    codexChatPinnedToBottom:false,codexChatUserBrowsing:true,selectedCodexTaskId:'t',codexDetailVersion:0,
    codexUnreadMessages:0,codexUnreadCounts:{t:0},scheduleCodexUiStateSave(){},
    selectedCodexMessages:Array.from({length:1024},(_,i)=>incoming('saved'+i,'existing'+i))
  });
  let scans=0;
  const original = reader.selectedCodexMessages;
  let processed = 0;
  const normalize=reader.deduplicateCodexMessages.bind(reader);
  reader.deduplicateCodexMessages=items=>{processed+=items.length;return normalize(items);};
  reader.mergeLatestCodexMessages([],false);
  reader.mergeLatestCodexMessages([],true);
  assert.equal(processed,0,'status-only updates do not normalize the transcript');
  assert.equal(reader.selectedCodexMessages,original);
  let comparisons=0;
  const equivalent=reader.equivalentCodexMessage.bind(reader);
  reader.equivalentCodexMessage=(a,b)=>{comparisons++;return equivalent(a,b);};
  const earlier=Array.from({length:15},(_,i)=>incoming('older'+i,'old'+i));
  assert.equal(reader.planOlderCodexMessages(earlier).additions.length,15);
  assert(comparisons<16,'a shared timestamp alone cannot match canonical IDs');
  assert.equal(reader.planOlderCodexMessages([{...original[5],id:'a'.repeat(24)}]).additions.length,0);
  reader.selectedCodexMessages=[{...earlier[0],id:'b'.repeat(24)},...original];
  assert.equal(reader.planOlderCodexMessages(earlier).additions.length,14);
  reader.selectedCodexMessages=original;
  for(const key of ['codexMessageIndexById','equivalentCodexMessageIndex']){
    const lookup=reader[key].bind(reader);
    reader[key]=(...args)=>{scans++;return lookup(...args);};
  }
  const block=Array.from({length:100},(_,i)=>incoming('added'+i,'more'+i));
  const anchor=reader.selectedCodexMessages.at(-1);
  reader.mergeLatestCodexMessages([...block,anchor],true);
  assert.equal(reader.selectedCodexMessages.length,1124);
  assert.equal(reader.selectedCodexMessages.at(-1).id,anchor.id);
  assert.equal(reader.codexUnreadMessages,0);
  assert(scans<12,'new IDs should not scan 1024 rows repeatedly: '+scans);
  const newer={...block[1],text:'more1 extended'};
  const rekeyed={...block[2],id:'updated',aliases:[block[2].id]};
  reader.mergeLatestCodexMessages([block[0],newer,rekeyed,block[3],anchor],true);
  assert.equal(reader.selectedCodexMessages.length,1124,'moving indices do not erase alias matches');
  assert.equal(reader.selectedCodexMessages[1024].text,newer.text);
  assert.equal(reader.selectedCodexMessages[1025].id,'updated');
}
const cachedReader = Object.assign(new context.Harness(), {
  selectedCodexMessages:[incoming('cache-tail')],selectedCodexTaskId:'reader',codexHistoryReady:true,
  codexChatPinnedToBottom:false,codexChatUserBrowsing:true,codexDetailVersion:0,
  codexLastSeenMessageIds:{reader:'cache-tail'},codexUnreadCounts:{reader:2},codexUnreadMessages:2,
  sameCodexMessage:(a,b)=>a.text===b.text,scheduleCodexUiStateSave(){}
});
const freshWindow=Array.from({length:15},(_,i)=>incoming('snapshot-'+i));
cachedReader.mergeLatestCodexMessages(freshWindow,true,true);
assert.equal(cachedReader.codexUnreadMessages,2,'an opening window arriving during browsing is not a batch of live messages');
assert.equal(cachedReader.selectedCodexMessages[0].id,'cache-tail');
assert.equal(cachedReader.selectedCodexMessages.at(-1).id,'snapshot-14');
cachedReader.mergeLatestCodexMessages([incoming('new-reply')]);
assert.equal(cachedReader.codexUnreadMessages,3,'a real live reply still increments the previous count');
{
  // A live row can arrive before the slower page that fills the gap to its left.
  const anchor={...incoming('bound'),text:'重叠行'};
  for(const full of [true,false]) for(const mode of ['id','newAlias','existingAlias','shared','fallback']){
    const before={...incoming('before'),text:'之前'};
    const live={...incoming('live'),text:'最新'};
    const saved={...anchor,aliases:mode==='existingAlias'?['new']:mode==='shared'?['event']:[]};
    const late={...anchor,id:mode==='id'?'bound':mode==='fallback'?'1'.repeat(24):'new',
      aliases:mode==='newAlias'?['bound']:mode==='shared'?['event']:[]};
    const reader=Object.assign(new context.Harness(),entranceState(),{
      selectedCodexMessages:[before,saved,live],selectedCodexTaskId:'reader',codexHistoryReady:true,
      codexChatPinnedToBottom:false,codexChatUserBrowsing:true,codexDetailVersion:0,
      codexUnreadCounts:{reader:1},codexUnreadMessages:1,scheduleCodexUiStateSave(){},
      scrollCodexChatToBottom(){assert.fail('a late page cannot move the reader');}
    });
    const page=Array.from({length:10},(_,i)=>({...incoming('missing'+i),text:'补回'+i}));
    reader.mergeLatestCodexMessages([...page,late],full);
    assert.deepEqual(Array.from(reader.selectedCodexMessages,r=>r.text),
      [before,...page,anchor,live].map(r=>r.text),mode+' must anchor an entire block before later live content');
    assert.equal(reader.codexUnreadMessages,1,'backfilled text is not new: '+mode);
    reader.mergeLatestCodexMessages([...page,late],full);
    assert.equal(reader.selectedCodexMessages.length,13,'idempotent second delivery');
    assert.equal(reader.codexUnreadMessages,1);
    reader.mergeLatestCodexMessages([incoming('actual-arrival')]);
    assert.equal(reader.codexUnreadMessages,2);
  }
}
{
  const oldId='f'.repeat(24);
  const renamed={...incoming('native-7'),aliases:[oldId]};
  const restored=Object.assign(new context.Harness(),{
    selectedCodexTaskId:'reader',codexLastSeenMessageIds:{reader:oldId},codexUnreadCounts:{reader:5},
    codexUnreadMessages:5,scheduleCodexUiStateSave(){}
  });
  restored.reconcileRestoredCodexUnread([renamed,{...incoming('action'),role:'activity'},incoming('new')]);
  assert.equal(restored.codexUnreadMessages,1,'the old read anchor can be an alias of a canonical message');
  assert.equal(restored.codexLastSeenMessageIds.reader,renamed.id);
  restored.reconcileRestoredCodexUnread([incoming('native-7')]);
  assert.equal(restored.codexUnreadMessages,0,'a later snapshot can omit the alias');
}
{
  const queued = {...incoming('local-pending'),role:'user'};
  const prior = incoming('known-reply');
  const reader = Object.assign(new context.Harness(),{
    selectedCodexTaskId:'reader',selectedCodexMessages:[prior,queued],codexDetailVersion:0,
    codexChatPinnedToBottom:false,codexChatUserBrowsing:true,codexUnreadMessages:0,
    codexLastSeenMessageIds:{reader:prior.id},codexUnreadCounts:{reader:0},
    sameCodexMessage:(a,b)=>a.text===b.text,scheduleCodexUiStateSave(){}
  });
  const arriving = [prior,{...incoming('action'),role:'activity'},incoming('reply')];
  reader.mergeLatestCodexMessages(arriving);
  assert.equal(reader.codexUnreadMessages,1,'a pending local send does not hide a newly received reply');
  assert.equal(reader.selectedCodexMessages.at(-1).id,queued.id);
  reader.mergeLatestCodexMessages(arriving);
  assert.equal(reader.codexUnreadMessages,1,'replay does not double count a reply');
  reader.codexUnreadMessages = reader.codexUnreadCounts.reader = 7;
  reader.mergeLatestCodexMessages(arriving,true,true);
  assert.equal(reader.codexUnreadMessages,1,'an unchanged opening snapshot still reconciles cached unread');
  queued.deliveryState = 'native_queued';
  reader.mergeLatestCodexMessages([incoming('live-final')]);
  assert.equal(reader.selectedCodexMessages.at(-2).id,'live-final','a single delta continues the active turn above the queue');
  assert.equal(reader.codexUnreadMessages,2);
  reader.mergeLatestCodexMessages([msg('another-turn','next-turn',116)]);
  assert.equal(reader.selectedCodexMessages.at(-1).id,'another-turn','do not reorder an unrelated turn');
  const pending = {...queued,id:'local-second',text:'next',deliveryState:'queued'};
  reader.selectedCodexMessages = [prior,queued,pending];
  const reconnect = [{...msg('persisted','new-turn',117),role:'user',text:'from desktop'},
    {...msg('tool-1','new-turn',118),role:'activity'},msg('final-1','new-turn',119)];
  reader.mergeLatestCodexMessages(reconnect,true);
  assert.deepEqual(Array.from(reader.selectedCodexMessages,m=>m.id),
    [prior.id,'persisted','tool-1','final-1',queued.id,pending.id],
    'a full disjoint reconnect window belongs before the still-queued local prompts');
  reader.mergeLatestCodexMessages(reconnect,true);
  assert.equal(reader.selectedCodexMessages.length,6);
}
arrival.codexChatPinnedToBottom = true;
arrival.codexChatUserBrowsing = false;
const beforeSwitch = incoming('before-switch');
arrival.mergeLatestCodexMessages([beforeSwitch]);
arrival.onCodexMessageArrivalVisibility(visible(beforeSwitch), true);
arrival.selectedCodexTaskId = 'another-thread';
settleArrival();
assert.equal(motionRuns, 4, 'a timer from the previous task must not animate the new task');
arrival.codexHistoryReady = false;
arrival.mergeLatestCodexMessages([incoming('initial-history')]);
assert.equal(arrival.codexMessageArrivalTimer, -1, 'no animation before the initial history layout');
const jumpCalls = [];
let jumpAtEnd = false;
const jump = Object.assign(new context.Harness(), {
  selectedCodexTaskId: 'jump', codexDisplayedRows: Array(21).fill(null),
  codexChatScrollTimer: -1, codexChatJumpTimer: -1, codexLastVisibleSlot: 16, codexChatUserBrowsing: true,
  markSelectedCodexRead: () => jumpCalls.push('read'),
  codexChatScroller: { scrollToIndex: (...args) => jumpCalls.push(args),
    scrollEdge: () => jumpCalls.push('edge'), isAtEnd: () => jumpAtEnd, getItemRect: () => ({height: 8}) }
});
jump.jumpToLatestCodexMessage();
assert.deepEqual(jumpCalls, [[20, true, 1]], 'nearby unread jump targets the same list sentinel');
assert.equal(jump.finishCodexChatJumpIfLanded(), false, 'do not mark read when not at the end');
jumpAtEnd = true;
assert.equal(jump.finishCodexChatJumpIfLanded(), false, 'a stale at-end signal cannot clear unread before the tail lays out');
jump.codexLastVisibleSlot = 20;
assert.equal(jump.finishCodexChatJumpIfLanded(), true);
assert.deepEqual(jumpCalls, [[20, true, 1], 'read']);
jumpAtEnd = false;
jump.codexLastVisibleSlot = 2;
jump.jumpToLatestCodexMessage();
assert.deepEqual(jumpCalls.at(-1), [20, false, 1], 'far unread jump skips old rows');
const fallback = timers.get(jump.codexChatJumpTimer);
jump.codexChatScroller.scrollToIndex=()=>{ throw Error('lazy rows changed during the jump'); };
timers.delete(jump.codexChatJumpTimer); fallback();
assert.equal(jumpCalls.at(-1),'edge','the bottom fallback works even if the previous index became invalid');
const expiry = timers.get(jump.codexChatJumpTimer);
timers.delete(jump.codexChatJumpTimer); expiry();
assert.equal(jump.codexChatJumping,false);
assert.equal(jumpCalls.filter(x=>x==='read').length,1,'failed jump preserves unread');
jump.jumpToLatestCodexMessage();
const currentJump=jump.codexChatJumpTimer;
expiry();
assert.equal(jump.codexChatJumpTimer,currentJump,'a delayed jump expiry cannot cancel a later jump');
assert.equal(jump.codexChatJumping,true);
jump.cancelCodexChatJump();
// A long return stages just outside the final viewport. Interrupting it
// invalidates even a queued callback, and new rows move the target forward.
context.LengthMetrics={vp:n=>n};
jump.codexCommandViewportHeight=500;
jump.codexChatScroller.scrollToIndex=(...args)=>jumpCalls.push(args);
const beforePrepare=jumpCalls.length;
const runPrepare=()=>{
  const id=jump.codexChatJumpTimer;
  const begin=timers.get(id);
  timers.delete(id);
  begin();
};
jump.jumpToLatestCodexMessage();
assert.equal(jumpCalls.length,beforePrepare,'paint the feedback before mounting the distant tail');
const oldPrepare=timers.get(jump.codexChatJumpTimer);
jump.cancelCodexChatJump();
jump.jumpToLatestCodexMessage();
oldPrepare();
assert.equal(jumpCalls.length,beforePrepare,'an interrupted preparation cannot scroll a later request');
runPrepare();
assert.equal(jumpCalls.at(-1)[3].extraOffset,-430);
const [interruptId,interrupted]=Array.from(timers.entries()).at(-1);
jump.cancelCodexChatJump();
jump.jumpToLatestCodexMessage();
runPrepare();
const [landingId,landing]=Array.from(timers.entries()).at(-1);
const callCount=jumpCalls.length;
timers.delete(interruptId); interrupted();
assert.equal(jumpCalls.length,callCount);
jump.codexDisplayedRows.push(null);
timers.delete(landingId); landing();
assert.deepEqual(jumpCalls.at(-1),[21,true,1]);
assert.equal(jumpCalls.filter(x=>x==='read').length,1);
jump.cancelCodexChatJump();
let tailY = 800;
const inbox = Object.assign(new context.Harness(), {
  selectedCodexTaskId:'long', codexLastSeenMessageIds:{long:'older-page'}, codexUnreadCounts:{long:0},
  selectedCodexMessages:Array.from({length:15},(_,i)=>({id:'line'+i,role:'assistant',aliases:[]})),
  codexDisplayedRows:Array(16).fill(null), codexCommandViewportHeight:600, codexLastVisibleSlot:10,
  codexChatJumpTimer:-1,codexChatScrollTimer:-1,codexHistoryTouchId:-1,
  codexChatUserBrowsing:true,codexChatPinnedToBottom:false, scheduleCodexUiStateSave(){},
  codexChatScroller:{getItemRect:()=>({height:8,y:tailY}),isAtEnd:()=>false,scrollToIndex(){}}
});
inbox.reconcileRestoredCodexUnread(inbox.selectedCodexMessages);
assert.equal(inbox.codexUnreadMessages,0,'an evicted anchor is not fifteen new replies');
inbox.updateCodexChatEdge();
assert(inbox.codexChatAwayFromEnd,'history offers a jump even with zero unread');
inbox.setSelectedCodexUnread(15);
inbox.jumpToLatestCodexMessage();
assert.equal(inbox.codexUnreadMessages,15);
tailY=574;
inbox.updateCodexChatEdge();
assert.equal(inbox.codexUnreadMessages,0,'a visible tail wins over delayed native index and edge callbacks');
assert.equal(inbox.codexUnreadCounts.long,0);
assert.equal(inbox.codexLastSeenMessageIds.long,'line14');
assert(inbox.codexChatPinnedToBottom && !inbox.codexChatJumping && !inbox.codexChatAwayFromEnd);
inbox.codexChatUserBrowsing=true;
inbox.codexChatPinnedToBottom=false;
inbox.codexChatAwayFromEnd=true;
inbox.finishCodexChatUserScroll();
assert(!inbox.codexChatAwayFromEnd && inbox.codexChatPinnedToBottom,'manual scroll to bottom dismisses button too');
Object.assign(inbox,{codexHistoryLoadingOlder:true,codexHistoryRequestId:'in-flight',
  codexHistoryCursor:'older:previous',codexHistoryBufferedMessages:[{id:'partial'}],
  codexHistoryRequestTimer:context.setTimeout(()=>assert.fail('stale history timeout')),
  codexChatPinnedToBottom:false,codexChatUserBrowsing:true,codexChatAwayFromEnd:true});
tailY=800;
inbox.jumpToLatestCodexMessage();
assert.equal(inbox.codexHistoryRequestId,'','late history must no longer match the request after a jump');
assert.equal(inbox.codexHistoryBufferedMessages.length,0);
assert.equal(inbox.codexHistoryCursor,'older:previous','a canceled page does not consume the earlier cursor');
assert.equal(inbox.codexChatJumping,true);
inbox.codexChatScroller.isAtEnd=()=>true;
inbox.codexLastVisibleSlot=15;
assert.equal(inbox.finishCodexChatJumpIfLanded(),false,'late media growth beats stale native end and index');
inbox.codexChatScroller.getItemRect=()=>{throw Error('not measured')};
assert(inbox.finishCodexChatJumpIfLanded(),'unavailable geometry can fall back to index + native edge');
Object.assign(inbox,{codexHistoryLoadingOlder:true,codexHistoryRequestId:'manual-return',
  codexChatUserBrowsing:true,codexChatPinnedToBottom:false});
inbox.setSelectedCodexUnread(2);
inbox.codexChatScroller.currentOffset=()=>({yOffset:0});
inbox.finishCodexChatUserScroll();
assert.equal(inbox.codexHistoryRequestId,'manual-return','a short page at both edges must still load older messages');
inbox.codexChatScroller.currentOffset=()=>({yOffset:1200});
inbox.finishCodexChatUserScroll();
assert.equal(inbox.codexHistoryRequestId,'','manually returning to latest also invalidates the old anchor');
assert.equal(context.remoteInputClient.cancelled.at(-1),'manual-return');
assert(inbox.codexChatPinnedToBottom && !inbox.codexUnreadMessages);
const leaving=Object.assign(new context.Harness(),{
  codexChatPinnedToBottom:false,codexChatUserBrowsing:true,isCodexConversationOpen:true,
  codexNewTaskMode:false,selectedCodexTaskId:'leave',codexUnreadMessages:3,
  isCodexChatAtLatest:()=>false,markSelectedCodexRead(){this.codexUnreadMessages=0;},
  resetCodexImmersion(){},resetChatMessageMenu(){},closeCodexFilePanel(){},closeCodexChatViewer(){},
  codexContextRepair:{reset(){}},
  resetCodexComposerMotion(){},clearCodexResourceRequest(){},closeCodexVisualization(){},
  codexChatScrollTimer:context.setTimeout(()=>assert.fail('closed chat moved to latest')),
  codexFollowVerifyTimer:context.setTimeout(()=>assert.fail('read check after closing')),
  codexDetailRetryTimer:context.setTimeout(()=>assert.fail('closed chat resubscribed')),
  codexDetailWatchdogTimer:context.setTimeout(()=>assert.fail('closed chat timed out')),
  codexDetailRequestToken:1,codexDetailRequestPending:true,codexDetailLoading:true,
  codexDetailPendingRequestId:'leaving',
  keyboardChatScrollTimer:-1
});
const followCheck=leaving.codexFollowVerifyTimer;
leaving.closeRemoteCodexConversation();
assert.equal(context.remoteInputClient.cancelled.at(-1),'leaving');
assert(!timers.has(followCheck) && leaving.codexFollowVerifyTimer===-1);
assert.equal(leaving.codexUnreadMessages,3,'leaving while browsing must not mark unseen messages read');
assert.equal(leaving.codexChatScrollTimer,-1,'closing cancels the old layout follow');
assert.equal(leaving.codexDetailWatchdogTimer,-1);
assert.equal(leaving.codexDetailRetryTimer,-1);
assert(!leaving.codexDetailRequestPending && !leaving.codexDetailLoading);
leaving.isCodexConversationOpen=true;
leaving.isCodexChatAtLatest=()=>true;
leaving.closeRemoteCodexConversation();
assert.equal(leaving.codexUnreadMessages,0,'leaving a fully visible reply still marks it read');
function listRow(message) {
  return Object.assign(new context.CodexTimelineRow(), {key:message.id, items:[message]});
}
const existingRow=listRow(answer), insertedRow=listRow(firstLive);
const nativeUpdates=[];
const projection=Object.assign(new context.Harness(),{
  codexDisplayedRows:[], codexTimelineRows:()=>[existingRow], sameCodexMessage:()=>false,
  codexTimelineDataSource:{update:(shown, head, removed, added, changed)=>
    nativeUpdates.push([shown.length,head,removed,added,Array.from(changed)])}
});
const originalList=projection.codexDisplayedRows;
for(const focus of [false,true]){
  const held = new Set(['end2','end3']);
  const op = (id,status='completed')=>Object.assign(msg(id,'active',1740000100),{
    role:'activity',activityKind:'command',activityStatus:status,turnState:'active'});
  const items = [...Array.from({length:80},(_,i)=>msg('old'+i,'past'+i,1740000000)),
    {...msg('ask','active',1740000000),role:'user'},op('end1'),op('end2'),op('end3','failed'),
    {...msg('note','active',1740000101),phase:'commentary'}, {...msg('local-a','',1740000102),role:'user',deliveryState:'queued'}];
  const changes=[];
  const test=Object.assign(new context.Harness(),{
    selectedCodexMessages:items,selectedCodexActiveTurnId:'active',codexChatUserBrowsing:false,
    codexFocusReading:focus,codexDisplayedRows:[],codexDesktopStreamText:'',
    codexCommandArchive:{ids:()=>new Set(held),next:()=>held.size?10:-1},
    codexTimelineDataSource:{update:(_,start,removed,added,changed)=>changes.push([start,...changed])}
  });
  test.syncCodexListRows();
  const before = test.codexDisplayedRows[79];
  assert.equal(test.codexArchiveWindow.start,80);
  for (const id of ['end2','end3']) {
    held.delete(id);
    test.syncCodexListRows('archiveFold');
    assert.equal(test.codexDisplayedRows[79],before);
    const view=rows=>JSON.stringify(rows,(key,v)=>key==='renderRevision'?undefined:v);
    assert.equal(view(test.codexDisplayedRows.slice(0,-1)),view(test.codexTimelineRows()));
    assert(changes.at(-1).every(i=>i>=80));
  }
}
projection.syncCodexListRows();
const sentinel=originalList[1];
projection.codexTimelineRows=()=>[insertedRow,listRow(answer)];
projection.syncCodexListRows();
assert.equal(projection.codexDisplayedRows,originalList);
assert.equal(originalList[1],existingRow,'history prepend preserves existing row instances');
assert.equal(originalList[2],sentinel,'one persistent sentinel remains at the exact bottom index');
assert.deepEqual(nativeUpdates,[[2,0,0,2,[]],[3,0,0,1,[]]],
  'native datasource receives the exact insertion range and new count');
const nativeSourceCode=fs.readFileSync(path.join(__dirname,'../main/ets/model/CodexTimelineDataSource.ets'),'utf8');
const nativeContext=vm.createContext({exports:{},DataOperationType:{ADD:'add',DELETE:'delete',CHANGE:'change',RELOAD:'reload'}});
vm.runInContext(ts.transpileModule(nativeSourceCode,{compilerOptions:{target:ts.ScriptTarget.ES2020,
  module:ts.ModuleKind.CommonJS}}).outputText,nativeContext);
const nativeSource=new nativeContext.exports.CodexTimelineDataSource();
const events=[];
const layouts=[];
const listener={onDatasetChange:ops=>{
  events.push([nativeSource.totalCount(),JSON.parse(JSON.stringify(ops))]);
  layouts.push(Array.from({length:nativeSource.totalCount()},(_,i)=>nativeSource.getData(i)));
}};
nativeSource.registerDataChangeListener(listener);
nativeSource.registerDataChangeListener(listener);
nativeSource.update([existingRow,sentinel],0,0,2,[]);
const updatedGroup = Object.assign(listRow(answer), {renderRevision:1});
const pendingInsert = [insertedRow,updatedGroup,sentinel];
nativeSource.update(pendingInsert,0,0,1,[1]);
assert.equal(nativeSource.getData(2),sentinel);
assert.deepEqual(events,[[2,[{type:'add',index:0,count:2}]],
  [3,[{type:'add',index:0,count:1}]],
  [3,[{type:'change',index:1}]]],
  'inserting a command while its summary changes must not reset native list measurements');
assert.equal(layouts[1][1],existingRow,'the insertion phase uses the old summary until the final-index change');
assert.equal(layouts[2][1],updatedGroup);
nativeSource.update([existingRow,insertedRow,sentinel],0,2,2,[]);
assert.deepEqual(events.slice(-2),[[1,[{type:'delete',index:0,count:2}]],
  [3,[{type:'add',index:0,count:2}]]], 'same-index replacement uses two valid batches');
const finalGroup = Object.assign(listRow(answer), {renderRevision:2});
nativeSource.update([finalGroup,sentinel],1,1,0,[0]);
assert.deepEqual(events.slice(-2),[[2,[{type:'delete',index:1,count:1}]],
  [2,[{type:'change',index:0}]]], 'folding a command and updating the summary keeps the rest of the viewport');
assert.deepEqual(layouts.at(-1),[finalGroup,sentinel]);
nativeSource.unregisterDataChangeListener(listener);
nativeSource.update([sentinel],0,1,0,[]);
assert.equal(nativeSource.getData(0),sentinel);
assert.equal(events.length,7);
Object.assign(h, { codexExpandedTurnItemIds: [], codexChatScrollTimer: -1, keyboardChatScrollTimer: -1,
  getUIContext: () => ({ animateTo(_options, action) { action(); } }) });
const firstGroup = { key: 'turn-process-old', items: [command] };
assert.equal(h.isCodexTurnProcessExpanded(firstGroup), false, 'execution groups start folded');
h.toggleCodexTurnProcess(firstGroup);
assert.equal(h.isCodexTurnProcessExpanded(firstGroup), true);
const grownGroup = { key: 'turn-process-new', items: [command, msg('late-tool', 'run', 112)] };
assert.equal(h.isCodexTurnProcessExpanded(grownGroup), true, 'expanded state follows the original activity through regrouping');
h.toggleCodexTurnProcess(grownGroup);
assert.equal(h.isCodexTurnProcessExpanded(firstGroup), false);
const currentGroup = { kind: 'process', key: grownGroup.key, items: grownGroup.items };
h.codexTimelineRows = () => [currentGroup];
h.activateCodexTurnProcess(currentGroup);
assert.equal(h.isCodexTurnProcessExpanded(currentGroup), true, 'the full-row control opens the current group');
h.activateCodexTurnProcess(currentGroup);
assert.equal(h.isCodexTurnProcessExpanded(currentGroup), false, 'the full-row control also closes the group');

const taskActivities = ['command', 'command', 'web', 'tool'].map((kind, index) =>
  Object.assign(msg(`tool-${index}`, 'mixed-run', 120 + index),
    { role: 'activity', activityKind: kind, activityStatus: 'completed' }));
const focusRows = (items, freeze=false) => context.exports.buildCodexTimeline(items, '', freeze, new Map(), true);
const seen = focusRows(taskActivities)[0];
assert.equal(seen.summary, '运行了 2 条命令 · 另有 2 项操作');
const renewed = Object.assign(msg('new-tool-3', 'mixed-run', 123),
  { role: 'activity', activityKind: 'tool', activityStatus: 'completed', aliases: ['tool-3'] });
const latestItems = [...taskActivities.slice(0, -1), renewed];
const latest = focusRows(latestItems)[0];
assert.equal(seen.key, latest.key, 'the turn key survives a newly canonicalized activity');
Object.assign(h, { selectedCodexMessages: latestItems, codexTimelineRows: () => [latest] });
h.activateCodexTurnProcess(seen);
assert.equal(h.isCodexTurnProcessExpanded(latest), true, 'a tap follows the newly canonicalized activity');
h.activateCodexTurnProcess(seen);
assert.equal(h.isCodexTurnProcessExpanded(latest), false, 'the same cached tap still closes the live row');

// The first touch may freeze the projection before the tap is dispatched.
h.codexTimelineRows = () => focusRows(h.selectedCodexMessages, true);
h.activateCodexTurnProcess(seen);
assert.equal(h.isCodexTurnProcessExpanded(latest), true, 'live identities preserve the action during regrouping');
h.activateCodexTurnProcess(latest);
assert.equal(h.isCodexTurnProcessExpanded(latest), false);
h.selectedCodexMessages = [];
h.activateCodexTurnProcess(seen);
assert.equal(h.codexExpandedTurnItemIds.length, 0, 'a removed group cannot affect another task');

const detailCommand = Object.assign(msg('detail-command', 'run', 113),
  { role: 'activity', activityKind: 'command', activityDetail: 'exit code: 0' });
const inlineImage = Object.assign(msg('inline-image', 'run', 114),
  { role: 'activity', activityKind: 'image', activityDetail: 'preview', resources: [{ resourceId: 'new-image' }] });
let openedImage = null;
Object.assign(h, { selectedCodexMessages: [command, detailCommand, inlineImage],
  codexExpandedActivityIds: [], openCodexActivityImages: message => { openedImage = message; } });
h.codexFocusReading=false;
assert.equal(h.canExpandCodexInlineActivity(command), true, 'inline rows expose status and timestamp');
h.codexFocusReading=true;
h.codexFocusExpandedTurnItemIds=[];
assert.equal(h.canExpandCodexInlineActivity(command), false, 'a focused row without details has no disclosure');
assert.equal(h.canExpandCodexInlineActivity(inlineImage), false, 'images open the viewer instead of folding');
h.activateCodexInlineActivity('detail-command');
assert.deepEqual(Array.from(h.codexExpandedActivityIds), ['detail-command']);
h.activateCodexInlineActivity('detail-command');
h.activateCodexInlineActivity('command');
h.activateCodexInlineActivity('missing');
h.activateCodexInlineActivity('inline-image');
assert.equal(openedImage, inlineImage, 'image action resolves the current record and its current resources');
assert.equal(h.codexExpandedActivityIds.length, 0, 'plain and image rows never alter the disclosure state');
const failedFirst = Object.assign(msg('failed-first','failed-turn',115), {
  role: 'activity', activityKind: 'command', activityStatus: 'failed', activityDetail: '退出码 2'
});
const failedSecond = Object.assign(msg('failed-second', 'failed-turn',116), {
  role: 'activity', activityKind: 'command', activityStatus: 'failed', activityDetail: '退出码 1'
});
const failedSummary = focusRows([failedFirst, failedSecond])[0];
Object.assign(h, { selectedCodexMessages: [failedFirst, failedSecond], codexTimelineRows: () => [failedSummary] });
h.activateCodexTurnProcess(failedSummary);
assert(h.isCodexTurnProcessExpanded(failedSummary));
assert.deepEqual(Array.from(h.codexExpandedActivityIds), ['failed-first'],
  'opening the warning summary reveals one available error, not every log');
h.activateCodexInlineActivity('failed-first');
assert.equal(h.codexExpandedActivityIds.length, 0, 'the original failure detail remains collapsible');
let scrolls = 0;
let atEnd = false;
Object.assign(h, { codexChatScrollTimer: -1, keyboardChatScrollTimer: -1,
  selectedCodexMessages: [], selectedCodexActiveTurnId: '', codexFrozenTurnGroups: new Map(),
  codexDisplayedRows: [{}, {}], codexLastVisibleSlot: 1,
  codexChatUserBrowsing: false, codexChatPinnedToBottom: true,
  markSelectedCodexRead() {}, codexChatScroller: {
    scrollEdge() { scrolls++; }, isAtEnd() { return atEnd; }, getItemRect() { return {height:8}; }
  } });
h.scrollCodexChatToBottom(false);
const queued = [...timers.values()][0];
h.pauseCodexChatFollowing();
assert.equal(timers.size, 0);
assert.equal(h.codexChatPinnedToBottom, false);
queued(); // Even a callback already dequeued cannot move a reader.
assert.equal(scrolls, 0);
timers.clear();
h.scheduleInitialCodexChatScroll();
assert.equal(timers.size, 0);
h.finishCodexChatUserScroll();
assert.equal(h.codexChatPinnedToBottom, false);
atEnd = true;
h.codexHistoryRestoring = true;
h.finishCodexChatUserScroll();
assert.equal(h.codexChatPinnedToBottom, false, 'history relayout must not mark the reader bottom-pinned');
h.codexHistoryRestoring = false;
h.finishCodexChatUserScroll();
assert.equal(h.codexChatPinnedToBottom, true);
h.scrollCodexChatToBottom(true);
for (let i = 0; timers.size && i < 10; i++) {
  const [id, fn] = timers.entries().next().value; timers.delete(id); fn();
}
assert.equal(scrolls, 0, 'a short viewport that already shows the tail must stay in place');
timers.clear();
h.codexDisplayedRows = Array.from({ length: 20 }, () => ({}));
h.codexLastVisibleSlot = 2;
atEnd = false;
h.codexChatScroller.scrollEdge = () => {
  scrolls++;
  h.codexLastVisibleSlot = 19;
  atEnd = true;
};
h.scheduleInitialCodexChatScroll();
for (let i = 0; timers.size && i < 10; i++) {
  const [id, fn] = timers.entries().next().value; timers.delete(id); fn();
}
assert.equal(scrolls, 1, 'opening an overflowing conversation reaches the latest row without a redundant second jump');
assert.equal(h.codexHistoryReady, true);
timers.clear();
let fallbackIndex = -1;
Object.assign(h, {
  isCodexConversationOpen: true, codexNewTaskMode: false,
  codexHistoryHasMore: true, codexDetailLoading: false,
  codexDesktopStreamText: 'stream', selectedCodexMessages: [{ id: 'one' }, { id: 'two' }],
  codexDisplayedRows: [{}, {}, { kind: 'preview' }, {kind:'tail'}],
  isSelectedCodexRunning() { return true; },
  codexChatScroller: { scrollEdge() { throw new Error('unsupported'); },
    scrollToIndex(index) { fallbackIndex = index; } }
});
h.performCodexChatBottomScroll(false);
assert.equal(fallbackIndex, 3, 'phone targets the real tail slot independent of the history shelf');
h.isCodexConversationOpen = false;
h.performCodexChatBottomScroll(false);
assert.equal(fallbackIndex, 3, 'wide layout uses the same rows and tail');
timers.clear();
const smoothFollows = [];
Object.assign(h, { codexChatScrollTimer: -1, codexHistoryReady: true, codexChatPinnedToBottom: true,
  codexChatUserBrowsing: false, codexChatJumping: false, codexLastVisibleSlot: 2,
  codexChatScroller: { scrollEdge() { throw new Error('no hard snap for new near-tail rows'); },
    scrollToIndex(...args) {smoothFollows.push(args);} } });
h.scrollCodexChatToBottom(false, true);
h.scrollCodexChatToBottom(true, true);
assert.equal(timers.size, 1, 'a stream update and a new command share one follow request');
const [onlyId, onlyFollow] = timers.entries().next().value;
timers.delete(onlyId);
onlyFollow();
assert.deepEqual(smoothFollows, [[3, true, 1]]);
assert.equal(timers.size, 0, 'live sync does not do a second snap after the smooth scroll');
Object.assign(h, {
  pendingCodexSends: new Map([['request-1', {
    requestId: 'request-1', threadId: 'thread-1', text: 'hello', image: '',
    timer: -1, verificationRequested: false, onlineMs:0,clockGeneration:0, attempt:1
  }]]),
  selectedCodexMessages: [{
    id: 'local-request-1', role: 'user', text: 'hello', deliveryState: 'sending'
  }],
  isConnected:true,isCodexConversationOpen:true,showInlineStudio:()=>false,
  requestSelectedCodexThread(){context.remoteInputClient.requestCodexThread(this.selectedCodexTaskId);},
  selectedCodexTaskId: 'thread-1', codexDetailVersion: 0, statusText: '', statusIsError: false
});
h.scheduleCodexAcknowledgementCheck('request-1', 'thread-1');
let timeout = timers.entries().next().value;
timers.delete(timeout[0]); timeout[1]();
assert.equal(context.remoteInputClient.threadRequests, 0);
assert.equal(context.remoteInputClient.queueRequests, 0);
assert.equal(context.remoteInputClient.snapshotRequests, 0);
assert.equal(context.remoteInputClient.probes,1);
assert.equal(h.selectedCodexMessages[0].deliveryState, 'checking_receipt');
timeout = timers.entries().next().value;
timers.delete(timeout[0]); timeout[1]();
assert.equal(h.selectedCodexMessages[0].deliveryState, 'receipt_unknown');
assert.equal(h.pendingCodexSends.get('request-1').retryable, true);
assert.equal(h.codexComposerFeedbackError, true);
for(const selected of ['thread-2','thread-1']){
  const old=h.pendingCodexSends.get('request-1');
  Object.assign(old,{attempt:2,verificationRequested:false,retryable:false});
  h.selectedCodexTaskId=selected;
  h.isCodexConversationOpen=selected!=='thread-1';
  h.scheduleCodexAcknowledgementCheck('request-1','thread-1');
  const verify=timers.get(old.timer);
  timers.delete(old.timer); verify();
  assert.equal(context.remoteInputClient.threadRequests,0,'a hidden task must not take over the active watch');
  assert.equal(old.verificationRequested,true,'still verify the public queue');
  const expire=timers.get(old.timer);
  timers.delete(old.timer); old.attempt++; expire();
  assert.equal(old.retryable,false,'a queued timer from an earlier send cannot time out the retry');
}
// The transcript and its floating hint share the same touch handler.
assert(source.includes('.onTouch((event: TouchEvent) => this.handleCodexHistoryTouch(event))'));
let pauses = 0;
const touchHarness = Object.assign(new context.Harness(), {
  codexHistoryReadTarget: 'old-anchor', pauseCodexChatFollowing() { pauses++; }
});
touchHarness.handleCodexHistoryTouch({type:'move', touches:[], changedTouches:[]}); assert.equal(pauses,0);
touchHarness.handleCodexHistoryTouch({type:'down', touches:[], changedTouches:[]});
assert.equal(pauses,0,'a tap during opening must not detach the reader');
touchHarness.codexChatJumping=true;
touchHarness.handleCodexHistoryTouch({type:'down', touches:[], changedTouches:[]});
assert.equal(pauses,1,'a touch can interrupt a programmatic jump');
assert.equal(touchHarness.codexHistoryReadTarget,'','user scroll supersedes pending history navigation');
assert(source.includes('this.buildCodexConversationSurface(false)'));
assert(source.includes('this.buildCodexConversationSurface(true)'));

{
  const h=Object.assign(new context.Harness(),entranceState());
  const rows=(lo,hi)=> Array.from({length:hi-lo+1}, (_,i)=>Object.assign(msg('row'+(lo+i),'turn'+(lo+i),lo+i),{text:'answer'+(lo+i),phase:'final_answer'}));
  Object.assign(h, { selectedCodexTaskId:'t',selectedCodexMessages:rows(1,15),codexChatUserBrowsing:true,codexChatPinnedToBottom:false,codexDetailVersion:0,codexHistoryReady:true,codexHistoryCursor:'',codexHistoryExhausted:false,codexLastSeenMessageIds:{t:'row15'},codexUnreadCounts:{t:0},codexUnreadMessages:0,codexHistoryRequestedCursors:[],codexHistoryBufferedMessages:[],codexHistoryDeadline:Date.now()+12000,isConnected:true,codexHistoryTouchId:-1,selectedCodexTimelineVersion:3,codexChatScrollTimer:-1,keyboardChatScrollTimer:-1,scheduleCodexUiStateSave(){},visibleCodexReadingId:()=>'',codexHistoryAnchorY:()=>0,showCodexHistoryFeedback(){},sameCodexMessage:(a,b)=>a.text==b.text});
  context.isCodexHistoryTextMessage=context.exports.isCodexHistoryTextMessage;
  const page={id:'t',messages:rows(21,35),updateMode:'latest',hasMoreBefore:true,historyCursor:'before21',timelineVersion:3};
  h.reconcileCodexTimelineSnapshot(page);h.mergeLatestCodexMessages(page.messages,true,true);

  h.requestOlderCodexHistoryPage=id=>h.codexHistoryRequestedCursors.push(id);
  h.requestOlderCodexHistoryPage(h.codexHistoryCursor);
  h.acceptOlderCodexHistory({messages:rows(6,20),hasMoreBefore:true,historyCursor:'before6'});
  h.acceptOlderCodexHistory({messages:rows(1,5),hasMoreBefore:false,historyCursor:''});
  assert.deepEqual(Array.from(h.selectedCodexMessages,m=>m.id),rows(1,35).map(m=>m.id),
    'the overlapping cache is an anchor, not a reason to prepend the missing middle');
  h.selectedCodexMessages=[...rows(1,1),...rows(3,3),...rows(5,5)];
  const overlap=rows(2,4);
  overlap[1].id='b'.repeat(24);
  assert(h.restoreCodexContext(overlap,'native:row5'));
  assert.deepEqual(Array.from(h.selectedCodexMessages,m=>m.id),rows(1,5).map(m=>m.id),
    'the fallback dedup match is also an ordering anchor inside a repaired gap');
  h.selectedCodexMessages=[...rows(1,1),...rows(3,3),...rows(5,5)];
  h.selectedCodexMessages[1].id='c'.repeat(24);
  h.restoreCodexContext(rows(2,4),'rollout:row5');
  assert.deepEqual(Array.from(h.selectedCodexMessages,m=>m.text),rows(1,5).map(m=>m.text),
    'cached fallback and incoming canonical row are also an ordering anchor');
  for (const end of [3,4]) {
    const saved=rows(3,3)[0];
    h.selectedCodexMessages=[...rows(1,1),saved,...rows(5,5)];
    const page=rows(3,end);
    page[0].id='e'.repeat(24);
    assert(h.restoreCodexContext(page,'native:row5'));
    assert(h.restoreCodexContext(rows(2,2),'rollout:'+page[0].id),
      'the next page can refer to an overlapping row by its other ID, even after a pure overlap');
    assert.deepEqual(Array.from(h.selectedCodexMessages,m=>m.id),[...rows(1,end),...rows(5,5)].map(m=>m.id));
    assert.equal(saved.aliases.length,0,'a cached object is not modified to remember a page cursor');
  }
  {
    const partial={...rows(3,3)[0],id:'old',text:'半句',turnState:'active'};
    const final={...partial,id:'canonical',text:'半句变完整',aliases:['old'],turnState:'completed',
      images:['picture']};
    for(const page of [[partial,final],[final,partial]]) {
      h.selectedCodexMessages=rows(5,5);
      assert(h.restoreCodexContext(page,'native:row5'));
      const kept=h.selectedCodexMessages[0];
      assert.equal(kept.id,'canonical','history uses the same canonical identity as the live page');
      assert.equal(kept.text,final.text);
      assert.equal(kept.images[0],'picture');
      assert.equal(h.selectedCodexMessages.length,2);
      assert(h.restoreCodexContext(rows(2,2),'rollout:old'),'a deduplicated row still resolves both cursors');
      assert.deepEqual(Array.from(h.selectedCodexMessages,x=>x.id),['row2','canonical','row5']);
    }
    const original=rows(3,3)[0];
    const moreIds={...original,aliases:['next-page-anchor']};
    h.selectedCodexMessages=rows(5,5);
    h.restoreCodexContext([original,moreIds],'native:row5');
    assert(h.restoreCodexContext(rows(2,2),'native:next-page-anchor'));
    assert.equal(original.aliases.length,0);
    for (const change of [{turnId:'unrelated'}, {text:'另一段'}, {phase:'commentary'}, {role:'user'}]) {
      const a={...original,aliases:['shared']};
      const b={...a,id:'row4',...change};
      h.selectedCodexMessages=rows(5,5);
      h.restoreCodexContext([a,b],'native:row5');
      assert.deepEqual(Array.from(h.selectedCodexMessages,r=>r.id),['row3','row4','row5'],
        'two new rows may reuse an event alias: '+JSON.stringify(change));
    }
    h.selectedCodexMessages=[final,...rows(5,5)];
    h.restoreCodexContext([partial,...rows(4,4)],'native:row5');
    assert.equal(h.selectedCodexMessages[0],final,'an overlapping history page cannot replace newer content');
    assert.equal(h.codexUnreadMessages,0,'filling a gap must not produce unread messages');
    for (const mode of ['id','event','canonical','shared']) {
      const draft={...partial,aliases:mode==='event'?[final.id]:mode==='shared'?['event']:[]};
      const full={...final,id:mode==='id'?draft.id:final.id,
        aliases:mode==='canonical'?[draft.id]:mode==='shared'?['event']:[]};
      h.selectedCodexMessages=[draft,...rows(5,5)];
      const beforeVersion=h.codexDetailVersion;
      assert(h.restoreCodexContext([full],'native:row5'));
      const filled=h.selectedCodexMessages[0];
      assert.equal(filled.id,draft.id,'retain the rendered row and its reading anchor');
      assert.equal(filled.text,full.text,'only history supplied the rest of the reply: '+mode);
      assert.equal(filled.turnState,'completed');
      assert.equal(filled.images[0],'picture');
      assert.equal(h.selectedCodexMessages.length,2);
      assert.equal(draft.text,'半句');
      h.restoreCodexContext([full],'native:row5');
      assert.equal(h.codexDetailVersion,beforeVersion+1,'a repeat is a pure overlap');
      assert(h.restoreCodexContext(rows(2,2),'native:'+full.id),'the remote cursor remains valid');
      assert.equal(h.codexUnreadMessages,0);
    }
    const withImage={...partial,images:['visible']};
    h.selectedCodexMessages=[withImage,...rows(5,5)];
    h.restoreCodexContext([{...final,id:withImage.id,aliases:[],images:[]}],'native:row5');
    assert.equal(h.selectedCodexMessages[0].text,final.text);
    assert.equal(h.selectedCodexMessages[0].images[0],'visible','text-only repair preserves the existing attachment');
    for(const change of [{turnId:'different'},{phase:'commentary'},{text:'另一条修订'},{turnState:'active'}]){
      h.selectedCodexMessages=[partial,...rows(5,5)];
      h.restoreCodexContext([{...final,id:partial.id,aliases:[],...change}],'native:row5');
      assert.equal(h.selectedCodexMessages[0],partial,'not a proven continuation '+JSON.stringify(change));
    }
  }
  const compare=h.equivalentCodexMessage.bind(h);
  let comparisons=0;
  h.equivalentCodexMessage=(a,b)=>{comparisons++;return compare(a,b);};
  h.selectedCodexMessages=rows(16,2063);
  h.restoreCodexContext(rows(1,15),'native:row16');
  assert.equal(h.selectedCodexMessages.length,2063);
  assert(comparisons<50,'15 unrelated bodies should not scan 2048 cached texts: '+comparisons);
  h.selectedCodexMessages=rows(1,15);
  Object.assign(h,{codexDisplayedRows:Array(16).fill(null),codexCommandViewportHeight:640,codexLastVisibleSlot:9,codexChatScroller:{getItemRect:()=>({height:10,y:1200}),isAtEnd:()=>false,scrollToIndex(){throw new Error('not laid out')},scrollEdge(){throw Error('not laid out')}},codexChatPinnedToBottom:true,codexChatUserBrowsing:false,codexChatJumpTimer:-1,codexHistoryReady:true,codexUnreadMessages:2,codexLastSeenMessageIds:{t:'row13'}});
  h.scrollCodexChatToBottom(true,true);const go=timers.get(h.codexChatScrollTimer);go();
  assert.equal(h.codexLastSeenMessageIds.t,'row13');
  assert.equal(h.codexUnreadMessages,2,'failed scroll did not read the last two messages');
  timers.get(h.codexFollowVerifyTimer)();
  assert(h.codexChatAwayFromEnd && !h.codexChatPinnedToBottom,
    'a rejected follow leaves a reachable return-to-latest control');
  assert.equal(h.codexUnreadMessages,2);
  // Receipt-panel resize after the native list accepted the first scroll.
  // Lagging geometry is not a user drag; the last layout must get a retry.
  let anchored=false, attempts=0;
  Object.assign(h,{codexChatPinnedToBottom:true,codexChatUserBrowsing:false,codexHistoryTouchId:-1,
    codexFollowVerifyTimer:-1,codexChatScrollTimer:-1,codexChatScroller:{
      getItemRect:()=>({height:8,y:anchored?600:920}),isAtEnd:()=>anchored,
      scrollToIndex(index,smooth){assert.equal(index,15);assert.equal(smooth,false);attempts++;},
      scrollEdge(){anchored=true;}
    }});
  h.markSelectedCodexRead();
  timers.get(h.codexFollowVerifyTimer)();
  assert.equal(attempts,1);
  assert(h.codexChatPinnedToBottom && !h.codexChatAwayFromEnd && !h.codexUnreadMessages);
  anchored=false;
  h.markSelectedCodexRead();
  const interrupted=timers.get(h.codexFollowVerifyTimer);
  h.pauseCodexChatFollowing();
  interrupted();
  assert.equal(attempts,1,'a manual drag cancels re-anchoring');
  h.codexUnreadMessages=2;
  h.codexChatPinnedToBottom=true;
  h.codexChatUserBrowsing=false;
  Object.assign(context,{DialogAlignment:{Center:1},codexViewerTransition(){},codexViewerMaskTransition(){}});
  const dialog={openCustomDialog:async()=>7,closeCustomDialog(){}};
  Object.assign(h,{codexChatViewerKind:'',codexChatViewerId:-1,codexChatViewerEpoch:0,
    mainSection:'codex',isCodexConversationOpen:true,codexHistoryLoadingOlder:false,
    codexHistoryRestoring:false,codexChatJumping:false,codexCommandArchiveTimer:-1,
    codexLastVisibleSlot:15,codexChatScroller:{getItemRect:()=>({y:560,height:8}),isAtEnd:()=>true},
    getUIContext:()=>({getPromptAction:()=>dialog})});
  h.showChatImage('data:image/jpeg;base64,fixture',false);
  assert.equal(h.codexChatViewerKind,'image');
  assert.equal(h.codexChatUserBrowsing,true);
  h.finishCodexChatUserScroll();
  assert.equal(h.codexUnreadMessages,2,'dialog covers the tail');
  h.closeCodexChatViewer();
  assert.equal(h.codexChatPinnedToBottom,true);
  assert.equal(h.codexUnreadMessages,0);
  assert.equal(h.canAnimateCodexCommandArchive(),true);
  context.CodexSourcePreview=class {};
  h.beginCodexFilePreview();h.codexFilePanelOpen=true;h.codexUnreadMessages=1;
  h.finishCodexChatUserScroll();h.markSelectedCodexRead();
  assert.equal(h.codexUnreadMessages,1,'file preview covers the chat');
  h.showChatImage('data:image/jpeg;base64,fixture',false);
  h.closeCodexChatViewer();
  assert(!h.codexChatPinnedToBottom && h.codexUnreadMessages===1,'the reader is still open');
  h.closeCodexFilePanel();
  assert(h.codexChatPinnedToBottom && !h.codexUnreadMessages,'only the last preview can restore following');
  h.beginCodexFilePreview();h.codexFilePanelOpen=true;
  h.codexChatScroller.getItemRect=()=>({y:1200,height:10});
  h.codexUnreadMessages=1;h.closeCodexFilePanel();
  assert(!h.codexChatPinnedToBottom && h.codexUnreadMessages===1,'new reply behind a file is not read');
  h.codexChatScroller.getItemRect=()=>({y:560,height:8});
  h.beginCodexFilePreview();h.codexFilePanelOpen=true;h.closeCodexFilePanel();
  assert(h.codexChatUserBrowsing && h.codexUnreadMessages===1,'preserve the original browsing mode');
  h.finishCodexChatUserScroll();
  h.showChatImage('data:image/jpeg;base64,fixture',false);
  h.codexChatScroller.getItemRect=()=>({y:1200,height:10});
  h.codexUnreadMessages=1;
  h.closeCodexChatViewer();
  assert.equal(h.codexChatPinnedToBottom,false,'new reply arrived behind the viewer');
  assert.equal(h.codexUnreadMessages,1);
  h.codexChatScroller.getItemRect=()=>({y:560,height:8});
  h.showChatImage('data:image/jpeg;base64,fixture',false);
  h.closeCodexChatViewer();
  assert.equal(h.codexChatUserBrowsing,true,'history readers must not be pulled to the bottom');
}
{
  const h=new context.Harness();
  context.codexThumbnails.reset=()=>{};
  context.CodexGoal=context.exports.CodexGoal;
  context.CodexQuota=context.exports.CodexQuota;
  context.CodexUiState=class {};
  const nop=()=>{};
  Object.assign(h,{codexThreadCaches:{A:'thread from PC A'},codexSyncRevisions:new Map(),codexResolvedStatuses:new Map(),approvalUncertainIds:new Set(),dismissedApprovalIds:new Set()});
  for (const m of ['resetChatMessageMenu','closeCodexFilePanel','closeCodexChatViewer','clearCodexResourceRequest','stopCodexAutoRefresh','clearAllPendingCodexAcknowledgements','clearCodexDetailTimers','clearCodexHistoryRequest','closeCodexTaskMenu','clearApprovalSecondConfirmTimer','resetCodexQuestionCards'])h[m]=nop;
  h.resetQueueControls=nop;
  h.clearCodexQueueContinueRequest=nop;
  const dormant = new context.CodexComposerDrafts();
  dormant.swap('thread:A','thread:B',new context.CodexComposerDraft('private'));
  Object.assign(h,{imageUploads:{clear(){},remove(){}},refreshImageProgress(){},codexDrafts:dormant,codexDraftKey:'thread:B',codexCommand:'B',
    pendingCodexCreateId:'A',pendingCodexCreateTimer:-1,codexNewTaskMode:true,
    codexImagePicking:true,codexImageGeneration:4,codexImages:[{data:'img'}]});
  h.resetCodexComputerView();
  assert.notEqual(h.codexDrafts,dormant);
  assert.equal(h.codexDraftKey,'');
  assert.equal(h.codexCommand,'');
  assert.equal(h.pendingCodexCreateId,'');
  assert.equal(h.codexNewTaskMode,false);
  assert.equal(h.codexImageGeneration,5);
  assert.equal(h.codexImages.length,0);
  assert.equal(h.codexImagePicking,false);
  h.restoreCodexDataCache({cacheSavedAt:0,cachedThreads:{}});
  assert.deepEqual(Object.keys(h.currentCodexUiState().cachedThreads),[]);
  h.restoreCodexDataCache({cacheSavedAt:Date.now(),cachedSnapshotJson:'',cachedThreads:{B:'b'},cachedThreadJson:''});
  assert.deepEqual(Object.keys(h.currentCodexUiState().cachedThreads),['B']);
}
assert(!source.includes('remote-${this.codexDetailVersion}-${message.id}'));
console.log('PASS: alias reconciliation, distinct replies, canceled timers, history reading, explicit bottom following, both chat layouts');
