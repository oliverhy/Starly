// Host-side regression for the public relay liveness and task-detail recovery path.
// node entry/src/test/gateway-heartbeat-regression.cjs [path/to/typescript.js]
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const path = require('path');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '..');
const clientSource = fs.readFileSync(
  path.join(root, 'main/ets/service/RemoteInputClient.ets'), 'utf8');
const pageSource = fs.readFileSync(path.join(root, 'main/ets/pages/Index.ets'), 'utf8');

function method(source, name) {
  const markers = [`  private ${name}(`, `  ${name}(`];
  const start = markers.map(marker => source.indexOf(marker)).find(index => index >= 0);
  assert(start >= 0, name);
  const bodyStart = source.indexOf('{', start);
  let depth = 0;
  for (let index = bodyStart; index < source.length; index += 1) {
    if (source[index] === '{') depth += 1;
    if (source[index] === '}') {
      depth -= 1;
      if (depth === 0) return source.slice(start, index + 1);
    }
  }
  throw new Error(`unterminated method: ${name}`);
}

const methods = ['startGatewayHeartbeat', 'clearGatewayHeartbeat',
  'forceGatewayReconnect', 'recoverGatewayConnection']
  .map(name => method(clientSource, name)).join('\n');
let heartbeat = null;
let now = 0;
const context = {
  exports: {}, JSON, Promise,
  Date: { now: () => now },
  setInterval: fn => { heartbeat = fn; return 7; },
  clearInterval: id => { if (id === 7) heartbeat = null; }
};
const compile = text => ts.transpileModule(text, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText;
vm.createContext(context);
vm.runInContext(compile(`class Harness {${methods}}`) + ';this.Harness=Harness;', context);

const client = new context.Harness();
let pings = 0;
let reconnects = 0;
let disconnectedMessage = '';
Object.assign(client, {
  connected: true,
  activeTransport: 'gateway',
  shouldReconnect: true,
  currentConfig: { hasGateway: () => true },
  gatewayHeartbeatTimer: -1,
  gatewayLastActivityAt: 0,
  gatewayRecoveryInProgress: false,
  socket: { send: async wire => { if (JSON.parse(wire).type === 'gateway_ping') pings += 1; return true; } },
  listener: { onConnectionChanged: (_online, message) => { disconnectedMessage = message; } },
  switchTransport: async transport => { assert.equal(transport, 'gateway'); reconnects += 1; return true; }
});
client.startGatewayHeartbeat();
assert.equal(typeof heartbeat, 'function');
now = 10000;
heartbeat();
assert.equal(pings, 1);
now = 31001;
heartbeat();
assert.equal(reconnects, 1);
assert.match(disconnectedMessage, /自动恢复/);
assert.equal(heartbeat, null);

assert(clientSource.includes("type === 'gateway_pong'"));
assert(clientSource.includes("'codex_thread_request'"));
assert(clientSource.includes('onCodexThread('));
assert(pageSource.includes('this.codexDetailRequestPending = true'));
assert(pageSource.includes('requestId === this.codexDetailPendingRequestId'));
const detailRead = pageSource.slice(pageSource.indexOf('  private async requestSelectedCodexThread('),
  pageSource.indexOf('  private scheduleCodexDetailRetry('));
assert(!detailRead.includes('recoverGatewayConnection'), 'a slow detail read must not reconnect a healthy relay');
assert(detailRead.includes('this.scheduleCodexDetailRetry(threadId, 500)'));
assert(pageSource.includes('this.requestSelectedCodexThread(true)'));
console.log('PASS: gateway heartbeat, stale-link reconnect, response correlation, selected-task recovery');
