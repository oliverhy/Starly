// Replay a phone staying on the relay while two paired computers reconnect.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const src = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const extract = (source,name) => {
  const start = source.search(new RegExp('  (?:private )?(?:async )?' + name + '\\('));
  assert(start >= 0, name);
  return source.slice(start, source.indexOf('\n  }', start) + 4);
};
const method = name=>extract(src,name);
const methods = ['handleMessage', 'handleGatewayMessage', 'promoteLanProbe', 'probeLanEndpoint',
  'parseGatewayDeviceList','sendGatewayControl','revokeGatewayDevice','renameGatewayDevice',
  'confirmGatewayChange','selectGatewayDevice','handleGatewayError','clearPendingGatewayMessages',
  'clearImageReadyWaiters','settleImageReady','waitForImageReady','canStageImages','canSendNativeImages',
  'pauseGatewayReads','stopPendingGatewayRetry','clearGatewayRetryTimer','finishContentRecovery',
  'cancelInactiveThreadReads','cancelCodexThreadRead','requestCodexSnapshot','requestCodexQueueSnapshot',
  'isLanProbeCurrent', 'deepSeekRoute', 'deepSeekComputer', 'bridgeComputerKey', 'sendDeepSeek',
  'resetCodexSnapshotRequest', 'resetCodexMetrics', 'resetRouteSnapshotRequest', 'detachSocket', 'isPendingWriteReceipt'];
const ctx = vm.createContext({GatewayPeerDevice: class {}, GatewayDeviceControlMessage: class {},
  ConnectionEvent: {}, clearTimeout, setTimeout,
  gatewayCryptoService:{updatePeerPublicKey() {},clearKeyCache() {}}});
vm.runInContext(ts.transpileModule('class Peer {' + methods.map(method).join('\n') +
  '} globalThis.Peer = Peer;', {compilerOptions:{target:ts.ScriptTarget.ES2020}}).outputText,ctx);
(async () => {
  const pageSource=fs.readFileSync(path.resolve(__dirname,'../main/ets/pages/Index.ets'),'utf8');
  const pageMethods=['handleGatewayDeviceTap','clearGatewaySwitchConfirmTimer','canManageGatewayDevice',
    'renameSelectedGatewayDevice','revokeSelectedGatewayDevice'].map(name=>extract(pageSource,name));
  vm.runInContext(ts.transpileModule('class Page {'+pageMethods.join('\n')+'} globalThis.Page=Page;',
    {compilerOptions:{target:ts.ScriptTarget.ES2020}}).outputText,ctx);
  const ui=Object.assign(new ctx.Page(),{isConnected:true,activeConnectionTransport:'gateway',
    selectedGatewayBridgeId:'old',gatewayDeviceName:'original',gatewaySwitchConfirmId:'',gatewaySwitchConfirmTimer:-1});
  const selected=[];
  ctx.remoteInputClient={selectGatewayDevice:id=>selected.push(id)};
  const alternate={deviceId:'other',displayName:'other name',online:true};
  ui.handleGatewayDeviceTap(alternate);
  assert.equal(ui.gatewayDeviceName,'original','pending switch cannot rename the current PC');
  assert.equal(ui.canManageGatewayDevice(),false);
  await ui.revokeSelectedGatewayDevice();
  await ui.renameSelectedGatewayDevice();
  assert.equal(ui.gatewayRevokeConfirm,false);
  ui.handleGatewayDeviceTap(alternate);
  assert.deepEqual(selected,['other']);
  ui.activeConnectionTransport='lan';
  assert.equal(ui.canManageGatewayDevice(),false);
  ui.handleGatewayDeviceTap(alternate);
  assert.equal(ui.gatewaySwitchConfirmId,'');
  const changes = [], writes = [], watches = [], catalogs = [], errors = [];
  const c = Object.assign(new ctx.Peer(), {socket:{}, activeTransport:'gateway', routeGeneration:4,
    stageProgress:new Map(),imageReadyResolvers:new Map(),imageReadyTimers:new Map(),stageEpoch:1,
    gatewayReadEpoch:0,readDispatch:new Map(),threadReadTargets:new Map(),pendingGatewayMessages:new Map(),
    resourceRequestIds:new Map(),closeAttachmentReads(){},closeCodexActivityDetails(){},
    currentConfig:{targetDeviceId:'selected'}, watchedThreadId:'chat', deepSeekEpoch:3,
    deepSeekProtocol:1, pendingRequestOperations:new Map(),requestSentAt:new Map(),
    listener:{onConnectionChanged:(_,value)=>changes.push(value),onGatewayDevices(){},onGatewayIdentity(){},
      onError:value=>errors.push(value)},
    startGatewayHeartbeat(){},clearTransportReadyTimer(){},scheduleLanProbe(){},retryPendingGatewayMessages(){},
    async maybeStartWebRtc(){},stopWebRtc(){},async requestCodexQueueSnapshot(){},
    async watchCodexThread(id){watches.push(id);},recoverWatchedContent(){},
    async requestCodexSnapshot(archived=false){if(!this.codexSnapshotInFlight)catalogs.push(archived);},
    async sendObject(r){writes.push(r);return true;}});
  const controls = [];
  const device = id => ({deviceId:id, role:'bridge',displayName:id,online:false});
  const effects = [];
  const broken = Object.assign(new ctx.Peer(), c, {
    connected:false, gatewayDevices:[device('remembered')], currentConfig:{targetDeviceId:'remembered'},
    listener:{onError:()=>effects.push('error')},startGatewayHeartbeat(){effects.push('heartbeat');},
    clearTransportReadyTimer(){effects.push('cancel timeout');}
  });
  for (const invalid of [{knownPeerDevices:{}}, {knownPeerDevices:[null]}, {peerDevices:[null]},
    {peerDevices:'not-an-array'}, {peerOnline:'false'}, {sessionToken:{}}]) {
    await broken.handleMessage(JSON.stringify({type:'gateway_ready',...invalid}),'gateway',broken.socket);
    assert.deepEqual(effects.splice(0),['error']);
    assert.equal(broken.gatewayDevices[0].deviceId,'remembered');
    assert.equal(broken.connected,false);
  }
  const manager = Object.assign(new ctx.Peer(), c, {
    connected:true, socket:{send:async raw=>{controls.push(JSON.parse(raw));return true;}},
    currentConfig:{targetDeviceId:'old',hasGateway:()=>true,gatewayPeerPublicKeys:{old:'known'}},
    gatewayDevices:[device('old'),device('other')], resourceChunks:new Map(),resourceRequestIds:new Map(),
    liveTextReducer:new Map(),priorApprovalEpochs:new Set(),resetNativeQuestionVersion(){},
    pendingGatewayMessages:new Map([['old-message',{wire:'old-frame'}]]),gatewayInFlightId:'old-message',
    gatewaySendGeneration:1, resetCodexContentIdentity(){this.watchedThreadId='';}
  });
  const packet = body=>manager.handleMessage(JSON.stringify(body),'gateway',manager.socket);
  const roster = devices=>packet({type:'gateway_devices',devices});
  manager.gatewayDevices[1].online = true;
  await packet({type:'gateway_error',message:'target device is not paired',clientMessageId:'unrelated'});
  assert.equal(controls.length,0);
  await packet({type:'gateway_error',message:'target device is not paired'});
  assert.equal(controls[0].type,'gateway_device_list');
  assert.equal(manager.pendingGatewayMessages.size,1,'never discard a write based on an error alone');
  let settled = false;
  const rejected = manager.revokeGatewayDevice('old').then(ok=>{settled=true;return ok;});
  assert.equal(await manager.revokeGatewayDevice('old'),false);
  assert.equal(controls.length,2,'suppress repeated controls before confirmation');
  for (const malformed of [undefined,null,{},[{}],[null],[device('other'),device('other')],
    [{deviceId:1}],[{...device('other'),role:'phone'}],[{...device('other'),displayName:123}]]) {
    await roster(malformed);
    assert.equal(manager.currentConfig.targetDeviceId,'old');
    assert.equal(manager.gatewayDevices.length,2);
    assert.equal(settled,false,'malformed device list or socket success is not a confirmation');
  }
  await roster([device('old'),device('other')]);
  assert.equal(await rejected,false);
  assert.equal(manager.pendingGatewayMessages.size,1);
  assert.equal(manager.gatewayDevices[1].online,true,'roster must retain presence for remaining devices');
  const renamed = manager.renameGatewayDevice('old','  updated  ');
  await roster([{...device('old'),displayName:'updated'},device('other')]);
  assert.equal(await renamed,true);
  const rejectedName = manager.renameGatewayDevice('old','not saved');
  await roster([device('old'),device('other')]);
  assert.equal(await rejectedName,false);
  const originalTimer = ctx.setTimeout;
  let expire;
  ctx.setTimeout=fn=>{expire=fn;return -1;};
  const stalled=manager.revokeGatewayDevice('old');
  expire();
  assert.equal(await stalled,false);
  assert.equal(manager.currentConfig.targetDeviceId,'old');
  ctx.setTimeout=originalTimer;
  const removed=manager.revokeGatewayDevice('old');
  await roster([device('other')]);
  assert.equal(await removed,true);
  assert.equal(manager.currentConfig.targetDeviceId,'','never switch to the first remaining PC');
  assert.equal(manager.pendingGatewayMessages.size,0,'retire frames bound to the removed PC');
  assert.equal(manager.watchedThreadId,'');
  assert(manager.gatewayReadsPaused);
  await packet({type:'gateway_ready',peerOnline:true,peerDevices:['other'],knownPeerDevices:[device('other')]});
  assert.equal(manager.currentConfig.targetDeviceId,'','a reconnect must not undo the removal');
  assert.equal(catalogs.length,0);
  assert.deepEqual(errors,[]);
  changes.length=0;
  const feed = frame=>c.handleMessage(JSON.stringify(frame),'gateway',c.socket);
  const presence=(deviceId,online)=>feed({type:'gateway_presence',role:'bridge',deviceId,online});
  await feed({type:'gateway_ready',peerOnline:true,peerDevices:['other'],
    knownPeerDevices:[{deviceId:'selected'},{deviceId:'other'}]});
  assert.deepEqual(errors,[]);
  assert.equal(c.deepSeekRoute(),'','a different online PC cannot make the selected PC reachable');
  assert.equal(catalogs.length,0);
  assert.deepEqual(watches,[],'the initial watch must not queue while only another PC is online');
  assert.match(changes.at(-1),/离线/);
  const count=changes.length;
  await presence('other',false);
  assert.equal(changes.length,count,'other devices cannot change connection status or trigger a resync');
  await presence('selected',true);
  c.deepSeekProtocol=1;
  const old=c.deepSeekRoute();
  assert(old);
  assert.equal(catalogs.length,1);
  await presence('other',true);
  assert.equal(c.deepSeekRoute(),old);
  c.codexSnapshotInFlight=true;
  c.codexSnapshotRequestId='old-list';
  c.codexSnapshotNeedsArchived=true;
  c.pendingRequestOperations.set('write','codex_send');
  c.pendingRequestOperations.set('old-list','codex_snapshot_request');
  const stageEpoch=c.stageEpoch;
  Object.assign(c,{imagePreupload:true,imageChunkUpload:true,nativeQueueImages:true});
  const upload=c.waitForImageReady('picture',30000,1);
  assert(c.canStageImages() && c.canSendNativeImages());
  c.pendingGatewayMessages=new Map([['write',{wire:'keep',attempted:true}],
    ['old-list',{wire:'expired',attempted:true,readOnly:true}]]);
  await presence('selected',false);
  assert(c.stageEpoch>stageEpoch,'offline retires connection-bound image references');
  assert.equal(await upload,false);
  assert.equal(c.imageReadyTimers.size,0);
  assert(!c.canStageImages() && !c.canSendNativeImages());
  assert.equal(c.codexSnapshotInFlight,false,'offline cannot leave the 35s relay recovery timer armed');
  assert.deepEqual([...c.pendingGatewayMessages.keys()],['write']);
  assert.deepEqual([...c.pendingRequestOperations.keys()],['write']);
  assert.equal(await ctx.Peer.prototype.requestCodexSnapshot.call(c),false);
  assert.equal(await ctx.Peer.prototype.requestCodexQueueSnapshot.call(c),false);
  assert.equal(c.deepSeekRoute(),'');
  assert.equal(await c.sendDeepSeek({type:'dsh_send',expiresAt:Date.now()+10000}),false);
  assert.equal(writes.length,0);
  await presence('selected',true);
  c.deepSeekProtocol=1;
  assert(c.deepSeekRoute() && c.deepSeekRoute()!==old,'a fast restart invalidates the old watch even between UI ticks');
  assert.deepEqual(catalogs,[false,true],'restore archived scope without waiting for a dead list request');
  assert.equal(c.codexSnapshotRequestId,'');
  assert.equal(watches.at(-1),'chat');
  const epoch=c.deepSeekRoute();
  await presence('selected','false');
  assert.equal(c.deepSeekRoute(),epoch,'malformed presence must not alter the active route');
  assert.equal(catalogs.length,2);
  assert.deepEqual(errors,[]);
  const config = c.currentConfig;
  Object.assign(config,{host:'local',port:10,lastReceivedSeq:0,gatewayPeerCounters:{}});
  const seen=[],acks=[],advanced=[];
  const previousSocket={off(){},close:async()=>true,send:async()=>true};
  const probe={};
  Object.assign(c,{socket:previousSocket,lanProbeSocket:probe,codexSnapshotInFlight:true,
    codexSnapshotRequestId:'stalled',codexSnapshotIncludesArchived:true,routeGeneration:7,
    handlePayload(v,t){seen.push([v.type,t||this.activeTransport]);},
    clearGatewayHeartbeat(){},clearGatewayRetryTimer(){},attachPromotedLanSocket(){},
    clearLanHealthCheck(){},cancelInactiveThreadReads(){},sendGatewayAck(seq){acks.push(seq);},
    listener:{onGatewaySequence(seq){advanced.push(seq);},onGatewayCryptoCounters(){}}});
  const delayed=async (body,seq,change)=>{
    let finish;
    ctx.gatewayCryptoService.decrypt=()=>new Promise(done=>{finish=done;});
    const received=c.handleGatewayMessage({seq,fromDeviceId:'selected',payload:{senderDeviceId:'selected'}},c.socket);
    change();
    finish(body);
    await received;
  };
  const scheduled=[];
  ctx.setTimeout=(fn,ms)=>scheduled.push([fn,ms]);
  const oldControl = c.renameGatewayDevice('selected','Before LAN promotion');
  assert.equal(typeof c.finishGatewayChange,'function');
  await delayed({type:'codex_snapshot'},1,()=>c.promoteLanProbe(probe,config,{type:'hello'},'local',10));
  assert.equal(await oldControl,false,'a retired relay control cannot cross a LAN handover');
  assert.equal(c.finishGatewayChange,undefined);
  for(const [fn,ms] of scheduled) if(ms===80) fn();
  assert.deepEqual(seen,[['hello','lan']],'a late relay snapshot must not be handled as LAN data');
  assert.equal(c.codexSnapshotInFlight,false);
  assert.deepEqual(catalogs,[false,true,true],'a stalled relay request cannot suppress the new LAN catalog');
  assert(c.routeGeneration>7);
  assert.deepEqual(advanced,[1]);
  assert.deepEqual(acks,[],'do not send a relay acknowledgement through the promoted LAN socket');
  c.pendingRequestOperations.set('send','codex_send');
  c.pendingRequestOperations.set('read','codex_snapshot_request');
  let seq=1;
  for(const body of [{type:'ack',id:'other'},{type:'error',id:'read'},
    {type:'ack',id:'send',operation:'codex_image_send'},{type:'ack',id:'send',operation:'codex_send'}]){
    Object.assign(c,{socket:previousSocket,activeTransport:'gateway'});
    await delayed(body,++seq,()=>{c.socket=probe;c.activeTransport='lan';});
  }
  assert.deepEqual(seen,[['hello','lan'],['ack','gateway']],'only a correlated write receipt can cross routes');
  assert.deepEqual(advanced,[1,2,3,4,5]);
  assert.deepEqual(acks,[]);
  config.mode='auto';
  let hello,closed=false;
  ctx.webSocket={createWebSocket:()=>({on(name,fn){if(name==='message')hello=fn;},off(){},
    async connect(){return true;},async close(){closed=true;}})};
  Object.assign(c,{socket:previousSocket,activeTransport:'gateway',lanProbeGeneration:9,
    shouldReconnect:true,connected:true,lanEndpointUrl:()=>''});
  const attempt=c.probeLanEndpoint(config,{host:'another',port:11},9);
  hello(undefined,JSON.stringify({type:'hello',dshHost:'other'}));
  assert.equal(await attempt,false,'do not switch a selected remote task onto a different paired PC');
  assert(closed);
  assert.equal(c.socket,previousSocket);
  assert.equal(config.host,'local');
  console.log('PASS: selected PC presence, offline guard, overlapping reconnect and task resubscription');
})().catch(error=>{console.error(error);process.exitCode=1;});
