const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const tree = ts.createSourceFile('RemoteInputClient.ts', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const classes = tree.statements.filter(ts.isClassDeclaration);
const wire = classes.find(node => node.name?.text === 'CodexWireMessage');
const client = classes.find(node => node.name?.text === 'RemoteInputClient');
assert(wire && client);
const wanted = ['sendImageToCodex', 'enqueueWithImages', 'uploadImageChunks', 'waitForImageReady', 'settleImageReady',
  'clearImageReadyWaiters', 'createCodexTask', 'stageImage', 'canStageImages', 'imageStageEpoch', 'releaseImage',
  'canSendNativeImages','canStageFiles','fileUploadLimit','sendFileBlock'];
const methods = wanted.map(name => {
  const node = client.members.find(member => member.name?.getText(tree) === name);
  assert(node, name);
  return node.getText(tree);
});
const code = `${wire.getText(tree)}\nclass Harness { ${methods.join('\n')} }`;
const js = ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.CommonJS } }).outputText;
const context = { Map, Set, Promise, Date, Math, Array, setTimeout, clearTimeout, IMAGE_CHUNK_CHARS: 256 * 1024 };
vm.createContext(context);
vm.runInContext(js + ';this.Harness = Harness;', context);

function makeHarness(failAt = -1) {
  const h = new context.Harness();
  const chunks = [];
  const commits = [];
  let errors = 0;
  Object.assign(h, {
    connected: true, socket: {}, currentConfig: {}, activeTransport: 'lan', imageChunkUpload: true, imageBatchLimit: 9,
    routeGeneration: 1, codexRequestGeneration: 1,
    imagePreupload: true, stageEpoch: 1, stageProgress: new Map(),
    imageReadyResolvers: new Map(), imageReadyTimers: new Map(), pendingGatewayMessages: new Map(),
    imageChunkService: { async prepare() { return { mimeType: 'image/jpeg', size: 600000,
      digest: 'a'.repeat(64), encoded: 'A'.repeat(800000), count: 4 }; } },
    createRequestId: () => 'generated', stopPendingGatewayRetry() {},
    listener: { onError() { errors++; } },
    async sendObject(message) {
      chunks.push(message);
      if (message.chunkIndex === failAt) return false;
      if (message.chunkIndex === message.chunkCount - 1 &&
        (message.imageBatchIndex ?? 0) + 1 === (message.imageBatchCount ?? 1))
        h.settleImageReady(message.originalRequestId, true, message.imageBatchCount ?? 1);
      return true;
    },
    async enqueueCodexRequest(message) { commits.push(message); return true; }
  });
  return { h, chunks, commits, getErrors: () => errors };
}

(async () => {
  const dataUrl = 'data:image/jpeg;base64,' + 'A'.repeat(800000);
  const tiny = 'data:image/jpeg;base64,QQ==';
  const offline = makeHarness();
  Object.assign(offline.h,{activeTransport:'gateway',gatewayReadsPaused:true,nativeQueueImages:true});
  assert.equal(await offline.h.stageImage('stage',tiny,()=>{}),false);
  for (const mode of ['desktop','native_queue','background']) {
    assert.equal(await offline.h.sendImageToCodex('thread','text',[tiny],'image/jpeg',
      'enter','','','default','',mode,'offline'),false);
  }
  assert.equal(offline.chunks.length+offline.commits.length,0,'offline images never enter the gateway queue');
  const batch = makeHarness();
  const mockPrepare = batch.h.imageChunkService.prepare;
  batch.h.imageChunkService.prepare = async url => url !== tiny ? mockPrepare() :
    {mimeType:'image/jpeg',size:1,encoded:'QQ==',count:1,digest:'b'.repeat(64)};
  const sendBatch = (h, images, mode = 'desktop') => h.sendImageToCodex('thread', 'caption',
    images, 'image/jpeg', 'enter', '', '', 'default', '', mode, 'batch');
  assert.equal(await sendBatch(batch.h, [tiny, dataUrl, tiny]), true);
  assert.deepEqual(batch.chunks.map(c => c.imageBatchIndex), [0,1,1,1,1,2]);
  assert.equal(new Set(batch.chunks.map(c => c.id)).size, 6);
  assert(batch.chunks.every(c => c.transferId === 'batch' && c.imageBatchCount === 3));
  assert.equal(batch.commits.length, 1);
  assert.equal(batch.commits[0].imageBatchCount, 3);
  assert.equal(batch.commits[0].imageTransferId, 'batch');
  assert.equal(batch.commits[0].imageData, '');
  assert.equal(batch.commits[0].text, 'caption');
  const staged = makeHarness();
  staged.h.imageChunkService.prepare = batch.h.imageChunkService.prepare;
  assert.equal(await staged.h.stageImage('img-one',tiny,()=>{}),true);
  assert.equal(await staged.h.stageImage('img-two',dataUrl,()=>{}),true);
  assert.equal(staged.commits.length,0);
  const commit = ids => staged.h.sendImageToCodex('thread', 'caption', [tiny, dataUrl],
    'image/jpeg', 'enter', '', '', 'default', '', 'desktop', 'commit', ids);
  assert.equal(await commit(['img-one']),false);
  assert.equal(await commit(['img-one','img-two']),true);
  assert.equal(staged.chunks.length,5);
  assert(staged.chunks.every(c=>c.type==='codex_image_stage'));
  assert.equal(staged.commits.length,1);
  assert.equal(staged.commits[0].imageData,'');
  assert.equal(staged.commits[0].imageStageIds.join(','),'img-one,img-two');
  staged.h.clearImageReadyWaiters();
  assert.equal(await commit(['img-one','img-two']),false);
  assert.equal(staged.commits.length,1);
  const old = makeHarness();
  const native = makeHarness();
  const sendNative = () => native.h.sendImageToCodex('thread', '', [tiny, dataUrl],
    'image/jpeg', 'enter', '', '', 'default', '', 'native_queue', 'native-id', ['ref-a','ref-b']);
  assert.equal(await sendNative(),false,'multi-image support alone does not authorize native image delivery');
  native.h.nativeQueueImages=true;
  assert.equal(await sendNative(),true);
  assert.equal(native.chunks.length,0);
  const nativeWire=native.commits[0];
  assert.equal(nativeWire.type,'codex_image_send');
  assert.equal(nativeWire.deliveryMode,'native_queue');
  assert.equal(nativeWire.id,'native-id');
  assert.equal(nativeWire.text,'');
  assert.equal(nativeWire.imageData,'');
  assert.equal(nativeWire.imageStageIds.join(','),'ref-a,ref-b');
  assert.equal(nativeWire.imageBatchCount,2);
  native.h.clearImageReadyWaiters();
  assert.equal(native.h.canSendNativeImages(),false);
  assert.equal(await sendNative(),false);
  assert.equal(native.commits.length,1,'switching away must revoke staged/native capability');
  const mixed = makeHarness();
  mixed.h.nativeQueueImages = true;
  const fileId = 'file-v1-0123456789abcdef';
  const commitMixed = () => mixed.h.sendImageToCodex('thread','inspect',[tiny,''],
    'image/jpeg','enter','','','default','','native_queue','one-request',['ref-a',fileId]);
  assert.equal(await commitMixed(),false,'old Bridge must not receive a partial prompt');
  mixed.h.fileStage = true;
  assert.equal(mixed.h.fileUploadLimit(),1024*1024*1024);
  assert.equal(await commitMixed(),true);
  assert.equal(mixed.commits.length,1);
  assert.equal(mixed.commits[0].id,'one-request');
  assert.equal(mixed.commits[0].imageStageIds.join(','),'ref-a,'+fileId);
  assert.equal(mixed.chunks.length,0);
  mixed.h.activeTransport='gateway';
  assert.equal(mixed.h.fileUploadLimit(),200*1024*1024);
  mixed.h.fileAcks=new Map();
  const packet={action:'append',transferId:fileId};
  const ack=mixed.h.sendFileBlock(packet);
  mixed.h.fileAcks.get(packet.id)({ok:true,action:'finish',transferId:fileId,offset:123});
  assert.equal(mixed.h.fileAcks.size,1,'wrong action cannot acknowledge an append');
  mixed.h.fileAcks.get(packet.id)({...packet,ok:true,offset:24});
  assert.equal(await ack,24);
  const interruptedFile=mixed.h.sendFileBlock(packet);
  mixed.h.clearImageReadyWaiters();
  await assert.rejects(interruptedFile,/连接中断/);
  assert.equal(mixed.h.fileAcks.size,0);
  assert.equal(mixed.h.canStageFiles(),false);
  assert.equal(mixed.commits.length,1);
  const wrongAck = makeHarness();
  wrongAck.h.imageChunkService.prepare = batch.h.imageChunkService.prepare;
  wrongAck.h.sendObject = async m => {
    if (m.imageBatchIndex === 1) wrongAck.h.settleImageReady(m.originalRequestId, true);
    return true;
  };
  assert.equal(await sendBatch(wrongAck.h,[tiny,tiny]),false);
  assert.equal(wrongAck.commits.length,0,'a single-photo acknowledgement cannot commit a batch');
  old.h.imageBatchLimit = 1;
  assert.equal(await sendBatch(old.h,[tiny,tiny]),false);
  assert.equal(await sendBatch(old.h,[tiny,tiny],'native_queue'),false);
  assert.equal(old.chunks.length + old.commits.length,0);
  const cut = makeHarness(2);
  cut.h.imageChunkService.prepare = batch.h.imageChunkService.prepare;
  assert.equal(await sendBatch(cut.h,[tiny,dataUrl]),false);
  assert.equal(cut.commits.length,0);
  assert.equal(cut.h.imageReadyTimers.size,0);
  const create = makeHarness();
  assert.equal(await create.h.createCodexTask('work','new','','','default','',[dataUrl,dataUrl],
    'image/jpeg','background','create-multi'),true);
  assert.equal(create.commits.length,1);
  assert.equal(create.commits[0].imageBatchCount,2);
  assert(create.chunks.every(c => c.originalOperation === 'codex_create'));
  const test = makeHarness();
  assert.equal(await test.h.sendImageToCodex('thread', 'hello', dataUrl, 'image/jpeg', 'enter',
    '', '', 'default', '', 'background', 'request'), true);
  assert.deepEqual(test.chunks.map(item => item.chunkIndex), [0, 1, 2, 3]);
  assert(test.chunks.every(item => item.originalRequestId === 'request' && item.type === 'codex_image_chunk'));
  assert.equal(test.commits.length, 1);
  assert.equal(test.commits[0].imageTransferId, 'request');
  assert.equal(test.commits[0].imageData, '');
  assert.equal(test.h.imageReadyResolvers.size, 0);
  const interrupted = makeHarness(1);
  assert.equal(await interrupted.h.sendImageToCodex('thread', 'hello', dataUrl, 'image/jpeg', 'enter',
    '', '', 'default', '', 'background', 'request'), false);
  assert.equal(interrupted.commits.length, 0, 'an incomplete image never submits a task');
  assert.equal(interrupted.getErrors(), 1);
  const legacy = makeHarness();
  legacy.h.imageChunkUpload = false;
  assert.equal(await legacy.h.sendImageToCodex('thread', 'hello', dataUrl, 'image/jpeg', 'enter',
    '', '', 'default', '', 'background', 'request'), true);
  assert.equal(legacy.chunks.length, 0);
  assert.equal(legacy.commits[0].imageData, dataUrl);
  const boundary = makeHarness();
  const single = 'data:image/jpeg;base64,' + 'A'.repeat(256 * 1024);
  assert.equal(await boundary.h.sendImageToCodex('thread', 'hello', single, 'image/jpeg', 'enter',
    '', '', 'default', '', 'background', 'boundary'), true);
  assert.equal(boundary.chunks.length, 0, 'a single chunk uses the legacy envelope');
  assert.equal(boundary.commits[0].imageData, single);
  const switched = makeHarness();
  switched.h.sendObject = async message => {
    switched.chunks.push(message);
    if (message.chunkIndex === message.chunkCount - 1) {
      switched.h.settleImageReady(message.originalRequestId, true);
      switched.h.socket = {};
    }
    return true;
  };
  assert.equal(await switched.h.sendImageToCodex('thread', 'hello', dataUrl, 'image/jpeg', 'enter',
    '', '', 'default', '', 'background', 'switch'), false);
  assert.equal(switched.commits.length, 0, 'connection change after ready cannot submit');
  for (const phase of ['prepare','first','last','commit','create']) {
    const {h, chunks, commits, getErrors} = makeHarness();
    h.activeTransport = 'gateway';
    h.currentConfig.targetDeviceId = 'A';
    const change = () => {
      h.currentConfig.targetDeviceId = 'B';
      h.codexRequestGeneration++;
    };
    const prepare = h.imageChunkService.prepare;
    const send = h.sendObject;
    const upload = h.uploadImageChunks.bind(h);
    h.imageChunkService.prepare = async () => {
      const result = await prepare();
      if (phase === 'prepare') change();
      return result;
    };
    h.sendObject = async message => {
      assert.equal(h.currentConfig.targetDeviceId, 'A');
      const result = await send(message);
      if ((phase === 'first' && !message.chunkIndex) ||
          (phase === 'last' && message.chunkIndex === message.chunkCount - 1)) change();
      return result;
    };
    h.uploadImageChunks = async (...args) => {
      const result = await upload(...args);
      if (phase === 'commit') change();
      if (phase === 'create') h.routeGeneration++;
      return result;
    };
    const sent = phase === 'create' ?
      await h.createCodexTask('work', 'hello', '', '', 'default', '', dataUrl, 'image/jpeg', 'background', phase) :
      await h.sendImageToCodex('thread', 'hello', dataUrl, 'image/jpeg', 'enter', '', '', 'default', '', 'background', phase);
    assert.equal(sent, false, phase);
    assert.equal(chunks.length, phase === 'prepare' ? 0 : phase === 'first' ? 1 : 4, phase);
    assert.equal(commits.length, 0, phase);
    assert.equal(h.imageReadyResolvers.size, 0, phase);
    assert.equal(getErrors(), 0, 'an old target error should not leak to the new one');
  }
  const tick = () => new Promise(resolve => setImmediate(resolve));
  for (const phase of ['prepare', 'send', 'disconnect', 'timeout']) {
    const {h, commits, chunks} = makeHarness();
    const prepare = h.imageChunkService.prepare;
    const originalSend = h.sendObject;
    let resume;
    const block = () => new Promise(resolve => { resume = resolve; });
    if (phase === 'prepare') h.imageChunkService.prepare = block;
    else h.sendObject = m => m.type === 'codex_image_release' ? Promise.resolve(true) : block();
    let result = 'pending';
    const attempt = h.stageImage('hung',tiny,()=>{}).then(ok => result = ok);
    await tick();
    assert.equal(typeof resume,'function');
    assert.equal(await h.stageImage('hung',tiny,()=>{}),false);
    assert(h.stageProgress.has('hung'),'a duplicate start cannot remove the active progress callback');
    if (phase === 'disconnect') h.clearImageReadyWaiters();
    else if (phase === 'timeout') h.settleImageReady('hung',false);
    else h.releaseImage('hung',h.imageStageEpoch());
    await tick();
    assert.equal(result,false,phase + ': cancellation must not depend on a native promise settling');
    assert.equal(h.stageProgress.size+h.imageReadyTimers.size+h.imageReadyResolvers.size,0);
    assert.equal(commits.length,0);
    h.imageChunkService.prepare=prepare;
    h.imagePreupload=true;
    h.sendObject=originalSend;
    assert(await h.stageImage('retry',tiny,()=>{}));
    resume(phase === 'prepare' ? await prepare() : true);
    await attempt;
    await tick();
    const data = chunks.filter(m=>m.type!=='codex_image_release');
    assert.equal(data.length,4);
    assert(data.every(m=>m.transferId==='retry'),'a late completion must not restart a canceled upload');
  }
  const retry=makeHarness();
  let attemptId=0;
  retry.h.createRequestId=()=> 'attempt-'+(++attemptId);
  const ids=[];
  const send=retry.h.sendObject;
  retry.h.sendObject=async m=>{
    ids.push(m.id);
    return ids.length===1 ? false : send(m);
  };
  const resend=()=>retry.h.sendImageToCodex('thread','hello',dataUrl,'image/jpeg','enter',
    '','','default','','background','same-command');
  assert.equal(await resend(),false);
  assert.equal(await resend(),true);
  assert.equal(new Set(ids).size,5,'single-image retries must not reuse old relay frame IDs');
  assert.equal(retry.commits.length,1);
  assert.equal(retry.commits[0].id,'same-command');
  assert.equal(retry.commits[0].imageTransferId,'same-command');
  console.log('PASS: ready-before-submit image upload, aborted transfer and old Bridge fallback');
})().catch(error => { console.error(error); process.exitCode = 1; });
