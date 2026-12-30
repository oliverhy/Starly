const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/WebRtcService.ets'), 'utf8');
const host = fs.readFileSync(path.resolve(__dirname, '../main/ets/component/WebRtcHost.ets'), 'utf8');
assert(host.includes('"path":"/starly-webrtc.html"'),
  'ArkWeb proxy allowlist must match the absolute rawfile path reported by the device');
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.CommonJS } }).outputText;
const mod = { exports: {} };
const context = { exports: mod.exports, module: mod, JSON, String, Array,
  require(name) { if (name === '@kit.ArkWeb') return { webview: {} }; throw new Error(name); } };
vm.createContext(context);
vm.runInContext(js, context);
const service = mod.exports.default;
const events = [];
let origin = 'https://untrusted.example/';
const scripts = [];
const controller = { getLastJavascriptProxyCallingFrameUrl() { return origin; },
  async runJavaScript(value) { scripts.push(value); return 'true'; } };
service.setListener(event => events.push(event));
service.attach(controller);
const event = JSON.stringify({ type: 'open', sessionId: 'a'.repeat(32) });
service.proxy.emit(event);
assert.equal(events.length, 1, 'untrusted origin cannot access native proxy');
origin = 'resource://rawfile/starly-webrtc.html';
service.proxy.emit(event);
assert.equal(events.length, 2);
service.proxy.emit(JSON.stringify({ type: 'send-command', sessionId: 'a'.repeat(32) }));
assert.equal(events.length, 2, 'only declared WebRTC events cross the bridge');
(async () => {
  assert.equal(await service.answer('a'.repeat(32), JSON.stringify({ type: 'answer', sdp: 'synthetic' })), true);
  assert.equal(await service.answer('a'.repeat(32), JSON.stringify({ type: 'offer', sdp: 'synthetic' })), false);
  assert.equal(await service.send('a'.repeat(32), '{}'), true);
  service.detach(controller);
  assert.equal(await service.send('a'.repeat(32), '{}'), false);
  assert(scripts.every(value => value.includes('window.StarlyRtc.')));
  console.log('PASS: trusted WebRTC page origin, bounded proxy events and detached host isolation');
})().catch(error => { console.error(error); process.exitCode = 1; });
