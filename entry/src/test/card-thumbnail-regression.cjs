const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const reads = [], canceled = [];
const client = {readCodexAttachment(spec) {
  return new Promise((resolve,reject)=>reads.push({spec,resolve,reject}));
}, closeAttachmentReads(owner) {
  canceled.push(owner);
  reads.filter(r=>r.spec.owner===owner).forEach(r=>r.reject(new Error('canceled')));
}};
function moduleAt(file, dependencies) {
  const exports = {};
  const src = fs.readFileSync(path.resolve(__dirname,'../main/ets',file+'.ets'),'utf8');
  const compiled = ts.transpileModule(src, {compilerOptions:{
    target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS
  }}).outputText;
  vm.runInNewContext(compiled, {exports, require:id=>dependencies[id]});
  return exports;
}
const reader = moduleAt('model/CodexAttachmentRead', {'./CodexModels':{CodexResource:class {}}});
const {CodexThumbnailStore} = moduleAt('service/CodexThumbnailStore',{
  '../model/CodexAttachmentRead':reader, './RemoteInputClient':{default:client}
});
const store = new CodexThumbnailStore();
const ready = [];
const watch = (id,resourceId,v='1',thread='first',hasThumbnail=true) =>
  store.watch(id,thread,{resourceId,version:v,hasThumbnail,size:500},src=>ready.push([id,src]));
const next = () => new Promise(resolve=>setImmediate(resolve));
(async()=>{
  watch('old','A','1','first',false);
  assert.equal(reads.length,0);
  watch('card','A'); watch('strip','A'); watch('second','B'); watch('removed','C'); watch('new','A','2');
  assert.equal(reads.length,2,'visible card and collapsed strip share the same read');
  const spec = reads[0].spec;
  assert.equal(spec.mode,'thumbnail');
  const wire = {resourceId:'A',version:'1',previewMode:'thumbnail',offset:0,size:3,total:500,
    mimeType:'image/jpeg',data:'/9j/'};
  assert.equal(reader.attachmentReplyData(spec,wire),wire.data);
  for(const bad of [{resourceId:'B'},{version:'2'},{total:501},{offset:1},{mimeType:'image/png'},
    {size:24579,data:'/9j/'.repeat(8193)},{previewMode:'range'},{data:'AAAA'}])
    assert.throws(()=>reader.attachmentReplyData(spec,{...wire,...bad}));
  store.unwatch('removed');
  store.unwatch('card');
  reads[0].resolve(wire.data); await next();
  assert.deepEqual(ready,[['strip','data:image/jpeg;base64,/9j/']]);
  assert.equal(reads.length,3);
  assert.equal(reads[2].spec.resource.version,'2','changed revision bypasses cache');
  watch('return','A');
  assert.equal(ready.at(-1)[0],'return');
  watch('other','A','1','another');
  reads[1].reject(new Error('offline')); await next();
  assert.equal(reads[3].spec.thread,'another','never reuse across threads');
  reads[2].resolve(wire.data); reads[3].resolve(wire.data); await next();
  watch('retry','B');
  assert.equal(reads.length,5,'failed read is retryable on re-entry');
  reads[4].resolve(wire.data); await next();
  const rid = 'a'.repeat(32);
  const reference = 'starly-frame:'+rid+':3:720:360';
  assert.equal(reader.codexInlineFrame(reference).ratio,2);
  for(const bad of [reference+'!',reference.replace('720','721'),reference.replace(':3:',':262145:'),
    reference.replace(rid,'file:///x'),reference.replace(':360',':0')]) {
    assert.equal(reader.codexInlineFrame(bad),undefined);
  }
  store.watchFrame('hidden','first',reference,()=>assert.fail('hidden frame received'));
  store.watchFrame('visible','first',reference,src=>ready.push(['inline',src]));
  store.unwatch('hidden');
  assert.equal(reads.length,6);
  const req=reads[5].spec;
  assert.equal(req.mode,'inlineFrame');
  const frame={...wire,total:3,previewMode:'inlineFrame',resourceId:rid,version:rid};
  for(const patch of [{version:'x'},{offset:1},{size:2},{data:'AAAA'},{mimeType:'text/plain'}])
    assert.throws(()=>reader.attachmentReplyData(req,{...frame,...patch}));
  reads[5].resolve(reader.attachmentReplyData(req,frame)); await next();
  assert.deepEqual(ready.at(-1),['inline','data:image/jpeg;base64,/9j/']);
  store.watchFrame('opened','first',reference,src=>ready.push(['opened',src]));
  assert.equal(reads.length,6,'opening uses the same preview without a second read');
  store.watchFrame('switch','other',reference,src=>ready.push(['other',src]));
  reads[6].reject(new Error('expired')); await next();
  assert.deepEqual(ready.at(-1),['other','']);
  store.retryVisible('first');
  assert.equal(reads.length,7,'unrelated refresh must not retry another thread');
  store.retryVisible('other');
  assert.equal(reads.length,8,'same ref is retried when the Bridge refreshes the page');
  reads[7].resolve(frame.data); await next();
  assert.deepEqual(ready.at(-1),['other','data:image/jpeg;base64,/9j/']);
  const once = [];
  store.watchFrame('card','joined',reference,src=>ready.push(['joined',src]));
  store.watchFrame('tap','joined',reference,src=>once.push(src),true);
  store.retryVisible('joined');
  reads[8].reject(new Error('stale request before fresh snapshot')); await next();
  assert.equal(reads.length,10,'refresh racing a failed read grants exactly one retry');
  reads[9].resolve(frame.data); await next();
  assert.deepEqual(ready.at(-1),['joined','data:image/jpeg;base64,/9j/']);
  assert.deepEqual(once,[''],'a failed tap must not open a viewer later');
  watch('one','slow-a');watch('two','slow-b');watch('three','fast');
  assert.equal(reads.length,12);
  store.unwatch('one');await next();
  assert.equal(canceled.at(-1),reads[10].spec.owner);
  assert.equal(reads[12].spec.resource.resourceId,'fast','abandoned reads cannot stall the next visible row');
  store.unwatch('two');
  watch('same-again','slow-b');
  await next();
  assert.equal(reads[13].spec.resource.resourceId,'slow-b','old cancellation cannot remove a new subscription');
  reads[12].resolve(frame.data); reads[13].resolve(frame.data); await next();
  assert.equal(ready.at(-1)[0],'same-again');
  assert.equal(store.reads.size,0);
  assert.equal(store.active,0);
  store.remember('older',[{id:'answer-id',images:[reference]}]);
  store.watchFrame('old-session','older',reference,()=>assert.fail('late thumbnail crossed computers'));
  assert.equal(reads.at(-1).spec.frameMessageId,'answer-id');
  store.reset();
  await next();
  store.watchFrame('new-session','older',reference,src=>ready.push(['new',src]));
  assert.equal(reads.at(-1).spec.frameMessageId,'');
  reads.at(-1).resolve(frame.data);await next();
  assert.equal(ready.at(-1)[0],'new');
  assert.equal(store.active,0);
  console.log('PASS: thumbnail limits, duplicate subscriptions, cancellation, cache isolation and retry');
})().catch(err=>{console.error(err);process.exitCode=1;});
