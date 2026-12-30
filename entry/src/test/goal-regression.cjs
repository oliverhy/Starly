const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const root = path.resolve(__dirname, '../main/ets');
const page = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const wire = fs.readFileSync(path.join(root, 'service/RemoteInputClient.ets'), 'utf8');
function extract(source, name) {
  const re = new RegExp(`  private (?:async )?${name}\\(`);
  const start = source.search(re);
  assert(start >= 0, name);
  const end = source.indexOf('\n  private ', start + 1);
  return source.slice(start, end);
}
const compile = source => ts.transpileModule(source, {
  compilerOptions: {target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS}
}).outputText;
let sent = [];
const context = { exports: {}, console, setTimeout, clearTimeout, Date,
  remoteInputClient: {createRequestId: () => 'goal-request', changeCodexGoal: async (...args) => {
    sent.push(args); return true;
  }} };
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexModels.ets'), 'utf8')), context);
const methods = ['cloneCodexGoal', 'beginCodexGoalEdit', 'finishCodexGoalRequest',
  'submitCodexGoalAction', 'applySyncedCodexGoal', 'applyCodexThreadDetail'];
vm.runInContext(compile(`class Harness { ${methods.map(n => extract(page,n)).join('\n')} }`) + ';this.Harness=Harness;', context);
const h = new context.Harness();
Object.assign(h, {selectedCodexTaskId: 'thread', selectedCodexGoal: context.exports.parseCodexThread({goal:{
  goalId: 'goal', objective:'old', status:'active', tokenBudget:200, updatedAt:2000}}).goal,
  isConnected:true, codexGoalBusy:false, codexGoalActionTimer:-1, codexThreadCaches:{},
  selectedCodexMessages:[{text:'keep chat'}], scheduleCodexUiStateSave: () => {} });
h.beginCodexGoalEdit();
assert.equal(h.codexGoalObjectiveDraft,'old');
assert.equal(h.codexGoalBudgetDraft,'200');
h.applySyncedCodexGoal({...h.selectedCodexGoal, updatedAt:1000, status:'paused'});
assert.equal(h.selectedCodexGoal.status,'active','stale details cannot undo goal controls');
const initialGoal=h.selectedCodexGoal;
h.codexGoalExpanded=true;
h.applySyncedCodexGoal({...initialGoal});
assert.equal(h.selectedCodexGoal,initialGoal,'a token-only push should not recreate the goal panel');
h.applySyncedCodexGoal({...initialGoal,tokensUsed:15});
assert.equal(h.selectedCodexGoal.tokensUsed,15,'usage may change within one timestamp');
assert.equal(h.codexGoalExpanded,true);
assert.equal(h.codexGoalEditing,true);
(async () => {
  h.codexGoalBudgetDraft='1.5'; await h.submitCodexGoalAction('edit'); assert.equal(sent.length,0);
  h.codexGoalBudgetDraft=''; h.codexGoalObjectiveDraft='new';
  await h.submitCodexGoalAction('edit');
  assert.equal(sent[0][2].objective,'old','edits carry original objective for conflict detection');
  assert.equal(sent[0][4],null,'empty budget is unlimited');
  assert.equal(h.codexGoalBusy,true);
  h.applyCodexThreadDetail({id:'thread',updateMode:'goal',goal:{...h.selectedCodexGoal,
    objective:'new', updatedAt:3000,status:'paused'}}, 'goal-request');
  assert.equal(h.codexGoalBusy,false); assert.equal(h.codexGoalEditing,false);
  assert.equal(h.selectedCodexMessages[0].text,'keep chat','goal response cannot erase messages');
  assert.equal(h.selectedCodexGoal.status,'paused');
  h.applyCodexThreadDetail({id:'thread',updateMode:'goal',goal:{goalId:'',updatedAt:4000}},'');
  assert.equal(h.codexGoalExpanded,false,'removing a goal should also close its detail panel');
  h.applySyncedCodexGoal({goalId:'',updatedAt:0});
  h.applySyncedCodexGoal({goalId:'old',updatedAt:3000});
  assert.equal(h.selectedCodexGoal.goalId,'','cleared goal must not be restored by stale data');
  vm.runInContext(compile(`class Wire { ${extract(wire,'handlePayload')} }`)+';this.Wire=Wire;',context);
  let detail;
  const c = new context.Wire();
  Object.assign(c,{pendingRequestOperations:new Map([['request','codex_goal_update']]),
    recordResponseTiming:()=>{},listener:{onCodexThread(value){detail=value;}}});
  c.handlePayload({type:'codex_goal',id:'request',threadId:'thread',goal:{goalId:'goal',status:'paused'}});
  assert.equal(detail.id,'thread'); assert.equal(detail.updateMode,'goal');
  assert.equal(c.pendingRequestOperations.size,0);
  assert(page.includes("Button(this.selectedCodexGoal.status === 'complete' ? '修改为新目标' : '修改')"));
  console.log('PASS: goal editing, budget validation, correlated confirmation, stale rejection, clear handling and chat preservation');
})().catch(error=>{console.error(error);process.exitCode=1;});
