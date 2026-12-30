const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/RemoteInputClient.ets'), 'utf8');
const tree = ts.createSourceFile('RemoteInputClient.ts', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const client = tree.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'RemoteInputClient');
const timing = client.members.find(node => node.name?.getText(tree) === 'recordResponseTiming');
assert(timing);
const code = ts.transpileModule(`class Harness { ${timing.getText(tree)} }`, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS } }).outputText;
const logs = [];
const context = { Date, console: { info(value) { logs.push(value); } } };
vm.createContext(context);
vm.runInContext(code + ';this.Harness=Harness;', context);
const harness = new context.Harness();
harness.activeTransport = 'gateway';
harness.requestSentAt = new Map([['direct', Date.now()], ['fallback', Date.now()]]);
harness.recordResponseTiming('direct', 'thread', 'webrtc');
harness.recordResponseTiming('fallback', 'thread', 'gateway');
assert(logs[0].includes('thread/webrtc response'), 'P2P timing must not be labelled as Gateway');
assert(logs[1].includes('thread/gateway response'), 'fallback timing must retain its actual route');
assert(source.includes('this.receiveCodexResourceChunk(message, transport)'), 'image chunks carry their route');
assert(source.includes("this.recordResponseTiming(requestId, 'resource', transport)"));
console.log('PASS: WebRTC and Gateway response timings use the actual data route');
