// Compare the generated USB reader with the shipping reader, without touching
// the device, production project or signing configuration.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const instrument = require('./instrument.cjs');
const root = path.resolve(__dirname,'../..');
const stage = path.join(root,'pc/build-rust-usbapp-20261226/StarlyUsbLab');
const read = (f,base=root) => fs.readFileSync(path.join(base,f),'utf8').replace(/^\uFEFF/,'').replace(/\r/g,'');
const entry = 'entry/src/main/';
const index = entry+'ets/pages/Index.ets';
const build = fullList => {
  const files = new Map();
  instrument({entry,read,save:(file,body)=>files.set(file,body),fullList});
  return files;
};
const current = build(undefined), control = build(true);
const field = read(index).match(/^  private codexTimelineEdges\??:[^;]+;/m)?.[0];
const init = ' = new CodexTimelineEdges()';
assert(field && field.includes(init), 'production reader must enable the index');
assert.equal(current.size, control.size);
for (const [file,body] of current) {
  const expected = file===index ? body.replace(field,field.replace(init,'')) : body;
  assert(expected === control.get(file), 'unrelated A/B difference: '+file);
}
assert.equal(current.get(index).match(/new CodexTimelineEdges\(/g)?.length,1);
assert(!control.get(index).includes('new CodexTimelineEdges('));
const staged = process.argv.includes('--staged');
if (staged) {
  assert.equal(read('.starly-usb-only',stage),'com.yinhe.starly.usblab');
  assert.equal(JSON.parse(read('AppScope/app.json5',stage)).app.bundleName,'com.yinhe.starly.usblab');
  const selected = process.argv.includes('--full-list') ? control : current;
  for (const [file,body] of selected) assert(read(file,stage)===body,'stale USB build: '+file);
  for (const file of ['model/CodexModels','model/CodexTimeline','model/CodexTimelineEdges',
    'model/CodexTimelineDataSource','service/NativeHistory']) {
    const src=entry+'ets/'+file+'.ets';
    assert(read(src)===read(src,stage),'different reader core: '+file);
  }
}
console.log('PASS: shipping reader is the default; control only disables edge updates'+
  (staged ? '; staged test sources verified' : ''));
