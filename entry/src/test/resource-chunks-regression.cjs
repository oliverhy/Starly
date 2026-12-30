const assert = require('assert/strict');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/ResourceChunkAssembler.ets'), 'utf8');
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.CommonJS } }).outputText;
let holdDigest = null;
const framework = { createMd() {
  const hash = crypto.createHash('sha256');
  return { async update(value) { hash.update(value.data); if (holdDigest) await holdDigest; },
    async digest() { return { data: hash.digest() }; } };
} };
const decodedSizes = [];
const util = { Base64Helper: class { decodeSync(text) {
  const bytes = Buffer.from(text, 'base64');
  decodedSizes.push(bytes.length);
  return new Uint8Array(bytes);
} } };
class CodexResourcePayload {}
const mod = { exports: {} };
const context = { exports: mod.exports, module: mod, Uint8Array, Map, Number, Date, Math,
  require(name) {
    if (name === '@kit.CryptoArchitectureKit') return { cryptoFramework: framework };
    if (name === '@kit.ArkTS') return { util };
    if (name === '../model/CodexModels') return { CodexResourcePayload };
    throw new Error(name);
  }
};
vm.createContext(context);
vm.runInContext(js, context);
const Assembler = mod.exports.ResourceChunkAssembler;
const raw = crypto.randomBytes(600000);
const data = raw.toString('base64');
const size = 256 * 1024;
const count = Math.ceil(data.length / size);
const sha256 = crypto.createHash('sha256').update(raw).digest('hex');
function frame(index, overrides = {}) {
  return { id: 'request', resourceId: 'resource', name: 'image.png', mimeType: 'image/png',
    size: raw.length, count, sha256, index, data: data.slice(index * size, (index + 1) * size), ...overrides };
}

(async () => {
  const a = new Assembler();
  assert.equal(await a.accept(frame(0)), null);
  assert.equal(await a.accept(frame(0)), null, 'same chunk can be retried idempotently');
  for (let i = 1; i < count - 1; i++) assert.equal(await a.accept(frame(i)), null);
  const result = await a.accept(frame(count - 1));
  assert.deepEqual(Buffer.from(result.data, 'base64'), raw);
  assert.equal(decodedSizes.length, count);
  assert.ok(Math.max(...decodedSizes) <= 192 * 1024);
  // All callbacks may arrive before the previous async hash operation settles.
  // A duplicate final frame while verifying must not complete the request twice.
  for (const n of [196609, 196610, 6 * 1024 * 1024]) {
    decodedSizes.length = 0;
    const body = Buffer.alloc(n, 219);
    const encoded = body.toString('base64');
    const total = Math.ceil(encoded.length / size);
    const digest = crypto.createHash('sha256').update(body).digest('hex');
    const packets = Array.from({ length: total }, (_, index) => frame(index, {
      size: n, count: total, sha256: digest, data: encoded.slice(index * size, (index + 1) * size)
    }));
    const results = await Promise.all([...packets, packets.at(-1)].map(p => a.accept(p)));
    assert.equal(results.filter(Boolean).length, 1);
    assert.equal(results[total - 1].data, encoded);
    assert.equal(decodedSizes.length, total);
    assert.ok(Math.max(...decodedSizes) <= 192 * 1024);
  }
  await assert.rejects(a.accept(frame(1)), /缺失/);
  await a.accept(frame(0));
  await assert.rejects(a.accept(frame(1, { sha256: '0'.repeat(64) })), /不一致/);
  await a.accept(frame(0));
  await assert.rejects(a.accept(frame(0, { data: 'A'.repeat(size) })), /重复/);
  await assert.rejects(a.accept(frame(0, { size: 7 * 1024 * 1024 })), /无效/);
  const changed = new Assembler();
  for (let i = 0; i < count - 1; i++) await changed.accept(frame(i, { sha256: '0'.repeat(64) }));
  await assert.rejects(changed.accept(frame(count - 1, { sha256: '0'.repeat(64) })), /完整性/);
  const stale = new Assembler();
  for (let i = 0; i < count - 1; i++) await stale.accept(frame(i));
  let release;
  holdDigest = new Promise(resolve => { release = resolve; });
  const pending = stale.accept(frame(count - 1));
  await Promise.resolve();
  stale.clear();
  release();
  await assert.rejects(pending, /取消/);
  holdDigest = new Promise(resolve => { release = resolve; });
  const old = Array.from({ length: count }, (_, i) => stale.accept(frame(i)));
  await Promise.resolve();
  stale.cancel('request');
  holdDigest = null;
  const retry = Array.from({ length: count }, (_, i) => stale.accept(frame(i)));
  release();
  assert.ok((await Promise.all(old)).every(x => x === null));
  assert.equal((await Promise.all(retry)).at(-1).data, data);
  for (let i = 0; i < count - 1; i++) await stale.accept(frame(i, {size: raw.length - 1}));
  await assert.rejects(stale.accept(frame(count - 1, {size: raw.length - 1})), /大小/);
  console.log('PASS: resource chunks, size, digest, duplicate, order, and session cancellation');
})().catch(error => { console.error(error); process.exitCode = 1; });
