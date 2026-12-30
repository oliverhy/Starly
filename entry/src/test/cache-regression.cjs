const fs = require('fs');
const path = require('path');
const vm = require('vm');
const crypto = require('crypto');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/CodexUiStateStore.ets'), 'utf8');
const files = new Map(); const handles = new Map(); let sequence = 0;
let requestedBytes=0;
const settings = new Map([['mainSection', 'codex']]);
const context = { exports: {}, preferences: {
  async getPreferences() { return {
    async get(key, fallback) { return settings.get(key) ?? fallback; },
    async put(key, value) { assert(value.length <= 8192, 'Preferences string cap'); settings.set(key, value); },
    async flush() {}
  }; }
}, util: { TextEncoder: class { encodeInto(text) { return new TextEncoder().encode(text); } } },
cryptoFramework: { createMd() { let value; return {
  async update(data) { value = data.data; },
  async digest() { return { data: new Uint8Array(crypto.createHash('sha256').update(value).digest()) }; }
}; } }, fileIo: {
  OpenMode: { WRITE_ONLY: 1, CREATE: 2, TRUNC: 4 },
  async open(name) { const fd = ++sequence; handles.set(fd, { name, bytes: Buffer.alloc(0) }); return { fd }; },
  async write(fd, input) { requestedBytes+=input.byteLength;const handle = handles.get(fd); const part = Buffer.from(input).subarray(0, 1024);
    handle.bytes = Buffer.concat([handle.bytes, part]); return part.length; },
  async close(target) { const handle = handles.get(target.fd); files.set(handle.name, handle.bytes.toString('utf8')); handles.delete(target.fd); },
  async rename(from, to) { assert(files.has(from)); files.set(to, files.get(from)); files.delete(from); },
  unlinkSync(name) { assert(name.endsWith('.tmp'));files.delete(name); },
  accessSync(name) { return files.has(name); },
  async readText(name) { if (!files.has(name)) throw new Error('absent'); return files.get(name); }
} };
vm.createContext(context);
const body = source.slice(source.indexOf('export class CodexUiState'), source.indexOf('export default'));
vm.runInContext(ts.transpileModule(`const STORE_NAME='state'; const COMPUTER_STATES_KEY='computerStates'; ${body}`, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText + ';this.Store=CodexUiStateStore;', context);
(async () => {
  const store = new context.Store();
  const first = new context.exports.CodexUiState();
  first.cachedThreadJson = '中'.repeat(12000); first.selectedThreadId = 'first'; first.cacheSavedAt = Date.now();
  const second = new context.exports.CodexUiState();
  second.cachedThreadJson = '末'.repeat(14000); second.selectedThreadId = 'second'; second.cacheSavedAt = Date.now();
  second.cachedThreads = { second: second.cachedThreadJson };
  await Promise.all([store.save({ filesDir: '/private' }, 'pc-1', first), store.save({ filesDir: '/private' }, 'pc-1', second)]);
  const loaded = await store.load({ filesDir: '/private' }, 'pc-1');
  assert.equal(loaded.selectedThreadId, 'second');
  assert.equal(loaded.cachedThreadJson, second.cachedThreadJson);
  assert.equal(loaded.cachedThreads.second, second.cachedThreadJson);
  assert.equal(handles.size, 0); assert.equal(files.size, 1);
  assert(requestedBytes<3*(Buffer.byteLength(first.cachedThreadJson)+Buffer.byteLength(second.cachedThreadJson)+2000),
    'short writes must not keep copying the whole remainder');
  assert.equal([...files.values()][0].split(second.cachedThreadJson).length,2,
    'the selected thread must be stored once even when it is also in the recent task list');
  const newer=JSON.stringify({id:'second',messages:[{text:'latest'}]});
  const legacy=JSON.stringify({selectedThreadId:'second',cachedThreadJson:newer,
    cachedThreads:{first:'one',second:'older'}});
  const restored=new context.exports.CodexUiState();
  store.applySerializedState(restored,legacy);
  assert.equal(restored.cachedThreads.second,newer,'do not revive an out-of-date copy when migrating old cache files');
  assert.equal(restored.cachedThreads.first,'one');
  for(const invalid of ['{bad',JSON.stringify({id:'other',messages:[]}),JSON.stringify({id:'second'})]){
    store.applySerializedState(restored,JSON.stringify({selectedThreadId:'second',cachedThreadJson:invalid,
      cachedThreads:{second:newer}}));
    assert.equal(restored.cachedThreadJson,newer,'mismatched or corrupt standalone copy must not replace the matching task');
    assert.equal(restored.cachedThreads.second,newer);
  }
  const damaged=new context.exports.CodexUiState();
  store.applySerializedState(damaged,JSON.stringify({selectedThreadId:'x',cachedThreads:{x:null,y:45,z:'ok'}}));
  assert.deepEqual(Object.keys(damaged.cachedThreads),['z'],'bad entries do not poison the cache budget');
  const writeBytes=context.fileIo.write,rename=context.fileIo.rename;
  for (const failure of ['zero','invalid','write','rename']){
    let attempt=0;
    context.fileIo.write=async (fd,input)=>{
      if(++attempt===2){
        if(failure==='zero')return 0;
        if(failure==='invalid')return input.byteLength+1;
        if(failure==='write')throw new Error('simulated disk error');
      }
      return writeBytes(fd,input);
    };
    if(failure==='rename')context.fileIo.rename=async()=>{throw new Error('simulated replace error');};
    await assert.rejects(store.save({filesDir:'/private'},'pc-1',first));
    context.fileIo.write=writeBytes;context.fileIo.rename=rename;
    assert.equal(handles.size,0);
    assert.equal(files.size,1,'no partial cache is left after '+failure);
    const recovered=await store.load({filesDir:'/private'},'pc-1');
    assert.equal(recovered.cachedThreadJson,second.cachedThreadJson,'preserve last good file on '+failure);
  }
  context.util.TextEncoder=class { encodeInto(text) {
    const inner=new TextEncoder().encode(text),backing=new Uint8Array(inner.length+13);
    backing.fill(42);backing.set(inner,6);return backing.subarray(6,6+inner.length);
  }};
  await store.save({filesDir:'/private'},'pc-1',second);
  assert.equal((await store.load({filesDir:'/private'},'pc-1')).cachedThreadJson,second.cachedThreadJson,
    'write only the encoder view, without neighboring bytes');
  assert.equal([...settings.keys()].includes('computerStates'), false);
  settings.set('selectedThreadId','unowned');
  settings.set('unreadCounts','{"private":3}');
  const blank=await store.load({filesDir:'/private'},'other');
  assert.equal(blank.selectedThreadId,'');
  assert.equal(Object.keys(blank.unreadCounts).length,0);
  const write=store.save({filesDir:'/private'},'pc-1',first);
  const after=await store.load({filesDir:'/private'},'pc-1');
  await write;
  assert.equal(after.selectedThreadId,'first','A→B→A waits for the preceding save');
  const ctx={filesDir:'/private'};
  await store.save(ctx,'pc-1',second);
  const baselineWrites = sequence;
  for(let i=0;i<8;i++) {
    second.cacheSavedAt+=750;
    await store.save(ctx,'pc-1',second);
  }
  assert.equal(sequence,baselineWrites,'unchanged frames do not rewrite history');
  second.mainSection='codex';
  await store.save(ctx,'pc-1',second);
  assert.equal(sequence,baselineWrites);
  assert.equal(settings.get('mainSection'),'codex');
  second.cachedThreads.extra='first';
  await store.save(ctx,'pc-1',second);
  second.cachedThreads.extra='other';
  await store.save(ctx,'pc-1',second);
  second.unreadCounts.extra=2;
  await store.save(ctx,'pc-1',second);
  second.cacheSavedAt+=300001;
  await store.save(ctx,'pc-1',second);
  assert.equal(sequence,baselineWrites+4,'mutations and TTL refresh persist');
  await store.save(ctx,'pc-2',second);
  assert.equal(sequence,baselineWrites+5,'never deduplicate across computers');
  const ref={threadId:'thread',requestId:'original-id',startedAt:123};
  await store.saveReceipts(ctx,'pc-1',[{...ref,text:'sensitive',images:['secret']}]);
  const disk=[...files.keys()].find(key=>key.endsWith('.receipts'));
  assert.deepEqual(JSON.parse(files.get(disk)),[ref],'keep no replayable text or image');
  assert.equal((await new context.Store().load(ctx,'pc-1')).openReceipts[0].requestId,'original-id');
  assert.equal((await store.load(ctx,'other')).openReceipts.length,0);
  await Promise.all([store.saveReceipts(ctx,'pc-1',[ref]),store.saveReceipts(ctx,'pc-1',[])]);
  assert.equal((await store.load(ctx,'pc-1')).openReceipts.length,0);
  files.set(disk,'{');
  assert.equal((await store.load(ctx,'pc-1')).receiptReadFailed,true);
  console.log('PASS: large cache bypasses Preferences cap, multibyte partial writes, atomic replacement and concurrent save ordering');
})().catch(error => { console.error(error); process.exitCode = 1; });
