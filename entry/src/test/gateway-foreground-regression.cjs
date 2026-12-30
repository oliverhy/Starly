// Run the app lifecycle and the real client with a virtual clock, never a live pairing.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = file => fs.readFileSync(path.join(__dirname, '../main/ets', file + '.ets'), 'utf8');
const wire = read('service/RemoteInputClient');
const app = read('entryability/EntryAbility');
const log = read('service/ConnectionLog');
const method = name => {
  const from = app.search(new RegExp('^  (?:private )?(?:async )?' + name + '\\(', 'm'));
  assert(from >= 0, name);
  return app.slice(from, app.indexOf('\n  }', from) + 4);
};
const source = [
  log.slice(log.indexOf('export enum ConnectionEvent'), log.indexOf('export const CONNECTION_LOG_LIMIT')),
  read('model/PairingConfig').split('export class PublicPairingRequest')[0],
  wire.slice(wire.indexOf('class WebRtcDescription'), wire.indexOf('export default new RemoteInputClient')),
  'class Ability { hasEnteredForeground = true;',
  ...['onForeground', 'onBackground', 'restoreRemoteConnection'].map(method),
  '}\nglobalThis.Remote = RemoteInputClient; globalThis.App = Ability; globalThis.Config = PairingConfig;'
].join('\n');
const compiled = new vm.Script(ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText);
const settle = () => new Promise(resolve => setImmediate(resolve));
class Empty { clear() {} reset() {} }
function setup(mask = 2, mode = 'auto') {
  let now = 100000, id = 0;
  const timers = new Map(), sockets = [], reads = [], events = [];
  function schedule(fn, ms, repeat) {
    timers.set(++id, { fn, ms, repeat, at: now + ms });
    return id;
  }
  async function advance(ms) {
    await settle();
    const end = now + ms;
    for (;;) {
      const next = [...timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!next) break;
      const [key, t] = next;
      now = t.at;
      if (!t.repeat) timers.delete(key);
      else t.at += t.ms;
      t.fn();
      await settle();
    }
    now = end;
  }
  function socket() {
    const s = {
      callbacks: {}, sent: [], closed: false,
      on(name, fn) { this.callbacks[name] = fn; },
      off(name) { delete this.callbacks[name]; },
      async connect(url) { this.route = url.startsWith('wss:') ? 'gateway' : 'lan'; return true; },
      async send(raw) { this.sent.push(JSON.parse(raw)); return true; },
      async close() { this.closed = true; },
      async packet(data) { this.callbacks.message(undefined, JSON.stringify(data)); await settle(); }
    };
    sockets.push(s);
    return s;
  }
  const ctx = vm.createContext({
    exports: {}, console, Date: { now: () => now },
    setTimeout: (fn, ms) => schedule(fn, ms, false), clearTimeout: key => timers.delete(key),
    setInterval: (fn, ms) => schedule(fn, ms, true), clearInterval: key => timers.delete(key),
    connectionLog: { record: (...args) => events.push(args), flush() {} },
    webSocket: { createWebSocket: socket },
    gatewayCryptoService: { clearKeyCache() {}, async ensureIdentity() {}, updatePeerPublicKey() {} },
    ImageChunkService: Empty, ResourceChunkAssembler: Empty, NativeLiveTextReducer: Empty, WebRtcFragments: Empty,
    webRtcService: { setListener() {}, stop() {} },
    AppStorage: { setOrCreate() {} }, deviceDisplayName: { refresh() {} }
  });
  compiled.runInContext(ctx);
  const config = Object.assign(new ctx.Config(), { mode, host: 'example.invalid', token: 'L'.repeat(16),
    gatewayUrl: 'wss://relay.invalid', gatewayDeviceCredential: 'D'.repeat(32),
    deviceId: 'mobile', pairingId: 'pair', targetDeviceId: 'bridge' });
  const c = ctx.remoteInputClient = new ctx.Remote();
  const ability = new ctx.App();
  ctx.pairingStore = { async load() { return config; } };
  Object.assign(c, {
    ensureNetworkWatcher() {}, readDefaultNetwork: async () => mask,
    async enqueueCodexRequest(packet) { reads.push(packet); return true; }
  });
  const ready = () => c.socket.packet({ type: 'gateway_ready', peerOnline: true, peerDevices: ['bridge'] });
  return { c, config, ability, sockets, reads, events, timers, advance, ready };
}

(async () => {
  for (const [mask, mode, route] of [[2, 'auto', 'gateway'], [10, 'auto', 'gateway'],
    [1, 'auto', 'lan'], [4, 'auto', 'lan'], [3, 'auto', 'lan'], [2, 'lan', 'lan'], [1, 'gateway', 'gateway']]) {
    const h = setup(mask, mode);
    await h.c.connect(h.config);
    await h.advance(350);
    assert.deepEqual(h.sockets.map(s => s.route), [route], mode + ':' + mask);
    await h.c.disconnect();
    await h.advance(60000);
    assert.equal(h.sockets.length, 1);
  }
  {
    const h = setup();
    h.c.readDefaultNetwork = () => new Promise(() => {});
    const dialing = h.c.connect(h.config);
    await h.advance(249);
    assert(h.c.hasPendingConnection());
    h.ability.onForeground();
    assert.equal(h.sockets.length, 0);
    await h.advance(1);
    assert(await dialing);
    assert.deepEqual(h.sockets.map(s => s.route), ['lan'], 'missing bearer does not block startup');
    await h.advance(2800);
    assert.equal(h.c.activeTransport, 'gateway');
  }
  {
    const { c, config, sockets, ability, advance, timers, ready } = setup();
    await c.connect(config);
    const first = c.socket;
    const obsolete = timers.get(c.transportReadyTimer);
    await advance(7500);
    first.callbacks.open();
    const authTimer = c.transportReadyTimer;
    obsolete.fn(); // OS delivered a previously cancelled timer
    ability.onBackground();
    ability.onForeground();
    await advance(5500);
    assert.equal(sockets.length, 1);
    assert.equal(c.transportReadyTimer, authTimer);
    assert.equal(first.sent.length, 1);
    await ready();
    assert.equal(c.connected, true);
    assert.equal(c.hasPendingConnection(), false);
    assert.equal(c.transportReadyTimer, -1);
    await advance(600);
    assert.equal(c.socket, first);
  }
  for (const auth of [false, true]) {
    const { c, sockets, advance, config, events } = setup(1);
    await c.connect(config);
    await advance(2800); // unfamiliar Wi-Fi, no Bridge on the saved LAN
    const relay = c.socket;
    if (auth) relay.callbacks.open();
    await advance(auth ? 6000 : 8000);
    assert.equal(c.connectionPhase, 'timeout');
    assert(events.some(e => e[0] === 'ws.ready_timeout' && e[1] === 'gateway' && e[3] === (auth ? 2 : 1)));
    await relay.packet({ type: 'gateway_ready' });
    assert(!c.connected, 'late ready cannot revive a timed-out socket');
    await advance(599);
    assert.equal(sockets.length, 2);
    await advance(1);
    assert.deepEqual(sockets.map(s => s.route), ['lan', 'gateway', 'gateway']);
    await advance(8000);
    await advance(1999);
    assert.equal(sockets.length, 3);
    await advance(1);
    assert.equal(sockets.length, 4, 'repeat failures back off');
    if (c.activeTransport === 'gateway') await advance(8000 + 4000);
    assert.equal(c.activeTransport, 'lan', 'a Wi-Fi change can be missed; reconsider LAN after cooldown');
  }
  {
    const { c, config, ability, sockets, advance, timers, reads, ready } = setup();
    await c.connect(config);
    c.socket.callbacks.open();
    await ready();
    c.resetCodexSnapshotRequest();
    c.watchedThreadId = 'visible';
    c.wireSession = 'session';
    c.contentCursors.set('visible', 27);
    reads.length = 0;
    c.gatewayLastActivityAt -= 60000;
    ability.onBackground();
    ability.onForeground();
    ability.onForeground();
    const timeout = timers.get(c.gatewayCheckTimer);
    timers.get(c.gatewayHeartbeatTimer).fn();
    assert.equal(c.socket.sent.filter(p => p.type === 'gateway_ping').length, 1);
    await advance(800);
    assert.equal(reads.length, 0, 'do not read through an unverified old socket');
    await c.socket.packet({ type: 'gateway_pong' });
    timeout.fn();
    assert(!c.checkingGateway());
    assert.equal(sockets.length, 1);
    assert.deepEqual(reads.map(p => p.type), ['codex_thread_request', 'codex_snapshot_request']);
    assert.equal(reads[0].afterContentSequence, 27);
    assert.equal(reads[0].contentSession, 'session');
  }
  {
    const { c, config, ability, sockets, ready, reads, timers } = setup();
    await c.connect(config);
    c.socket.callbacks.open();
    await ready();
    const oldList = timers.get(c.codexSnapshotTimeoutTimer);
    await c.requestCodexSnapshot(true);
    ability.onForeground();
    oldList.fn();
    assert(c.checkingGateway(), 'old snapshot cannot interrupt the foreground probe');
    await c.socket.packet({ type: 'gateway_pong' });
    const lists = reads.filter(p => p.type === 'codex_snapshot_request');
    assert.equal(lists.length, 2);
    assert(lists[1].includeArchived, 'the recovery keeps the selected filter');
    timers.get(c.codexSnapshotTimeoutTimer).fn();
    await settle();
    assert.equal(sockets.length, 1, 'a slow catalog should not disconnect a responsive relay');
  }
  {
    const { c, config, ability, sockets, ready, advance } = setup();
    await c.connect(config);
    c.socket.callbacks.open();
    await ready();
    let release;
    c.incomingChain = new Promise(done => { release = done; });
    await c.socket.packet({ type: 'gateway_pong' });
    ability.onForeground();
    release();
    await settle();
    assert(c.checkingGateway(), 'a buffered pong from before resume is not a fresh reply');
    await c.socket.packet({ type: 'unrelated', detail: 'gateway_pong' });
    await advance(3000);
    assert.equal(sockets.length, 2);
  }
  {
    const { c, config, ability, advance, sockets, ready } = setup();
    await c.connect(config);
    c.socket.callbacks.open();
    await ready();
    // A large attachment can still be decrypting on the ordered payload lane.
    let release;
    c.incomingChain = new Promise(done => { release = done; });
    ability.onForeground();
    await c.socket.packet({ type: 'gateway_pong', timestamp: 100100 });
    await advance(3001);
    assert.equal(sockets.length, 1, 'a pong already received must not wait behind payload decryption');
    release();
    await settle();
  }
  for (const failure of ['silent', 'false', 'throw', 'rejected']) {
    const { c, config, ability, sockets, advance, ready, reads } = setup();
    await c.connect(config);
    const first = c.socket;
    first.callbacks.open();
    await ready();
    c.watchedThreadId = 'active';
    c.wireSession = 'session';
    c.contentCursors.set('active', 42);
    const oldMessage = first.callbacks.message;
    if (failure === 'false') first.send = async () => false;
    if (failure === 'throw') first.send = () => { throw new Error('offline'); };
    if (failure === 'rejected') first.send = async () => { throw new Error('offline'); };
    let staleRefresh = 0;
    ability.onForeground();
    c.deferGatewayRefresh(() => staleRefresh++);
    if (failure === 'silent') {
      await advance(2999);
      assert.equal(sockets.length, 1);
      await advance(1);
    }
    await settle();
    assert(first.closed);
    assert.deepEqual(sockets.map(s => s.route), ['gateway', 'gateway']);
    ability.onForeground();
    oldMessage(undefined, '{"type":"gateway_pong"}');
    await settle();
    assert.equal(staleRefresh, 0);
    assert.equal(c.connected, false);
    c.socket.callbacks.open();
    await ready();
    assert.equal(c.contentCursors.get('active'), 42);
    assert.equal(c.watchedThreadId, 'active');
    assert.equal(c.wireSession, 'session');
    assert.equal(sockets.length, 2);
    assert(reads.every(p => p.type.endsWith('_request')), 'recovery must only issue reads');
  }
  {
    const { c, config, ability, sockets, advance, ready } = setup();
    await c.connect(config);
    c.socket.callbacks.open();
    await ready();
    let refresh = 0;
    ability.onForeground();
    assert(c.deferGatewayRefresh(() => refresh++));
    assert(c.deferGatewayRefresh(() => refresh += 10));
    await c.socket.packet({ type: 'gateway_pong' });
    await c.socket.packet({ type: 'gateway_pong' });
    assert.equal(refresh, 10);
    ability.onForeground();
    await c.disconnect();
    await advance(45000);
    assert.equal(sockets.length, 1, 'explicit disconnect retires the probe and heartbeat');
  }
  console.log('PASS: public startup, split timeouts, single-flight foreground probe, cursor recovery, route and write safety');
})().catch(error => { console.error(error); process.exitCode = 1; });
