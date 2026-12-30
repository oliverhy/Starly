const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const compile = source => ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const basic = {
  settings: { general: { DEVICE_NAME: 'test_setting' },
    getValueSync() { return '  手机名称  '; } },
  deviceInfo: { marketName: '型号名', productModel: 'MODEL-00' },
};
const env = { exports: {}, require(name) {
  assert.equal(name, '@kit.BasicServicesKit');
  return basic;
} };
vm.createContext(env);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'service/DeviceDisplayName.ets'), 'utf8')), env);
const { default: name, normalizeDeviceDisplayName } = env.exports;
name.refresh({});
assert.equal(name.current(), '手机名称');
basic.settings.getValueSync = () => { throw new Error('custom name restricted'); };
name.refresh({});
assert.equal(name.current(), '型号名');
basic.deviceInfo.marketName = 'unknown';
assert.equal(name.current(), 'MODEL-00');
basic.deviceInfo.productModel = '';
assert.equal(name.current(), 'HarmonyOS 设备');
assert.equal(normalizeDeviceDisplayName('手机\n标记\u202e'), '手机 标记');
assert.equal(Array.from(normalizeDeviceDisplayName('📱'.repeat(60))).length, 48);

const source = fs.readFileSync(path.join(root, 'service/RemoteInputClient.ets'), 'utf8');
const fieldDefinition = source.slice(source.indexOf('class QueueSnapshotRequest'),
  source.indexOf('class GatewayAuthMessage'));
const helpers = source.slice(source.indexOf('  async requestCodexQueueSnapshot('),
  source.indexOf('  async cancelCodexQueueItem('));
env.deviceDisplayName = name;
vm.runInContext(compile(`class CodexWireMessage {}
${fieldDefinition}
class Harness { ${helpers} }
this.Harness=Harness;`), env);
(async () => {
  const client = new env.Harness();
  const peer = {
    deviceId: 'phone-stable', targetDeviceId: 'pc', gatewayPrivateKey: 'key',
    gatewayVerifiedPeerKeys: { pc: 'verified' }, gatewayPeerPublicKeys: { pc: 'verified' },
  };
  Object.assign(client, { connected: true, currentConfig: peer, activeTransport: 'lan',
    createRequestId: () => 'report', async enqueueCodexRequest(message) {
      this.report = message; return true;
    } });
  assert.equal(await client.requestCodexQueueSnapshot(), true);
  assert.equal(client.report.phoneDisplayName, '', 'names are not added before routing');
  client.attachPhoneDisplayName(client.report);
  assert.equal(client.report.phoneDisplayName, 'HarmonyOS 设备');
  client.activeTransport = 'gateway';
  client.attachPhoneDisplayName(client.report);
  assert.equal(client.report.phoneDisplayName, 'HarmonyOS 设备');
  peer.targetDeviceId = 'another-computer';
  client.attachPhoneDisplayName(client.report);
  assert.equal(client.report.phoneDisplayName, '', 'a queued request must not expose the name to an unverified target');
  client.activeTransport = 'webrtc';
  assert.equal(client.canSharePhoneDisplayName(), false);
  assert(source.includes('this.attachPhoneDisplayName?.(message)'));
  console.log('PASS: system name, model fallback, display limits and route-time verified sharing');
})().catch(error => { console.error(error); process.exitCode = 1; });
