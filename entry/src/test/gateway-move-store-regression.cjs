// Exercise the production preference write order with a delayed OS key-store call.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const compile = file => ts.transpileModule(fs.readFileSync(path.resolve(__dirname,
  '../main/ets', file + '.ets'), 'utf8'), { compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
  } }).outputText;
const model = { exports: {} };
vm.runInNewContext(compile('model/PairingConfig'), model);
const PairingConfig = model.exports.PairingConfig;
const data = new Map();
let unblock, rejectOnce = false;
const db = {
  async get(name, initial) { return data.get(name) ?? initial; },
  async put(name, value) { data.set(name, value); },
  async delete(name) { data.delete(name); },
  async flush() { if (rejectOnce) { rejectOnce = false; throw Error('simulated storage failure'); } },
  async clear() { data.clear(); }
};
const secrets = {
  async protect(value) {
    if (value === 'old-session') await new Promise(resolve => { unblock = resolve; });
    return value ? 'protected:' + value : '';
  },
  async unprotect(value) {
    assert.ok(value.startsWith('protected:'));
    return value.slice(10);
  }
};
function createStore() {
  const context = { exports: {}, require(name) {
    if (name === '@kit.ArkData') return { preferences: { async getPreferences() { return db; } } };
    if (name === '../model/PairingConfig') return { PairingConfig };
    if (name === './SecureSecretStore') return { default: secrets };
    throw Error(name);
  } };
  vm.runInNewContext(compile('service/PairingStore'), context);
  return context.exports.default;
}
(async () => {
  const store = createStore();
  const cfg = Object.assign(new PairingConfig(), {
    host: 'local.test', mode: 'auto', port: 8766, token: 'lan-token'.repeat(4),
    gatewayUrl: 'wss://old.test/ws', gatewaySessionToken: 'old-session',
    pairingId: 'active-pair', deviceId: 'phone-a', targetDeviceId: 'pc',
    gatewayPrivateKey: 'private', gatewayPublicKey: 'public',
    gatewayDeviceCredential: 'd'.repeat(40), gatewayVerifiedPeerKeys: { pc: 'pinned' },
    gatewayPeerPublicKeys: { pc: 'pinned' }, lastReceivedSeq: 95, gatewaySendCounter: 76
  });
  const original = store.save({}, cfg);
  while (!unblock) await new Promise(resolve => setImmediate(resolve));
  const moved = { ...cfg, gatewayUrl: 'wss://new.test:8443/ws', gatewaySessionToken: '' };
  const next = store.save({}, moved);
  const read = store.load({});
  await new Promise(resolve => setImmediate(resolve));
  unblock();
  await Promise.all([original, next]);
  assert.equal((await read).gatewayUrl, moved.gatewayUrl);
  const after = await createStore().load({});
  assert.equal(JSON.stringify(after), JSON.stringify(moved));
  assert.equal(after.hasGateway(), true);
  rejectOnce = true;
  await assert.rejects(store.save({}, moved));
  await store.save({}, { ...moved, lastReceivedSeq: 99 });
  assert.equal((await createStore().load({})).lastReceivedSeq, 99);
  await Promise.all([store.save({}, moved), store.clear({})]);
  assert.equal(data.size, 0);
  console.log('PASS: gateway move saved after pending writes, reload, storage retry and unpair');
})().catch(e => { console.error(e); process.exitCode = 1; });
