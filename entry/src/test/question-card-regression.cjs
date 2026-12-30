const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main');
const read = file => fs.readFileSync(path.join(root, file), 'utf8');
const compile = source => ts.transpileModule(source, {compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
}}).outputText;
const page = read('ets/pages/Index.ets');
function method(name) {
  const from = page.search(new RegExp(`  private (?:async )?${name}\\(`));
  assert(from >= 0, name);
  return page.slice(from, page.indexOf('\n  }', from) + 4);
}
const methods = ['isInlineCodexQuestion', 'visibleCodexQuestionCards', 'canReachCodexQuestion', 'desktopQuestionStatus',
  'codexAttentionQuestions', 'isSelectedCodexWaitingForAnswer', 'controlPhoneWait',
  'replaceCodexQuestion', 'addCodexQuestion', 'applyCodexQuestionSnapshot', 'focusRequestedCodexQuestion',
  'toggleCodexQuestion', 'hideCodexQuestion', 'chooseCodexQuestionAnswer', 'submitCodexQuestion', 'settleCodexQuestion',
  'closeCodexQuestionFromComputer','handleNotificationTaskOpen','preparePendingNotificationTask','openPendingNotificationTask'];
let sequence = 0;
const sent = [], retriesStopped = [], notifications = [], timers = new Map();
const context = vm.createContext({exports: {}, Date, codexFoldTiming: () => ({}),
  setTimeout: callback => {const id = ++sequence; timers.set(id, callback); return id;},
  clearTimeout: id => timers.delete(id),
  remoteInputClient: {createRequestId: () => 'answer-' + (++sequence),
    answerCodexQuestion: async (id, answers, requestId) => {sent.push({id, answers, requestId}); return true;},
    stopPendingGatewayRetry: id => retriesStopped.push(id),requestCodexSnapshot(){},requestCodexQueueSnapshot(){}},
  taskNotificationService: {publish: (...items) => notifications.push(items)}
});
vm.runInContext(compile(read('ets/model/CodexQuestionFlow.ets')), context);
Object.assign(context, context.exports);
const wire = read('ets/service/RemoteInputClient.ets');
function receiverMethod(name) {
  const start = wire.indexOf('  private ' + name + '(');
  assert(start >= 0, name);
  return wire.slice(start, wire.indexOf('\n  }', start) + 4);
}
context.CodexApprovalRequest = class {};
const wireMethods = ['handlePayload', 'acceptNativeQuestionSnapshot', 'parseCodexApproval', 'acceptApprovalVersion',
  'validApprovalRecords'];
vm.runInContext(compile('class Receiver {' + wireMethods.map(receiverMethod).join('\n') +
  '} globalThis.Receiver = Receiver;'), context);
vm.runInContext(compile(`class Page {${methods.map(method).join('\n')}} globalThis.Page = Page;`), context);
const request = (id, threadId = 't1') => ({id, threadId, method: context.CODEX_QUESTION_METHOD,
  questions: [{id:'q', question:'先测哪条连接？', options:[{label:'LAN'}, {label:'WAN'}], isSecret:false, isOther:false}]});
assert.match(page, /this\.buildCodexInlineQuestions\(\)[\s\S]{0,55}this\.buildCodexRemoteComposer\(\)/);
assert.match(read('ets/service/TaskNotificationService.ets'), /starlyQuestionId: questionId/);
assert.match(read('ets/entryability/EntryAbility.ets'), /openCodexTask\(threadId, questionId\)/);

(async () => {
  const p = Object.assign(new context.Page(), {selectedCodexTaskId:'t1', codexQuestionCards:[],
    isConnected:true, nativeQuestionAvailable:false, approvalAvailable:true, codexQuestionTimers:new Map(),
    codexCommand:'未提交的独立草稿', requestedQuestionId:'', requestedQuestionThread:'',
    getUIContext: () => ({animateTo: (_timing, change) => change()})});
  const id = 'native-question-test';
  p.applyCodexQuestionSnapshot([request(id), request('native-question-other','t2')], true, true);
  assert.deepEqual(Array.from(p.visibleCodexQuestionCards(), card => card.id),[id]);
  assert.equal(notifications[0][3], 't1');
  assert.equal(notifications[0][4], id, 'notification carries the exact question');
  assert(!notifications[0][1].includes('先测'));
  assert(!p.visibleCodexQuestionCards()[0].ready());
  p.chooseCodexQuestionAnswer(id, 'q', 'invalid');
  await p.submitCodexQuestion(id);
  assert.equal(sent.length, 0, 'reject arbitrary options');
  p.chooseCodexQuestionAnswer(id,'q','LAN');
  const revised = request(id);
  revised.questions[0].question = '选择另一个测试目标';
  revised.questions.push({...revised.questions[0],id:'secondary',question:'第二条连接'});
  const notified = notifications.length;
  p.applyCodexQuestionSnapshot([revised,request('native-question-other','t2')],true,true);
  const changed=p.visibleCodexQuestionCards()[0];
  assert.equal(changed.questions[0].question,'选择另一个测试目标');
  assert.equal(changed.value('q'),'','old selection cannot authorize a new prompt with identical labels');
  assert.equal(changed.formRevision,1);
  p.chooseCodexQuestionAnswer(id,'secondary','WAN');
  const reordered=JSON.parse(JSON.stringify(revised));
  reordered.questions.reverse();
  p.applyCodexQuestionSnapshot([reordered,request('native-question-other','t2')],true,true);
  const kept=p.visibleCodexQuestionCards()[0];
  assert.equal(kept.value('secondary'),'WAN','unchanged fields retain the answer by ID');
  assert.equal(kept.formRevision,2);
  p.applyCodexQuestionSnapshot([reordered,request('native-question-other','t2')],true,true);
  assert.equal(p.visibleCodexQuestionCards()[0],kept,'identical replay must not replace a folded or edited card');
  assert.equal(notifications.length,notified,'a form update is not another desktop question');
  p.applyCodexQuestionSnapshot([request(id),request('native-question-other','t2')],true,true);
  assert.equal(p.visibleCodexQuestionCards()[0].answers.length,0,'removed fields cannot be submitted');
  p.chooseCodexQuestionAnswer(id,'q','LAN');
  p.toggleCodexQuestion(id);
  assert(!p.visibleCodexQuestionCards()[0].expanded);
  p.requestedQuestionThread = 't1';
  p.requestedQuestionId = id;
  p.focusRequestedCodexQuestion();
  assert(p.visibleCodexQuestionCards()[0].expanded, 'notification reopens just the card');
  assert.equal(p.visibleCodexQuestionCards()[0].value('q'),'LAN');
  assert.equal(p.codexCommand,'未提交的独立草稿');
  assert.equal(sent.length,0,'select alone does not send');
  Object.assign(p,{taskEngine:'deepseek',mainSection:'codex',isCodexConversationOpen:false,
    showInlineStudio:()=>false,openRemoteCodexTask(thread){this.selectedCodexTaskId=thread;},
    startCodexAutoRefresh(){},scheduleCodexUiStateSave(){}});
  p.handleNotificationTaskOpen('t1',id);
  assert.equal(p.taskEngine,'codex','a Codex notification must leave the DeepSeek tab');
  assert.equal(p.visibleCodexQuestionCards()[0].value('q'),'LAN');
  p.activeConnectionTransport='gateway';
  p.selectedGatewayDeviceOnline=()=>false;
  await p.submitCodexQuestion(id);
  assert.equal(sent.length,0,'a connected relay is not proof the desktop can receive a reply');
  p.activeConnectionTransport='lan';
  await p.submitCodexQuestion(id);
  await p.submitCodexQuestion(id);
  assert.equal(sent.length,1,'rapid taps cannot re-send');
  p.applyCodexQuestionSnapshot([revised],true,true);
  assert.equal(p.visibleCodexQuestionCards()[0].phase,'submitting');
  assert.equal(p.visibleCodexQuestionCards()[0].questions.length,1,'submitted choices stay bound to the original prompt');
  p.applyCodexQuestionSnapshot([],true,true);
  assert.equal(p.visibleCodexQuestionCards()[0].phase,'submitting','snapshot removal does not imply our answer');
  timers.values().next().value();
  assert.equal(p.visibleCodexQuestionCards()[0].phase,'uncertain');
  assert.deepEqual(retriesStopped,[sent[0].requestId]);
  await p.submitCodexQuestion(id);
  assert.equal(sent.length,1);
  assert(!p.settleCodexQuestion('wrong-id','answered'));
  assert(p.settleCodexQuestion(sent[0].requestId,'answered'));
  assert.equal(p.visibleCodexQuestionCards().length,0,'confirmed receipts leave the composer');
  assert.equal(p.codexQuestionCards.find(card=>card.id===id).phase,'answered');
  p.applyCodexQuestionSnapshot([request(id)],true,true);
  assert.equal(p.visibleCodexQuestionCards().length,0,'the answer cannot be offered twice');
  assert.equal(p.codexCommand,'未提交的独立草稿');

  const replay = request('native-question-reconnected');
  p.applyCodexQuestionSnapshot([replay],true,true);
  p.applyCodexQuestionSnapshot([],false,true);
  p.chooseCodexQuestionAnswer(replay.id, 'q', 'LAN');
  await p.submitCodexQuestion(replay.id);
  assert.equal(sent.length,1,'cannot answer over an unverified new route');
  p.applyCodexQuestionSnapshot([],true,true);
  assert.equal(p.visibleCodexQuestionCards().length,0);
  p.applyCodexQuestionSnapshot([replay],true,true);
  assert.equal(p.visibleCodexQuestionCards()[0].phase,'pending','an authoritative replay can restore an unsent question');
  const secret = request('secret', 'private'); secret.questions[0].isSecret = true;
  p.addCodexQuestion(secret,true);
  assert.equal(p.codexQuestionCards.find(card=>card.id==='secret').questions.length,0);
  const component=read('ets/component/CodexQuestionCard.ets');
  const fields=component.slice(component.indexOf('questionFields(question:'),component.indexOf('ForEach(question.options'));
  assert(fields.includes('question.question')&&!fields.includes('this.card.questions.length > 1'),
    'even a single question needs a complete, scrollable prompt beyond the one-line title');
  const rx = Object.assign(new context.Receiver(), {
    priorNativeQuestionEpochs: new Set(), nativeQuestionEpoch:'', nativeQuestionRevision:0,
    listener:{onCodexApprovalSnapshot:(...args) => p.applyCodexQuestionSnapshot(...args)},
    recordResponseTiming(){}, pendingRequestOperations:new Map(), acceptApprovalVersion:()=>false,
    acceptQueueVersion:()=>false
  });
  const queue = {type:'codex_queue_snapshot', approvalsAvailable:true};
  // A delayed unavailable snapshot must not deactivate controls on a newer
  // service. Invalid approval rows must not cost a valid native/queue update.
  const received=[], nativeFrames=[];
  const gate=Object.assign(new context.Receiver(),{
    approvalEpoch:'',approvalRevision:0,priorApprovalEpochs:new Set(),nativeQuestionEpoch:'live',
    pendingRequestOperations:new Map(),recordResponseTiming(){},
    listener:{onCodexApprovalSnapshot:(items,ok)=>received.push([ok,items.length])},
    acceptNativeQuestionSnapshot:packet=>nativeFrames.push(packet)
  });
  const approval={approvalId:'active',approvalMethod:'item/commandExecution/requestApproval'};
  const normal={...queue,approvals:[approval],approvalEpoch:'server',approvalRevision:5};
  gate.handlePayload(normal);
  gate.handlePayload({...normal,approvalsAvailable:false,approvals:[],approvalRevision:4});
  for(const approvals of [undefined,null,'invalid',[null],[approval,approval],[{...approval,questions:[null]}]]){
    gate.handlePayload({...normal,approvals,approvalRevision:99,nativeQuestions:{epoch:'independent'}});
  }
  assert.equal(nativeFrames.length,6);
  assert.deepEqual(received,[[true,1]]);
  assert.equal(gate.approvalRevision,5);
  gate.handlePayload({...normal,approvalsAvailable:false,approvals:[],approvalRevision:6});
  gate.handlePayload({...normal,approvalRevision:7});
  assert.deepEqual(received,[[true,1],[false,0],[true,1]]);
  rx.handlePayload(queue);
  assert.match(p.desktopQuestionStatus(), /未开启或需更新/);
  rx.handlePayload({...queue, nativeQuestions:{epoch:'off',revision:0,enabled:false,available:false,questions:[]}});
  assert.equal(p.desktopQuestionStatus(),'电脑未开启监听');
  const snapshot = process.argv.includes('--wire') ? JSON.parse(fs.readFileSync(0, 'utf8')) :
    {epoch:'live',revision:1,available:true,questions:[{approvalId:'native-question-wire',threadId:'waiting',
      approvalMethod:context.CODEX_QUESTION_METHOD,isBlocking:true,questions:[{id:'link',question:'Which link?',
        options:[{label:'LAN'}, {label:'WAN'}]}]}]};
  const first=snapshot.questions[0];
  const second={...first,approvalId:'native-question-notified'};
  const frame={...snapshot,type:'codex_native_questions',questions:[first,second]};
  rx.handlePayload({...frame,revision:0,available:false,questions:[]});
  assert.match(p.desktopQuestionStatus(),/等待共享服务/);
  p.handleNotificationTaskOpen(first.threadId, second.approvalId);
  const count=notifications.length;
  rx.handlePayload(frame);
  assert.equal(p.desktopQuestionStatus(),'等待回答');
  const cards=p.visibleCodexQuestionCards();
  assert.equal(cards[0].id,second.approvalId,'the notification target must be visible first');
  assert(cards[0].expanded && !cards[1].expanded);
  assert.equal(cards[0].questions[0].options[1].label,'WAN');
  p.chooseCodexQuestionAnswer(second.approvalId,'link','WAN');
  rx.handlePayload({...queue,nativeQuestions:frame});
  rx.handlePayload({...frame,epoch:'off',questions:[]});
  rx.handlePayload({...frame,revision:0,questions:[]});
  rx.handlePayload({...frame,epoch:'invalid',questions:[null]});
  rx.handlePayload({...frame,revision:50,questions:null});
  rx.handlePayload({...frame,revision:52,questions:[first,first]});
  for(const malformed of [{id:'q'}, {id:'q',question:'bad',options:'not an array'},
      {id:'q',question:'bad',isSecret:true}, {id:'q',question:'bad',options:[{label:'a'},{label:'a'}]}]){
    rx.handlePayload({...frame,revision:53,questions:[{...first,questions:[malformed]}]});
  }
  assert.equal(rx.nativeQuestionRevision,frame.revision,'a malformed form must not consume the next real revision');
  assert.equal(notifications.length,count+2,'no extra notifications for stale or replayed snapshots');
  assert.equal(p.visibleCodexQuestionCards()[0].value('link'),'WAN');
  rx.handlePayload({...frame,revision:frame.revision+1,questions:[]});
  assert.equal(p.desktopQuestionStatus(),'监听就绪');
  assert.equal(p.visibleCodexQuestionCards().length,0,'closed cards must not occupy the composer');
  assert.equal(p.requestedQuestionId,'','a resolved notification may not keep stealing focus');
  p.handleNotificationTaskOpen(first.threadId,second.approvalId);
  assert.equal(p.visibleCodexQuestionCards().length,0,'a stale notification cannot reopen a closed receipt');
  rx.handlePayload(frame);
  assert.equal(p.visibleCodexQuestionCards().length,0,'old snapshots never revive resolved questions');
  assert.equal(sent.length,1,'closing on desktop does not submit a selected answer');
  const many = Array.from({length:8},(_,i)=>({...first,approvalId:'native-question-batch-'+i,threadId:'batch-'+i}));
  rx.handlePayload({...frame,revision:frame.revision+2,questions:many});
  assert.equal(p.codexAttentionQuestions().filter(card=>card.threadId.startsWith('batch-')).length,8);
  p.handleNotificationTaskOpen('batch-0',many[0].approvalId);
  assert(p.isSelectedCodexWaitingForAnswer());
  rx.handlePayload({...frame,revision:frame.revision+3,available:false,questions:[]});
  assert(p.isSelectedCodexWaitingForAnswer(),'transient outage must not close a pending form');
  rx.handlePayload({...queue,nativeQuestions:{epoch:'off-new',revision:0,enabled:false,available:false,questions:[]}});
  assert(!p.isSelectedCodexWaitingForAnswer(),'an explicitly disabled observer cannot leave a task waiting forever');
  assert.equal(p.requestedQuestionId,'');
  assert.equal(p.codexCommand,'未提交的独立草稿');
  p.isConnected=false;
  p.handleNotificationTaskOpen('t1',replay.id);
  p.taskEngine='deepseek';
  p.isConnected=true;
  p.openPendingNotificationTask();
  assert.equal(p.taskEngine,'codex','reconnect honors the queued Codex notification');
  const desk = {...first, approvalId:'native-question-async-test', threadId:'t1', turnId:'turn',
    questionSource:'desktop-async', isBlocking:false, canReply:false};
  const deskFrame = {...frame, epoch:'desktop', revision:1, questions:[desk]};
  rx.handlePayload(deskFrame);
  p.handleNotificationTaskOpen('t1',desk.approvalId);
  assert.equal(p.visibleCodexQuestionCards()[0].id,desk.approvalId);
  assert.equal(p.desktopQuestionStatus(),'桌面提问 · 暂不能回传');
  assert(!p.isSelectedCodexWaitingForAnswer(),'a non-blocking question does not pause the task');
  p.chooseCodexQuestionAnswer(desk.approvalId,'link','WAN');
  await p.submitCodexQuestion(desk.approvalId);
  assert.equal(sent.length,1,'desktop-only answers cannot be put in the ordinary queue');
  p.hideCodexQuestion(desk.approvalId);
  rx.handlePayload(deskFrame);
  assert.equal(p.visibleCodexQuestionCards().length,0,'refresh does not unhide a question');
  assert(p.codexAttentionQuestions().some(c=>c.id===desk.approvalId),'hiding is local, not rejection');
  p.handleNotificationTaskOpen('t1',desk.approvalId);
  assert.equal(p.visibleCodexQuestionCards()[0].value('link'),'WAN');
  assert(p.visibleCodexQuestionCards()[0].expanded);
  rx.handlePayload({...deskFrame, revision:2, questions:[{...desk, canReply:true}]});
  assert.equal(p.desktopQuestionStatus(),'桌面提问可回答');
  assert.equal(p.visibleCodexQuestionCards()[0].value('link'),'WAN');
  assert.equal(sent.length,1,'reconnection must not submit an answer automatically');
  rx.handlePayload({...deskFrame, revision:4, questions:[{...desk,questionSource:'other'}]});
  rx.handlePayload({...deskFrame, revision:3, questions:[]});
  assert.equal(p.visibleCodexQuestionCards().length,0,'PC answer dismisses the form');
  rx.handlePayload(deskFrame);
  assert.equal(p.visibleCodexQuestionCards().length,0);
  const live={...desk,approvalId:'native-question-async-live',canReply:true};
  const blocking={...first,threadId:'t1',approvalId:'native-question-blocking'};
  const both={...deskFrame,revision:5,questions:[live,blocking],sharedAvailable:true,desktopAvailable:true};
  rx.handlePayload(both);
  p.chooseCodexQuestionAnswer(live.approvalId,'link','LAN');
  p.chooseCodexQuestionAnswer(blocking.approvalId,'link','WAN');
  rx.handlePayload({...both,revision:6,sharedAvailable:false,questions:[{...live,canReply:false}]});
  assert.equal(p.visibleCodexQuestionCards().length,2);
  await p.submitCodexQuestion(blocking.approvalId);
  rx.handlePayload({...both,revision:7,desktopAvailable:false,questions:[blocking]});
  assert.equal(p.visibleCodexQuestionCards().length,2);
  await p.submitCodexQuestion(live.approvalId);
  assert.equal(sent.length,1,'partial snapshots cannot enable a missing reply channel');
  rx.handlePayload({...both,revision:8});
  assert.equal(p.visibleCodexQuestionCards()[0].value('link'),'LAN');
  assert.equal(p.visibleCodexQuestionCards()[1].value('link'),'WAN');
  await Promise.all([p.submitCodexQuestion(live.approvalId),p.submitCodexQuestion(live.approvalId)]);
  assert.equal(sent.length,2);
  assert.equal(sent[1].id,live.approvalId);
  assert(p.settleCodexQuestion(sent[1].requestId,'answered'));
  rx.handlePayload({...both,revision:9,questions:[]});
  assert.equal(p.visibleCodexQuestionCards().length,0);
  const owned={...live,approvalId:'native-question-async-owned',replyRoute:'bridge'};
  rx.handlePayload({...both,revision:10,sharedAvailable:false,questions:[owned]});
  assert.equal(p.desktopQuestionStatus(),'桌面提问可回答');
  assert(p.canReachCodexQuestion(p.visibleCodexQuestionCards()[0]));
  rx.handlePayload({...both,revision:11,questions:[{...owned,replyRoute:'other'}]});
  assert.equal(rx.nativeQuestionRevision,10);
  p.chooseCodexQuestionAnswer(owned.approvalId,'link','LAN');
  await p.submitCodexQuestion(owned.approvalId);
  assert.equal(sent.length,3);
  assert.equal(sent[2].id,owned.approvalId);
  assert(p.settleCodexQuestion(sent[2].requestId,'answered'));
  assert.equal(p.visibleCodexQuestionCards().length,0);
  const seen = [];
  context.CodexWireMessage = class {};
  rx.createRequestId=()=>'receipt';
  rx.enqueueCodexRequest=async m=> {seen.push(m);return true;};
  const direct={...owned,phoneFirst:true,approvalId:'native-question-async-first-'+'e'.repeat(32)};
  const offer={...both,revision:12,sharedAvailable:false,questions:[direct]};
  rx.handlePayload({...offer,questions:[{...direct,replyRoute:'shared'}]});
  assert.equal(seen.length,0);
  rx.handlePayload(offer);
  rx.handlePayload(offer);
  assert.equal(seen.length,1);
  assert.equal(seen[0].type,'codex_question_seen');
  assert.equal(seen[0].waitMinutes,2);
  assert.equal(seen[0].approvalId,direct.approvalId);
  assert.equal(sent.length,3,'automatic receipt never answers');
  assert.equal(p.desktopQuestionStatus(),'手机优先 · 等待回答');
  p.chooseCodexQuestionAnswer(direct.approvalId,'link','WAN');
  await Promise.all([p.submitCodexQuestion(direct.approvalId),p.submitCodexQuestion(direct.approvalId)]);
  assert.equal(sent.length,4);
  assert.equal(sent[3].id,direct.approvalId);
  assert(p.settleCodexQuestion(sent[3].requestId,'answered'));
  rx.handlePayload({...offer,revision:13,questions:[]});
  assert.equal(p.visibleCodexQuestionCards().length,0);
  rx.phoneWaitMinutes=0;
  const active={...direct,approvalId:'native-question-async-first-'+'c'.repeat(32)};
  rx.handlePayload({...offer,revision:14,questions:[{...active,waitToken:'',waitRemainingMs:0}]});
  assert.equal(seen[1].waitMinutes,0);
  const timed={...active,waitToken:'a'.repeat(32),waitRemainingMs:120000};
  rx.handlePayload({...offer,revision:15,questions:[timed]});
  assert.equal(seen.length,2,'no acknowledgement loop');
  p.chooseCodexQuestionAnswer(active.approvalId,'link','WAN');
  const waitCard=p.visibleCodexQuestionCards()[0];
  assert.equal(waitCard.waitLabel(waitCard.waitUntil-120000),'02:00');
  assert.equal(waitCard.waitLabel(waitCard.waitUntil-1),'00:01');
  assert(waitCard.waitExpired(waitCard.waitUntil));
  const controls=[];
  context.remoteInputClient.controlPhoneQuestion=async (...args)=>{controls.push(args);return true;};
  assert(await p.controlPhoneWait(active.approvalId,timed.waitToken,'extend'));
  const next={...active,waitToken:'b'.repeat(32),waitRemainingMs:420000};
  rx.handlePayload({...offer,revision:16,questions:[next]});
  assert(!await p.controlPhoneWait(active.approvalId,timed.waitToken,'desktop'));
  assert.equal(p.visibleCodexQuestionCards()[0].value('link'),'WAN');
  rx.handlePayload({...offer,revision:17,questions:[{...next,waitRemainingMs:-2}]});
  assert.equal(rx.nativeQuestionRevision,16);
  rx.handlePayload({...offer,revision:17,questions:[{...next,waitRemainingMs:-1}]});
  assert.equal(p.visibleCodexQuestionCards()[0].waitLabel(Date.now()),'始终等待手机回答');
  assert(await p.controlPhoneWait(active.approvalId,next.waitToken,'desktop'));
  assert.deepEqual(controls.map(c=>c[2]),['extend','desktop']);
  assert.equal(sent.length,4,'hand-off never sends selected answer');
  rx.handlePayload({...offer,revision:18,available:false,desktopAvailable:false,questions:[]});
  assert.equal(p.visibleCodexQuestionCards().length,0);
  assert.equal(p.codexCommand,'未提交的独立草稿');
  console.log('PASS: exact notification route, isolated draft, independent selection, reply confirmation and no replay');
})().catch(error => { console.error(error); process.exitCode = 1; });
