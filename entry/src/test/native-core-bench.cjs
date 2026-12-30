// Windows host comparison, including the actual Rust/Node-API crossing.
// Not an ArkVM, UI, radio, battery or on-device benchmark.
'use strict';
const vm = require('node:vm');
const assert = require('node:assert/strict');
require('../../../lab/mobile-rust/baseline.cjs').prepare();
const fixtures = require('../../../lab/mobile-rust/fixtures.cjs')().tests;
const {Driver} = require('../../../lab/mobile-rust/target/ark/Driver');
const {load} = require('./native-host.cjs')(vm.createContext({
  Math, JSON, Map, Set, String, Array, Number, Object, RegExp
}));
const {NativeHistory} = load('NativeHistory');
const driver = new Driver();

function compare(name, reference, native) {
  const times = [[],[]];
  const funcs = [reference,native];
  for (let i=0; i<11; ++i) {
    for (const j of (i%2 ? [1,0] : [0,1])) {
      const start = performance.now();
      funcs[j]();
      if (i>=2) times[j].push(performance.now()-start);
    }
  }
  console.log(name, ...times.map(sample=>sample.sort((a,b)=>a-b)[4].toFixed(3)));
}
console.log('Host median ms (9 runs): case / transpiled ArkTS / ArkTS + Rust via Node-API');
for (const name of ['merge-page','merge-long']) {
  const {prior,page} = fixtures[name];
  const rows = prior.concat(page);
  const kernel = new NativeHistory(()=>[]);
  const baseline = () => driver.deduplicateCodexMessages(rows);
  const warm = () => kernel.dedup(rows);
  assert.deepEqual(JSON.parse(JSON.stringify(warm())),JSON.parse(JSON.stringify(baseline())));
  compare(name+' fresh',baseline,()=>new NativeHistory(()=>[]).dedup(rows));
  compare(name+' repeated',baseline,warm);
}
for (const name of ['md-mixed','md-code']) {
  const {texts} = fixtures[name];
  const render = C => () => {
    const renderer = new C();
    for (const text of texts) renderer.render(text);
  };
  compare(name,render(load('CodexMarkdown').CodexMarkdownStream),
    render(load('NativeMarkdownStream').NativeMarkdownStream));
}
const {frames} = fixtures['stream-clean'];
const replay = C => () => {
  const reducer = new C();
  for (const frame of frames) {
    if (!reducer.apply(frame)) throw new Error('unexpected recovery');
    if (frame.messages[0].textAppend) frame.messages[0].text = '';
  }
};
compare('stream-clean '+frames.length+' frames',replay(load('LiveTextReducer').LiveTextReducer),
  replay(load('NativeLiveTextReducer').NativeLiveTextReducer));
