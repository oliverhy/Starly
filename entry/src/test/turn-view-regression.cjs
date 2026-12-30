const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const modules = new Map();
const read = file => fs.readFileSync(path.join(root, file), 'utf8');
const compile = source => ts.transpileModule(source, {compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
}}).outputText;
function load(name) {
  if (modules.has(name)) return modules.get(name);
  const exports = {};
  vm.runInNewContext(compile(read('model/' + name + '.ets')),
    {exports, Observed: value => value, require: id => load(id.replace(/^\.\//, ''))});
  modules.set(name, exports);
  return exports;
}
const {CodexMessage, CodexResource} = load('CodexModels');
const m = (id, role, extra = {}) => Object.assign(new CodexMessage(), {
  id, role, turnId: 'one', turnState: 'completed', text: id, ...extra
});
const tool = (id, status, extra = {}) => m(id, 'activity', {
  activityKind: 'command', activityStatus: status, ...extra
});
const comment = id => m(id, 'assistant', {phase: 'commentary'});
const file = Object.assign(new CodexResource(), {name:'report.pdf', resourceId:'doc', version:'1'});
const updated = Object.assign(new CodexResource(), file, {version:'2'});
const messages = [m('prompt','user'), comment('progress-a'), tool('first','completed'),
  tool('failure','failed'), comment('progress-b'), tool('third','completed'),
  tool('approval','pending', {activityKind:'approval'}),
  m('answer','assistant',{phase:'final_answer', resources:[file,updated], images:['data:image/png;base64,placeholder']})];
const {buildCodexTimeline, codexTimelineIndexOf, codexTimelineGroupMembership, updateCodexTimelineLiveText,
  codexTimelineLiveReplyVisible} = load('CodexTimeline');
const direct = buildCodexTimeline(messages,'');
assert.deepEqual(Array.from(direct.flatMap(r=>r.items), item=>item.id), messages.map(m=>m.id));
assert.equal(direct[2].failureCount, 1, 'failed commands keep a count on their own stage');
const steps = [tool('a','completed'), tool('edit','completed',{activityKind:'file'}),
  tool('photo','completed',{activityKind:'image',imageCount:2}), comment('barrier'),
  tool('b','completed'),tool('c','completed'),tool('q','pending'),
  tool('d','completed'),tool('e','completed',{turnId:'two'})];
const stages = buildCodexTimeline(steps,'one');
assert.deepEqual(Array.from(stages,r=>r.items.map(m=>m.id).join(',')),['a,edit,photo','barrier','b,c','q','d','e']);
assert.match(stages[0].summary,/编辑了文件.*命令.*2 张图片/);
const freshStage = buildCodexTimeline(steps,'one',false,new Map(),false,new Set(['photo','edit']));
assert.equal(freshStage[0].kind,'message');
assert.equal(freshStage[2].items[0].id,'photo');
assert.equal(codexTimelineGroupMembership(steps,'one').get('photo'),'stage-a');
const marker='::browser-complete{title="检查了浏览器显示"}';
const external=Array.from({length:11},(_,i)=>tool('tool'+i,'completed',{activityKind:'tool'}));
const mixed = load('CodexModels').parseCodexThread({id:'mixed',messages:[
  comment('start'), ...external.slice(0,5),tool('run','completed'),tool('img1','completed',{activityKind:'image',imageCount:1}),
  ...external.slice(5),tool('img2','completed',{activityKind:'image',imageCount:1}),comment(marker),
  comment('after'),tool('web','completed',{activityKind:'web'}),tool('waiting','pending',{activityKind:'tool'}),
  tool('live','running',{activityKind:'tool'}),m('u','user',{text:marker}),comment('example: '+marker)
]}).messages;
const combined=buildCodexTimeline(mixed,'');
assert.equal(combined[1].kind,'process');
assert.equal(combined[1].items.length,15,'11 tools, command, 2 photos and browser caption belong together');
assert.equal(combined[1].items.at(-1).text,'检查了浏览器显示');
assert.equal(combined[2].items[0].id,'after','a real paragraph still ends a stage');
assert.deepEqual(Array.from(combined.slice(3),r=>r.items.length),[1,1,1,1,1]);
assert.equal(mixed.at(-2).role,'user');
assert.equal(mixed.at(-1).role,'assistant');
assert.equal(buildCodexTimeline(mixed,'one',false,new Map(),false,new Set(['tool0']))[1].kind,'message',
  'just completed tools stay separate during their hold interval');
const captioned = buildCodexTimeline(['已读取文件','已搜索代码','已运行命令'].map(
  (text,index)=>tool('t'+index,'completed',{text})), '');
assert.equal(captioned[0].summary, '已读取文件、搜索代码等（3 条命令）');
assert(direct.at(-1).finalReply && !direct.at(-1).hasArtifactShelf, 'attachments belong to their message');
const rows = buildCodexTimeline(messages,'',false,new Map(),true);
assert.deepEqual(Array.from(rows, r=>r.kind), ['message','message','process','message','artifacts']);
assert.deepEqual(Array.from(rows[2].items, r=>r.id), ['progress-a','first','failure','progress-b','third']);
assert.equal(rows[2].failureCount, 1);assert(rows[2].hasFailure);
assert.equal(rows[1].items[0].id,'approval', 'input requiring consent stays outside the fold');
assert(rows[3].finalReply);
assert.equal(rows[4].artifacts.length,2,'one original resource and one standalone image');
assert.equal(rows[4].artifacts[0].resource.version,'2','latest resource metadata wins without duplicate cards');
assert.deepEqual(Array.from(rows.flatMap(row=>row.items), x=>x.id).sort(),messages.map(x=>x.id).sort());

const newestPage = messages.slice(4);
const before = buildCodexTimeline(newestPage,'',false,new Map(),true);
const fold = before.find(row=>row.kind==='process');
const after = buildCodexTimeline(messages,'',true,codexTimelineGroupMembership(newestPage,'',true),true);
assert.equal(after[codexTimelineIndexOf(after,fold.key)].key,fold.key,'partial-turn prepend keeps its reading anchor');
assert.equal(after[codexTimelineIndexOf(after,'third')].key,fold.key);
const active = buildCodexTimeline(messages.slice(0,7),'one');
assert.equal(active[codexTimelineIndexOf(active,'progress-b')].kind,'message','a live explanation is visible');
const held = buildCodexTimeline(messages,'',true,codexTimelineGroupMembership(messages.slice(0,7),'one',true),true);
assert.equal(held[codexTimelineIndexOf(held,'progress-b')].kind,'message','settling does not hide the item under a reader');
assert.equal(buildCodexTimeline([tool('stopped','incomplete',{turnState:'interrupted'})],'').at(-1).summary,'本轮已中断');
const bulkFailure = buildCodexTimeline([tool('bad-one','failed'), tool('bad-two','failed'),
  tool('failed-image','failed',{activityKind:'image'}), tool('needs-answer','pending',{activityKind:'approval'})], '',
  false, new Map(), true);
assert.equal(bulkFailure.find(row=>row.kind==='process').failureCount, 2);
assert(!bulkFailure.find(row=>row.kind==='process').summary, 'two failures must not claim any successful commands');
assert.equal(bulkFailure[codexTimelineIndexOf(bulkFailure,'failed-image')].kind, 'message');
assert.equal(bulkFailure[codexTimelineIndexOf(bulkFailure,'needs-answer')].kind, 'message');
const prompt = messages[0];
const first = m('answer-live','assistant',{text:'a',phase:'final_answer',turnState:'active'});
const growing = m('answer-live','assistant',{text:'abc',phase:'final_answer',turnState:'active'});
const firstRows = buildCodexTimeline([prompt,first],'one');
const nextRows = buildCodexTimeline([prompt,growing],'one');
const savedRow = firstRows.at(-1), liveCell = savedRow.liveText;
assert(updateCodexTimelineLiveText(savedRow,nextRows.at(-1)));
assert.equal(savedRow.liveText,liveCell,'text deltas update the existing native cell');
assert.equal(liveCell.text,'abc');assert.equal(savedRow.renderRevision,0);
assert.equal(liveCell.pending,true);
const stableItems = savedRow.items;
const same = buildCodexTimeline([prompt,growing],'one').at(-1);
let observedWrites=0;
savedRow.liveText=new Proxy(liveCell,{set(target,key,value){observedWrites++;target[key]=value;return true;}});
assert(updateCodexTimelineLiveText(savedRow,same));
assert.equal(savedRow.items,stableItems);
assert.equal(observedWrites,0,'a refresh must not invalidate every unchanged text row');
same.liveText.pending=false;
assert(updateCodexTimelineLiveText(savedRow,same));
assert.equal(observedWrites,1,'a status-only change still reaches the original cell');
assert.equal(liveCell.pending,false);
assert(updateCodexTimelineLiveText(savedRow,nextRows.at(-1)));
assert.equal(liveCell.pending,true);
assert(!updateCodexTimelineLiveText(savedRow,buildCodexTimeline([prompt,{...growing,aliases:['other']}],'one').at(-1)),
  'a changed identity must still take the structural path');
assert.equal(buildCodexTimeline([prompt,growing],'').at(-1).liveText.pending,false);
assert(!updateCodexTimelineLiveText(savedRow,buildCodexTimeline([prompt,growing],'').at(-1)),
  'final reply decoration is still a structural update');
assert(codexTimelineLiveReplyVisible(firstRows,'one'));
assert(!codexTimelineLiveReplyVisible(active,'one'),'progress comments do not hide the working status');
const speaking = [prompt, comment('a'), tool('cmd','running'), comment('b'), first];
const whileRunning = buildCodexTimeline(speaking,'one');
const whileHeld = buildCodexTimeline(speaking.map(row => row.id === 'cmd' ? tool('cmd','completed') : row),
  'one', false, new Map(), false, new Set(['cmd']));
const whileArchived = buildCodexTimeline(speaking.map(row => row.id === 'cmd' ? tool('cmd','completed') : row),'one');
const order = ['message-prompt','message-a','message-cmd','message-b','message-answer-live'];
assert.deepEqual(Array.from(whileRunning, row => row.key), order);
assert.deepEqual(Array.from(whileHeld, row => row.key), order, 'running to completed does not switch sides of prose');
assert.deepEqual(Array.from(whileArchived, row => row.key), order, 'normal reading never relocates a completed command');

// A native snapshot can timestamp all its operations identically, or stamp a
// commentary with the end of the turn. The sequence in the packet wins.
const transcript = load('CodexTranscript');
assert.equal(transcript.transcriptActivityTitle(tool('t','completed',{text:'已启动电脑端 Codex 提问监听'})),
  '已启动电脑端 Codex 提问监听');
assert.equal(transcript.transcriptActivityTitle(tool('s','completed',{activityKind:'reasoning',
  activityDetail:'**检查配对通道**\n第二行'})), '检查配对通道');
const between = load('CodexTimeline').codexBetweenSteps;
const activeRows = activityStatus => buildCodexTimeline([tool('checking',activityStatus,{turnState:'active'})],'one');
assert(between(activeRows('completed'),'one'));
assert(!between(activeRows('running'),'one'));
assert(!between(activeRows('pending'),'one'));
assert(!between(stages,'one'));
const alternated = [
  m('intro','user',{timestamp:1710010200}), comment('checking'),
  tool('shell','completed',{timestamp:1710010200, text:'已运行命令'}),
  comment('result'), tool('page','completed',{activityKind:'web', timestamp:1710010200,
    text:'检查了标签与病害点重叠情况',resources:[{kind:'web',url:'https://example.org/'}]}),
  comment('showing'), tool('frame','completed',{activityKind:'image',images:['data:image/png;base64,AA==']}),
  m('last','assistant',{phase:'final_answer',timestamp:1710010300})
];
const directIds = values => Array.from(values, entry=>entry.items[0].id);
const frozenPage = buildCodexTimeline(alternated.slice(3),'one');
const settledPage = buildCodexTimeline(alternated,'',true,new Map(),false,new Set(['shell']));
assert.deepEqual(directIds(settledPage),alternated.map(e=>e.id));
assert.deepEqual(directIds(settledPage).slice(3),directIds(frozenPage));
assert.deepEqual(Array.from(settledPage.slice(3),r=>r.key),Array.from(frozenPage,r=>r.key));
assert.equal(transcript.transcriptActivityTitle(alternated[2]),'运行了命令');
assert.equal(transcript.transcriptActivityTitle(alternated[4]),alternated[4].text);
assert.equal(transcript.transcriptWebResources(alternated[4]).length,1);
assert.equal(transcript.transcriptThumbnail(alternated[6]),alternated[6].images[0]);
assert.equal(transcript.transcriptThumbnail({images:['https://example.org/a.jpg']}),'');
const startMs=transcript.transcriptTurnStart(alternated,'one');
assert.equal(startMs,1710010200000);
assert.equal(transcript.transcriptTurnStart([{...alternated[0],timestamp:startMs}],'one'),startMs);
assert.equal(transcript.transcriptElapsed(startMs,startMs+638999),'10分钟 38秒');
assert.equal(transcript.transcriptElapsed(transcript.transcriptTurnStart(alternated.slice(1),'one'),startMs),'');
const replayData=[m('foreign','assistant',{turnId:'other'}),...alternated,m('local-staged','user')];
const replaySource=read('pages/Index.ets');
const replayMethods=['toggleCodexReplay','advanceCodexReplay','stopCodexReplay','revealCodexActivity'].map(name=>{
  const start=replaySource.indexOf('  private '+name+'(');
  assert(start>=0,name);
  return replaySource.slice(start,replaySource.indexOf('\n  }',start)+4);
});
let nextStep, yTarget;
const ctrl=vm.runInNewContext(compile('class Controller {'+replayMethods.join('\n')+'} new Controller();'),{
  ...load('CodexTimeline'),...transcript, Curve:{},ScrollAlign:{},
  setTimeout:cb=>{nextStep=()=>{nextStep=undefined;cb();};return 1;},clearTimeout:()=>{nextStep=undefined}
});
Object.assign(ctrl,{selectedCodexMessages:replayData,selectedCodexActiveTurnId:'one',
  codexReplayRows:[],showCodexProgress:()=>true,getUIContext:()=>({animateTo:(_,cb)=>cb()}),
  isCodexActivityOpen:()=>false,codexReplayScroller:{scrollToIndex:()=>{}}});
ctrl.toggleCodexReplay();
assert.deepEqual(ctrl.codexReplayRows.map(r=>r.id),['checking']);
ctrl.codexProgressOpen=true;
nextStep();
assert.equal(ctrl.codexReplayRows.length,1);
ctrl.codexProgressOpen=false;
nextStep();
assert.deepEqual(ctrl.codexReplayRows.map(r=>r.id),['checking','shell']);
ctrl.selectedCodexActiveTurnId='other';
nextStep();
assert.equal(ctrl.codexReplayRows.length,0);
assert.equal(nextStep,undefined);
assert.equal(replayData.length,10);
Object.assign(ctrl,{codexDisplayedRows:settledPage,codexRevealActivityId:'shell',
  codexCommandViewportHeight:500,codexRevealActivityUntil:Date.now()+1000,isCodexActivityOpen:()=>true,
  codexChatScroller:{getItemRect:()=>({y:420,height:120}),currentOffset:()=>({yOffset:30}),
    scrollTo:pos=>{yTarget=pos.yOffset}}});
ctrl.revealCodexActivity(alternated[2]);
assert.equal(yTarget,88,'uncover only the clipped area and the bottom inset');
yTarget=undefined;
ctrl.codexChatScroller.getItemRect=()=>({y:30,height:120});
ctrl.revealCodexActivity(alternated[2]);
assert.equal(yTarget,undefined,'fully visible detail must not move the reader');

const {parseCodexMarkdown, formatCodexMessageForDisplay} = load('CodexMarkdown');
const CodexMarkdownStream = process.env.STARLY_TEST_NATIVE === '1'
  ? require('./native-host.cjs')().load('NativeMarkdownStream').NativeMarkdownStream
  : load('CodexMarkdown').CodexMarkdownStream;
const {visibleCodexStreamText} = load('CodexMarkdown');
for (let n=1;n<marker.length;n++) assert.equal(visibleCodexStreamText(marker.slice(0,n)),'');
assert.equal(visibleCodexStreamText('::普通文本'),'::普通文本');
const mark = ':codex-annotation{index="2" id="6b4609d0-84a2-4bbe-a6e6-c2b5b5ee1d2c"}';
for (let n=1;n<mark.length;n++) {
  const part=mark.slice(0,n);
  assert.equal(visibleCodexStreamText('回复 '+part),'回复','split metadata '+n);
  for (const before of ['\x60\x60\x60txt\n','    ','\x60示例 ','https://test/','\\']) {
    assert.equal(visibleCodexStreamText(before+part),before+part);
  }
}
assert.equal(visibleCodexStreamText('使用 :codex-cli'),'使用 :codex-cli');
assert.equal(visibleCodexStreamText('正文 '+mark),'正文 '+mark);
assert.notEqual(parseCodexMarkdown('# 标题')[0].key,parseCodexMarkdown('### 标题')[0].key);
const markdown = [
  '# Title', '', 'text **strong** :codex-annotation{index="1"}', '',
  '| a | b |', '|---|---|', '| a | b |', '', '- outer', '', '  same item',
  '  - inner', '', 'normal', '', '````sh', 'printf hello', '', '```', '````', '', 'final'
].join('\n');
const stream = new CodexMarkdownStream();
const plain = value => JSON.parse(JSON.stringify(value));
let title;
for (let end=1;end<=markdown.length;end++) {
  const prefix = markdown.substring(0,end);
  const rendered = stream.render(prefix);
  const full = parseCodexMarkdown(formatCodexMessageForDisplay('assistant',prefix));
  assert.deepEqual(plain(rendered),plain(full),'incremental Markdown must equal full parse at '+end);
  if(end===9) title=rendered[0];
  if(end>9) assert.equal(rendered[0],title,'parked prefix is not parsed again');
}
assert.deepEqual(plain(stream.render('server revised the whole reply')),plain(parseCodexMarkdown('server revised the whole reply')));
for (const text of ['-  \n\n  next', '1.\t\t\n\n  continued', '- item\n'+mark+'\n\n  continued',
  '- parent\n  - child\n'+mark+'\n\n    nested', '\t~~~js\n'+mark+'\n~~~\n\n正文 '+mark,
  '- first\r\n\r\n  second\r\n\r\n## next', '段落\n\n- item\n\n  child\n\n- next']) {
  const current=new CodexMarkdownStream();
  for (let end=1;end<=text.length;end++) {
    const prefix=text.slice(0,end);
    const full=parseCodexMarkdown(formatCodexMessageForDisplay('assistant',prefix));
    assert.deepEqual(plain(current.render(prefix)),plain(full),'stream mismatch at '+JSON.stringify(prefix));
  }
}
assert.equal(formatCodexMessageForDisplay('assistant','\t~~~js\n'+mark+'\n~~~\n\n回复 '+mark),
  '\t~~~js\n'+mark+'\n~~~\n\n回复','a code example stays literal; a trailing annotation is hidden');

const {parseCodexActivityDetail,codexActivityDetailLines} = load('CodexActivityDetail');
const packet={threadId:'thread',turnId:'one',activityId:'failure',
  detail:{version:1,kind:'command',status:'failed',exitCode:2,durationMs:1123,outputLines:12,outputCountPartial:true,
    rawOutput:'never show this'}};
const parsed=parseCodexActivityDetail(packet,'thread','one','failure');
assert.match(codexActivityDetailLines(parsed).join('\n'),/退出码：2.*\n耗时：1\.1 秒.*\n返回文本：至少 12 行/);
assert(!JSON.stringify(parsed).includes('rawOutput'));
assert.throws(()=>parseCodexActivityDetail(packet,'foreign','one','failure'),/不属于/);
assert.throws(()=>parseCodexActivityDetail(packet,'thread','two','failure'),/不属于/);
assert.throws(()=>parseCodexActivityDetail(packet,'thread','one','different'),/不属于/);

async function verifyReadLifecycle() {
  const remote = read('service/RemoteInputClient.ets');
  const methods = ['readCodexActivityDetail', 'closeCodexActivityDetails'].map(name => {
    const at = remote.indexOf('  ' + name + '(');
    assert(at >= 0);
    return remote.slice(at, remote.indexOf('\n  }', at) + 4);
  });
  const context = vm.createContext({
    setTimeout, clearTimeout, parseCodexActivityDetail,
    PendingAttachmentRead: class {}, ActivityDetailRequest: class {}
  });
  vm.runInContext(compile('class Reader {' + methods.join('\n') + '} globalThis.Reader = Reader;'), context);
  let sent, sequence = 0;
  const stopped = [];
  const reader = Object.assign(new context.Reader(), {
    connected:true, routeGeneration:1, currentConfig:{},
    activityDetailReads:new Map(), pendingRequestOperations:new Map(), requestSentAt:new Map(),
    createRequestId: () => 'read-' + (++sequence), stopPendingGatewayRetry: id => stopped.push(id),
    enqueueCodexRequest: async request => { sent = request; return true; },
  });
  const start = () => reader.readCodexActivityDetail('panel', 'thread', 'one', 'failure');
  const accepted = start();
  assert.deepEqual([sent.type, sent.threadId, sent.turnId, sent.activityId],
    ['codex_activity_detail_request','thread','one','failure']);
  reader.closeCodexActivityDetails('different-panel');
  reader.activityDetailReads.get(sent.id).accept(packet);
  assert.equal((await accepted).exitCode, 2);
  const staleRoute = start();
  ++reader.routeGeneration;
  reader.activityDetailReads.get(sent.id).accept(packet);
  await assert.rejects(staleRoute, /切换/);
  const closed = start();
  reader.closeCodexActivityDetails('panel');
  await assert.rejects(closed, /结束/);
  assert.equal(reader.activityDetailReads.size, 0);
  assert.deepEqual(stopped, ['read-1','read-2','read-3']);
}
verifyReadLifecycle().then(() => {
  console.log('PASS: turn grouping, warning visibility, artifacts, live cells, paged anchors and scoped detail reads');
}).catch(error => { console.error(error); process.exitCode = 1; });
