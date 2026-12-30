const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const root = path.resolve(__dirname, '../main/ets');
const source = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const extract = name => {
  const start = source.indexOf(`  private ${name}(`);
  assert(start >= 0, name);
  return source.slice(start, source.indexOf('\n  private ', start + 1));
};
const compile = text => ts.transpileModule(text, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
}}).outputText;
const context = { exports: {}, Observed: value => value, remoteInputClient: {
  requestCodexSnapshot() {}, watchCodexThread: async () => true
}};
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root,'model/CodexComposerDrafts.ets'),'utf8')),context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexModels.ets'), 'utf8')), context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexTimeline.ets'), 'utf8')), context);
Object.assign(context, context.exports);
const names = ['handleCreatedCodexTask', 'applyCodexThreadDetail', 'openNewCodexTask',
  'switchCodexDraft','clearCodexImage','finishCodexCreate','codexCreateFeedback',
  'deduplicateCodexMessages', 'codexMessageIndexById', 'equivalentCodexMessageIndex',
  'equivalentCodexMessage', 'cloneCodexMessage', 'resolveCodexMessageIdentity', 'matchPendingCodexMessage'];
vm.runInContext(compile(`class Harness {${names.map(extract).join('\n')}}`) + ';this.Harness=Harness;', context);
if (process.env.STARLY_TEST_NATIVE === '1') require('./native-host.cjs')(context, context.Harness);
const h = new context.Harness();
// Real phone regression: turn start and the first msg_ record are 5s
// apart. Both views need to keep their own addressing IDs for replay.
{
  const live=Object.assign(new context.CodexMessage(),{role:'user',turnId:'one',
    id:'01900000-03ff-7222-8333-000000000001',text:'重复的指令',timestamp:100});
  const disk={...live,id:'msg_01900000-03ff-7222-8333-000000000002',timestamp:105};
  for(const rows of [[live,disk],[disk,live]]){
    const one=h.deduplicateCodexMessages(rows);
    assert.equal(one.length,1);
    assert.equal(one[0].id,disk.id);
    assert(one[0].aliases.includes(live.id));
    assert.equal(h.deduplicateCodexMessages([...one,live]).length,1);
  }
  for(const other of [{turnId:'two'},{id:disk.id.replace('03ff','0499')},{text:'有意修改'},
      {images:['a.jpg']},{resources:[{name:'不同文件'}]}]){
    assert.equal(h.deduplicateCodexMessages([live,{...disk,...other}]).length,2);
  }
  const repeated={...live,id:live.id.slice(0,-1)+'8'};
  assert.equal(h.deduplicateCodexMessages([live,disk,repeated]).length,3);
  assert.equal(live.aliases.length,0);
}
let closedFile = 0, cancelledRead = 0, cancelledHistory = 0;
Object.assign(h, { codexProjects: () => ['workspace'], selectedCodexProject: '',
  imageUploads:{clear(){},remove(){},invalidate(){},references:()=>[]},refreshImageProgress(){},codexDrafts:new context.CodexComposerDrafts(),codexDraftKey:'thread:old',codexImageGeneration:0,
  codexCommand:'old task draft',codexImages:[{data:'fixture',uri:'1.jpg'}],
  closeCodexFilePanel() { closedFile++; }, clearCodexResourceRequest() { cancelledRead++; },
  clearCodexHistoryRequest() { cancelledHistory++; },
  codexContextRepair:{reset(){}},
  clearCodexDetailTimers() {}, pauseCodexChatFollowing() {}, codexTasks: [],
  selectedCodexMessages: [{ text: 'old task' }],
  selectedCodexTaskId: 'old', selectedCodexActiveTurnId: 'old-turn',
  acceptCodexRevision: () => true, applyCodexTaskDelta() {}, rememberCodexTaskStatus() {} });
h.openNewCodexTask();
assert.equal(closedFile, 1);
assert.equal(cancelledRead, 1);
assert.equal(cancelledHistory, 1, 'a new task must cancel pending history loading and motion');
assert.equal(h.selectedCodexTaskId, '');
assert.equal(h.selectedCodexMessages.length, 0);
h.applyCodexThreadDetail({ id: 'old', status: 'idle', activeTurnId: '', updateMode: 'latest', messages: [{text:'wrong'}] });
assert.equal(h.selectedCodexMessages.length, 0, 'old details cannot populate a new draft');
assert(source.includes('if (!this.codexNewTaskMode && this.selectedCodexTaskId.length === 0'));
assert(source.includes('if (!this.codexNewTaskMode && !this.isCodexConversationOpen &&'));
let selections = [];
assert.equal(h.codexImages.length,0);assert.equal(h.codexCommand,'');
Object.assign(h, { selectCodexTask: id => selections.push(id),
  pendingCodexCreateKey:h.codexDraftKey,pendingCodexCreateImages:[],
  pendingCodexCreateId: 'create-1', pendingCodexCreateText: 'hello', codexCommand: 'hello' });
h.handleCreatedCodexTask('new-thread', 'unrelated');
assert.equal(selections.length, 0);
h.handleCreatedCodexTask('new-thread', 'create-1');
assert.deepEqual(selections, ['new-thread']);
assert.equal(h.codexCommand, '');
h.handleCreatedCodexTask('new-thread', 'create-1');
assert.equal(selections.length, 1, 'duplicate receipt cannot select twice');
Object.assign(h, { pendingCodexCreateId: 'create-2', codexNewTaskMode: false, codexCommand: 'newer draft' });
h.handleCreatedCodexTask('late-thread', 'create-2');
assert.equal(selections.length, 1, 'late receipt must not override manual navigation');
assert.equal(h.codexCommand, 'newer draft');
for (const [key, image] of [['new:work', 'changed'], ['new:other', 'old-image']]) {
  Object.assign(h,{codexNewTaskMode:true, isCodexConversationOpen:true,
    pendingCodexCreateId:'create-3', pendingCodexCreateKey:'new:work', codexDraftKey:key,
    pendingCodexCreateText:'unchanged',codexCommand:'unchanged',pendingCodexCreateImages:[{data:'old-image'}],
    codexImages:[{data:image,uri:'new.jpg'}]});
  h.handleCreatedCodexTask('late-thread','create-3');
  assert.equal(selections.length,1,'changed draft or project must not be replaced');
  assert.equal(h.codexImages[0].data,image);
  assert.equal(h.codexCommand,'unchanged');
}
Object.assign(h,{codexNewTaskMode:false,codexCommand:'newer draft',codexImages:[]});
const msg = (id, timestamp) => Object.assign(new context.CodexMessage(), {
  id, role: 'user', text: 'hello', timestamp, turnId: id
});
const local = msg('local-old-create', 100);
const persisted = msg('canonical', 102);
assert.equal(h.deduplicateCodexMessages([local, persisted]).length, 1);
assert.equal(h.deduplicateCodexMessages([persisted, local])[0].id, 'canonical');
assert.equal(h.deduplicateCodexMessages([persisted, msg('second-real-send', 103)]).length, 2);
assert.equal(h.deduplicateCodexMessages([local, msg('local-second', 101), persisted]).length, 3,
  'ambiguous repeated local sends must not be merged');
assert.equal(h.deduplicateCodexMessages([local, persisted, msg('second-real-send', 103)]).length, 3,
  'one local echo must not hide either of two real sends');
assert.equal(h.matchPendingCodexMessage([local, msg('local-second', 101)], persisted), -1);
assert.equal(h.matchPendingCodexMessage([local],local),-1,'a cached local echo cannot confirm itself');
const receiptReader = Object.assign(new context.Harness(), {
  selectedCodexTaskId:'t', pendingCodexSends:new Map([['old-create',{threadId:'t',startedAt:100999}]])
});
assert.equal(receiptReader.matchPendingCodexMessage([local],msg('recovered',40)),-1,'older history is not a receipt');
assert.equal(receiptReader.matchPendingCodexMessage([local],persisted),-1,'matching text cannot acknowledge an active ID');
receiptReader.selectedCodexTaskId='other';
assert.equal(receiptReader.matchPendingCodexMessage([local],persisted),-1);
const queuedReader = Object.assign(new context.Harness(), {
  selectedCodexTaskId:'t',codexQueueItems:[{threadId:'t',queueId:'old-create',state:'waiting_user'}]
});
assert.equal(queuedReader.deduplicateCodexMessages([local,persisted]).length,2,'a queue ID must survive legacy repair');
assert.equal(queuedReader.matchPendingCodexMessage([local],msg('recovered',40)),-1);
for(const reader of [receiptReader,queuedReader]){
  const far=msg('local-legacy',1000);
  for(const group of [[local,persisted,far],[far,persisted,local],[persisted,local,far]]){
    assert.deepEqual(Array.from(reader.deduplicateCodexMessages(group),x=>x.id),group.map(x=>x.id),
      'a distant legacy echo cannot enable text repair for an active ID');
  }
}
for(const deliveryState of ['sending','receipt_unknown','native_queued','waiting_user','failed']){
  const offline={...local,deliveryState};
  assert.equal(h.deduplicateCodexMessages([offline,persisted]).length,2,'unsettled echoes retain their identity');
  assert.equal(h.matchPendingCodexMessage([offline],msg('earlier',50)),-1);
}
assert.equal(h.deduplicateCodexMessages([msg('earlier',50),local]).length,2);
assert.equal(h.deduplicateCodexMessages([msg('earlier',50),local,persisted]).length,2,
  'a valid legacy echo can still be reconciled alongside an older send');
for(const [old,next] of [
  [persisted,persisted],
  [persisted,{...persisted,id:'moved',aliases:['canonical']}],
  [{...persisted,aliases:['moved']},{...persisted,id:'moved'}],
  [{...persisted,aliases:['event']},{...persisted,id:'moved',aliases:['event']}]
]){
  assert.equal(h.matchPendingCodexMessage([old,local],next),-1,'a renamed copy is still the old send');
  assert.equal(h.matchPendingCodexMessage([old,local],msg('new-user',105)),1);
}
const imageLocal = Object.assign(msg('local-image', 100), { images: ['image-a'] });
const imagePersisted = Object.assign(msg('image-real', 102), { images: ['image-b'] });
assert.equal(h.deduplicateCodexMessages([imageLocal, imagePersisted]).length, 2);
const pendingPreviews = Object.assign(msg('local-pair',100),{imageCount:2});
assert.equal(h.deduplicateCodexMessages([pendingPreviews,persisted]).length,2,
  'a two-image queue row without thumbnails is not a text-only echo');
assert.equal(h.matchPendingCodexMessage([pendingPreviews],persisted),-1);
assert.equal(h.matchPendingCodexMessage([local],{...persisted,imageCount:2}),-1);
assert.deepEqual(Array.from(h.deduplicateCodexMessages([msg('source-first', 105), persisted]), item => item.id),
  ['source-first', 'canonical'], 'deduplication must not reorder already ordered history by display time');
assert.equal(h.deduplicateCodexMessages([Object.assign(msg('context', 103), {
  text: '<external_codex_apps_open_page>{"page_id":null}</external_codex_apps_open_page>'
})]).length, 0);
console.log('PASS: new draft isolation, receipt correlation, late/duplicate receipts, legacy local echo repair, legitimate repeated sends');
