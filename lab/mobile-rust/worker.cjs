'use strict';
const fs = require('node:fs');
const {parseCodexThread} = require('./target/ark/CodexModels');
const {reconcileCodexSnapshotOrder} = require('./target/ark/CodexTimeline');
const {CodexMarkdownStream} = require('./target/ark/CodexMarkdown');
const {LiveTextReducer} = require('./target/ark/LiveTextReducer');
const {Driver} = require('./target/ark/Driver');
const c = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const driver = new Driver();
const reset = new Map();
for (const f of c.frames || []) {
  const edits = (f.messages || []).filter(m => m.textAppend !== undefined);
  if (edits.length) reset.set(f, edits);
}
let sink;
function run(verify) {
  switch (c.kind) {
    case 'parse': return parseCodexThread(JSON.parse(c.wire));
    case 'merge': return reconcileCodexSnapshotOrder(
      driver.deduplicateCodexMessages([...c.prior, ...c.page]), c.page);
    case 'markdown': {
      const md = new CodexMarkdownStream();
      const output = verify ? [] : null;
      for (const s of c.texts) {
        sink = md.render(s);
        if (verify) output.push(sink);
      }
      return output || sink;
    }
    case 'stream': {
      const receiver = new Driver();
      const cache = new LiveTextReducer();
      const output = verify ? [] : null;
      for (const f of c.frames) {
        const accepted = receiver.acceptSyncStream(f);
        const valid = accepted ? cache.apply(f) : null;
        sink = {accepted, valid, recoveries: receiver.recoveries, retry: receiver.watchNeedsRetry,
          texts: valid ? (f.messages || []).map(m => m.text || '') : []};
        if (verify) output.push(sink);
        // Release each intermediate text immediately, like the live consumer.
        const changed = reset.get(f);
        if (changed) for (const m of changed) m.text = '';
      }
      return output || sink;
    }
    default: throw Error(c.kind);
  }
}
function measure() {
  let n = 0;
  const t0 = performance.now();
  while (performance.now() - t0 < 90 || n < 4) { sink = run(false); n++; }
  const batch = Math.max(1, Math.min(4096, Math.round(3 * n / (performance.now() - t0))));
  const samples = [];
  const warmRss = process.memoryUsage.rss();
  const cpu = process.cpuUsage();
  const start = performance.now();
  while ((performance.now() - start < 230 || samples.length < 25) && samples.length < 400) {
    const t = performance.now();
    for (let i = 0; i < batch; i++) sink = run(false);
    samples.push((performance.now() - t) / batch);
  }
  const end = process.cpuUsage(cpu);
  if (!sink) throw Error('Empty benchmark');
  return {samples, batch, cpuMs: (end.user + end.system) / 1000,
    warmRss, peakRss: process.resourceUsage().maxRSS * 1024};
}
process.stdout.write(JSON.stringify(process.argv[2] === 'verify' ? run(true) : measure()));
