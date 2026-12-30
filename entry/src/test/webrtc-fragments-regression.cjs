const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/WebRtcFragments.ets'), 'utf8');
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.CommonJS } }).outputText;
const util = { Base64Helper: class { decodeSync(text) { return new Uint8Array(Buffer.from(text, 'base64')); } },
  TextDecoder: { create() { return { decodeToString: bytes => new TextDecoder('utf-8', { fatal: true }).decode(bytes) }; } } };
const mod = { exports: {} };
const context = { exports: mod.exports, module: mod, Uint8Array, Map, Number, Date, Math,
  require(name) { if (name === '@kit.ArkTS') return { util }; throw new Error(name); } };
vm.createContext(context);
vm.runInContext(js, context);
const Fragments = mod.exports.WebRtcFragments;
const sourceText = JSON.stringify({ type: 'codex_thread', text: '鸿蒙😀'.repeat(10000) });
const raw = Buffer.from(sourceText, 'utf8');
const count = Math.ceil(raw.length / 8192);
function frame(index, overrides = {}) {
  return { type: 'rtc_fragment', sessionId: 'a'.repeat(32), transferId: 'b'.repeat(32),
    index, count, size: raw.length, data: raw.subarray(index * 8192, (index + 1) * 8192).toString('base64'),
    ...overrides };
}
const assembler = new Fragments();
assembler.reset('a'.repeat(32));
for (let i = 0; i < count - 1; i++) assert.equal(assembler.accept(frame(i)), null);
assert.equal(assembler.accept(frame(count - 1)), sourceText);
assert.throws(() => assembler.accept(frame(1)), /缺失/);
assert.throws(() => assembler.accept(frame(0, { sessionId: 'c'.repeat(32) })), /无效/);
assert.throws(() => assembler.accept(frame(0, { data: 'YQ==' })), /长度/);
assembler.accept(frame(0));
assert.throws(() => assembler.accept(frame(0)), /顺序/);
assembler.reset();
assert.throws(() => assembler.accept(frame(0)), /无效/);
console.log('PASS: WebRTC fragments, Unicode, session isolation, order and size bounds');
