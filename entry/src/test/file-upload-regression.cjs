const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createHash} = require('node:crypto');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const compile = (name, globals = {}) => {
  const code = fs.readFileSync(path.resolve(__dirname, '../main/ets', name + '.ets'), 'utf8');
  const exports = {};
  vm.runInNewContext(ts.transpileModule(code, {compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
  }}).outputText, {exports, ...globals});
  return exports;
};
const { CodexComposerImage, CodexComposerDraft } = compile('model/CodexComposerDrafts');
const block = 384 * 1024;
const bytes = Buffer.alloc(block * 2 + 17);
for (let i=0;i<bytes.length;i++) bytes[i]=i%251;
let cursor, opened=0, closed=0, largest=0;
const fileIo={
  OpenMode:{READ_ONLY:0},
  async open(){ opened++; cursor=0; return {fd:1}; },
  async stat(){ return {size:bytes.length, mtime:7}; },
  async read(fd,buffer,options) {
    largest=Math.max(largest,buffer.byteLength);
    assert.equal(options.offset,undefined);
    const n=Math.min(options.length, bytes.length-cursor);
    new Uint8Array(buffer).set(bytes.subarray(cursor,cursor+n));
    cursor+=n;
    return n;
  },
  async close(){closed++;}
};
const {transferFile}=compile('service/CodexFileTransfer',{ require(id){
  if(id==='@kit.ArkTS') return {util:{Base64Helper:class {
    async encodeToString(data){return Buffer.from(data).toString('base64');}
  }}};
  if(id==='@kit.CryptoArchitectureKit') return {cryptoFramework:{createMd(){
    const hash=createHash('sha256');
    return {async update({data}){hash.update(data);}, async digest(){return {data:hash.digest()};}};
  }}};
  if(id==='@kit.CoreFileKit') return {fileIo};
  throw Error(id);
}});
let clock=0;
const {CodexImageUploads}=compile('service/CodexImageUploads',{
  setTimeout:()=>1,clearTimeout(){},Date:{now:()=>clock}
});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  const item=Object.assign(new CodexComposerImage('picker://recording','',bytes.length),
    {fileName:'演示.mp4',isVideo:true,transferId:'file-v1-abcdef0123456789'});
  const other=Object.assign(new CodexComposerImage('other','',bytes.length),
    {fileName:'其他.pdf',transferId:'file-v1-other123456789'});
  assert(!CodexComposerDraft.sameImages([item],[other]));
  const output=[], progress=[];
  let alive=true, offset=0, completed=false;
  const ack=async msg=>{
    assert.equal(msg.transferId,item.transferId);
    assert.equal(msg.size,bytes.length);
    if(msg.action==='begin') return offset;
    if(msg.action==='append'){
      assert.equal(msg.offset,offset);
      const data=Buffer.from(msg.data,'base64');
      output.push(data);
      offset+=data.length;
      if(offset===block) throw new Error('lost ack');
      return offset;
    }
    assert.equal(msg.action,'finish');
    assert.equal(msg.sha256,createHash('sha256').update(bytes).digest('hex'));
    completed=true;
    return offset;
  };
  const start=()=>transferFile(item,2**30,ack,()=>alive,value=>progress.push(value));
  await assert.rejects(start(),/lost ack/);
  assert.equal(completed,false);
  assert.equal(await start(),true);
  assert.equal(completed,true);
  assert.deepEqual(Buffer.concat(output),bytes);
  assert.equal(output.length,3);
  assert.equal(largest,block);
  assert.equal(progress.at(-1),99);
  await assert.rejects(transferFile(item,42,ack,()=>true,()=>{}),/200 MB/);
  assert.equal(opened,2);
  let messages=0;
  assert.equal(await transferFile(item,2**30,async()=>{messages++;alive=false;return 0;},
    ()=>alive,()=>{}),false);
  assert.equal(messages,1);
  assert.equal(opened,closed);
  const photo=new CodexComposerImage('photo','data:image/jpeg;base64,YQ==',1);
  let epoch=1, attempts=0, photos=0, ready;
  const transport={canStageImages:()=>true,canStageFiles:()=>true,imageStageEpoch:()=>epoch,
    createRequestId:()=>String(++photos),stageImage:async()=>true,releaseImage(){},
    async stageFile(file,report,current){
      assert.equal(file.transferId,item.transferId);
      attempts++; report(40);
      if(attempts===1) throw Error('offline');
      return new Promise(resolve=>{ready=()=>resolve(current());});
    }};
  const jobs=new CodexImageUploads(transport,()=>{});
  const selection=[item,photo];
  assert.equal(jobs.references(selection),undefined);
  jobs.start(selection); await tick();
  assert.equal(jobs.progress(item),-1);
  assert.equal(jobs.progress(photo),100);
  jobs.retry(item); await tick();
  assert.equal(jobs.progress(item),40);
  assert.equal(jobs.references(selection),undefined);
  clock=550000; ready(); await tick();
  assert.equal(jobs.references(selection).join(','),item.transferId+',2');
  epoch++;
  assert.equal(jobs.references(selection),undefined);
  jobs.resumeBatch(selection); jobs.resumeBatch(selection); await tick();
  assert.equal(attempts,3);
  assert.equal(jobs.references(selection),undefined);
  ready(); await tick();
  assert.equal(jobs.references(selection).join(','),item.transferId+',3');
  jobs.clear();
  console.log('PASS: bounded file reads, lost ACK resume, digest, cancellation, expiry, mixed commit and reconnect');
})().catch(e=>{console.error(e);process.exitCode=1;});
