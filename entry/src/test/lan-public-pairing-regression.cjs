// Exercise the actual pairing page methods, with the LAN and gateway transports substituted.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = file => fs.readFileSync(path.join(__dirname, '../main/ets', file), 'utf8');
const compile = text => ts.transpileModule(text, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const ctx = vm.createContext({ exports: {} });
vm.runInContext(compile(read('model/PairingConfig.ets')), ctx);
Object.assign(ctx, ctx.exports);
const page = read('pages/Index.ets');
function method(name) {
  const start = page.search(new RegExp('^  private (async )?' + name + '\\(', 'm'));
  const end = page.indexOf('\n  }', start);
  assert(start >= 0 && end > start, name);
  return page.slice(start, end + 4);
}
const methods = ['connectionModeHint', 'selectPairingNetworkMode', 'selectConnectionMode', 'pairSelectedComputer',
  'pairPublicGateway', 'mergeLanPairing', 'mergeGatewayPairing', 'applyConfig', 'readConfigFromForm',
  'currentGatewayIdentityVerified','connectPairedComputer','codexUiKey','gatewayCodexUiComputerKey'];
vm.runInContext(compile('class Page {\n' + methods.map(method).join('\n') + '\n};this.Page=Page;'), ctx);
const local = () => Object.assign(new ctx.PairingConfig(), {
  host: 'bridge.test', port: 8766, token: 'x'.repeat(32), mode: 'auto'
});
const verified = () => Object.assign(local(), {
  deviceId: 'phone', targetDeviceId: 'pc', pairingId: 'pair', gatewayUrl: 'wss://example.test/ws',
  gatewayDeviceCredential: 'a'.repeat(40), gatewayPeerPublicKeys: { pc: 'pinned' },
  gatewayVerifiedPeerKeys: { pc: 'pinned' }, gatewayPrivateKey: 'private', gatewayPublicKey: 'public'
});
const writes = [], connects = [], joins = [];
let invite = null;
const pc = { name: 'PC', deviceId: 'pc' };
const identity = { gatewayPublicKey: 'new-key' };
ctx.pairingStore = { async save(_, config) { writes.push(config); } };
const wire = read('service/RemoteInputClient.ets');
const start = wire.indexOf('  changesLanPairing(');
assert(start>=0);
vm.runInContext(compile('class Client{'+wire.slice(start,wire.indexOf('\n  }',start)+4)+
  '\n};this.Client=Client;'),ctx);
ctx.remoteInputClient = Object.assign(new ctx.Client(),{currentConfig:null,
  async connect(config) { this.currentConfig=config; connects.push(config.mode); return true; } });
ctx.pairingDiscoveryService = { async pair(target, code, key) {
  assert.equal(target, pc);
  assert.equal(code, '111111');
  return { ...local(), publicInvite: key ? invite : null };
} };
ctx.publicPairingService = {
  async createIdentity() { return identity; },
  async openLanInvitation(value, _, keys) { assert.equal(keys, identity); return value; },
  async pair(request, code, url, status, keys, bridge) {
    joins.push({request, code, keys, bridge});
    status('verify', 'fingerprints');
    return await new Promise((resolve, reject) => { ctx.allow = resolve; ctx.reject = reject; });
  }
};
function fixture(config) {
  const h = Object.assign(new ctx.Page(), {
    isPairingOverlayMounted: true, selectedPairingComputer: () => pc, pairingNetworkMode: 'lan',
    resets:0, codexComputerSwitchGeneration:0, resetCodexComputerView(){this.resets++;},
    activateCodexComputer(key){this.codexUiComputerKey=key;this.resetCodexComputerView();},
    pairingCode: '111111', discoveredComputers: [pc], getContext() {}
  });
  h.applyConfig(config);
  h.codexUiComputerKey=h.codexUiKey(config);
  return h;
}
(async () => {
  const old = fixture(local());
  assert.equal(old.connectionMode, 'lan');
  assert.match(old.connectionModeHint(), /公网未配对/);
  await old.selectConnectionMode('auto');
  assert.equal(writes.length, 0);
  await old.pairSelectedComputer();
  assert.equal(writes.at(-1).mode, 'lan');
  assert.equal(old.closePairingAfterConnect, false);
  assert.match(old.pairingDiscoveryMessage, /未收到有效公网邀请/);
  invite = { sessionId: 'test' };
  const h = fixture(local());
  const pairing = h.pairSelectedComputer();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(joins, [{request: invite, code: '', keys: identity, bridge: 'pc'}]);
  assert.equal(h.pairingNetworkMode, 'public');
  h.selectPairingNetworkMode('lan');
  assert.equal(h.publicPairingVerification, 'fingerprints');
  assert.equal(h.closePairingAfterConnect, false);
  assert.equal(writes.at(-1).mode, 'lan', 'do not persist public pairing before approval');
  ctx.allow(verified());
  await pairing;
  assert.equal(writes.at(-1).mode, 'auto');
  assert.equal(writes.at(-1).token, local().token);
  assert.equal(h.currentGatewayIdentityVerified(), true);
  assert.deepEqual(connects, ['lan', 'lan', 'auto']);
  const trusted = fixture(verified());
  await trusted.pairSelectedComputer();
  assert.equal(trusted.closePairingAfterConnect, true);
  assert.equal(joins.length, 1, 'a known PC does not need a second join');
  const failed = fixture(local());
  const waiting = failed.pairSelectedComputer();
  await new Promise(resolve => setImmediate(resolve));
  ctx.reject(new Error('rejected'));
  await waiting;
  assert.equal(failed.publicPairingVerification, '');
  assert.match(failed.publicPairingStatus, /局域网配对仍可用/);
  assert.equal(writes.at(-1).mode, 'lan');
  const reconnected=fixture(local());
  ctx.remoteInputClient.currentConfig=local();
  await reconnected.connectPairedComputer(local());
  assert.equal(reconnected.resets,0,'a reconnect to the original PC keeps drafts');
  const replaced=Object.assign(local(),{token:'z'.repeat(32)});
  await reconnected.connectPairedComputer(replaced);
  assert.equal(reconnected.resets,1,'the same address with a different pairing cannot inherit drafts');
  assert.equal(reconnected.codexComputerSwitchGeneration,1,'ignore a late restore from the previous pairing');
  await reconnected.connectPairedComputer(Object.assign(local(),{host:'second.test'}));
  assert.equal(reconnected.resets,2);
  assert.equal(reconnected.codexUiComputerKey,'lan:second.test:8766');
  console.log('PASS: LAN-only, invite hand-off, approval, verified reuse and refusal recovery');
})().catch(error => { console.error(error); process.exitCode = 1; });
