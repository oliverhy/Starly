// Exercise the real ArkTS gateway crypto code against Node's X25519/AES-GCM.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const crypto = require('crypto');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));

let secretCalls = 0;
let holdSecret = null;
const framework = {
  CryptoMode: { ENCRYPT_MODE: 1, DECRYPT_MODE: 2 },
  createAsyKeyGenerator() {
    return { async convertKey(publicData, privateData) {
      return {
        pubKey: publicData ? crypto.createPublicKey({ key: Buffer.from(publicData.data), format: 'der', type: 'spki' }) : null,
        priKey: privateData ? crypto.createPrivateKey({ key: Buffer.from(privateData.data), format: 'der', type: 'pkcs8' }) : null
      };
    } };
  },
  createKeyAgreement() {
    return { async generateSecret(privateKey, publicKey) {
      secretCalls++;
      if (holdSecret) await holdSecret;
      return { data: crypto.diffieHellman({ privateKey, publicKey }) };
    } };
  },
  createMd() {
    const hash = crypto.createHash('sha256');
    return { async update(data) { hash.update(data.data); }, async digest() { return { data: hash.digest() }; } };
  },
  createRandom() { return { async generateRandom(count) { return { data: crypto.randomBytes(count) }; } }; },
  createSymKeyGenerator() { return { async convertKey(key) { return Buffer.from(key.data); } }; },
  createCipher() {
    let mode, key, params;
    return {
      async init(m, k, p) { mode = m; key = k; params = p; },
      async doFinal(value) {
        const iv = Buffer.from(params.iv.data);
        const aad = Buffer.from(params.aad.data);
        if (mode === 1) {
          const cipher = crypto.createCipheriv('aes-256-gcm', key, iv);
          cipher.setAAD(aad);
          const encrypted = Buffer.concat([cipher.update(value.data), cipher.final(), cipher.getAuthTag()]);
          return { data: new Uint8Array(encrypted) };
        }
        const cipher = crypto.createDecipheriv('aes-256-gcm', key, iv);
        cipher.setAAD(aad);
        cipher.setAuthTag(Buffer.from(params.authTag.data));
        return { data: new Uint8Array(Buffer.concat([cipher.update(value.data), cipher.final()])) };
      }
    };
  }
};
const util = {
  TextEncoder: class { encodeInto(value) { return new Uint8Array(Buffer.from(value, 'utf8')); } },
  TextDecoder: class { decodeWithStream(value) { return Buffer.from(value).toString('utf8'); } },
  Base64Helper: class {
    encodeToStringSync(value) { return Buffer.from(value).toString('base64'); }
    decodeSync(value) { return new Uint8Array(Buffer.from(value, 'base64')); }
  }
};
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/GatewayCryptoService.ets'), 'utf8');
const js = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
const moduleStub = { exports: {} };
const context = {
  exports: moduleStub.exports, module: moduleStub, Uint8Array, Map, Date, Math, JSON,
  require(name) {
    if (name === '@kit.CryptoArchitectureKit') return { cryptoFramework: framework };
    if (name === '@kit.ArkTS') return { util };
    throw new Error(`Unexpected import: ${name}`);
  }
};
vm.createContext(context);
vm.runInContext(js, context);
const service = moduleStub.exports.default;

function identity(id, peerId, pair, peerPair) {
  return {
    pairingId: 'synthetic-pair', deviceId: id,
    gatewayPrivateKey: pair.privateKey.export({ type: 'pkcs8', format: 'der' }).toString('base64'),
    gatewayPublicKey: pair.publicKey.export({ type: 'spki', format: 'der' }).toString('base64'),
    gatewayPeerPublicKeys: { [peerId]: peerPair.publicKey.export({ type: 'spki', format: 'der' }).toString('base64') },
    gatewayVerifiedPeerKeys: { [peerId]: peerPair.publicKey.export({ type: 'spki', format: 'der' }).toString('base64') },
    gatewaySendCounter: 0, gatewayPeerCounter: 0, gatewayPeerCounters: {}
  };
}

async function checkGatewayMove(phoneKey, pcKey) {
  const read = name => fs.readFileSync(path.resolve(__dirname, '../main/ets', name + '.ets'), 'utf8');
  const compile = text => ts.transpileModule(text, { compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
  } }).outputText;
  const harness = vm.createContext({
    exports: {}, cryptoFramework: framework, ConnectionEvent: { GatewayMoved: 'moved' },
    require(name) {
      if (name === '../model/PairingConfig') return { PairingConfig: harness.PairingConfig };
      if (name === './GatewayCryptoService') return { default: service };
      throw new Error(name);
    }
  });
  vm.runInContext(compile(read('model/PairingConfig')), harness);
  harness.PairingConfig = harness.exports.PairingConfig;
  harness.exports = {};
  vm.runInContext(compile(read('service/GatewayMove')), harness);
  Object.assign(harness, harness.exports);
  const client = read('service/RemoteInputClient');
  const a = client.indexOf('  private async requestGatewayMove(');
  const b = client.indexOf('  private async handleMessage(', a);
  assert.ok(a > 0 && b > a);
  vm.runInContext(compile('class Harness {' + client.slice(a, b) + '} this.Harness=Harness;'), harness);
  const phone = Object.assign(new harness.PairingConfig(), identity('phone', 'pc', phoneKey, pcKey), {
    host: 'pc.local', token: 'x'.repeat(32), gatewayDeviceCredential: 'c'.repeat(40),
    gatewayUrl: 'wss://old.test/ws', gatewaySessionToken: 'old-session', targetDeviceId: 'pc',
    lastReceivedSeq: 413, gatewayPeerCounter: 53, gatewayPeerCounters: { pc: 53 }, gatewaySendCounter: 92
  });
  const next = 'wss://new.test:8443/ws';
  let request, saves = 0;
  const socket = { async send(raw) { request = JSON.parse(raw); return true; } };
  const h = Object.assign(new harness.Harness(), { socket, currentConfig: phone, connected: true,
    activeTransport: 'lan', listener: { onGatewayMove(old, url) {
      assert.equal(old, phone); assert.equal(url, next); saves++; return true;
    } }
  });
  async function reply(values = {}) {
    await h.requestGatewayMove('pc');
    assert.equal(request.type, 'gateway_move_request');
    const challenge = request.id;
    const pc = identity('pc', 'phone', pcKey, phoneKey);
    pc.pairingId = 'starly-lan-endpoint-v1:' + challenge;
    return await service.encrypt({ type: 'gateway_move', phoneId: 'phone', pairingId: phone.pairingId,
      fromUrl: 'wss://old.test/ws', url: next, challenge, ...values }, pc, 'phone');
  }
  await h.requestGatewayMove('other');
  assert.equal(request, undefined);
  for (const invalid of [{ url: 'ws://new.test/ws' }, { url: 'wss://user@new.test/ws' },
    { url: 'wss://new.test/ws?x=1' }, { url: 'wss://new.test:99999/ws' },
    { fromUrl: 'wss://different.test/ws' }, { phoneId: 'other' }, { pairingId: 'other' },
    { challenge: 'wrong' }]) await h.acceptGatewayMove(socket, await reply(invalid));
  const stale = await reply();
  await h.acceptGatewayMove({}, stale);
  const frame = await reply();
  await assert.rejects(h.acceptGatewayMove(socket, stale));
  await h.acceptGatewayMove(socket, frame);
  const untrusted = await reply();
  phone.gatewayVerifiedPeerKeys.pc = '';
  await h.acceptGatewayMove(socket, untrusted);
  phone.gatewayVerifiedPeerKeys.pc = phone.gatewayPeerPublicKeys.pc;
  assert.equal(saves, 0);
  assert.equal(phone.gatewaySessionToken, 'old-session');
  const ok = await reply({ fromUrl: 'wss://old.test:443/ws' });
  await h.acceptGatewayMove(socket, ok);
  await h.acceptGatewayMove(socket, ok);
  assert.equal(saves, 1);
  assert.equal(phone.gatewayUrl, next);
  assert.equal(phone.gatewaySessionToken, '');
  assert.equal(phone.gatewayDeviceCredential, 'c'.repeat(40));
  assert.deepEqual([phone.lastReceivedSeq, phone.gatewayPeerCounters.pc, phone.gatewaySendCounter], [413,53,92]);
  console.log('PASS: LAN gateway move, authenticated one-use response, stale sockets, trust and cursors');
}

(async () => {
  const phoneKey = crypto.generateKeyPairSync('x25519');
  const pcKey = crypto.generateKeyPairSync('x25519');
  const phone = identity('phone', 'pc', phoneKey, pcKey);
  const pc = identity('pc', 'phone', pcKey, phoneKey);
  const first = await service.encrypt({ n: 1 }, phone, 'pc');
  assert.equal(secretCalls, 1);
  await service.encrypt({ n: 2 }, phone, 'pc');
  assert.equal(secretCalls, 1, 'a verified key is reused');
  assert.equal((await service.decrypt(first, pc)).n, 1);
  const concurrent = await Promise.all([
    service.encrypt({ n: 3 }, phone, 'pc'),
    service.encrypt({ n: 4 }, phone, 'pc')
  ]);
  concurrent.sort((a, b) => a.counter - b.counter);
  assert.deepEqual(concurrent.map(item => item.counter), [3, 4]);
  assert.deepEqual([ (await service.decrypt(concurrent[0], pc)).n,
    (await service.decrypt(concurrent[1], pc)).n ], [3, 4], 'each frame uses its own AAD counter');
  const prior = secretCalls;
  service.clearKeyCache();
  await service.encrypt({ n: 5 }, phone, 'pc');
  assert.equal(secretCalls, prior + 1, 'explicit invalidation re-derives the key');
  phone.gatewayVerifiedPeerKeys.pc = 'changed';
  await assert.rejects(service.encrypt({ n: 6 }, phone, 'pc'), /公钥已改变/);
  phone.gatewayVerifiedPeerKeys.pc = phone.gatewayPeerPublicKeys.pc;
  service.clearKeyCache();
  let release;
  holdSecret = new Promise(resolve => { release = resolve; });
  const pending = service.encrypt({ n: 7 }, phone, 'pc');
  while (!release || secretCalls === prior + 1) await new Promise(resolve => setImmediate(resolve));
  service.clearKeyCache();
  release();
  await assert.rejects(pending, /设备身份已变化/);
  holdSecret = null;
  await checkGatewayMove(phoneKey, pcKey);
  console.log('PASS: real X25519/AES-GCM, concurrent counter AAD, cache pinning and invalidation');
})().catch(error => { console.error(error); process.exitCode = 1; });
