// Compare the real Index watcher and native merge with/without edge projection.
// Prerequisite: same local native-host build as native-core-check.cjs.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const ctx = vm.createContext({DataOperationType:{DELETE:'-',ADD:'+',CHANGE:'=',RELOAD:'reload'}});
const {load} = require('./native-host.cjs')(ctx);
for (const mod of ['CodexModels','CodexTimeline','CodexTimelineEdges','CodexTimelineDataSource','NativeHistory']) {
  Object.assign(ctx,load(mod));
}
const source = fs.readFileSync(path.join(__dirname,'../main/ets/pages/Index.ets'),'utf8');
// Compile the real reader's default. Only the comparison arm may opt out.
const field = source.match(/^  private codexTimelineEdges\??:[^;]+;/m)?.[0];
assert.match(field, /= new CodexTimelineEdges\(\);$/);
const methods = ['codexTimelineRows','syncCodexListRows','planOlderCodexMessages','insertCodexHistoryWindow',
  'mergeLatestCodexMessages','mergeCodexTextContinuation','sameCodexMessage','resolveCodexMessageIdentity',
  'cloneCodexMessage','deduplicateCodexMessages','codexMessageIndexById','equivalentCodexMessageIndex',
  'equivalentCodexMessage','matchPendingCodexMessage'].map(name => {
    const pos=source.indexOf('  private '+name+'(');
    assert(pos>0, name);
    return source.slice(pos,source.indexOf('\n  }',pos)+4);
  });
vm.runInContext(ts.transpileModule('class Reader {' + field + '\n' + methods.join('\n') + '} this.Reader=Reader;',{
  compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}
}).outputText,ctx);
const norm = obj => JSON.parse(JSON.stringify(obj));
let checks = 0, head = 0, tail = 0, full = 0;

function make(rows,opt) {
  const r=Object.assign(new ctx.Reader(),{
    selectedCodexTaskId:'thread', selectedCodexActiveTurnId:'', codexDisplayedRows:[], codexQueueItems:[],
    codexTimelineDataSource:new ctx.CodexTimelineDataSource(), transcriptKernel:new ctx.NativeHistory(()=>[]),
    codexFrozenTurnGroups:new Map(), codexCommandArchive:{ids:()=>new Set(),next:()=>-1},
    codexDetailVersion:0, codexDesktopStreamText:'',codexChatUserBrowsing:true, codexUnreadMessages:0,
    codexChatPinnedToBottom:false, setSelectedCodexUnread(n){this.codexUnreadMessages=n;},
    rekeyCodexMessageArrival(){},pendingCodexSends:new Map(),events:[]
  });
  if (!opt) r.codexTimelineEdges=undefined;
  else {
    assert(r.codexTimelineEdges instanceof ctx.CodexTimelineEdges);
    const e=r.codexTimelineEdges;
    const project=e.project.bind(e);
    e.project=(...args)=>{
      const out=project(...args);
      if(!out)full++;
      else if(out.atHead)head++;
      else tail++;
      return out;
    };
  }
  const ds=r.codexTimelineDataSource;
  ds.registerDataChangeListener({onDatasetChange(ops) {
    r.events.push([ds.totalCount(),norm(ops)]);
  }});
  let items;
  Object.defineProperty(r,'selectedCodexMessages',{get(){return items;},set(value){
    // ArkUI wraps a new array without replacing the message objects.
    items=new Proxy(value,{});
    r.syncCodexListRows('selectedCodexMessages');
  }});
  r.selectedCodexMessages=rows.slice();
  return r;
}
function pair(start) {
  const both=[make(start,false),make(start,true)];
  const compare=(label, action)=>{
    for(const r of both){
      r.events.length=0;
      action(r);
      const ds=r.codexTimelineDataSource;
      assert.equal(ds.totalCount(),r.codexDisplayedRows.length,label);
      for(let i=0;i<ds.totalCount();i++)assert.equal(ds.getData(i),r.codexDisplayedRows[i],label+' @'+i);
    }
    const [ref,fast]=both;
    assert.deepEqual(norm(fast.events),norm(ref.events),label+' listener phases');
    assert.deepEqual(norm(fast.selectedCodexMessages),norm(ref.selectedCodexMessages),label+' canonical');
    assert.deepEqual(norm(fast.codexDisplayedRows),norm(ref.codexDisplayedRows),label+' all row fields');
    assert.equal(fast.codexUnreadMessages,ref.codexUnreadMessages,label+' unread');
    checks++;
  };
  return {both,compare,
    set(k,v){ compare(k,r=>{r[k]=v;r.syncCodexListRows(k);}); },
    older(rows,cursor){ compare('page '+rows[0].id,r=>r.insertCodexHistoryWindow(
        r.planOlderCodexMessages(rows),cursor??'rollout:'+r.selectedCodexMessages[0].id)); },
    merge(page,auth=false){ compare('latest '+page[0].id,r=>r.mergeLatestCodexMessages(page,auth)); }};
}

const m=(id,turn,role='assistant',extra={})=>Object.assign(new ctx.CodexMessage(),{
  id,turnId:turn,role,text:'测试 '+id,timestamp:1700000000,turnState:'completed'
},extra);
function fixture(count) {
  const all=[];
  for(let i=0;i<count;i++) {
    const timestamp=1700000000 + i*36000;
    const t='t-'+i,at=(id,role,x={})=>m(id+i,t,role,{timestamp,...x});
    all.push(at('u','user',{aliases:['native-'+i]}));
    for(let j=0;j<1+i%5;j++)all.push(at('activity-item-'+j+'-','activity',{
      activityKind:'command',activityStatus:(j===1&&i%3===0)?'failed':'completed',
      aliases:['activity-command-'+j+'-'+i],images:j===2?['image'+i]:[],timestamp:timestamp-40000}));
    if(i%2)all.push(at('p','assistant',{phase:'commentary'}));
    all.push(at('a','assistant',{turnState:i%8?'completed':'failed',phase:'final_answer',
      timestamp:i%4?timestamp:timestamp*1000}));
  }
  return all;
}
const values=fixture(65);
let n=values.length-65;
const reader=pair(values.slice(n));
for(let j=1;n>0;j++) {
  const from=Math.max(0,n-(j*7%16+1));
  const last=reader.both[1].codexDisplayedRows.at(-2);
  reader.older(values.slice(from,n),j%3===0?'opaque-cursor':undefined);
  assert.equal(reader.both[1].codexDisplayedRows.at(-2),last);
  n=from;
}
assert(head>25,'prefix path must be exercised across mixed pages');
reader.set('codexChatUserBrowsing',false);
for(let i=0;i<4;i++){
  const thread='turn-'+i;
  reader.set('selectedCodexActiveTurnId',thread);
  const live=m('part'+i,thread,'assistant',{turnState:'active'});
  reader.merge([live]);
  for(let step=1;step<=6;step++)reader.merge([{...live,text:live.text+'💡'.repeat(step)}]);
  reader.merge([{...live,text:live.text+'💡'.repeat(7),turnState:'completed',phase:'final_answer'}]);
  reader.set('selectedCodexActiveTurnId','');
}
assert(tail>=16,'active start, append, completion and idle must take the tail path');

// Small streaming patches use a separate Rust generation. A duplicate
// completion must neither invalidate the archive nor update visible rows.
{
  const p=pair(values.slice(-110));
  const fast=p.both[1];
  const kernel=fast.transcriptKernel;
  p.merge([values.at(-7),values.at(-1)],true);
  const base=kernel.archive.base;
  assert(base>0);
  const prior=kernel.archive.prior;
  const extra=m('late','late-turn','assistant',{phase:'final_answer'});
  p.merge([extra]);
  p.merge([extra]);
  assert.deepEqual(fast.events,[]);
  assert.equal(kernel.archive.base,base);
  assert.equal(kernel.archive.prior,prior);
  assert(kernel.window.base>=2);
  p.merge([values.at(-2),values.at(-1),extra],true);
}

// Reused identities, non-leading cursors and non-contiguous turns must
// resolve identically to a complete Rust merge, not just look plausible.
const sample=values.slice(-85);
{
  const p=pair(sample);
  const fast=p.both[1];
  fast.codexTimelineEdges.project=()=>{throw Error('injected projection failure');};
  p.older([m('preface','before')]);
  assert.equal(fast.codexTimelineEdges,undefined);
  assert.equal(fast.events.length,1,'no second dataset mutation on recovery');
  p.merge([m('ending','after')]);
  assert(pair(sample).both[1].codexTimelineEdges,'disable only the affected reader');
}
for(const page of [
  [sample[0]], [m('local-draft','draft','user',{deliveryState:'native_queued'})],
  [m('other','other','assistant',{aliases:[sample.at(-1).id]})],
  [m('other',sample[5].turnId)], [m('1234567890abcdef12345678','legacy')],
  [m('dup','other'),m('dup','other')],
  [m('other','other','user',{text:'  <external_codex_apps_open_page>hidden'})],
  [m('again',sample.at(-1).turnId,'user')]
]) {
  const test=pair(sample);
  const prior=head;
  test.older(page);
  assert.equal(head,prior,'ambiguous prefix should use the full path');
}
{
  const test=pair(sample);
  const prior=head;
  test.older([m('context','separate')],sample[4].id);
  assert.equal(head,prior);
  test.merge([m('cross',sample[6].turnId)]);
  test.merge(sample.slice(-4),true);
}
// When Rust ordering is unavailable, cursor IDs that were not included
// in a sparse plan must still anchor the gap in the middle of the list.
for (const kernel of ['missing','insert-failed']) {
  for (const asAlias of [false,true]) {
    const test=pair(sample);
    const slot=sample.findIndex((row,i)=>i>3 && row.aliases.length>0);
    const id=asAlias?sample[slot].aliases[0]:sample[slot].id;
    for (const r of test.both) {
      if(kernel==='missing') r.transcriptKernel=undefined;
      else r.transcriptKernel.insert=()=>undefined;
    }
    test.older([m('gap','inside')], (asAlias?'rollout:':'native:')+id);
    for(const r of test.both) assert.equal(r.selectedCodexMessages[slot].id,'gap',kernel);
  }
}
for(const state of ['codexDesktopStreamText','codexFocusReading','codexNewTaskMode']){
  const test=pair(sample);
  test.set(state,state==='codexDesktopStreamText'?'微调':true);
  assert(!test.both[1].codexTimelineEdges.matches(test.both[1].selectedCodexMessages));
  test.older([m('old','outside')]);
  test.set(state,state==='codexDesktopStreamText'?'':false);
}
// A full snapshot can replace a single interior item without changing the
// count, first/last objects or active turn. Never preserve an old plain array.
{
  const p=pair(sample);
  p.older([m('preface','before')]);
  const replacement=p.both[0].selectedCodexMessages.slice();
  const slot=replacement.findIndex((row,i)=>i>10 && row.role==='assistant');
  replacement[slot]={...replacement[slot],text:'已校正的正文'};
  p.compare('same-sized snapshot',r=>{r.selectedCodexMessages=replacement.slice();});
  p.older([m('prior','prior')]);
  p.merge([m('after','after')]);
  for (const r of p.both) assert.equal(r.selectedCodexMessages[slot+1].text,'已校正的正文');
}
// Archive animations own the segmentation until the last held command
// has folded; a later page must be allowed back onto the fast path.
{
  const command=id=>m(id,'last','activity',{activityKind:'command',activityStatus:'completed'});
  const p=pair([...sample,command('one'),command('two')]);
  p.set('codexChatUserBrowsing',false);
  p.compare('hold command',r=>{
    r.codexCommandArchive={ids:()=>new Set(['two']),next:()=>100};
    r.syncCodexListRows('archiveFold');
  });
  assert(!p.both[1].codexTimelineEdges.matches(p.both[1].selectedCodexMessages));
  assert.equal(p.both[1].codexDisplayedRows.at(-2).items.length,1);
  p.compare('fold command',r=>{
    r.codexCommandArchive={ids:()=>new Set(),next:()=>-1};
    r.syncCodexListRows('archiveFold');
  });
  const folded=p.both[1].codexDisplayedRows.at(-2);
  assert.equal(folded.items.length,2);
  const prior=head;
  p.older([m('older','before')]);
  assert.equal(head,prior+1);
  assert.equal(p.both[1].codexDisplayedRows.at(-2),folded);
}
// A compact terminal delta may omit attachments that arrived on the live
// row. The same applies after a history prepend and a late active replay.
{
  const p=pair(sample);
  const file=Object.assign(new ctx.CodexResource(),{resourceId:'test.pdf',title:'附件'});
  const start=m('media','media-turn','assistant',{turnState:'active',text:'预览',
    images:['image-a','image-b'],imageCount:2,resources:[file]});
  const end=m('media','media-turn','assistant',{phase:'final_answer',text:'预览完成'});
  p.set('selectedCodexActiveTurnId','media-turn');
  p.merge([start]);
  p.older([m('earlier','earlier')]);
  p.merge([end]);
  p.merge([end]);
  p.set('selectedCodexActiveTurnId','');
  p.merge([start]);
  for (const r of p.both) {
    const matches=r.codexDisplayedRows.filter(row=>row.items[0]?.id===start.id);
    assert.equal(matches.length,1);
    const reply=matches[0].items[0];
    assert.equal(reply.text,end.text);
    assert.deepEqual(norm(reply.images),start.images);
    assert.equal(reply.resources[0],file);
  }
}
// Reject a kernel which declines a single-row patch without touching the
// current assignment. The normal merge sees the original page exactly once.
{
  const p=pair(sample), kernel=p.both[1].transcriptKernel;
  let calls=0;
  kernel.latestEdge=()=>undefined;
  const merge=kernel.latest.bind(kernel);
  kernel.latest=(...args)=>{calls++;return merge(...args);};
  p.merge([m('end','after')]);
  assert.equal(calls,1);
  assert.equal(p.both[1].selectedCodexMessages.length,sample.length+1);
}
// Exercise every cut within the same command group, overlapping pages,
// transitions across midnight and a full refresh during streaming.
for(let shift=0;shift<13;shift++){
  const data=values.slice(-115);
  const split=31+shift;
  const p=pair(data.slice(split));
  p.older(data.slice(split-8,split));
  p.older(data.slice(split-17,split-6));
  p.set('selectedCodexActiveTurnId',data[split+12].turnId);
  p.set('selectedCodexActiveTurnId','');
  const live=m('live','live-turn','assistant',{aliases:['wire-id'],turnState:'active'});
  p.set('selectedCodexActiveTurnId',live.turnId);
  p.merge([live]);
  p.merge([{...live,id:'wire-id',aliases:[],text:'测试 live 追加'}]);
  p.merge([{...live,text:'测试 live 追加后'}]);
  p.merge(data.slice(-6),true);
  p.older(data.slice(0,split-17));
  p.merge([{...live,text:'测试 live 追加后完成',phase:'final_answer',turnState:'completed'}]);
  p.set('selectedCodexActiveTurnId','');
}
console.log('PASS: '+checks+' differential states; '+head+' head / '+tail+' tail / '+full+' full projections');
