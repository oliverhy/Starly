// Execute the actual ArkTS streaming adapter + playback state machine. The
// decoder is simulated: tests exercise byte delivery, not device codecs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = name => fs.readFileSync(path.join(__dirname, '../main/ets', name + '.ets'), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
const calls = [], canceled = [], failures = [];
let id = 0;
const payload = Buffer.alloc(2 * 262144 + 711);
for (let i = 0; i < payload.length; i++) payload[i] = (i * 17) % 251;
const client = {
  createRequestId() { return 'stream-' + (++id); },
  closeAttachmentReads(owner) { assert(owner); canceled.push(owner); },
  async readCodexAttachment(spec) {
    assert.equal(spec.thread, 't');
    assert.equal(spec.resource.version, 'v');
    calls.push(spec);
    if (spec.mode === 'poster') throw Error('cover unavailable');
    assert.equal(spec.mode, 'range');
    assert(spec.length > 0 && spec.length <= 262144);
    return payload.subarray(spec.offset, spec.offset + spec.length).toString('base64');
  }
};
const media = {
  LoadingRequestError: { LOADING_ERROR_SUCCESS: 0, LOADING_ERROR_NO_RESOURCE: 2 },
  createMediaSourceWithUrl(url) {
    return { url, setMediaResourceLoaderDelegate(loader) { this.loader = loader; } };
  },
  SeekMode: { SEEK_CLOSEST: 3 },
  BufferingInfoType: { BUFFERING_START: 1, BUFFERING_END: 2 }
};
const ctx = vm.createContext({
  exports: {}, require: () => ctx, default: client, remoteInputClient: client,
  media, setTimeout, clearTimeout, SliderChangeMode: { Begin: 0, Moving: 1, End: 2, Click: 3 },
  util: { Base64Helper: class { decodeSync(raw) { return Uint8Array.from(Buffer.from(raw, 'base64')); } } },
  XComponentController: class { getXComponentSurfaceId() { return 'surface'; } }
});
function compile(code) {
  const output = ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
  vm.runInContext('(function(){' + output + '\n})();', ctx);
  Object.assign(ctx, ctx.exports);
}
for (const file of ['model/CodexModels', 'model/CodexAttachmentRead', 'service/CodexMediaSource']) compile(source(file));
const component = source('component/CodexMediaPlayer');
compile('class Player {' + component.slice(component.indexOf('  @Prop'), component.indexOf('  build()'))
  .replace(/@(Prop|State) /g, '') + '} globalThis.Player = Player;');
const clip = Object.assign(new ctx.CodexResource(), { name: 'recording.mp4', resourceId: 'r', version: 'v',
  previewProtocol: 1, previewKind: 'video', size: payload.length, mimeType: 'video/mp4' });
const song = { ...clip, name: 'sample.m4a', previewKind: 'audio', mimeType: 'audio/mp4' };

function fixture(resource, accept = b => b.length) {
  const stream = new ctx.CodexMediaSource(resource, 't', err => failures.push(err));
  const { loader, url } = stream.create();
  assert.equal(loader.open({ url: 'https://untrusted.invalid/other' }), 0);
  const headers = [], chunks = [], endings = [];
  const request = {
    url,
    respondHeader(handle, h) { assert.equal(handle, key); headers.push(h); },
    respondData(handle, offset, data) {
      assert.equal(handle, key);
      assert.equal(headers.length, 1);
      const bytes = Buffer.from(data);
      const n = accept(bytes);
      if (n > 0) chunks.push({ offset, bytes: bytes.subarray(0, n) });
      return n;
    },
    finishLoading(handle, code) { assert.equal(handle, key); endings.push(code); }
  };
  const key = loader.open(request);
  assert(key > 0);
  return { stream, loader, key, headers, chunks, endings, request,
    read: (pos, length) => loader.read(key, pos, length) };
}

async function ranges() {
  assert.throws(() => fixture({ ...clip, version: '' }));
  for (const resource of [clip, song]) {
    calls.length = 0;
    const s = fixture(resource, bytes => Math.min(bytes.length, 50000));
    assert.equal(calls.length, 0);
    s.read(0, -1);
    await flush();
    assert.deepEqual(calls.map(r => r.length), [262144, 262144, 711]);
    assert.equal(s.headers[0]['Content-Length'], String(payload.length));
    assert.equal(s.headers[0]['Content-Type'], resource.mimeType);
    assert.equal(s.headers[0]['Accept-Ranges'], 'bytes');
    assert.deepEqual(Buffer.concat(s.chunks.map(p => p.bytes)), payload);
    for (const { offset, bytes } of s.chunks) assert.deepEqual(bytes, payload.subarray(offset, offset + bytes.length));
    assert.deepEqual(s.endings, [0]);
    s.stream.release();
    s.read(0, -1);
    assert.equal(s.loader.open(s.request), 0);
    assert.equal(calls.length, 3);
  }

  // Finite reads are not EOF, and large-file offsets must not wrap at 2 GB.
  const actualRead = client.readCodexAttachment;
  const total = 3 * 1024 ** 3 + 8;
  let range;
  client.readCodexAttachment = async spec => {
    range = [spec.offset, spec.length];
    return Buffer.alloc(spec.length, 1).toString('base64');
  };
  const large = fixture({ ...clip, unavailableReason: 'tooLarge', size: total });
  large.read(0, 4096);
  await flush();
  assert.deepEqual(range, [0, 4096]);
  assert.deepEqual(large.endings, []);
  large.read(total - 8, 65536);
  await flush();
  assert.deepEqual(range, [total - 8, 8]);
  assert.deepEqual(large.endings, [0]);
  large.stream.release();
  client.readCodexAttachment = actualRead;

  for (const stop of [-2, -3]) {
    calls.length = 0;
    let full = true;
    const s = fixture(song, b => full ? stop : b.length);
    s.read(0, -1);
    await flush();
    assert.equal(calls.length, 1);
    assert.deepEqual(s.endings, []);
    full = false;
    s.read(song.size - 32, -1);
    await flush();
    assert.deepEqual(s.chunks.map(p => p.offset), [song.size - 32]);
    assert.deepEqual(s.endings, [0]);
    s.stream.release();
  }

  for (const close of [true, false]) {
    let resolve, oldOwner;
    client.readCodexAttachment = spec => new Promise(done => { resolve = done; oldOwner = spec.owner; });
    const s = fixture(clip);
    s.read(0, 32);
    await flush();
    client.readCodexAttachment = actualRead;
    if (close) s.loader.close(s.key);
    else s.read(500, 40);
    assert(canceled.includes(oldOwner));
    resolve(Buffer.alloc(32).toString('base64'));
    await flush();
    assert.deepEqual(s.chunks.map(p => p.offset), close ? [] : [500]);
    s.stream.release();
  }
  assert.deepEqual(failures, []);
  client.readCodexAttachment = async () => 'YQ==';
  const bad = fixture(clip);
  bad.read(0, 8);
  await flush();
  assert.equal(bad.chunks.length, 0);
  assert.deepEqual(bad.endings, [2]);
  assert.equal(failures.length, 1);
  bad.stream.release();
  client.readCodexAttachment = actualRead;
}

async function lifecycle() {
  let fake;
  media.createAVPlayer = async () => {
    const events = {};
    fake = {
      events, duration: 60000, on(key, fn) { events[key] = fn; },
      async setMediaSource(src) { this.source = src; events.stateChange('initialized'); },
      async prepare() { events.stateChange('prepared'); },
      async play() { events.stateChange('playing'); },
      async pause() { events.stateChange('paused'); },
      seek(pos) { this.seekTo = pos; },
      async release() { this.released = true; }
    };
    return fake;
  };
  for (const resource of [clip, song]) {
    calls.length = 0;
    const p = Object.assign(new ctx.Player(), { resource, thread: 't', surfaceReady: resource === clip });
    p.aboutToAppear();
    await flush();
    assert.deepEqual(calls.map(s => s.mode), resource === clip ? ['poster'] : []);
    assert.equal(p.playing, false);
    await p.toggle();
    assert.equal(p.playing, true);
    assert.equal(fake.surfaceId, resource === clip ? 'surface' : undefined);
    await p.toggle();
    assert.equal(p.playing, false);
    p.seek(12000, ctx.SliderChangeMode.Begin);
    fake.events.timeUpdate(10);
    assert.equal(p.playhead, 12000);
    p.seek(42000, ctx.SliderChangeMode.End);
    assert.equal(fake.seekTo, 42000);
    await p.toggle();
    const old = fake;
    old.events.error();
    assert(old.released);
    assert(p.problem);
    await p.toggle();
    old.events.error();
    assert.equal(p.playing, true);
    assert.equal(p.problem, '');
    p.aboutToDisappear();
    assert(fake.released);
    assert.equal(fake.source.loader.open({url:fake.source.url}), 0);
  }
}
ranges().then(lifecycle).then(() => console.log('PASS: native AVPlayer ranges, buffering, seeking, stale reads, pause, retry and release'))
  .catch(error => { console.error(error); process.exitCode = 1; });
