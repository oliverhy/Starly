const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const page = fs.readFileSync(path.resolve(__dirname, '../main/ets/pages/Index.ets'), 'utf8');
const client = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
function extract(source, name) {
  const start = source.search(new RegExp(`  private (?:async )?${name}\\(`));
  assert(start >= 0, name);
  const rest = source.slice(start + 1);
  const offset = rest.search(/\n  (?:(?:private|public|protected)\s+|(?:async\s+)?[A-Za-z_$][\w$]*\s*\(|@Builder)/);
  const classOffset = source.slice(start).search(/\n}\r?\n/);
  const next = offset < 0 ? source.length : start + 1 + offset;
  const end = classOffset < 0 ? next : Math.min(next, start + classOffset);
  return source.slice(start, end);
}
const methods = ['addCodexApproval', 'showNextApproval', 'applyCodexApprovalSnapshot',
  'beginApprovalSubmission', 'canRespondToApproval', 'suspendApprovalInteraction',
  'finishApproval', 'markApprovalDecisionUncertain', 'submitApprovalDecision',
  'approvalIsQuestion', 'isInlineCodexQuestion', 'activeCodexQuestions', 'codexAnswerValue', 'setCodexAnswer',
  'canSubmitCodexAnswers', 'submitCodexAnswers'];
const compiled = ts.transpileModule(`class Page {${methods.map(name => extract(page, name)).join('\n')}}\n` +
  `class Client {${extract(client, 'acceptApprovalVersion')}}`, { compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText;
let lastTimer = null, notifications = 0;
const context = {
  CODEX_QUESTION_METHOD: 'item/tool/requestUserInput',
  setTimeout: fn => { lastTimer = fn; return 1; }, clearTimeout() {},
  taskNotificationService: { publish() { notifications++; } },
  CodexInputAnswer: class { constructor() { this.questionId = ''; this.value = ''; } },
  remoteInputClient: { createRequestId: () => 'req-1', decideCodexApproval: async () => true,
    stopPendingGatewayRetry() {},
    answerCodexQuestion: async (_id, answers) => { context.sentAnswers = answers; return true; } }
};
vm.createContext(context);
vm.runInContext(compiled + ';this.Page=Page;this.Client=Client;', context);

(async () => {
  const p = new context.Page();
  Object.assign(p, { approvalQueue: [], approvalId: '', approvalAvailable: true, isConnected: true,
    approvalSubmitting: false, approvalUncertain: false, approvalSecondConfirm: false,
    approvalDecisionTimer: -1, approvalPendingRequestId: '', approvalPendingApprovalId: '',
    approvalUncertainIds: new Set(), dismissedApprovalIds: new Set(),
    clearApprovalSecondConfirmTimer() {} });
  const one = { id: 'one', highRisk: false, threadId: 't1', method: 'commandExecution' };
  const two = { id: 'two', highRisk: false, threadId: 't2', method: 'commandExecution' };
  p.addCodexApproval(one, true);
  p.addCodexApproval(two, true);
  p.addCodexApproval(one, true);
  assert.equal(p.approvalQueue.length, 2, 'distinct approvals queue; duplicates do not');
  assert.equal(p.approvalId, 'one');
  assert.equal(notifications, 2);
  await p.submitApprovalDecision('accept');
  assert.equal(p.approvalId, 'one', 'sending does not claim PC acknowledgement');
  assert.equal(p.approvalSubmitting, true);
  lastTimer();
  assert.equal(p.approvalUncertain, true, 'timeout is uncertain, not success');
  p.applyCodexApprovalSnapshot([two], true);
  assert.equal(p.approvalId, 'one', 'uncertain approval remains until checked');
  p.finishApproval('one', true);
  assert.equal(p.approvalId, 'two', 'second approval remains available');
  p.finishApproval('two', true);
  assert.equal(p.approvalId, '');
  const question = { id: 'q1', question: 'Choose', options: [{ label: 'A' }], isOther: false, isSecret: false };
  p.addCodexApproval({ id: 'question', highRisk: false, threadId: 't1',
    method: 'item/tool/requestUserInput', isBlocking: false, questions: [question] }, false);
  assert.equal(p.canSubmitCodexAnswers(), false);
  p.setCodexAnswer('q1', 'A');
  assert.equal(p.canSubmitCodexAnswers(), true);
  await p.submitCodexAnswers();
  assert.equal(context.sentAnswers[0].value, 'A');
  assert.equal(p.approvalId, 'question', 'answer is retained until acknowledgement');
  p.finishApproval('question', true);
  p.addCodexApproval({ id: 'secret', highRisk: false, threadId: 't1',
    method: 'item/tool/requestUserInput', isBlocking: false, questions: [{ ...question, isSecret: true }] }, false);
  p.setCodexAnswer('q1', 'A');
  assert.equal(p.canSubmitCodexAnswers(), false, 'secret prompts cannot be answered remotely');
  p.finishApproval('secret', true);
  const risk = {...one,id:'risk',command:'change setting',highRisk:true};
  p.addCodexApproval(risk, false);
  p.approvalSecondConfirm = true;
  p.applyCodexApprovalSnapshot([{...risk}, {...two,id:'other'}],true);
  assert.equal(p.approvalSecondConfirm,true,'an unchanged active approval keeps its confirmation');
  p.applyCodexApprovalSnapshot([{...risk,command:'changed'}, {...two,id:'other'}],true);
  assert.equal(p.approvalSecondConfirm,false,'a new command must not inherit the old confirmation');
  let sent = 0, resolveFirst;
  context.remoteInputClient.createRequestId = () => 'wait-' + sent;
  context.remoteInputClient.decideCodexApproval = () => { sent++; return new Promise(resolve => { resolveFirst = resolve; }); };
  await p.submitApprovalDecision('accept');
  assert.equal(sent,0,'high-risk approval requires the second step');
  p.activeConnectionTransport='gateway';
  p.selectedGatewayDeviceOnline=()=>false;
  await p.submitApprovalDecision('decline');
  assert.equal(sent,0,'a connected gateway cannot receive decisions for an offline PC');
  p.activeConnectionTransport='lan';
  lastTimer=null;
  const inFlight=p.submitApprovalDecision('decline');
  assert.equal(sent,1);
  assert.equal(typeof lastTimer,'function','lost native callback must not bypass the timeout');
  const oldTimer=lastTimer;
  await p.submitApprovalDecision('decline');
  assert.equal(sent,1);
  oldTimer();
  assert.equal(p.approvalSubmitting,false);
  assert.equal(p.approvalUncertain,true);
  p.finishApproval('risk', true);
  assert.equal(p.approvalId,'other');
  context.remoteInputClient.decideCodexApproval=async()=>{sent++;return true;};
  await p.submitApprovalDecision('accept');
  resolveFirst(false);
  await inFlight;
  oldTimer();
  assert.equal(p.approvalSubmitting,true,'old callback and timer cannot change a later decision');
  p.applyCodexApprovalSnapshot([],false);
  assert.equal(p.approvalSubmitting,false);
  assert.equal(p.approvalUncertain,true);
  p.finishApproval('other',true);
  const form={id:'typed',threadId:'t',method:'item/tool/requestUserInput',isBlocking:false,questions:[question]};
  p.addCodexApproval(form,false);
  p.setCodexAnswer('q1','wrong');
  assert.equal(p.canSubmitCodexAnswers(),false);
  p.setCodexAnswer('q1','A');
  p.applyCodexApprovalSnapshot([{...form}],true);
  assert.equal(p.canSubmitCodexAnswers(),true);
  p.applyCodexApprovalSnapshot([{...form, questions:[{...question,question:'Different form'}]}],true);
  assert.equal(p.canSubmitCodexAnswers(),false,'same id with a changed question needs a new answer');
  p.setCodexAnswer('q1','A');
  lastTimer=null;
  context.remoteInputClient.answerCodexQuestion=()=>new Promise(()=>{});
  p.submitCodexAnswers();
  p.setCodexAnswer('q1','B');
  assert.equal(p.codexAnswerValue('q1'),'A','freeze submitted answers');
  lastTimer();
  assert.equal(p.approvalUncertain,true,'lost question callback is also bounded');

  const c = new context.Client();
  let recoveries = 0;
  Object.assign(c, { approvalEpoch: '', approvalRevision: 0, priorApprovalEpochs: new Set(),
    requestCodexQueueSnapshot: async () => { recoveries++; return true; } });
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'a', approvalRevision: 1}, false), false);
  assert.equal(recoveries, 1, 'unknown epoch requests a fresh snapshot');
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'a', approvalRevision: 2}, true), true);
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'a', approvalRevision: 1}, false), false);
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'a', approvalRevision: 3}, false), true);
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'a', approvalRevision: 2}, true), false);
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'a', approvalRevision: 5}, false), true);
  assert.equal(recoveries, 2, 'out-of-order approval events request a complete snapshot');
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'b', approvalRevision: 1}, true), true);
  assert.equal(c.acceptApprovalVersion({approvalEpoch: 'a', approvalRevision: 4}, true), false);
  const retired=recoveries;
  assert.equal(c.acceptApprovalVersion({approvalEpoch:'a',approvalRevision:5},false),false);
  assert.equal(recoveries,retired,'retired events must not trigger a snapshot storm');
  for(const packet of [{},{approvalRevision:11},{approvalEpoch:'b'},{approvalEpoch:' '},
      ...[-1,0.5,NaN,Infinity,'9',false,null,2**53].map(approvalRevision=>({approvalEpoch:'b',approvalRevision}))]){
    assert.equal(c.acceptApprovalVersion(packet,true),false,'incomplete metadata must not poison active approval state');
  }
  assert.equal(c.approvalRevision,1);
  assert.equal(c.approvalEpoch,'b');
  assert.equal(c.acceptApprovalVersion({approvalEpoch:'b',approvalRevision:2},true),true);
  const legacy=Object.assign(new context.Client(),{approvalEpoch:'',approvalRevision:0,priorApprovalEpochs:new Set()});
  assert.equal(legacy.acceptApprovalVersion({},true),true,'legacy Bridge remains supported');
  console.log('PASS: approval queue, uncertain acknowledgement, stale snapshots and epoch isolation');
})().catch(error => { console.error(error); process.exitCode = 1; });
