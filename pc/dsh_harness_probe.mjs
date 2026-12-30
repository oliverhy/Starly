// Standalone experiment for dsh Web 0.2.2-rc.5. Not imported by Starly Bridge.
// No persisted DSH credential, Codex process, or production pairing/config access.
import { execFile } from 'node:child_process';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { setTimeout as delay } from 'node:timers/promises';
import { promisify } from 'node:util';

const [, , manifestPath, hdc] = process.argv;
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
if (manifest.name !== '@deepseek-ai/dsh' || manifest.version !== '0.2.2-rc.5') {
  throw new Error('This probe is pinned to @deepseek-ai/dsh 0.2.2-rc.5');
}
const WebSocket = createRequire(manifestPath)('ws');
const exec = promisify(execFile);
const origin = 'http://127.0.0.1:3080';
const target = process.argv[4]?.trim();
if (!target || target.startsWith('-')) throw new Error('Specify the HDC target after the manifest and hdc paths.');
const operatorKey = randomBytes(18).toString('hex');
const deviceKey = randomBytes(18).toString('hex');
const requestId = randomUUID();
const tag = randomBytes(5).toString('hex').toUpperCase();
const marker = `STARLY_DSH_TEST_${tag}`;
const expected = `STARLY_DSH_OK_${tag}`;
const testText = `${marker}：这是连通性测试。不要调用工具、读取文件或执行任何操作。只回复 ${expected}`;
const log = (event, extra = {}) => console.log(JSON.stringify({ event, ...extra }));
const hash = (text) => createHash('sha256').update(text).digest('hex');
const problem = (code) => Object.assign(new Error(code), { code });
const safeCode = (error) => typeof error?.code === 'string' && /^[\w/:-]{1,80}$/.test(error.code)
  ? error.code : 'probe-error';
const ops = ['/select', '/authorize', '/stop'];

let socket, cookie, selected, streamId, devicePort, localPort, mapping;
let done = false, connecting = false, following = false, authorized = false;
let baseline, readProof, fail, submitted = false, received = false, sendRPCs = 0, desktopUserCount = 0;
let markerEvents = 0, matchedReply = false, matchedTurn, deviceFrames = 0, sentState = '';
let sessions = new Map(), frames = [], delivered = new Map(), completed = new Map();
const uniquePromptSeqs = new Set();

function json(res, status, value) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
  res.end(JSON.stringify(value));
}

async function body(req) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > 4096) throw problem('input-too-large');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

async function rpc(method, args) {
  const rpcId = randomUUID();
  const r = await fetch(`${origin}/api/${method}`, {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(15_000),
    headers: { cookie, 'content-type': 'application/json' },
    body: JSON.stringify({ type: 'client-request', rpcId, method, payload: { args } }),
  });
  if (!r.ok) throw problem(`dsh-http-${r.status}`);
  const reply = await r.json();
  if (reply.type !== 'server-response' || reply.rpcId !== rpcId) throw problem('dsh-rpc-mismatch');
  if (reply.result?.ok !== true) throw problem(safeCode(reply.result?.error));
  return reply.result.value;
}

async function authorize(input) {
  if (connecting || authorized || selected) throw problem('already-authorized');
  connecting = true;
  try {
    const launch = new URL(input.trim().replace(/^dsh web:\s*/i, ''));
    const token = launch.searchParams.get('token');
    if (!['127.0.0.1', 'localhost'].includes(launch.hostname) || launch.port !== '3080' ||
        launch.protocol !== 'http:' || !/^[A-Za-z0-9_-]{18,256}$/.test(token ?? '')) {
      throw problem('expected-local-dsh-launch-link');
    }
    const url = new URL('/connect', origin);
    url.searchParams.set('token', token);
    url.searchParams.set('interactions', 'none');
    const exchange = await fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(6000) });
    if (exchange.status !== 302) throw problem(`dsh-auth-${exchange.status}`);
    const location = new URL(exchange.headers.get('location') ?? '', `${origin}/`);
    cookie = exchange.headers.getSetCookie()[0]?.split(';', 1)[0];
    await exchange.body?.cancel();
    if (!cookie || location.origin !== origin || location.pathname !== '/api/remote.mux') {
      throw problem('dsh-invalid-connect-response');
    }
    location.protocol = 'ws:';
    socket = new WebSocket(location.href, { headers: { Cookie: cookie }, handshakeTimeout: 6000,
      followRedirects: false, maxPayload: 16 * 1024 * 1024 });
    await new Promise((resolve, reject) => {
      socket.once('open', resolve);
      socket.once('error', () => reject(problem('dsh-socket-unavailable')));
      socket.once('close', () => reject(problem('dsh-socket-closed')));
    });
    socket.on('error', () => { fail = 'dsh-socket-error'; });
    socket.on('close', () => { cookie = undefined; authorized = false; if (!done) fail = 'dsh-socket-closed'; });
    socket.on('message', onWire);
    const list = await rpc('session/list', { _request: {} });
    if (!Array.isArray(list?.items)) throw problem('dsh-list-schema');
    sessions = new Map(list.items.filter(row => row.origin !== 'subagent' && typeof row.sessionId === 'string')
      .slice(0, 100).map(row => [row.sessionId, row]));
    authorized = true;
    fail = undefined;
    log('dsh-authorized', { existingSessions: sessions.size });
  } catch (e) {
    socket?.terminate();
    cookie = undefined;
    throw e;
  } finally { connecting = false; }
}

function label(row) {
  const title = row.projections?.values?.title;
  return String(typeof title === 'string' ? title : title?.title ?? row.title ?? row.sessionId).slice(0, 140);
}

function select(id) {
  if (!authorized || selected || !sessions.has(id) || socket?.readyState !== WebSocket.OPEN) {
    throw problem('select-one-existing-session');
  }
  selected = id;
  streamId = randomUUID();
  socket.send(JSON.stringify({ type: 'open', streamId, endpoint: 'session/follow', payload: { args: {
    request: { address: { kind: 'session', sessionId: id }, maxMessages: 5, assistantStream: true },
  } } }));
  void witness();
}

function onWire(bytes) {
  let msg;
  try { msg = JSON.parse(bytes.toString()); } catch { fail = 'bad-dsh-frame'; return; }
  if (msg.streamId !== streamId || !selected) return;
  if (msg.type !== 'item') { if (!done) fail = safeCode(msg.error ?? problem('follow-ended')); return; }
  const value = msg.value;
  if (value?.type === 'snapshot') {
    baseline = value.cursor;
    following = true;
    log('read-only-snapshot', { cursor: baseline, records: value.records?.length ?? 0 });
    return;
  }
  if (!following) return;
  if (value?.type === 'assistant-stream') {
    const f = value.frame;
    if (f.type === 'chunk' && f.chunk?.type === 'text-delta' && typeof f.chunk.text === 'string' && f.chunk.text && frames.length < 3500) {
      const text = f.chunk.text.slice(0, 4096);
      frames.push({ n: frames.length + 1, attempt: f.attemptId, index: f.index, text, hash: hash(text) });
    } else if (f.type === 'end' && f.outcome?.kind === 'committed' && f.outcome.eventType === 'assistant/message') {
      completed.set(f.attemptId, Date.now());
      const observations = [...delivered.values()].filter(e => e.attempt === f.attemptId);
      const distinct = new Set(observations.map(e => e.index)).size;
      if (!readProof && !submitted && distinct >= 2) {
        readProof = { deltasBeforeCommit: distinct, leadMs: Date.now() - observations[0].at };
        log('device-passive-stream-pass', readProof);
      }
    }
  } else if (value?.type === 'event') {
    const e = value.event;
    if (e?.seq <= baseline) return;
    if (!submitted && e.type === 'user/message') desktopUserCount++;
    if (submitted && e.type === 'user/message' && JSON.stringify(e.data).includes(marker) && !uniquePromptSeqs.has(e.seq)) {
      uniquePromptSeqs.add(e.seq);
      markerEvents++;
      matchedTurn = e.data?.turn;
      log('dsh-authoritative-user-message', { count: markerEvents, seq: e.seq });
    }
    if (submitted && markerEvents && e.type === 'assistant/message' &&
        (matchedTurn == null || matchedTurn === e.data?.turn) && JSON.stringify(e.data?.message).includes(expected)) {
      matchedReply = true;
      log('dsh-authoritative-test-reply', { seq: e.seq });
    }
  }
}

const deviceBase = () => `http://127.0.0.1:${devicePort}/${deviceKey}`;
const hdcRun = (...args) => exec(hdc, ['-t', target, ...args], { timeout: 12_000, windowsHide: true });

async function onDevice(path, post = false) {
  const args = ['shell', 'wget', '-O', '-'];
  if (post) args.push('--post-data=starly-one-shot');
  const response = await hdcRun(...args, deviceBase() + path);
  const line = response.stdout.split(/\r?\n/).map(s => s.trim()).find(s => s.startsWith('{') && s.endsWith('}'));
  if (!line) throw problem('device-probe-response-missing');
  return JSON.parse(line);
}

async function witness() {
  let after = 0;
  try {
    while (!done && !fail) {
      const packet = await onDevice(`/read/${after}`);
      if (!Array.isArray(packet.frames)) throw problem('device-probe-invalid-response');
      const at = Date.now();
      for (const entry of packet.frames) {
        if (entry.n !== after + 1 || typeof entry.text !== 'string' || hash(entry.text) !== entry.hash) {
          throw problem('device-delta-gap-or-mismatch');
        }
        after = entry.n;
        deviceFrames++;
        if (!completed.has(entry.attempt)) delivered.set(entry.n, { attempt: entry.attempt, index: entry.index, at });
      }
      if (readProof && !submitted) {
        const live = await rpc('session/state', { request: { sessionId: selected } });
        if (live?.active === true && live.running === false && live.queue?.length === 0 && live.pendingInput?.length === 0) {
          const receipt = await onDevice('/send', true);
          received = receipt.accepted === true;
          log('device-send-receipt', { accepted: received, sendRPCs });
        }
      }
      if (received && matchedReply) {
        await delay(500);
        // Read the *same* canonical session journal again, not the test client's echo.
        const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId: selected }, maxMessages: 8 } });
        const users = page?.records?.filter(r => r.event?.type === 'user/message' && JSON.stringify(r.event.data).includes(marker));
        if (!Array.isArray(users) || users.length !== 1 || markerEvents !== 1 || sendRPCs !== 1) throw problem('verify-exactly-once-not-proven');
        sentState = 'verified';
        log('live-pass', { sameSession: true, userMessages: users.length, sendRPCs,
          deviceFrames, ...readProof, marker, expected });
        return;
      }
    }
  } catch (e) { if (!done) { fail = safeCode(e); log('probe-stopped', { reason: fail }); } }
}

const deviceServer = createServer(async (req, res) => {
  const root = `/${deviceKey}`;
  // The HarmonyOS diagnostic wget sends a loopback Host without the port.
  if (!['127.0.0.1', `127.0.0.1:${devicePort}`].includes(req.headers.host) || !req.url?.startsWith(root + '/')) return json(res, 404, {});
  const path = req.url.slice(root.length);
  try {
    const match = /^\/read\/(\d{1,5})$/.exec(path);
    if (req.method === 'GET' && match) {
      const after = Number(match[1]);
      for (let i = 0; i < 14 && after >= frames.length && !done; i++) await delay(100);
      return json(res, 200, { frames: frames.slice(after, after + 48) });
    }
    if (req.method === 'POST' && path === '/send' && following && readProof && !submitted && !fail &&
        authorized && await body(req) === 'starly-one-shot' && !submitted) {
      submitted = true; // Consumed before any await that can issue a write. Never retry.
      sentState = 'checking-idle';
      const state = await rpc('session/state', { request: { sessionId: selected } });
      if (state?.active !== true || state.running !== false || state.queue?.length !== 0 || state.pendingInput?.length !== 0) {
        throw problem('session-not-idle-no-write');
      }
      sentState = 'submitting';
      sendRPCs++;
      const receipt = await rpc('session/prompt', { request: { requestId, sessionId: selected, mode: 'queue',
        content: [{ type: 'text', text: testText }] } });
      if (receipt?.accepted !== true) throw problem('no-confirmed-dsh-receipt');
      sentState = 'accepted';
      return json(res, 200, { accepted: true });
    }
    return json(res, 409, { error: 'read-only-or-already-consumed' });
  } catch (e) {
    fail = safeCode(e);
    return json(res, 409, { error: fail, accepted: false });
  }
});

function status() {
  return { authorized, following, selected: Boolean(selected), frames: deviceFrames, readProof, sentState,
    markerEvents, matchedReply, fail, desktopUserCount,
    sessions: selected ? [] : [...sessions.values()].map(row => ({ id: row.sessionId, title: label(row), running: row.running })) };
}

function panel() {
  const nonce = randomBytes(12).toString('base64');
  return { nonce, html: `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1">
<title>Starly · DeepSeek 会话测试</title><style nonce="${nonce}">body{font:16px system-ui;max-width:680px;margin:50px auto;padding:20px;color:#253253}input,select,button{font:inherit;padding:10px;margin:8px 0;max-width:100%}input[type=password]{width:92%}pre{background:#f2f4fa;padding:14px;white-space:pre-wrap}</style>
<h1>DeepSeek 会话测试</h1><p>仅本机。不会保存 Harness 启动链接、读取模型密钥或改动 Starly 的正式连接。</p>
<div id=login><label for=link>粘贴当前 dsh web 启动终端里「dsh web:」后面的完整链接：</label><br>
<input type=password autocomplete=off id=link><br><button id=auth>授权独立测试</button></div>
<div id=choose hidden><label for=choices>请选择一个已有、专门用于测试的会话。不要选正在跑正式工作的会话。</label><br>
<select id=choices></select><br><button id=listen disabled>订阅此测试会话</button></div>
<p id=tip hidden>看到「只读订阅已就绪」后，请在 Harness 网页的同一会话发一句：不调用工具，请用纯文本写一段约 400 字的四季短文。这用于观察实时输出。通过后，.70 会自动回发一条固定的无操作标记，仅一次。</p>
<pre id=state aria-live=polite>正在等待本机授权</pre><button id=stop>结束实验</button>
<script nonce="${nonce}">
const el=id=>document.getElementById(id), base=location.pathname;
async function post(path,data){const r=await fetch(base+path,{method:'POST',headers:{'Content-Type':'text/plain'},body:data}); const j=await r.json();if(!r.ok)throw Error(j.error);return j;}
el('auth').onclick=async()=>{const s=el('link').value;el('link').value='';el('auth').disabled=true;try{await post('/authorize',s);await refresh()}catch(e){el('state').textContent=e.message;el('auth').disabled=false}};
el('listen').onclick=async()=>{if(!el('choices').value)return;try{await post('/select',el('choices').value);await refresh()}catch(e){el('state').textContent=e.message}};
el('stop').onclick=async()=>{await post('/stop','');el('state').textContent='已请求结束实验。'};
async function refresh(){const r=await fetch(base+'/state',{cache:'no-store'});const s=await r.json();el('login').hidden=s.authorized||s.selected;el('choose').hidden=!s.authorized||s.selected;el('tip').hidden=!s.following||!!s.readProof;
if(!el('choices').options.length){for(const x of s.sessions){const o=document.createElement('option');o.value=x.id;o.textContent=x.title+(x.running?'（执行中）':'');el('choices').append(o)}el('listen').disabled=!el('choices').options.length}
el('state').textContent=s.fail?'实验停止：'+s.fail:s.sentState==='verified'?'同一会话：收到 1 条测试消息，已回复。':s.following?'只读订阅已就绪 · .70 已接收 '+s.frames+' 个正文片段'+(s.readProof?' · 流式同步已验证':''):s.authorized?'已授权，请选测试会话。':'等待本机授权。';}
setInterval(()=>refresh().catch(()=>{}),700);
</script>` };
}

const local = createServer(async (req, res) => {
  const root = `/${operatorKey}`;
  if (req.headers.host !== `127.0.0.1:${localPort}` || !req.url?.startsWith(root)) return json(res, 404, {});
  const path = req.url.slice(root.length);
  try {
    if (req.method === 'GET' && path === '') {
      const { nonce, html } = panel();
      res.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store',
        'referrer-policy': 'no-referrer', 'content-security-policy': `default-src 'none'; script-src 'nonce-${nonce}'; style-src 'nonce-${nonce}'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'` });
      return res.end(html);
    }
    if (req.method === 'GET' && path === '/state') return json(res, 200, status());
    if (req.method !== 'POST' || !ops.includes(path) || req.headers.origin !== `http://127.0.0.1:${localPort}`) return json(res, 404, {});
    if (path === '/authorize') await authorize(await body(req));
    if (path === '/select') select((await body(req)).trim());
    if (path === '/stop') setTimeout(() => void stop('operator'), 50);
    return json(res, 200, { ok: true });
  } catch (e) { return json(res, 409, { error: safeCode(e) }); }
});

const listenLoopback = (server) => new Promise((resolve, reject) => {
  server.once('error', reject);
  server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});

async function stop(reason) {
  if (done) return;
  done = true;
  socket?.terminate(); cookie = undefined; frames = [];
  local.closeAllConnections(); deviceServer.closeAllConnections();
  local.close(); deviceServer.close();
  if (mapping) {
    try {
      const r = await hdcRun('fport', 'rm', mapping, mapping);
      log('reverse-removed', { devicePort, removed: !/\[Fail\]|error/i.test(r.stdout) });
    } catch { log('reverse-removal-needs-check', { devicePort }); }
  }
  log('stop', { reason, sentState, sendRPCs, markerEvents });
  process.exit(reason === 'startup-error' ? 1 : 0);
}

process.on('SIGINT', () => void stop('interrupt'));
process.on('SIGTERM', () => void stop('terminate'));
setTimeout(() => void stop('expired'), 15 * 60_000).unref();

try {
  const { stdout: identity } = await hdcRun('shell', 'param get const.product.model');
  const { stdout: type } = await hdcRun('shell', 'param get const.product.devicetype');
  if (identity.trim() !== 'HAD-W32' || type.trim() !== '2in1') throw problem('wrong-target-device');
  devicePort = await listenLoopback(deviceServer);
  const port = `tcp:${devicePort}`;
  const before = await hdcRun('fport', 'ls');
  const hasMapping = (output) => output.split(/\r?\n/).some(line => line.split(/\s+/).filter(part => part === port).length === 2);
  if (hasMapping(before.stdout)) throw problem('reverse-port-already-in-use');
  const result = await hdcRun('rport', port, port);
  if (!/\[Fail\]/i.test(result.stdout)) mapping = port;
  const after = await hdcRun('fport', 'ls');
  if (!hasMapping(after.stdout)) throw problem('reverse-mapping-not-confirmed');
  const diag = await onDevice('/read/0');
  if (!Array.isArray(diag.frames)) throw problem('device-loopback-not-verified');
  localPort = await listenLoopback(local);
  log('ready', { target, model: identity.trim(), devicePort, operatorUrl: `http://127.0.0.1:${localPort}/${operatorKey}` });
} catch (e) { log('startup-error', { reason: safeCode(e) }); await stop('startup-error'); }
