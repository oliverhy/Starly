const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const tree = ts.createSourceFile('RemoteInputClient.ts', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const client = tree.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'RemoteInputClient');
const names = ['sendObject', 'handleWebRtcEvent', 'finishWebRtcRead', 'fallbackWebRtcRead', 'stopWebRtc',
  'maybeStartWebRtc', 'requestWebRtcTurn'];
const methods = names.map(name => {
  const node = client.members.find(member => member.name?.getText(tree) === name);
  assert(node, name);
  return node.getText(tree);
});
const code = ts.transpileModule(`class Harness { ${methods.join('\n')} }`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS } }).outputText;
let direct = [];
const rtc = { async send(_session, message) { direct.push(JSON.parse(message)); return true; }, stop() {} };
const context = { Map, Set, Promise, Date, Math, Array, JSON, setTimeout, clearTimeout,
  webRtcService: rtc, gatewayCryptoService: { async encrypt(message) { return { message }; } } };
vm.createContext(context);
vm.runInContext(code + ';this.Harness=Harness;', context);

function makeHarness() {
  const h = new context.Harness();
  const delivered = [];
  Object.assign(h, {
    connected: true, activeTransport: 'gateway', socket: {}, currentConfig: { targetDeviceId: 'pc',
      gatewaySendCounter: 0, gatewayPeerCounter: 0, gatewayPeerCounters: {} },
    rtcEnabled: true, rtcReady: true, rtcSessionId: 'a'.repeat(32), rtcHandshakeTimer: -1,
    rtcReadTimers: new Map(), rtcReadRequests: new Map(), rtcFallbackIds: new Set(),
    rtcFragments: { accept(frame) { return JSON.stringify(frame.payload); }, reset() {} },
    resourceChunks: { cancel() {} }, pendingRequestOperations: new Map(), requestSentAt: new Map(),
    sendAttempts: new Map(), sendAttemptSequence: 0,
    pendingGatewayMessages: new Map(), gatewaySendGeneration: 0, gatewaySendChain: Promise.resolve(true),
    listener: { onGatewayCryptoCounters() {}, onError() {} }, stopPendingGatewayRetry() {},
    createRequestId() { return 'generated'; }, flushNextGatewayMessage() {},
    handlePayload(message, transport) { delivered.push({ message, transport }); }
  });
  return { h, delivered };
}

(async () => {
  {
    const pc=makeHarness().h;
    Object.assign(pc.currentConfig,{gatewayPeerPublicKeys:{pc:'bound'},gatewayVerifiedPeerKeys:{pc:'bound'},
      gatewayPrivateKey:'fixture'});
    Object.assign(pc,{rtcReady:false,rtcSessionId:'',rtcStarting:false,rtcSetupEpoch:0,
      rtcTurnAvailable:true,rtcTurnTimer:-1,gatewayReadsPaused:true});
    const offers=[],starts=[];
    pc.socket.send=async msg=>offers.push(msg);
    await pc.maybeStartWebRtc();
    assert.equal(offers.length,0,'a relay with an offline selected peer does not initiate a direct handshake');
    const readOffline=await pc.sendObject({type:'codex_thread_request',id:'offline-read'});
    assert.equal(readOffline,false);
    assert.equal(await pc.sendObject({type:'codex_send',id:'offline-write'}),true);
    assert.deepEqual([...pc.pendingGatewayMessages.keys()],['offline-write']);
    pc.gatewayReadsPaused=false;
    pc.rtcTurnAvailable=false;
    let n=0;
    context.cryptoFramework={createRandom:()=>({generateRandom:async size=>({data:Array(size).fill(++n)})})};
    rtc.start=(id)=>new Promise(resolve=>starts.push({id,resolve}));
    const first=pc.maybeStartWebRtc();
    await new Promise(r=>setImmediate(r));
    assert.equal(starts.length,1);
    pc.stopWebRtc(false);
    const second=pc.maybeStartWebRtc();
    await new Promise(r=>setImmediate(r));
    assert.equal(starts.length,2,'a retired WebView callback cannot block a fresh handshake');
    pc.handleWebRtcEvent({type:'open',sessionId:starts[1].id});
    starts[1].resolve(true);
    await second;
    starts[0].resolve(false);
    await first;
    assert.equal(pc.rtcSessionId,starts[1].id);
    assert.equal(pc.rtcReady,true,'late rejection must not stop a replacement channel');
    assert.equal(pc.rtcHandshakeTimer,-1,'an early open does not get a new timeout');
    pc.stopWebRtc(false);
  }
  const { h, delivered } = makeHarness();
  const read = { type: 'codex_thread_request', id: 'read-1', threadId: 'thread' };
  assert.equal(await h.sendObject(read), true);
  assert.equal(direct.length, 1);
  assert.equal(h.pendingGatewayMessages.size, 0);
  const preview={type:'codex_thread_preview',previewFor:'read-1',role:'assistant',text:'public'};
  h.handleWebRtcEvent({type:'fragment',sessionId:h.rtcSessionId,data:JSON.stringify({payload:preview})});
  assert.equal(delivered.pop().message.text,'public');
  assert(h.rtcReadTimers.has('read-1'),'a preview cannot suppress the direct response watchdog');
  assert(h.rtcReadRequests.has('read-1'));
  h.handleWebRtcEvent({ type: 'fragment', sessionId: h.rtcSessionId,
    data: JSON.stringify({ payload: { type: 'codex_thread', id: 'read-1' } }) });
  assert.equal(delivered.length, 1);
  assert.equal(delivered[0].transport, 'webrtc');
  assert.equal(h.rtcReadTimers.size, 0);
  direct = [];
  const write = { type: 'codex_send', id: 'write-1', text: 'test' };
  assert.equal(await h.sendObject(write), true);
  assert.equal(direct.length, 0, 'mutations stay on Gateway');
  assert(h.pendingGatewayMessages.has('write-1'));
  const read2 = { type: 'codex_thread_request', id: 'read-2', threadId: 'thread' };
  assert.equal(await h.sendObject(read2), true);
  h.fallbackWebRtcRead('read-2');
  h.handleWebRtcEvent({type:'fragment',sessionId:h.rtcSessionId,
    data:JSON.stringify({payload:{...preview,previewFor:'read-2'}})});
  await new Promise(resolve => setTimeout(resolve, 0));
  assert(h.pendingGatewayMessages.has('read-2'), 'timed-out reads fall back to Gateway');
  h.handleWebRtcEvent({ type: 'fragment', sessionId: h.rtcSessionId,
    data: JSON.stringify({ payload: { type: 'codex_thread', id: 'read-2' } }) });
  assert.equal(delivered.length, 1, 'late P2P responses cannot overwrite fallback');
  h.stopWebRtc(false);
  // A slow channel can report failure after cancellation, a route switch
  // or a fallback already triggered by hostGone.
  let complete;
  rtc.send=()=>new Promise(resolve=>{complete=resolve;});
  const closing=makeHarness().h;
  const pending=closing.sendObject({...read,id:'cancelled'});
  closing.finishWebRtcRead('cancelled');
  complete(false);
  await pending;
  assert(!closing.pendingGatewayMessages.has('cancelled'),'a cancelled read must not reappear in the relay');
  assert.equal(closing.rtcReady,true,'a cancelled read must not close a working data channel');
  const reconnect=makeHarness().h;
  const lost=reconnect.sendObject({...read,id:'old'});
  reconnect.stopWebRtc(false);
  reconnect.socket={};
  reconnect.rtcReady=true;
  reconnect.rtcSessionId='b'.repeat(32);
  complete(false);
  assert.equal(await lost,false);
  assert.equal(reconnect.rtcReady,true);
  assert.equal(reconnect.pendingGatewayMessages.size,0);
  const host=makeHarness().h;
  const early=host.sendObject({...read,id:'early'});
  host.stopWebRtc(true);
  await new Promise(resolve=>setImmediate(resolve));
  host.rtcSessionId='c'.repeat(32);
  host.rtcReady=true;
  complete(false);
  assert.equal(await early,true);
  assert.equal(host.pendingGatewayMessages.size,1);
  assert.equal(host.rtcReady,true,'do not stop the replacement channel after fallback');
  const slow=makeHarness().h;
  const timers=new Map();
  let timerId=0;
  context.setTimeout=(fn,ms)=>{timers.set(++timerId,{fn,ms});return timerId;};
  context.clearTimeout=id=>timers.delete(id);
  const stalled=slow.sendObject({...read,id:'hung-js'});
  const late=complete;
  for(const t of [...timers.values()])if(t.ms<8000)t.fn();
  await new Promise(resolve=>setImmediate(resolve));
  assert(slow.pendingGatewayMessages.has('hung-js'),'a lost webview send callback cannot suppress Gateway fallback');
  assert.equal(await stalled,true);
  late(false);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(slow.pendingGatewayMessages.size,1);
  assert.equal(timers.size,0);
  const fallback=makeHarness().h;
  let release;
  const warnings=[];
  fallback.listener.onError=(...args)=>warnings.push(args);
  fallback.sendObject=()=>new Promise(resolve=>{release=resolve;});
  for(const reason of ['cancel','route','fail']){
    fallback.rtcReadRequests.set(reason,{...read,id:reason});
    fallback.pendingRequestOperations.set(reason,read.type);
    fallback.fallbackWebRtcRead(reason);
    if(reason==='cancel')fallback.finishWebRtcRead(reason);
    if(reason==='route')fallback.socket={};
    release(false);
    await new Promise(resolve=>setImmediate(resolve));
  }
  assert.deepEqual(warnings.map(args=>args.slice(1)),[['fail',read.type]],'only the current reader owns a fallback failure');
  console.log('PASS: P2P reads, Gateway-only writes, timeout fallback and stale response isolation');
})().catch(error => { console.error(error); process.exitCode = 1; });
