const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = name => fs.readFileSync(path.join(__dirname, '../main/ets', name + '.ets'), 'utf8');
const compile = src => ts.transpileModule(src, {compilerOptions:{target:ts.ScriptTarget.ES2020}}).outputText;
const page = read('pages/Index');
const service = read('service/TaskNotificationService').replace(/^import .*$/gm,'')
  .replace('export default new TaskNotificationService();','this.Service=TaskNotificationService;');
const method = name => {
  const at = page.indexOf('  private ' + name + '(');
  assert(at >= 0);
  return page.slice(at, page.indexOf('\n  }',at)+4);
};
let cache = '', writes = 0, offline = false;
const publishes = [];
const store = {
  async get(){ return cache; },
  async put(key,value){ assert.equal(key,'seen'); cache=value; },
  async flush(){ writes++; }
};
const context = vm.createContext({
  preferences:{async getPreferences(){ if(offline) throw new Error('offline'); return store; }},
  remoteInputClient:{bridgeComputerKey:()=> 'pc-A'},
  notificationManager:{ SlotType:{},ContentType:{},async publish(request){publishes.push(request);} }
});
vm.runInContext(compile(service + '\nclass Page {'+
  ['notifyCodexTurn','codexTaskNotificationLabel','showInlineStudio'].map(method).join('\n')+
  '} this.Page=Page;'), context);
function start(){
  const app = new context.Service();
  app.createTaskWantAgent=async(threadId,code,questionId)=>({threadId,questionId});
  context.taskNotificationService=app;
  return app;
}
async function run(){
  let app=start();
  const h=Object.assign(new context.Page(),{getContext:()=>({}), selectedCodexTaskId:'visible',
    isCodexConversationOpen:true,readingForeground:true,mainSection:'codex',taskEngine:'codex',
    codexTasks:[{id:'visible',title:'任务名称'},{id:'another',title:'另一个项目'}],useTwoPaneCodexLayout:()=>false});
  h.notifyCodexTurn('visible','turn1',false);
  h.notifyCodexTurn('another','turn2',false);
  h.notifyCodexTurn('another','turn2',false);
  await app.turnTail;
  assert.equal(writes,2);
  assert.equal(publishes.length,1);
  assert.equal(publishes[0].content.normal.text,'另一个项目');
  assert.equal(publishes[0].wantAgent.threadId,'another');
  assert(!cache.includes('任务名称') && !cache.includes('another') && !cache.includes('pc-A'));
  app=start();
  h.readingForeground=false;
  h.notifyCodexTurn('visible','turn1',false);
  h.notifyCodexTurn('another','turn2',false);
  h.notifyCodexTurn('visible','',false);
  await app.turnTail;
  assert.equal(publishes.length,1,'cold restart or lack of identity must not alert');
  h.notifyCodexTurn('visible','turn3',true);
  await app.turnTail;
  assert.match(publishes.at(-1).content.normal.title,/失败/);
  h.readingForeground=true;
  h.isCodexConversationOpen=false;
  h.useTwoPaneCodexLayout=()=>true;
  h.notifyCodexTurn('visible','turn4',false);
  h.codexStudioBrowseTasks=true;
  h.notifyCodexTurn('visible','turn5',false);
  await app.turnTail;
  assert.equal(publishes.length,3,'wide conversation suppresses, task list does not');
  await app.publishTurn({},'pc-B','visible','turn5',false,'task',false);
  assert.equal(publishes.length,4,'separate computers remain independent');
  await app.publish('等待回答','请处理','question-id','visible','question-id');
  assert.equal(publishes.at(-1).wantAgent.questionId,'question-id');
  offline=true;
  await Promise.all([1,2].map(()=>app.publishTurn({},'pc-B','visible','x',false,'task',false)));
  assert.equal(publishes.length,6,'storage failure falls back to in-memory dedupe');
  offline=false;
  for(let i=0;i<300;i++) await app.publishTurn({},'pc-A','task','t'+i,false,'task',true);
  assert.equal(cache.split(',').length,256);
  console.log('PASS: named live notifications, visible thread, restart, privacy, storage failure and questions');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
