// Offline tests of the native workspace models and the actual page handlers.
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const assert = require('node:assert/strict');
const base = path.join(__dirname, '../main/ets');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const compile = s => ts.transpileModule(s, {
  compilerOptions: { target:ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
const modules = {};
function load(name) {
  const exports = {};
  vm.runInNewContext(compile(fs.readFileSync(path.join(base,'model', name + '.ets'),'utf8')),
    { exports, Observed: value => value, require: id => {
      assert(modules[id], 'unexpected dependency: '+id); return modules[id];
    } });
  modules['./' + name] = exports;
  return exports;
}
const m = load('CodexModels');
const order = load('CodexQueueOrder');
const list = ['a','b','c','d'].map((id,i)=>({id,thread:'test',text:'same',position:1+i*2,textRevision:0,lane:'native_queued'}));
const stamp = order.orderStamp(list);
assert(order.movableQueue(list));
assert.deepEqual([...order.movedIds(list,stamp,3,0)],['d','a','b','c']);
assert.deepEqual([...order.movedIds(list,stamp,1,3)],['a','c','d','b']);
assert.equal(order.dragSlot(0,28,53,4),1);
assert.equal(order.dragSlot(2,-800,53,4),0);
assert.equal(order.dragSlot(2,800,53,4),3);
assert.equal(order.displaced(2,3,1),1);
assert.equal(order.displaced(0,1,3),0);
assert.equal(order.displaced(3,1,3),-1);
for (const change of [{position:1},{textRevision:2},{lane:'queued'},{thread:'other'},{id:'a'}]) {
  const next = list.map((v,i)=>i===1?{...v,...change}:v);
  assert.equal(order.movedIds(next,stamp,3,0).length,0,'never reorder a stale snapshot');
}
assert.equal(order.movedIds(list,stamp,2,2).length,0);
assert.equal(order.movedIds(list,stamp,0,6).length,0);
const { CodexQuestionCardState } = load('CodexQuestionFlow');
const { workspacePending, workspaceFeed } = load('CodexWorkspace');
const { studioOutline, studioQuoteDraft } = load('CodexStudioOutline');
const card = (id, threadId, isSecret = false) => Object.assign(new CodexQuestionCardState(),
  { id, threadId, questions:[{id:'q', question:'private ' + id, isSecret}] });
const a = card('first','a'), closed = card('finished','c'), secret = card('restricted','b',true);
closed.phase = 'answered';
const queue = (queueId,state) => Object.assign(new m.CodexQueueItem(), {queueId,threadId:'c',state,text:'cmd'});
const queued = queue('one','native_queued');
const items = workspacePending([a,closed,secret,a],
  [{id:'first',threadId:'a',method:'item/tool/requestUserInput'}, {id:'confirm',threadId:'d',method:'approval'}],
  [queued, queued, queue('two','waiting_user'), queue('old','canceled')]);
assert.deepEqual(Array.from(items, x=>x.kind),['question','question','approval','queue']);
assert(!JSON.stringify(items).includes('private restricted'));
assert.equal(items[1].label,'需要电脑处理');
assert.equal(items[3].label,'待确认');
assert.match(items[3].caption,/^2 条/);
const tasks = ['a','e','f','g'].map((id,i)=>Object.assign(new m.CodexTask(),{
  id, title:'Starly '+id, updatedAt:i+1, status: i===2 ? 'active' : 'idle'
}));
const feed = (filter='all', query='', statusFor=t=>t.status) =>
  workspaceFeed(items, tasks, filter, query, statusFor);
assert.deepEqual(Array.from(feed(), i=>i.threadId),['a','b','d','c','g','f','e']);
assert.deepEqual(Array.from(feed('done'), i=>i.threadId),['g','e']);
assert.equal(feed('action','STARLY a').length, 1);
assert.equal(feed('done','',()=> 'unknown').length, 0);
const msg = (id,role,turnId,activityKind='')=>Object.assign(new m.CodexMessage(), {id,role,turnId,activityKind});
const old = msg('last','activity','old','command');
const u = msg('prompt','user','now'), edit = msg('edit','activity','now','file');
const cmd = msg('cmd','activity','now','command');
const done = Object.assign({},cmd,{activityStatus:'completed'});
const source = {name:'Index.ets',resourceId:'resource1',kind:'file'};
edit.resources=[source,{kind:'file',name:'shot.png',resourceId:'image'}, {kind:'web',name:'link.js'}];
const answer = msg('answer','assistant','now');
answer.resources = [source, {name:'fix.patch',resourceId:'resource2',kind:'file'}];
const queuedBubble = Object.assign(msg('local-q','user','next'),{deliveryState:'queued'});
const summary = studioOutline([old,u,cmd,edit,done,answer,queuedBubble]);
assert.equal(summary.firstId, 'prompt');
assert.deepEqual(Array.from(summary.changes,x=>x.id), ['edit']);
assert.deepEqual(Array.from(summary.commands,x=>x.activityStatus), ['completed']);
assert.deepEqual(Array.from(summary.sources,x=>x.label), ['Index.ets','fix.patch']);
assert.deepEqual(Array.from(summary.files,x=>x.label), ['Index.ets','shot.png','fix.patch']);
assert.equal(studioOutline([old,cmd,queuedBubble]).commands.length, 1);
assert.equal(studioOutline([u,edit,cmd,msg('new','user','next')]).changes.length,0);
assert.equal(studioQuoteDraft('原草稿','x.ets',3,'let x = 1;'),'原草稿\n> x.ets:3  let x = 1;\n');
assert.equal(studioQuoteDraft('a','x',0,'b'),'a');
assert(studioQuoteDraft('','x',2,'x'.repeat(3000)).length < 620);
const page=fs.readFileSync(path.join(base,'pages/Index.ets'),'utf8').replace(/\r/g,'');
const method=name=>{
  const start=page.indexOf('  private '+name+'(');
  assert(start>0,name);
  return page.slice(start,page.indexOf('\n  }', start)+4);
};
assert.match(page,/Repeat<WorkspaceEvent>\(this\.workspaceEvents\(\)\)/);
assert.match(page,/buildWorkspacePriority\(\) \{/);
assert.match(page,/buildReviewTab\(tab: string, title: string\) \{/);
assert.match(page,/Repeat<CodexMessage>\(this\.reviewRecords\(terminal\)\)[\s\S]{1,520}\.virtualScroll\(\)/);
const methods = ['quoteStudioLine','selectReviewTab','markSelectedCodexRead','openWorkspaceEvent','handleCodexHistoryTouch',
  'reviewCount','reviewRecords','alignStudioActivity','studioContextStart','studioContextItems'];
const ctx=vm.createContext({studioQuoteDraft,codexFoldTiming:()=>({})});
vm.runInContext(compile('class Page {'+methods.map(method).join('\n')+'};this.Page=Page'),ctx);
const log=[];
const h=Object.assign(new ctx.Page(),{
  reviewTab:'diff', selectedCodexTaskId:'a', codexFilePanelOpen:true, codexFilePanelPayload:{},
  codexFilePanelThread:'b',codexFilePanelName:'x.ets',taskEngine:'codex',codexCommand:'草稿',codexReplayRows:[],
  codexFilePanelPreview:{lines:[{number:2,text:'code'}]},
  getUIContext:()=>({animateTo:(_,fn)=>fn()}),
  closeCodexFilePanel(){this.codexFilePanelOpen=false;log.push('close');},
  isCodexChatAtLatest:()=>false, codexChatUserBrowsing:true,
  openRemoteCodexTask:id=>log.push('task '+id),
  openApprovalFromAttention:id=>log.push('approve '+id),
  handleNotificationTaskOpen:(thread,id)=>log.push('question '+thread+':'+id)
});
h.codexUnreadMessages=2;
assert.equal(h.reviewCount('chat'),2);
h.codexUnreadMessages=0;
assert.equal(h.reviewCount('chat'),0);
const bigGroup={items:Array.from({length:216},(_,i)=>msg('cmd'+i,'activity','now','command'))};
bigGroup.items[124].aliases=['cmd-alias'];
assert.equal(h.studioContextItems(bigGroup),bigGroup.items);
h.studioContextId='cmd-alias';
assert.equal(h.studioContextStart(bigGroup),119);
assert.equal(h.studioContextItems(bigGroup).length,24);
assert.equal(h.studioContextItems(bigGroup)[5],bigGroup.items[124]);
const smallGroup={items:bigGroup.items.slice(0,40)};
h.studioContextId='cmd0';
assert.equal(h.studioContextItems(smallGroup),smallGroup.items);
assert.equal(h.studioContextStart(bigGroup),0);
h.studioContextId='cmd215';
assert.equal(h.studioContextStart(bigGroup),192);
h.studioContextId='cmd1';
h.studioContextLatest=true;
bigGroup.items.push(msg('cmd216','activity','now','command'));
assert.equal(h.studioContextItems(bigGroup).at(-1).id,'cmd216');
h.studioContextId='other-group';
assert.equal(h.studioContextItems(bigGroup),bigGroup.items);
h.studioContextId='';
h.studioContextLatest=false;
const ticks=[], scroll=[];
ctx.setTimeout=(fn)=>ticks.push(fn);
h.codexChatScroller={scrollBy:(x,y)=>scroll.push(y)};
const ui=h.getUIContext();
ui.px2vp=x=>x/2;
ui.getComponentUtils=()=>({getRectangleById:id=>({windowOffset:{y:id==='studio-activity-edit'?740:40},size:{height:72}})});
h.getUIContext=()=>ui;
h.studioJumpGeneration=1;
h.reviewTab='chat';
h.alignStudioActivity('edit','a',1);
ticks.shift()();
h.studioJumpGeneration++;
ticks.forEach(fn=>fn());
assert.deepEqual(scroll,[338],'align the nested edit once; a real touch supersedes later passes');
h.reviewTab='diff';
h.quoteStudioLine(2,'code');
assert.equal(h.codexCommand,'草稿','wrong owner must never write to a second thread');
h.codexFilePanelThread='a';
h.quoteStudioLine(2,'stale');
assert.equal(h.codexCommand,'草稿','ignore old pages');
h.quoteStudioLine(2,'code');
assert.equal(h.codexCommand,'草稿\n> x.ets:2  code\n');
assert.equal(h.reviewTab,'chat');
assert(h.codexChatUserBrowsing);
h.selectReviewTab('log');
assert.equal(h.reviewTab,'log');
h.isCodexChatAtLatest=()=>true;
h.markSelectedCodexRead(); // must not call any read-cursor APIs
h.handleCodexHistoryTouch({}); // must not enter the chat's pull-to-load gesture
h.openWorkspaceEvent(items[0]);
h.openWorkspaceEvent(items[2]);
h.openWorkspaceEvent(items[3]);
assert(h.codexQueuePanelExpanded);
assert.deepEqual(log,['close','question a:first','approve confirm','task c']);
assert.doesNotMatch(method('openWorkspaceEvent')+method('quoteStudioLine'),/sendCodex|\.send\(|sendRemote/);
assert.match(page,/this\.buildReviewTab\('log', '终端'/);
assert.match(page,/this\.buildReviewTab\('diff', '变更'/);
assert.match(page,/this\.buildWorkspaceTab\('events', '动态'/);
assert.doesNotMatch(page,/this\.buildVoiceSection\(/);
console.log('PASS: workspace routing, sensitive questions, pending queues, stale events, turn scoping, review/read guards, draft-only source citations');
