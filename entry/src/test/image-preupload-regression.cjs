const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const load = (name, globals) => {
  const code = fs.readFileSync(path.resolve(__dirname, '../main/ets', name + '.ets'), 'utf8');
  const exports = {};
  vm.runInNewContext(ts.transpileModule(code, {compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
  }}).outputText, { exports, ...globals });
  return exports;
};
const {CodexComposerImage} = load('model/CodexComposerDrafts');
let epoch=0, key=0, clock=0;
const requests=[], released=[];
const transport={
  imageStageEpoch:()=>epoch, canStageImages:()=>true, createRequestId:()=>String(++key),
  stageImage(id,data,progress){return new Promise(resolve=>requests.push({id,data,progress,resolve}));},
  releaseImage(id,e){released.push([id,e]);}
};
const {CodexImageUploads} = load('service/CodexImageUploads', {
  setTimeout:()=>1, clearTimeout(){}, Date:{now:()=>clock}
});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  const uploader=new CodexImageUploads(transport,()=>{});
  const images=['one','two','three'].map(data=>new CodexComposerImage('same',data,1));
  const [a,b,c]=images;
  assert.equal(uploader.references(images).length,0);
  uploader.start(images);
  uploader.start(images);
  assert.equal(requests.length,2);
  requests[0].progress(35);
  requests[0].progress(5);
  assert.equal(uploader.progress(a),35);
  requests[1].resolve(true); await tick();
  assert.equal(uploader.progress(b),100);
  assert.equal(requests.length,3);
  requests[0].resolve(false); requests[2].resolve(true); await tick();
  assert.equal(uploader.references(images),undefined);
  assert.equal(uploader.progress(a),-1);
  uploader.retry(b); uploader.retry(a); uploader.retry(a);
  assert.deepEqual(requests.map(r=>r.data),['one','two','three','one']);
  requests[3].resolve(true); await tick();
  assert.equal(uploader.references(images).join(','),'4,2,3');
  uploader.remove([b]);
  assert.equal(uploader.references([a,c]).join(','),'4,3');
  assert(released.some(([id])=>id==='2'));
  uploader.invalidate([a]);
  assert.equal(uploader.progress(a),-1);
  assert.equal(uploader.progress(c),100);
  clock+=541000;
  assert.equal(uploader.progress(c),-1);
  assert.equal(uploader.references([a,c]),undefined);
  uploader.retry(c); epoch++;
  requests[4].resolve(true); await tick();
  assert.equal(uploader.progress(c),-1);
  uploader.retry(c); uploader.remove([c]);
  requests[5].progress(70); requests[5].resolve(true); await tick();
  assert.equal(uploader.progress(c),-2);
  uploader.clear();
  const inbox = load('service/SharedImageInbox', {require(id){
    if (id==='@kit.ShareKit') return {systemShare:{getSharedData:want=>want.data}};
    if (id==='@kit.ArkData') return {uniformTypeDescriptor:{
      UniformDataType:{IMAGE:'general.image'},getTypeDescriptor:type=>({belongsTo:()=>type==='public.jpeg'})
    }};
    if (id==='../model/CodexComposerDrafts') return {CODEX_IMAGE_LIMIT:9};
    throw new Error(id);
  }}).default;
  const action='ohos.want.action.sendData';
  const record=n=>({utd:'public.jpeg',uri:'file://media/Photo/'+n});
  const batch=rows=>({action,data:{getRecords:()=>rows}});
  assert.equal(inbox.accept({action:'home'}),false);
  inbox.accept(batch([record(1),record(1),record(2)])); await tick();
  let offered,error;
  inbox.setListener((uris,err)=>{offered=uris; error=err;});
  assert.equal(offered.join(','),[record(1).uri,record(2).uri].join(','));
  for(const rows of [[record(1), {...record(2),utd:'general.text'}],
      [{...record(3),uri:'file://com.yinhe.starly/private'}],
      [record('%2e%2E/secret')], Array(10).fill(record(4))]){
    inbox.accept(batch(rows)); await tick();
    assert.equal(offered.length,0);
    assert(error);
  }
  let finish;
  inbox.accept({action,data:new Promise(resolve=>{finish=resolve})});
  inbox.accept(batch([record(8)])); await tick();
  finish(batch([record(9)]).data); await tick();
  assert.equal(offered[0],record(8).uri);
  inbox.dismiss();
  assert.equal(offered.length,0);
  assert.equal(requests.length,6,'sharing must not start a transfer');
  console.log('Image staging regression passed');
})().catch(e=>{console.error(e); process.exitCode=1;});
