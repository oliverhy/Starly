const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const crypto = require('crypto');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const root = path.resolve(__dirname, '../main/ets');

function load(relative, modules) {
  const source = fs.readFileSync(path.join(root, relative), 'utf8');
  const js = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
  } }).outputText;
  const module = { exports: {} };
  const sandbox = { module, exports: module.exports, console, setTimeout, clearTimeout,
    require: name => { if (!(name in modules)) throw new Error(`Unexpected import: ${name}`); return modules[name]; } };
  vm.runInNewContext(js, sandbox, { filename: relative });
  return module.exports;
}

class Base64Helper {
  decodeSync(value) { return new Uint8Array(Buffer.from(value, 'base64')); }
  encodeToStringSync(value) { return Buffer.from(value).toString('base64'); }
}
const cryptoFramework = {
  createAsyKeyGenerator() { return { async convertKey(value) {
    const key = crypto.createPublicKey({ key: Buffer.from(value.data), format: 'der', type: 'spki' });
    if (key.asymmetricKeyType !== 'x25519') throw new Error('invalid key');
    return { pubKey: key };
  } }; },
  createMd() { const hash = crypto.createHash('sha256'); return {
    async update(value) { hash.update(value.data); },
    async digest() { return { data: new Uint8Array(hash.digest()) }; }
  }; }
};
const gatewayCrypto = load('service/GatewayCryptoService.ets', {
  '@kit.CryptoArchitectureKit': { cryptoFramework },
  '@kit.ArkTS': { util: { TextEncoder, TextDecoder, Base64Helper } }
}).default;

class PairingConfig {
  constructor() { this.gatewayPublicKey = ''; this.gatewayPrivateKey = '';
    this.gatewayPeerPublicKeys = {}; this.gatewayVerifiedPeerKeys = {};
    this.deviceId = ''; this.targetDeviceId = ''; }
  isComplete() { return !!this.pairingId && !!this.gatewayDeviceCredential && !!this.targetDeviceId; }
}
let socket;
class FakeSocket {
  constructor() { this.listeners = {}; this.sent = []; }
  on(type, callback) { this.listeners[type] = callback; }
  async connect() { setImmediate(() => this.listeners.open(null, {})); return true; }
  async send(value) { this.sent.push(JSON.parse(value)); return true; }
  async close() { return true; }
  emit(value) { this.listeners.message(null, JSON.stringify(value)); }
}
const fakeCrypto = {
  async ensureIdentity(config) { config.gatewayPrivateKey = 'phone-private'; config.gatewayPublicKey = 'phone-public'; },
  async deviceKeyFingerprint(value) { return `FP-${value}`; }
};
const pairing = load('service/PublicPairingService.ets', {
  '@kit.NetworkKit': { webSocket: { createWebSocket: () => (socket = new FakeSocket()) } },
  '../model/PairingConfig': { PairingConfig },
  './GatewayCryptoService': { default: fakeCrypto }
}).default;
const tick = () => new Promise(resolve => setImmediate(resolve));
const request = { gatewayUrl: 'wss://example.test/ws?pair=1', sessionId: 'session', secret: 'secret' };

async function begin() {
  const statuses = [];
  const result = pairing.pair(request, '', '', (message, verification) => statuses.push({ message, verification }));
  for (let i = 0; i < 10 && (!socket || socket.sent.length === 0); i++) await tick();
  assert.equal(socket.sent[0].pairingProtocol, 2);
  const id = socket.sent[0].deviceId;
  return { result, statuses, id };
}

(async () => {
  const keys = crypto.generateKeyPairSync('x25519');
  const der = keys.publicKey.export({ format: 'der', type: 'spki' });
  const publicKey = der.toString('base64');
  const fingerprint = await gatewayCrypto.deviceKeyFingerprint(publicKey);
  assert.equal(fingerprint.replaceAll(' ', ''), crypto.createHash('sha256').update(der).digest('hex').slice(0, 16).toUpperCase());
  const config = { gatewayPeerPublicKeys: {}, gatewayVerifiedPeerKeys: {} };
  gatewayCrypto.updatePeerPublicKey(config, 'pc', publicKey);
  assert.throws(() => gatewayCrypto.updatePeerPublicKey(config, 'pc', 'changed'), /公钥已改变/);
  assert.equal(config.gatewayPeerPublicKeys.pc, publicKey);

  const a = await begin();
  let resolved = false;
  a.result.then(() => { resolved = true; });
  socket.emit({ type: 'gateway_pairing_waiting', pairingProtocol: 2, pairingId: 'pair',
    targetDeviceId: 'pc', targetPublicKey: 'pc-public' });
  await tick();
  assert.match(a.statuses.at(-1).verification, /电脑指纹：FP-pc-public/);
  assert.match(a.statuses.at(-1).verification, /手机指纹：FP-phone-public/);
  socket.emit({ type: 'gateway_pairing_complete', pairingProtocol: 2, pairingId: 'pair',
    deviceId: a.id, targetDeviceId: 'pc', targetPublicKey: 'pc-public', deviceCredential: 'credential' });
  await tick();
  assert.equal(resolved, false, 'a forged relay completion must not bypass phone confirmation');
  pairing.confirmFingerprints();
  const paired = await a.result;
  assert.equal(paired.gatewayPeerPublicKeys.pc, 'pc-public');
  assert.equal(paired.gatewayVerifiedPeerKeys.pc, 'pc-public');

  const b = await begin();
  socket.emit({ type: 'gateway_pairing_waiting', pairingProtocol: 2, pairingId: 'pair',
    targetDeviceId: 'pc', targetPublicKey: 'pc-public' });
  await tick();
  pairing.confirmFingerprints();
  socket.emit({ type: 'gateway_pairing_complete', pairingProtocol: 2, pairingId: 'pair',
    deviceId: b.id, targetDeviceId: 'pc', targetPublicKey: 'attacker-key', deviceCredential: 'credential' });
  await assert.rejects(b.result, /配对身份发生变化/);

  const c = await begin();
  socket.emit({ type: 'gateway_pairing_waiting', pairingProtocol: 1, verificationCode: '123456' });
  await assert.rejects(c.result, /升级/);
  console.log('PASS: independent fingerprints, key pinning, explicit confirmation and downgrade rejection');
})().catch(error => { console.error(error); process.exitCode = 1; });
