const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const tree = ts.createSourceFile('RemoteInputClient.ts', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const client = tree.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'RemoteInputClient');
const method = client.members.find(node => node.name?.getText(tree) === 'receiveWebRtcTurn');
const js = ts.transpileModule(`class Harness { ${method.getText(tree)} }`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS } }).outputText;
class WebRtcIceServer { constructor() { this.urls = []; this.username = ''; this.credential = ''; } }
let timers = 0;
const context = { WebRtcIceServer, Array, Object, String, Number, Date, Math,
  setTimeout() { return ++timers; }, clearTimeout() {} };
vm.createContext(context);
vm.runInContext(js + ';this.Harness=Harness;', context);
let starts = 0;
let stops = 0;
const h = new context.Harness();
Object.assign(h, { rtcEnabled: true, activeTransport: 'gateway', rtcTurnTimer: -1,
  rtcTurnRefreshTimer: -1, rtcIceServers: [], rtcSessionId: '',
  maybeStartWebRtc() { starts++; return Promise.resolve(); }, stopWebRtc() { stops++; } });
const expiry = Math.floor(Date.now() / 1000) + 600;
h.receiveWebRtcTurn({ expiresAt: expiry, iceServers: [{ urls: ['stun:server.example:3478',
  'turn:server.example:3478?transport=udp'], username: 'short-lived', credential: 'temporary' }] });
assert.equal(h.rtcIceServers.length, 1);
assert.equal(h.rtcIceServers[0].urls.length, 2);
assert.equal(starts, 1);
h.rtcSessionId = 'a'.repeat(32);
h.receiveWebRtcTurn({ expiresAt: expiry, iceServers: [{ urls: ['turn:server.example:3478'],
  username: 'new', credential: 'temporary' }] });
assert.equal(stops, 1, 'renewal replaces the old direct session');
h.receiveWebRtcTurn({ expiresAt: expiry, iceServers: [{ urls: ['https://evil.example'],
  username: 'new', credential: 'temporary' }] });
assert.equal(h.rtcIceServers.length, 0);
h.receiveWebRtcTurn({ expiresAt: 1, iceServers: [] });
assert.equal(h.rtcIceServers.length, 0);
console.log('PASS: ephemeral TURN credentials, URL validation, renewal and expiry');
