const assert = require('assert/strict');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/ImageChunkService.ets'), 'utf8');
const output = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.CommonJS } }).outputText;
const mod = { exports: {} };
const decodedSizes = [];
const context = { exports: mod.exports, module: mod, Uint8Array, Math,
  require(name) {
    if (name === '@kit.CryptoArchitectureKit') return { cryptoFramework: { createMd() {
      const hash = crypto.createHash('sha256');
      return { async update(value) { hash.update(value.data); }, async digest() { return { data: hash.digest() }; } };
    } } };
    if (name === '@kit.ArkTS') return { util: { Base64Helper: class {
      decodeSync(value) {
        const bytes = Buffer.from(value, 'base64');
        decodedSizes.push(bytes.length);
        return new Uint8Array(bytes);
      }
    } } };
    throw Error(name);
  } };
vm.createContext(context);
vm.runInContext(output, context);

(async () => {
  const raw = crypto.randomBytes(600000);
  const encoded = raw.toString('base64');
  const service = new mod.exports.ImageChunkService();
  const chunks = await service.prepare(`data:image/png;base64,${encoded}`, 'image/png');
  assert.equal(chunks.size, raw.length);
  assert.equal(chunks.digest, crypto.createHash('sha256').update(raw).digest('hex'));
  assert.equal(chunks.encoded, encoded);
  assert.equal(chunks.count, Math.ceil(encoded.length / (256 * 1024)));
  assert.equal(decodedSizes.length, chunks.count);
  assert.ok(Math.max(...decodedSizes) <= 192 * 1024);
  for (const n of [1, 2, 196607, 196608, 196609, 196610, 6 * 1024 * 1024]) {
    decodedSizes.length = 0;
    const body = Buffer.alloc(n, 171);
    const prepared = await service.prepare('data:image/png;base64,' + body.toString('base64'), 'image/png');
    assert.equal(prepared.size, n);
    assert.equal(prepared.digest, crypto.createHash('sha256').update(body).digest('hex'));
    assert.equal(decodedSizes.length, prepared.count);
    assert.ok(Math.max(...decodedSizes) <= 192 * 1024);
  }
  decodedSizes.length = 0;
  await assert.rejects(service.prepare('data:image/png;base64,' + encoded, 'image/png',
    () => decodedSizes.length === 0), /中断/);
  assert.deepEqual(decodedSizes, [192 * 1024], 'cancel must stop further decoding');
  await assert.rejects(service.prepare('data:image/png;base64,' + 'A'.repeat(262143) + '=YQ==',
    'image/png'), /编码/);
  await assert.rejects(service.prepare(`data:image/jpeg;base64,${encoded}`, 'image/png'), /格式/);
  await assert.rejects(service.prepare('data:image/png;base64,??', 'image/png'), /编码/);
  console.log('PASS: upload image chunks, MIME, bounds and SHA-256');
})().catch(error => { console.error(error); process.exitCode = 1; });
