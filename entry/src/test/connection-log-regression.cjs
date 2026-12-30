const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const files = new Map();
const handles = new Map();
const timers = new Map();
const settings = new Map();
let nextFd = 1;
let nextTimer = 1;
const fileIo = {
  OpenMode: { CREATE: 1, WRITE_ONLY: 2, TRUNC: 4 },
  async stat(name) {
    if (!files.has(name)) throw new Error('not found');
    return { size: Buffer.byteLength(files.get(name)) };
  },
  async readText(name) { return files.get(name); },
  async open(name) {
    const fd = nextFd++;
    handles.set(fd, name);
    files.set(name, '');
    return { fd };
  },
  async write(fd, bytes) {
    const name = handles.get(fd);
    const buffer = Buffer.from(bytes);
    files.set(name, files.get(name) + buffer.toString());
    return buffer.length;
  },
  async close(file) { handles.delete(file.fd); },
  async rename(source, target) { files.set(target, files.get(source)); files.delete(source); },
};
const compile = source => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
const code = compile(fs.readFileSync(path.join(root, 'service/ConnectionLog.ets'), 'utf8'));
function load() {
  const env = {
    exports: {},
    setTimeout(fn, delay) { const key = nextTimer++; timers.set(key, { fn, delay }); return key; },
    clearTimeout(id) { timers.delete(id); },
    require(name) {
      if (name === '@kit.CoreFileKit') return { fileIo };
      if (name === '@kit.ArkData') return { preferences: {
        async getPreferences() {
          return {
            async get(key, fallback) { return settings.get(key) ?? fallback; },
            async put(key, value) { settings.set(key, value); },
            async flush() {},
          };
        },
      } };
      if (name === '@kit.ArkTS') return { util: { TextEncoder: class {
        encodeInto(value) { return Uint8Array.from(Buffer.from(value)); }
      } } };
      throw new Error(name);
    }
  };
  vm.createContext(env);
  vm.runInContext(code, env);
  return env;
}

function fire(key) {
  const timer = timers.get(key);
  assert(timer, 'timer must be active');
  timers.delete(key);
  timer.fn();
}

(async () => {
  const env = load();
  const { default: log, ConnectionEvent, decodeConnectionLog, CONNECTION_LOG_LIMIT } = env.exports;
  await log.initialize({ filesDir: '/private' });
  assert.equal(await log.isEnabled(), false);
  log.record(ConnectionEvent.AppStart);
  log.flush();
  await log.writes;
  assert.equal(files.size, 0, 'default-off must not create a diagnostic file');
  assert.equal((await log.lines()).length, 0);
  await log.setEnabled(true);
  log.record(ConnectionEvent.AppStart);
  log.record(ConnectionEvent.AuthSent, 'wss://example.test/ws?token=private', 'private', 'chat body');
  log.record('capture arbitrary task text', 'gateway', 1);
  log.record(ConnectionEvent.Close, 'gateway', 4001, 0);
  log.flush();
  await log.writes;
  const serialized = files.get('/private/starly-connection-diagnostics.json');
  assert(!/private|example\.test|chat body|arbitrary/.test(serialized));
  assert.equal(JSON.parse(serialized).length, 3);
  const reboot = load().exports.default;
  await reboot.initialize({ filesDir: '/private' });
  assert.equal(await reboot.isEnabled(), true);
  reboot.record(ConnectionEvent.Foreground);
  const restored = await reboot.lines();
  assert.match(restored[2], /\[gateway\] ws\.close closeCode=4001/);
  assert.match(restored[3], /app\.foreground/);
  reboot.record(ConnectionEvent.Prediction, 'lan', 2, 2640);
  reboot.record(ConnectionEvent.Prediction, 'gateway', 15);
  const prediction = await reboot.lines();
  assert.match(prediction[4], /composer\.prediction status=ready-isolated elapsedMs=2640/);
  assert.match(prediction[5], /composer\.prediction status=retry/);
  reboot.record(ConnectionEvent.ReadyTimeout, 'gateway', 8000, 1);
  reboot.record(ConnectionEvent.ReadyTimeout, 'gateway', 6000, 2);
  reboot.record(ConnectionEvent.GatewayCheck, 'gateway', 4, 125);
  reboot.record(ConnectionEvent.NetworkDecision, 'gateway', 7);
  const changes = (await reboot.lines()).slice(-4).join('\n');
  assert.match(changes, /ws\.ready_timeout elapsedMs=8000 stage=dial/);
  assert.match(changes, /ws\.ready_timeout elapsedMs=6000 stage=auth/);
  assert.match(changes, /gateway\.foreground_check result=pong elapsedMs=125/);
  assert.match(changes, /action=mobile-direct-gateway/);
  assert.equal(decodeConnectionLog(JSON.stringify([{ time: Date.now() - 8*86400000, event: 'app.start' }]),
    Date.now()).length, 0);
  for (let n = 0; n < CONNECTION_LOG_LIMIT + 10; n++) reboot.record(ConnectionEvent.RetryStarted, 'lan');
  assert.equal((await reboot.lines()).length, CONNECTION_LOG_LIMIT);
  await reboot.setEnabled(false);
  const frozen = (await reboot.lines()).join('\n');
  reboot.record(ConnectionEvent.AppStart);
  await reboot.writes;
  assert.equal((await reboot.lines()).join('\n'), frozen);
  const disabledReboot = load().exports.default;
  await disabledReboot.initialize({ filesDir: '/private' });
  assert.equal(await disabledReboot.isEnabled(), false);
  assert.equal((await disabledReboot.lines()).join('\n'), frozen);

  const client = fs.readFileSync(path.join(root, 'service/RemoteInputClient.ets'), 'utf8');
  const begin = client.indexOf('  private notifyNetworkChanged(');
  const end = client.indexOf('\n  hasIncrementalSync()', begin);
  assert(begin >= 0 && end > begin);
  env.ConnectionEvent = ConnectionEvent;
  const section = (start, finish) => {
    const from = client.indexOf(start);
    const to = client.indexOf(finish, from + start.length);
    assert(from >= 0 && to > from);
    return client.slice(from, to);
  };
  env.GatewayAuthMessage = class {};
  env.webSocket = { createWebSocket() {
    return {
      handlers: new Map(),
      sent: [],
      on(name, handler) { this.handlers.set(name, handler); },
      async send(raw) { this.sent.push(JSON.parse(raw)); return true; },
      connect: async () => true,
    };
  } };
  vm.runInContext(compile(`class ClientHarness {
    ${client.slice(begin, end)}
    ${section('  private async openSocket(', '  async sendText(')}
    ${section('  private scheduleReconnect(', '  private scheduleLanProbe(')}
    ${section('  private attachPromotedLanSocket(', '  private clearLanProbe(')}
  }; this.ClientHarness=ClientHarness;`), env);
  const config = (mode = 'auto') => ({
    mode, hasGateway: () => true, hasLan: () => true, getWebSocketUrl: () => 'example',
    gatewaySessionToken: '', gatewayDeviceCredential: 'mock-credential', gatewayToken: '', gatewayPeerPublicKeys: {},
  });
  const makeMobile = (cfg = config()) => {
    const mobile = new env.ClientHarness();
    Object.assign(mobile, { shouldReconnect: true, connected: true, activeTransport: 'lan',
      currentConfig: cfg, connectionPhase: 'ready', networkChangeGeneration: 0,
      networkChangeTimer: -1, transportReadyTimer: -1, reconnectAttempt: 0, reconnectTimer: -1,
      lanAuthRecoveryTried: false, lanRetryAfter: 0,
      lanHealthTimer: -1, lanHealthId: '', lanHealthGeneration: 0, failedSocket: null, switchCalls: [], listenerNotes: [],
      listener: { onConnectionChanged(online, message) { mobile.listenerNotes.push({ online, message }); },
        onGatewayIdentity() {} },
      traceConnection: (...args) => log.record(...args), readDefaultNetwork: async () => 2,
      clearGatewayHeartbeat() {}, clearLanProbe() {}, scheduleLanProbe() {}, enqueueIncoming() {},
      requestCodexSnapshot: async () => true,
      switchTransport: async route => { mobile.switchCalls.push(route); return true; } });
    return mobile;
  };
  const mobile = makeMobile();
  // No close/error event: OS context is enough to leave an apparently live LAN.
  mobile.socket = {};
  mobile.notifyNetworkChanged(2);
  fire(mobile.networkChangeTimer);
  await Promise.resolve();
  assert((await log.lines()).some(line => line.includes('net.change signal=lost wasOnline=true')));
  assert((await log.lines()).some(line => line.includes('net.decision action=fallback-to-gateway')));
  assert.equal(mobile.connectionPhase, 'switching');
  assert.equal(timers.get(mobile.reconnectTimer).delay, 0);
  fire(mobile.reconnectTimer);
  assert.deepEqual(mobile.switchCalls, ['gateway']);
  mobile.activeTransport = 'gateway';
  assert.equal(mobile.nextReconnectTransport(), 'gateway', 'cellular must not bounce back to LAN');
  mobile.networkMask = 1;
  assert.equal(mobile.nextReconnectTransport(), 'lan', 'Wi-Fi can regain the LAN-first path');

  for (const mode of ['lan', 'auto']) {
    const local = makeMobile({ ...config(mode), hasGateway: () => false });
    const stale = env.webSocket.createWebSocket();
    local.socket = stale;
    local.closeSocket = async () => { local.connected = false; local.socket = null; };
    await local.applyNetworkChange(0, 2);
    assert.equal(local.connected, true, 'first probe a possibly live local-only Wi-Fi connection');
    assert.equal(stale.sent[0].type, 'ping');
    fire(local.lanHealthTimer);
    assert.equal(local.connectionPhase, 'gateway-unpaired');
    assert.match(local.listenerNotes.at(-1).message, /公网未配对/);
    assert.equal(timers.get(local.reconnectTimer).delay, 30000);
    local.handleTransportFailure(stale, 'lan', 'closed');
    await local.applyNetworkChange(0, 1);
    assert.equal(local.listenerNotes.length, 1);
    assert.deepEqual(local.switchCalls, [], 'no invalid retries when mobile-only');
    local.readDefaultNetwork = async () => 1;
    await local.applyNetworkChange(0, 1);
    assert.equal(timers.get(local.reconnectTimer).delay, 0);
    fire(local.reconnectTimer);
    assert.deepEqual(local.switchCalls, ['lan']);
  }
  assert((await log.lines()).some(line => line.includes('net.decision action=gateway-unpaired')));

  const promoted = makeMobile();
  promoted.socket = env.webSocket.createWebSocket();
  promoted.attachPromotedLanSocket(promoted.socket);
  promoted.socket.handlers.get('error')({ code: 200 });
  assert.equal(timers.get(promoted.reconnectTimer).delay, 0, 'Socket error alone schedules fallback');
  const retry = promoted.reconnectTimer;
  promoted.socket.handlers.get('close')(undefined, { code: 1006 });
  assert.equal(promoted.reconnectTimer, retry, 'error plus close does not schedule two retries');

  const noAnswer = makeMobile();
  noAnswer.socket = env.webSocket.createWebSocket();
  noAnswer.readDefaultNetwork = async () => -1;
  await noAnswer.applyNetworkChange(0, 2);
  assert.equal(timers.get(noAnswer.lanHealthTimer).delay, 2500);
  fire(noAnswer.lanHealthTimer);
  assert.equal(noAnswer.connectionPhase, 'switching');
  assert.equal(timers.get(noAnswer.reconnectTimer).delay, 0);

  const wan = makeMobile();
  wan.connected = false;
  await wan.openSocket(wan.currentConfig, 'gateway');
  const failedWan = wan.socket;
  fire(wan.transportReadyTimer);
  assert.equal(wan.connectionPhase, 'timeout');
  failedWan.handlers.get('message')(undefined, '{"type":"gateway_ready"}');
  assert.equal(wan.connected, false, 'late frames from timed-out socket must not restore it');
  failedWan.handlers.get('close')(undefined, { code: 4003 });
  assert.equal(wan.connectionPhase, 'auth-failed', 'auth close can refine a generic failure');
  fire(wan.reconnectTimer);
  assert.deepEqual(wan.switchCalls, ['gateway']);
  assert.equal(wan.currentConfig.gatewayDeviceCredential, 'mock-credential');

  const restoredWifi = makeMobile();
  restoredWifi.connected = false;
  restoredWifi.activeTransport = 'gateway';
  restoredWifi.connectionPhase = 'auth-failed';
  restoredWifi.networkMask = 2;
  restoredWifi.reconnectAttempt = 5;
  restoredWifi.scheduleReconnect();
  const wanBackoff = restoredWifi.reconnectTimer;
  assert.equal(timers.get(wanBackoff).delay, 30000);
  restoredWifi.readDefaultNetwork = async () => 1;
  await restoredWifi.applyNetworkChange(0, 1);
  assert(!timers.has(wanBackoff), 'Wi-Fi recovery cancels the gateway retry');
  const lanRetry = restoredWifi.reconnectTimer;
  assert.equal(timers.get(lanRetry).delay, 0);
  await restoredWifi.applyNetworkChange(0, 1);
  assert.equal(restoredWifi.reconnectTimer, lanRetry, 'repeated Wi-Fi events do not start a second recovery');
  fire(lanRetry);
  assert.deepEqual(restoredWifi.switchCalls, ['lan']);
  await restoredWifi.openSocket(restoredWifi.currentConfig, 'lan');
  assert.equal(timers.get(restoredWifi.transportReadyTimer).delay, 4500, 'auth recovery allows the LAN handshake to finish');
  fire(restoredWifi.transportReadyTimer);
  fire(restoredWifi.reconnectTimer);
  assert.deepEqual(restoredWifi.switchCalls, ['lan', 'gateway'], 'unreachable LAN falls back once');
  await restoredWifi.openSocket(restoredWifi.currentConfig, 'gateway');
  restoredWifi.socket.handlers.get('close')(undefined, { code: 4001 });
  assert.equal(timers.get(restoredWifi.reconnectTimer).delay, 30000, 'failed LAN does not create a rapid retry loop');
  await restoredWifi.applyNetworkChange(0, 1);
  assert.equal(timers.get(restoredWifi.reconnectTimer).delay, 30000);
  restoredWifi.readDefaultNetwork = async () => 2;
  await restoredWifi.applyNetworkChange(0, 2);
  assert.equal(restoredWifi.lanAuthRecoveryTried, false, 'leaving Wi-Fi rearms recovery');
  assert((await log.lines()).some(line => line.includes('net.decision action=retry-lan-after-gateway-auth')));

  const publicOnly = makeMobile(config('gateway'));
  publicOnly.connected = false;
  publicOnly.activeTransport = 'gateway';
  publicOnly.connectionPhase = 'auth-failed';
  publicOnly.readDefaultNetwork = async () => 1;
  publicOnly.scheduleReconnect();
  const publicOnlyRetry = publicOnly.reconnectTimer;
  await publicOnly.applyNetworkChange(0, 1);
  assert.equal(publicOnly.reconnectTimer, publicOnlyRetry, 'manual gateway mode never switches to LAN');
  fire(publicOnlyRetry);
  assert.deepEqual(publicOnly.switchCalls, ['gateway']);

  const both = makeMobile();
  both.connected = false;
  both.currentConfig.gatewaySessionToken = 'mock-session';
  await both.openSocket(both.currentConfig, 'gateway');
  both.socket.handlers.get('open')();
  assert.equal(both.socket.sent[0].sessionToken, 'mock-session');
  assert.equal(both.socket.sent[0].deviceCredential, 'mock-credential', 'prevent session-only rotation on old Gateways');
  await Promise.resolve();
  assert((await log.lines()).some(line => line.includes('gateway.auth_sent method=session+device')));
  both.socket.handlers.get('close')(undefined, { code: 4001 });
  assert.equal(both.connectionPhase, 'auth-failed', 'both already rejected; do not immediately resend only the same credential');
  assert.equal(both.currentConfig.gatewaySessionToken, '');
  assert.equal(both.currentConfig.gatewayDeviceCredential, 'mock-credential');
  assert(timers.get(both.reconnectTimer).delay > 0);

  const expired = makeMobile();
  expired.connected = false;
  expired.currentConfig.gatewaySessionToken = 'mock-session';
  expired.currentConfig.gatewayDeviceCredential = '';
  expired.currentConfig.gatewayToken = 'mock-legacy';
  await expired.openSocket(expired.currentConfig, 'gateway');
  expired.socket.handlers.get('open')();
  expired.socket.handlers.get('close')(undefined, { code: 4001 });
  assert.equal(expired.connectionPhase, 'switching');
  assert.equal(expired.currentConfig.gatewaySessionToken, '');
  assert.equal(expired.currentConfig.gatewayToken, 'mock-legacy');
  fire(expired.reconnectTimer);
  assert.deepEqual(expired.switchCalls, ['gateway']);

  const ui = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
  for (const label of ['正在切换', '连接超时', '认证失败']) assert(ui.includes(label));
  log.record(ConnectionEvent.DefaultNetwork, 'lan', 2, 1);
  assert((await log.lines()).some(line => line.includes('net.default bearer=cellular systemValidated=true')));
  assert.match(client, /ConnectionEvent.AuthSent/);
  assert.match(client, /ConnectionEvent.SnapshotFailed/);
  console.log('PASS: LAN fallback, error/close dedupe, auth retry, diagnostic opt-in/redaction/persistence and ring limit');
})().catch(error => { console.error(error); process.exitCode = 1; });
