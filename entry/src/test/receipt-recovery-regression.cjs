// Run the real wire and page methods, with a virtual clock and no Codex connection.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = file => fs.readFileSync(path.join(__dirname,'../main/ets',file+'.ets'),'utf8');
const page = source('pages/Index'), wire = source('service/RemoteInputClient');
function methods(src,names) {
  return names.map(name=>{
    const index=src.search(new RegExp('^  (?:private )?(?:async )?'+name+'\\(','m'));
    assert(index>=0,name);
    return src.slice(index,src.indexOf('\n  }',index)+4);
  }).join('\n');
}
let now=1000,id=0;
const timers=new Map(), requests=[], events=[];
const ctx=vm.createContext({exports:{}, Observed: x=>x, CodexWireMessage:class {},
  Date:class extends Date {static now(){return now;}},
  setTimeout(fn,ms){timers.set(++id,{fn,at:now+ms});return id;},
  clearTimeout(k){timers.delete(k);}});
const run=s=>vm.runInContext(ts.transpileModule(s,{compilerOptions:{
  target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText,ctx);
function advance(ms){
  now+=ms;
  for(const [k,timer] of [...timers]){
    if(timer.at<=now && timers.delete(k)) timer.fn();
  }
}
run(source('model/CodexModels')); Object.assign(ctx,ctx.exports);
run('this.Peer=class {'+methods(wire,['requestCodexQueueReceipt','handlePayload','acceptQueueVersion','resetReceiptReads',
  'retireCodexSubmission','stopPendingGatewayRetry'])+'}');
const client=Object.assign(new ctx.Peer(),{
  connected:true,activeTransport:'lan',routeGeneration:1,queueEpoch:'bridge',queueRevision:2,
  priorQueueEpochs:new Set(),receiptReads:new Map(),receiptFloors:new Map(),receiptLookup:true,
  readDispatch:new Map(),createRequestId:()=> 'read-'+(++id),pendingGatewayMessages:new Map(),
  pendingRequestOperations:new Map(),sendAttempts:new Map(),requestSentAt:new Map(),clearGatewayRetryTimer(){},
  flushNextGatewayMessage(){this.flushed=true;},
  async enqueueCodexRequest(m){requests.push(m);return true;},
  listener:{onCodexQueueEvent(item){events.push(item);}},
  async requestCodexQueueSnapshot(){this.fallbacks=(this.fallbacks||0)+1;return true;}
});
const row={queueId:'send-1',threadId:'a',state:'completed',deliveryMode:'native_queue'};
function reply(request,extra={}){
  return {type:'codex_queue_receipt',status:'found',queueId:'send-1',threadId:'a',
    id:request.id,queueRevision:5,queueEpoch:'bridge',item:row,...extra};
}
const read=()=>client.requestCodexQueueReceipt('a','send-1');
async function protocol(){
  for(const malformed of [{threadId:'b'},{queueId:'other'},{queueEpoch:'old'},{queueRevision:1},
    {status:'unknown'},{item:{...row,threadId:'b'}},{item:{...row,queueId:'other'}},{item:undefined}]){
    const result=read();
    client.handlePayload(reply(requests.at(-1),malformed));
    assert.equal(await result,false);
  }
  assert.equal(events.length,0);
  const found=read(), req=requests.at(-1);
  client.handlePayload(reply(req),'gateway');
  assert.equal(events.length,0,'foreign route');
  client.handlePayload(reply(req));
  client.handlePayload(reply(req));
  assert.equal(await found,true);
  assert.equal(events.length,1,'accept once');
  assert.equal(client.queueRevision,2,'a single receipt cannot advance the full stream');
  assert.equal(client.acceptQueueVersion({queueEpoch:'bridge',queueRevision:4},true),false);
  for(const rev of [3,4]){
    client.handlePayload({type:'codex_queue_event',item:{...row,state:'queued'},queueEpoch:'bridge',queueRevision:rev});
  }
  assert.equal(events.length,1,'late queue events cannot demote the receipt');
  assert(client.acceptQueueVersion({queueEpoch:'bridge',queueRevision:5},true));
  const expired=read();
  advance(8000);
  assert.equal(await expired,false);
  client.handlePayload(reply(requests.at(-1)));
  assert.equal(events.length,1,'expired response');
  const retired=read();
  client.resetReceiptReads();
  assert.equal(await retired,false);
  assert.equal(client.receiptReads.size,0);
  assert(await read());
  await read();
  assert.equal(client.fallbacks,1,'legacy peer only reads the queue');
  client.pendingGatewayMessages.set('send-1',{attempted:true});
  client.gatewayInFlightId='send-1';
  client.pendingGatewayMessages.set('send-2',{attempted:false});
  client.pendingRequestOperations.set('send-1','codex_image_send');
  client.retireCodexSubmission('send-1');
  assert(client.flushed && !client.pendingRequestOperations.has('send-1'));
  assert.deepEqual([...client.pendingGatewayMessages.keys()],['send-2']);
  assert(requests.every(r=>r.type==='codex_queue_receipt_request' && r.id!==r.queueId &&
    r.threadId==='a' && r.queueId==='send-1' && !r.text && !r.imageData));
}

run(page.slice(page.indexOf('class PendingCodexSend'),page.indexOf('class PageRemoteListener'))+
  'this.Page=class {'+methods(page,['receiptChannelOnline','syncCodexReceiptClocks','scheduleCodexAcknowledgementCheck',
    'markCodexSendRetryable','clearPendingCodexAcknowledgement','applyCodexUiState',
    'setCodexComposerFeedback','clearAcknowledgedCodexComposer','confirmCodexQueueReceipt'])+'}');
async function recovery(){
  const checks=[];
  let settle;
  ctx.remoteInputClient={setDesktopStreaming(){},requestCodexQueueReceipt(thread,key){
    checks.push([thread,key,now]);return new Promise(r=>{settle=r;});
  }};
  const ui=Object.assign(new ctx.Page(),{
    isConnected:true,activeConnectionTransport:'gateway',selectedGatewayDeviceOnline(){return this.online;},
    online:true,readingForeground:true,pendingCodexSends:new Map(),codexQueueItems:[],sharedUris:[],
    async saveOpenCodexReceipts(){this.saved=this.pendingCodexSends.size;return true;},
    restoreCodexDataCache(){},selectedCodexTaskId:'a',codexCommand:'new draft',codexImages:[],
    updatePendingCodexMessage(id,state){this.bubble=state;}
  });
  ui.applyCodexUiState({openReceipts:[{threadId:'a',requestId:'send-1',startedAt:10}]});
  const pending=ui.pendingCodexSends.get('send-1');
  assert.equal(checks.length,1);
  advance(3000);
  ui.online=false;ui.syncCodexReceiptClocks(false);
  advance(90000);
  assert.equal(checks.length,1);
  assert(!pending.retryable);
  ui.online=true;ui.syncCodexReceiptClocks(true);
  advance(1000);
  assert.equal(ui.bubble,'checking_receipt');
  advance(15999);
  assert(!pending.retryable);
  advance(1);
  assert.equal(checks.length,4);
  const stale=settle;
  assert(!pending.retryable,'wait for final read');
  ui.syncCodexReceiptClocks(false);
  stale(false);
  await Promise.resolve();
  assert(!pending.retryable,'lost connection invalidates a pending final read');
  ui.syncCodexReceiptClocks(true);
  advance(0);
  settle(false);
  await Promise.resolve();
  assert(pending.retryable);
  assert.equal(ui.bubble,'receipt_unknown');
  ui.confirmCodexQueueReceipt({...row,threadId:'elsewhere'});
  assert(ui.pendingCodexSends.size);
  ui.confirmCodexQueueReceipt(row);
  assert.equal(ui.saved,0);
  assert.equal(ui.codexCommand,'new draft');
  assert(checks.every(([thread,key])=>thread==='a' && key==='send-1'));
}
protocol().then(recovery).then(()=>console.log('PASS: scoped receipt reads, stale events, restart and connected-time checks'))
  .catch(error=>{console.error(error);process.exitCode=1;});
