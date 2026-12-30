// Exercise actual ArkTS gateway sending helpers with a deterministic socket.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
function method(name) {
  const starts = ['  private ', '  private async ', '  ', '  async '].map(prefix => prefix + name + '(');
  const start = starts.map(value => source.indexOf(value)).find(value => value >= 0);
  assert(start >= 0, name);
  const body = source.indexOf('{', start);
  let depth = 0;
  for (let i = body; i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw Error(`Unterminated ${name}`);
}
const names = ['sendObject', 'handleGatewayAccepted', 'handleGatewayError',
  'scheduleGatewayRetry', 'flushNextGatewayMessage', 'retryPendingGatewayMessages',
  'clearGatewayRetryTimer', 'clearPendingGatewayMessages', 'stopPendingGatewayRetry', 'cancelCodexResource',
  'withdrawUnsentGatewayFrame', 'requestCodexResource', 'resetRequestDispatch', 'handlePayload'];
const js = ts.transpileModule(`class Harness {${names.map(method).join('\n')}}`, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
let now = 100000;
let timerId = 0;
const timers = new Map();
const errors = [];
let encryptCalls = 0;
let holdEncryption = null;
const context = {
  console, JSON, Promise, Map, Number, Math, CodexWireMessage:class {}, AttachmentReadRequest:class {},
  Date: { now: () => now },
  setTimeout(fn, delay) { timers.set(++timerId, { fn, delay }); return timerId; },
  clearTimeout(id) { timers.delete(id); },
  gatewayCryptoService: { async encrypt(payload, config) {
    encryptCalls++;
    if (holdEncryption) await holdEncryption;
    return { type: 'e2ee', counter: ++config.gatewaySendCounter, value: payload.type };
  } }
};
vm.createContext(context);
vm.runInContext(js + ';this.Harness=Harness;', context);

(async () => {
  const sent = [];
  const socket = { async send(raw) { sent.push(raw); return true; } };
  const config = { targetDeviceId: 'pc', gatewaySendCounter: 0, gatewayPeerCounter: 0,
    gatewayPeerCounters: {} };
  const h = new context.Harness();
  let created = 0;
  Object.assign(h, {
    connected: true, socket, currentConfig: config, activeTransport: 'gateway',
    sendAttempts:new Map(), sendAttemptSequence:0,
    pendingGatewayMessages: new Map(), pendingRequestOperations: new Map(), requestSentAt: new Map(),
    resourceRequestIds: new Map(), resourceChunks: {cancel(){}},
    gatewaySendChain: Promise.resolve(true), gatewaySendGeneration: 0, gatewayInFlightId: '',
    gatewayInFlightSentAt: 0, gatewayRetryNotBefore: 0, gatewayTimingLoggedAt: 0,
    gatewayRetryTimer: -1, createRequestId: () => `generated-${++created}`,
    listener: { onError(message) { errors.push(message); }, onGatewayCryptoCounters() {} }
  });
  const ok = await Promise.all([
    h.sendObject({ type: 'codex_send', id: 'one' }),
    h.sendObject({ type: 'codex_interrupt', id: 'two' }),
    h.sendObject({ type: 'codex_watch' })
  ]);
  assert(ok.every(Boolean));
  assert.equal(encryptCalls, 3);
  assert.equal(sent.length, 1, 'later encrypted counters wait for the first acceptance');
  assert.equal(JSON.parse(sent[0]).clientMessageId, 'one');
  assert.equal(JSON.parse(sent[0]).payload.counter, 1);
  h.handleGatewayAccepted({ clientMessageId: 'two' });
  assert(h.pendingGatewayMessages.has('two'), 'an unsolicited acknowledgement cannot remove a queued item');
  h.handleGatewayAccepted({ clientMessageId: 'one', gatewayWaitMs: 2, gatewayStoreMs: 1 });
  assert.equal(JSON.parse(sent[1]).clientMessageId, 'two');
  assert.equal(JSON.parse(sent[1]).payload.counter, 2);
  const secondWire = sent[1];
  h.handleGatewayError({ code: 'rate_limited', clientMessageId: 'two', retryAfterMs: 2000 });
  now += 1999;
  h.clearGatewayRetryTimer();
  h.retryPendingGatewayMessages();
  assert.equal(sent.length, 2, 'backoff delays retry without releasing later counters');
  now += 2;
  h.clearGatewayRetryTimer();
  h.retryPendingGatewayMessages();
  assert.equal(sent[2], secondWire, 'retry reuses the same ID and ciphertext');
  h.handleGatewayAccepted({ clientMessageId: 'two' });
  assert.equal(JSON.parse(sent[3]).clientMessageId, 'generated-1', 'watch frames also receive an outer ID');
  assert.equal(JSON.parse(sent[3]).payload.counter, 3);
  h.handleGatewayAccepted({ clientMessageId: 'generated-1' });
  assert.equal(h.pendingGatewayMessages.size, 0);
  assert.equal(timers.size, 0);

  await h.sendObject({ type: 'codex_approval_decision', id: 'approval' });
  await h.sendObject({ type: 'codex_interrupt', id: 'after-approval' });
  h.stopPendingGatewayRetry('approval');
  assert.equal(JSON.parse(sent.at(-1)).clientMessageId, 'after-approval',
    'stopping an expired in-flight approval cannot stall later work');
  h.handleGatewayAccepted({ clientMessageId: 'approval' });
  assert(h.pendingGatewayMessages.has('after-approval'), 'a late acceptance is ignored');
  h.handleGatewayAccepted({ clientMessageId: 'after-approval' });

  h.pendingGatewayMessages.set('large-pending', {wire:'x'.repeat(32 * 1024 * 1024), deadline:0, attempted:false});
  assert.equal(await h.sendObject({ type: 'codex_send', id: 'over-byte-limit' }), false);
  assert(h.pendingGatewayMessages.has('large-pending'), 'memory limit does not evict old frames');
  h.clearPendingGatewayMessages();

  // The admission deadline also applies while waiting behind another
  // frame, during backoff, and after a network switch/reconnect.
  await h.sendObject({type:'codex_watch',id:'block'});
  const delayed = sent.length;
  await h.sendObject({type:'codex_send',id:'expired'},false,now+8000);
  await h.sendObject({type:'codex_create',id:'expired-create'},false,now+8000);
  await h.sendObject({type:'codex_watch',id:'fresh'});
  now+=9000;
  h.handleGatewayAccepted({clientMessageId:'block'});
  assert.deepEqual(sent.slice(delayed).map(raw=>JSON.parse(raw).clientMessageId),['fresh'],
    'expired commands must not be dispatched when the previous receipt arrives');
  assert(!h.pendingRequestOperations.has('expired-create'));
  h.handleGatewayAccepted({clientMessageId:'fresh'});
  await h.sendObject({type:'input',id:'backoff'},false,now+5000);
  h.handleGatewayError({code:'rate_limited',clientMessageId:'backoff',retryAfterMs:6000});
  await h.sendObject({type:'codex_watch',id:'next'});
  now+=6001;
  h.clearGatewayRetryTimer();
  h.retryPendingGatewayMessages();
  assert.equal(JSON.parse(sent.at(-1)).clientMessageId,'next','do not retry an expired transmission');
  h.handleGatewayAccepted({clientMessageId:'next'});
  assert.equal(timers.size,0);

  // Cancel while the async preparation step hasn't finished yet.
  let unblock;
  holdEncryption=new Promise(resolve=>{unblock=resolve;});
  const cancelled=h.sendObject({type:'codex_resource_request',id:'cancel-read'});
  await new Promise(resolve=>setImmediate(resolve));
  h.cancelCodexResource('cancel-read');
  unblock();
  assert.equal(await cancelled,false,'do not resurrect a request after its reader closes');
  assert.equal(h.pendingGatewayMessages.size,0);
  holdEncryption=null;

  // Reconnect: an attempted write is ambiguous, not a definite failure.
  const errorCount=errors.length;
  await h.sendObject({type:'codex_send',id:'unconfirmed'},false,now+8000);
  const countBeforeReconnect=sent.length;
  h.clearGatewayRetryTimer();
  h.gatewayInFlightId='';
  now+=8500;
  h.retryPendingGatewayMessages();
  assert.equal(sent.length,countBeforeReconnect);
  assert.equal(errors.length,errorCount,'do not report attempted writes as unsent');
  assert.equal(h.pendingGatewayMessages.size,0);
  assert.equal(h.pendingRequestOperations.get('unconfirmed'),'codex_send','allow a late PC receipt');

  await h.sendObject({type:'codex_watch',id:'held'});
  assert.equal(h.withdrawUnsentGatewayFrame('held'),false);
  assert.equal(h.withdrawUnsentGatewayFrame('unknown'),false);
  await h.sendObject({type:'dsh_send',id:'definitely-unsent'},true,now+15000);
  assert.equal(h.withdrawUnsentGatewayFrame('definitely-unsent'),true);
  await h.sendObject({type:'codex_send',id:'same'},false,now+8000);
  now+=9000;
  await h.sendObject({type:'codex_send',id:'same'},false,now+8000);
  h.handleGatewayAccepted({clientMessageId:'held'});
  assert.equal(JSON.parse(sent.at(-1)).clientMessageId,'same','an explicit same-id retry gets a new time budget');
  h.handleGatewayAccepted({clientMessageId:'same'});
  assert.equal(timers.size,0);

  // A transport/identity change during asynchronous encryption cannot send
  // the resulting ciphertext to the new socket or restore cleared messages.
  let release;
  holdEncryption = new Promise(resolve => { release = resolve; });
  const stale = h.sendObject({ type: 'codex_send', id: 'stale' });
  await Promise.resolve();
  await Promise.resolve();
  h.clearPendingGatewayMessages();
  h.socket = { async send() { throw new Error('stale send'); } };
  release();
  assert.equal(await stale, false);
  assert.equal(h.pendingGatewayMessages.size, 0);
  holdEncryption=null;
  // A socket may finish after route replacement or after a user retries the
  // same command ID. Neither the new lookup nor the status should be lost.
  for(const mode of ['replacement','retry','cancel','ack','active']){
    const before=errors.length;
    let reject,first=true;
    const id='slow-'+mode;
    h.activeTransport='lan';
    h.socket={send(){
      if(!first)return Promise.resolve(true);
      first=false;return new Promise((_,fail)=>{reject=fail;});
    }};
    const message={type:mode==='cancel'?'codex_resource_request':'codex_send',id};
    const delayedSend=h.sendObject(message);
    if(mode==='replacement')h.socket=socket;
    if(mode==='replacement'||mode==='retry'){
      now+=1;
      assert.equal(await h.sendObject(message),true);
    }
    if(mode==='cancel')h.cancelCodexResource(id);
    if(mode==='ack')h.pendingRequestOperations.delete(id);
    reject(new Error('late socket failure'));
    assert.equal(await delayedSend,false);
    assert.equal(errors.length,before+(mode==='active'?1:0),mode+' failure ownership');
    if(mode==='replacement'||mode==='retry'){
      assert.equal(h.pendingRequestOperations.get(id),message.type,mode+' cannot clear the current retry');
      assert.equal(h.requestSentAt.get(id),now);
    }
    if(mode==='active')assert(!h.requestSentAt.has(id));
  }
  h.activeTransport='gateway';
  h.socket=socket;
  let finishOld;
  holdEncryption=new Promise(resolve=>{finishOld=resolve;});
  const stalePreparation=h.sendObject({type:'codex_send',id:'previous-pc'});
  await new Promise(resolve=>setImmediate(resolve));
  h.clearPendingGatewayMessages();
  holdEncryption=null;
  const fresh=h.sendObject({type:'codex_send',id:'next-pc'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(JSON.parse(sent.at(-1)).clientMessageId,'next-pc','new target cannot depend on the previous preparation');
  finishOld();
  assert.deepEqual(await Promise.all([stalePreparation,fresh]),[false,true]);
  h.handleGatewayAccepted({clientMessageId:'next-pc'});
  for(const scenario of ['cancel','timeout']){
    const start=sent.length;
    let unblockOld;
    holdEncryption=new Promise(resolve=>{unblockOld=resolve;});
    const oldId='preparing-'+scenario;
    const inProgress=h.sendObject({type:'codex_resource_request',id:oldId},false,now+1500);
    await new Promise(resolve=>setImmediate(resolve));
    holdEncryption=null;
    const nextId='after-'+scenario;
    const nextSend=h.sendObject({type:'codex_send',id:nextId});
    if(scenario==='cancel')h.cancelCodexResource(oldId);
    else {
      now+=1500;
      for(const timer of [...timers.values()])if(timer.delay<=1500)timer.fn();
    }
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(JSON.parse(sent.at(-1)).clientMessageId,nextId,'stalled preparation after '+scenario);
    assert.deepEqual(await Promise.all([inProgress,nextSend]),[false,true]);
    unblockOld();
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(sent.slice(start).map(raw=>JSON.parse(raw).clientMessageId),[nextId]);
    h.handleGatewayAccepted({clientMessageId:nextId});
    assert.equal(timers.size,0,'no preparation timers left behind');
  }
  h.stageEpoch=4;
  const offset=sent.length;
  await h.sendObject({type:'codex_send',id:'txt-start'});
  await h.sendObject({type:'codex_image_send',id:'old-picture',imageStageIds:['old']});
  await h.sendObject({type:'codex_image_chunk',id:'orphan-chunk'});
  await h.sendObject({type:'codex_send',id:'txt-end'});
  h.stageEpoch++;
  h.handleGatewayAccepted({clientMessageId:'txt-start'});
  assert.deepEqual(sent.slice(offset).map(raw=>JSON.parse(raw).clientMessageId),['txt-start','txt-end']);
  assert.match(errors.at(-1),/未发出/);
  assert(!h.pendingRequestOperations.has('old-picture'));
  h.handleGatewayAccepted({clientMessageId:'txt-end'});
  await h.sendObject({type:'codex_image_send',id:'attempted-picture',imageStageIds:['new']});
  assert.equal(h.gatewayInFlightId,'attempted-picture');
  h.stageEpoch++;
  h.retryPendingGatewayMessages();
  assert.equal(h.pendingGatewayMessages.size,0);
  assert.equal(h.pendingRequestOperations.get('attempted-picture'),'codex_image_send','leave the existing receipt owner intact');
  assert.equal(sent.slice(offset).filter(raw=>JSON.parse(raw).clientMessageId==='attempted-picture').length,1);
  h.activeTransport='lan';
  h.resourceReadControl=true;
  const traffic=[];
  h.socket={async send(raw){traffic.push(JSON.parse(raw));return true;}};
  h.enqueueCodexRequest=m=>h.sendObject(m);
  await h.requestCodexResource('pic','photo-1','v1');
  assert.equal(traffic[0].version,'v1','pin the original to the visible revision');
  h.cancelCodexResource('photo-1');
  h.cancelCodexResource('photo-1');
  assert.deepEqual(traffic.map(m=>m.type),['codex_resource_request','codex_resource_read_cancel']);
  assert.equal(traffic[1].originalRequestId,'photo-1');
  for(const reason of ['legacy','unsent','paused','complete','error']){
    const id='photo-'+reason;
    h.resourceReadControl=reason!=='legacy';
    h.resourceRequestIds.set(id,'pic');
    h.pendingRequestOperations.set(id,'codex_resource_request');
    if(reason==='unsent')h.pendingGatewayMessages.set(id,{attempted:false});
    h.gatewayReadsPaused=reason==='paused';
    h.activeTransport=h.gatewayReadsPaused||reason==='unsent'?'gateway':'lan';
    if(['complete','error'].includes(reason)){
      const finish=()=>h.cancelCodexResource(id);
      h.attachmentReads=new Map([[id,{accept:finish,fail:finish}]]);
      h.recordResponseTiming=()=>{};
      h.handlePayload({type:reason==='complete'?'codex_resource':'error',id,resourceId:'pic'});
    }else h.cancelCodexResource(id);
    assert(!h.pendingRequestOperations.has(id));
    assert.equal(traffic.length,2,reason+' must not produce a cancellation');
  }
  assert.equal(h.pendingGatewayMessages.size,0);
  // A transport change must keep admitted commands, but never replay a
  // thumbnail, old range request or read cancellation on the next socket.
  Object.assign(h,{connected:false,resourceReadControl:true,readDispatch:new Map(),
    controlChains:new Map(),controlSentAt:new Map(),attachmentReads:new Map()});
  h.resourceRequestIds.set('offscreen','pic');
  h.pendingGatewayMessages=new Map([['keep',{wire:'command',attempted:true}],
    ['offscreen',{wire:'photo',attempted:true,readOnly:true}],
    ['cancelled',{wire:'cancel',attempted:false,readOnly:true}]]);
  h.pendingRequestOperations=new Map([['keep','codex_send'],['offscreen','codex_resource_request']]);
  h.resetRequestDispatch();
  assert.deepEqual([...h.pendingGatewayMessages.keys()],['keep']);
  assert.deepEqual([...h.pendingRequestOperations.keys()],['keep']);
  assert.equal(h.resourceRequestIds.size,0);
  assert.equal(traffic.length,2);
  // Slow native completion still owns its failure after lots of other ACKs.
  let rejectOld;
  h.activeTransport='lan';
  h.connected=true;
  h.listener.onAcknowledged=()=>{};
  h.socket={send(wire){
    if(JSON.parse(wire).id==='still-pending')return new Promise((_,fail)=>{rejectOld=fail;});
    return Promise.resolve(true);
  }};
  const slow=h.sendObject({type:'codex_send',id:'still-pending'});
  for(let n=0;n<150;n++){
    const id='quick-'+n;
    await h.sendObject({type:'codex_send',id});
    h.handlePayload({type:'ack',id,operation:'codex_send'});
  }
  const beforeReject=errors.length;
  rejectOld(new Error('failed'));
  assert.equal(await slow,false);
  assert.equal(errors.length,beforeReject+1,'a timing cache eviction cannot hide the active failure');
  assert(!h.pendingRequestOperations.has('still-pending'));
  assert(!h.requestSentAt.has('quick-149'));
  const delayedAgain=h.sendObject({type:'codex_send',id:'still-pending'});
  for(let n=0;n<152;n++) await h.sendObject({type:'codex_send',id:'later-'+n});
  assert(h.requestSentAt.size<=128,'diagnostic samples must remain bounded');
  rejectOld(new Error('busy'));
  assert.equal(await delayedAgain,false);
  assert(!h.pendingRequestOperations.has('still-pending'),'unacknowledged sends cannot orphan an active attempt');
  assert.equal(h.sendAttempts.size,0);
  console.log('PASS: serialized encryption, FIFO acknowledgements, bounded retry and stale-session isolation');
})().catch(error => { console.error(error); process.exitCode = 1; });
