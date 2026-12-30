const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = name => fs.readFileSync(path.resolve(__dirname, '../main/ets', name + '.ets'), 'utf8');
const client = read('service/RemoteInputClient');
const panel = read('component/NativeQueueControl');
const page = read('pages/Index');
const compile = source => ts.transpileModule(source, {compilerOptions:{
  module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2020
}}).outputText;
const timers = new Map();
let timer = 0;
const ctx = vm.createContext({exports:{}, console,
  setTimeout(fn) {timers.set(++timer,fn); return timer;}, clearTimeout(id) {timers.delete(id);}});
vm.runInContext(compile(read('model/NativeQueueSettings')),ctx);
Object.assign(ctx,ctx.exports);
function method(src, name) {
  const pos = src.search(new RegExp('^  (?:private )?(?:async )?' + name + '\\(', 'm'));
  assert(pos >= 0, name);
  return src.slice(pos, src.indexOf('\n  }', pos) + 4);
}
const methods = ['nativeSettings','handlePayload','canSharePhoneDisplayName','resetCodexMetrics'];
vm.runInContext(compile('class CodexWireMessage {}\nclass Remote {' +
  methods.map(key=>method(client,key)).join('\n')+'}\nthis.Remote=Remote;'),ctx);
const actions=['exchange','allowApply','clearConsent','retire','aboutToDisappear','stage','hasPending','filteredModels'];
vm.runInContext(compile('class Control {'+actions.map(key=>method(panel,key)).join('\n')+
  '}\nthis.Control=Control;'),ctx);
const request = {type:'codex_native_settings',operation:'codex_native_settings_get',threadId:'T',syncSession:'S',
  ticket:'a'.repeat(32),queued:true,temporary:false,model:'sol',effort:'low',serviceTier:'priority',
  models:[{model:'sol',displayName:'Sol',efforts:['low','high','persistent'],defaultEffort:'low',
    tiers:['default','priority','ultrafast']},
    {model:'astra',efforts:['medium','max'],defaultEffort:'medium',tiers:['default','priority']}]};
const view=ctx.parseNativeSettings(request,false);
assert.equal(view.models.length,2);
assert.deepEqual(Array.from(view.models[0].efforts),['low','high']);
assert.equal(ctx.nativeSpeedKey('ultra'),'');
assert.equal(ctx.nativeSpeedName('priority'),'快速');
assert.equal(ctx.nativeSpeedName('ultrafast'),'超快');
assert.equal(ctx.nativeSpeedName(''),'待同步');
assert.equal(ctx.nativeChangeAllowed(view,ctx.nativeDraft(view)),false);
const draft=ctx.selectNativeModel(view,view.models[1]);
assert.equal(draft.serviceTier,'default');
assert.equal(draft.effort,'medium');
assert(ctx.nativeChangeAllowed(view,draft));
assert(!ctx.nativeChangeAllowed(view,{...draft,serviceTier:'ultrafast'}));
assert(!ctx.nativeChangeAllowed(view,{...draft,effort:'low'}));
assert(!ctx.nativeChangeAllowed(view,{...draft,serviceTier:''}));
const unknown=ctx.parseNativeSettings({...request,serviceTier:''},false);
assert(ctx.nativeChangeAllowed(unknown,{...ctx.nativeDraft(unknown),effort:'high'}));
const temporary=ctx.parseNativeSettings({...request,temporary:true,queued:false},false);
const readOnly=ctx.parseNativeSettings({...request,readOnly:'电脑占用',ticket:undefined},false);
assert.equal(readOnly.readOnly,'电脑占用');
assert.equal(readOnly.models.length,2);
assert(ctx.nativeSelectionChanged(readOnly,draft));
assert(!ctx.nativeSelectionChanged(readOnly,{...draft,effort:'low'}));
assert.equal(ctx.parseNativeSettings({...request,readOnly:'旧版',ticket:undefined,models:undefined},false).models.length,0);
assert(ctx.parseNativeSettings({...request,readOnly:'不能用于后台消息',ticket:undefined,queueId:'q'},false).error);
assert(!ctx.nativeChangeAllowed(readOnly,draft));
vm.runInContext(compile('class DraftPage {'+['nativeTurnDraft','updateNativeTurnDraft','nativeSendBlocked']
  .map(key=>method(page,key)).join('\n')+'} this.DraftPage=DraftPage;'),ctx);
function testDraftScope(){
  let computer='pc1', saved='';
  ctx.remoteInputClient={bridgeComputerKey:()=>computer};
  ctx.codexUiStateStore={saveNativeDrafts:async(_,raw)=>{saved=raw;}};
  const h=Object.assign(new ctx.DraftPage(),{selectedCodexTaskId:'T',nativeReviewRequest:0,
    nativeTurnDrafts:[],getContext:()=>({}),setCodexComposerFeedback(id,message){this.message=message;}});
  assert(h.updateNativeTurnDraft('pc1','T',{...draft,ticket:'secret',temporary:true}));
  assert(!saved.includes('secret') && !saved.includes('temporary'));
  assert(h.nativeSendBlocked());
  assert.equal(h.nativeReviewRequest,1);
  assert.match(h.message,/未发送/);
  h.nativeTurnDrafts=ctx.readNativeDrafts(saved);
  assert.equal(h.nativeTurnDraft().model,'astra');
  h.selectedCodexTaskId='U';
  assert(!h.nativeSendBlocked());
  assert(!h.updateNativeTurnDraft('pc1','T'));
  h.selectedCodexTaskId='T';
  computer='pc2';
  assert(!h.nativeSendBlocked());
  assert(!h.updateNativeTurnDraft('pc1','T'));
  assert(h.updateNativeTurnDraft('pc2','T',view));
  assert(h.nativeSendBlocked());
  computer='pc1';
  assert.equal(h.nativeTurnDraft().model,'astra');
  assert(h.updateNativeTurnDraft('pc1','T'));
  assert(!h.nativeSendBlocked());
  assert.equal(h.nativeTurnDrafts.length,1);
  assert.equal(ctx.readNativeDrafts('[{"ticket":"secret"}]').length,0);
  assert.equal(ctx.readNativeDrafts('bad').length,0);
}
assert(temporary.temporary && !temporary.queued);
for (const invalid of [{models:[]},{models:[{}]},{models:Array(101).fill({})},{ticket:''},
  {temporary:true},{temporary:1},{readOnly:'occupied'},{temporary:undefined},
  {serviceTier:'bad'},{threadId:''},{queued:'false'},{models:[null]},{effort:null}]) {
  assert(ctx.parseNativeSettings({...request,...invalid},false).error);
}
const sent=[],stopped=[];
const h=Object.assign(new ctx.Remote(),{activeTransport:'lan',connected:true,watchedThreadId:'T',
  wireSession:'S',nativeSettingsEnabled:true,currentConfig:{deviceId:'phone'},routeGeneration:1,gatewayReadEpoch:0,
  sendObject:async frame=>{sent.push(frame);return true;},createRequestId:()=> 'id'+(sent.length+1),
  stopPendingGatewayRetry(id){stopped.push(id);}});
const deliver=(reply,route=h.activeTransport)=>h.handlePayload({id:sent.at(-1).id,...reply},route);
const applied={...request,operation:'codex_native_settings_apply',applied:true,...draft};
async function testPanel() {
  const changes=[],calls=[];
  let finish;
  ctx.remoteInputClient={nativeSettings(...args) {
    calls.push(args);
    return new Promise(resolve=>{finish=resolve;});
  }};
  const saved=[];
  const control=Object.assign(new ctx.Control(),{threadId:'T',view:temporary,draft,
    computer:'PC',pending:new ctx.NativeTurnDraft(),onDraft:(pc,thread,value)=>{saved.push([pc,thread,value]);return true;},
    generation:0,visible:true,busy:'',choosingModel:false,onApplied:result=>changes.push(result)});
  assert(!control.allowApply());
  control.temporaryConfirmed=true;
  assert(control.allowApply());
  const old=control.exchange(true);
  const oldFinish=finish;
  await control.exchange(true);
  assert.equal(calls.length,1);
  assert.equal(calls[0][4],true);
  control.aboutToDisappear();
  assert(!control.temporaryConfirmed);
  control.threadId='new';
  control.visible=true;
  const current=control.exchange(false);
  finish({...readOnly,threadId:'new',readOnly:'occupied'});
  await current;
  // Resolve the previous call after a new task already rendered its panel.
  oldFinish({applied:true,threadId:'T'});
  await old;
  assert.equal(control.view.threadId,'new');
  assert.equal(control.visible,true);
  assert.deepEqual(changes,[]);
  assert.equal(saved.length,1,'late reply must not clear another selection');
  assert.equal(saved[0][2].model,'astra');
  control.search='SOL';
  assert.equal(control.filteredModels()[0].model,'sol');
  control.pending={...draft,computer:'PC',threadId:'T'};
  assert(!control.hasPending());
  control.threadId='T';
  assert(control.hasPending());
  const restore=control.exchange(false);
  finish(readOnly);
  await restore;
  assert.equal(control.draft.model,'astra');
  assert(!control.allowApply());
  assert.equal(control.draft.ticket,undefined);
  control.view=view;
  control.draft=draft;
  assert(!control.allowApply());
  control.queuedConfirmed=true;
  assert(control.allowApply());
  const edit=control.exchange(true);
  finish(applied);
  await edit;
  assert.equal(changes.length,1);
  assert.equal(saved.at(-1)[2],undefined);
  assert(!control.queuedConfirmed && !control.visible && !control.busy);
}
async function run(){
  const loading=h.nativeSettings('T');
  assert.equal(sent[0].type,'codex_native_settings_get');
  deliver(request,'webrtc');
  deliver({...request,id:'old'});
  assert.equal(timers.size,1);
  deliver(request);
  const opened=await loading;
  assert.equal(opened.model,'sol');
  assert.equal(opened.connectionScope,'1:0:S');
  view.connectionScope=temporary.connectionScope=opened.connectionScope;
  assert.equal(timers.size,0);
  assert((await h.nativeSettings('T',view,draft,false)).error);
  assert.equal(sent.length,1);
  const applying=h.nativeSettings('T',view,draft,true);
  assert((await h.nativeSettings('T',view,draft,true)).error);
  assert.equal(sent.length,2);
  assert.equal(sent[1].type,'codex_native_settings_apply');
  assert.equal(sent[1].ticket,view.ticket);
  assert.equal(sent[1].confirmQueued,true);
  assert.equal(sent[1].model,'astra');
  deliver(applied);
  assert((await applying).applied);
  assert.deepEqual(stopped,['id1','id2']);
  assert((await h.nativeSettings('T',temporary,draft)).error);
  assert((await h.nativeSettings('T',view,draft,true,true)).error);
  assert((await h.nativeSettings('T',readOnly,draft)).error);
  assert.equal(sent.length,2);
  const oneOff=h.nativeSettings('T',temporary,draft,false,true);
  assert.equal(sent.at(-1).confirmTemporary,true);
  assert.equal(sent.at(-1).confirmQueued,false);
  deliver({...applied,temporary:true});
  assert((await oneOff).applied);
  for(const mismatch of [{id:undefined,threadId:'other'},{syncSession:'old'},{model:'sol'},
    {operation:'codex_native_settings_get'},{applied:false},{temporary:true},{serviceTier:'ultrafast'}]){
    const pending=h.nativeSettings('T',view,draft,true);
    deliver({...applied,...mismatch,id:sent.at(-1).id});
    assert((await pending).error);
  }
  const previous=h.nativeSettings('T',view,draft,true);
  h.routeGeneration++;
  deliver(applied);
  assert((await previous).error);
  const before=sent.length;
  assert.match((await h.nativeSettings('T',view,draft,true)).error,/连接已变化/);
  assert.equal(sent.length,before);
  view.connectionScope='2:0:S';
  const expired=h.nativeSettings('T',view,draft,true);
  timers.values().next().value();
  deliver(applied);
  assert((await expired).error);
  assert.equal(timers.size,0);
  const reboot=h.nativeSettings('T');
  h.resetCodexMetrics();
  assert((await reboot).error);
  assert.match((await h.nativeSettings('T')).error,/新版/);
  assert.equal(timers.size,0);
  h.nativeSettingsEnabled=true;
  h.activeTransport='gateway';
  h.currentConfig={deviceId:'phone',targetDeviceId:'pc',gatewayPrivateKey:'present',
    gatewayVerifiedPeerKeys:{pc:'verified'},gatewayPeerPublicKeys:{pc:'other'}};
  assert.match((await h.nativeSettings('T')).error,/配对/);
  h.currentConfig.gatewayPeerPublicKeys.pc='verified';
  const gateway=h.nativeSettings('T');
  deliver(request);
  assert.equal((await gateway).model,'sol');
  const queued = { ...request, operation:'codex_queued_settings_get', queueId:'q', queued:false };
  const one = h.nativeSettings('T',undefined,undefined,false,false,'q');
  assert.equal(sent.at(-1).type,'codex_queued_settings_get');
  deliver(queued);
  const editor = await one;
  assert.equal(editor.queueId,'q');
  const count = sent.length;
  assert((await h.nativeSettings('T',editor,draft)).error);
  assert((await h.nativeSettings('T',editor,draft,false,false,'other')).error);
  assert.equal(sent.length,count,'cannot upgrade a queued edit to a thread edit or swap queued messages');
  const save = h.nativeSettings('T',editor,draft,false,false,'q');
  assert.equal(sent.at(-1).type,'codex_queued_settings_apply');
  assert.equal(sent.at(-1).queueId,'q');
  deliver({...applied,operation:'codex_queued_settings_apply',queueId:'q'});
  assert((await save).applied);
  const stale = h.nativeSettings('T',undefined,undefined,false,false,'q');
  deliver({...queued,queueId:'other'});
  assert((await stale).error);
  assert.equal(timers.size,0);
  assert(!sent.some(p=>['codex_send','codex_image_send','codex_queue_steer'].includes(p.type)));
  assert.match(panel,/\.bindSheet/);
  assert.match(panel,/我已了解/);
  assert.match(panel,/临时连接并修改/);
  assert.match(panel,/下一轮预选 · 待生效/);
  assert.match(panel,/showClose: true/);
  assert(!panel.includes("Button('关闭')"));
  for(const label of ['模型','思考强度','速度','权限','搜索模型','跟随电脑','保存预选']) assert(panel.includes(label));
  assert.match(page,/NativeQueueControl\(/);
  testDraftScope();
  await testPanel();
  console.log('PASS: native settings draft, current route, model-specific speeds, typed receipts, no send or replay');
}
run().catch(error=>{console.error(error);process.exitCode=1;});
