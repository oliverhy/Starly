const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require('C:/Program Files/Huawei/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js');
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const start = source.indexOf('  private enqueueIncoming(');
assert(start >= 0);
const method = source.slice(start, source.indexOf('\n  private ', start + 1));
const js = ts.transpileModule(`class Harness {${method}}`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const context = {};
vm.createContext(context);
vm.runInContext(js + ';this.Harness=Harness;', context);

(async () => {
  const a = {}, b = {};
  const events = [];
  let release;
  const blocked = new Promise(resolve => { release = resolve; });
  const h = new context.Harness();
  Object.assign(h, { socket: a, incomingChain: Promise.resolve(), lanIncomingChain: Promise.resolve(), listener: { onError() {} },
    async handleMessage(raw) { events.push(`start:${raw}`); if (raw === '1') await blocked; events.push(`end:${raw}`); }
  });
  h.enqueueIncoming(a, '1', 'gateway');
  h.enqueueIncoming(a, '2', 'gateway');
  await Promise.resolve();
  assert.deepEqual(events, ['start:1']);
  release();
  await h.incomingChain;
  assert.deepEqual(events, ['start:1', 'end:1', 'start:2', 'end:2']);

  let releaseAgain;
  const blockedAgain = new Promise(resolve => { releaseAgain = resolve; });
  h.handleMessage = async raw => { events.push(`start:${raw}`); if (raw === '3') await blockedAgain; events.push(`end:${raw}`); };
  h.enqueueIncoming(a, '3', 'gateway');
  h.enqueueIncoming(a, 'stale', 'gateway');
  await Promise.resolve();
  h.socket = b;
  h.enqueueIncoming(b, 'new', 'lan');
  h.enqueueIncoming(b, 'next', 'lan');
  await h.lanIncomingChain;
  assert.deepEqual(events.slice(-5),['start:3','start:new','end:new','start:next','end:next'],
    'LAN must not wait for decryption on the retired relay socket');
  h.socket = {};
  h.enqueueIncoming(h.socket, 'relay-again', 'gateway');
  await Promise.resolve();
  assert(!events.includes('start:relay-again'), 'relay counter updates stay ordered across reconnects');
  releaseAgain();
  await h.incomingChain;
  assert(!events.includes('start:stale'));
  assert.deepEqual(events.slice(-3), ['end:3', 'start:relay-again', 'end:relay-again']);
  console.log('PASS: incoming decryptions stay ordered and obsolete socket frames are discarded');
})().catch(error => { console.error(error); process.exitCode = 1; });
