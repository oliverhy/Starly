const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const source = fs.readFileSync(path.resolve(__dirname, '../main/ets/service/LiveTextReducer.ets'), 'utf8');
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.CommonJS } }).outputText;
const mod = { exports: {} };
const context = { exports: mod.exports, module: mod, Map, Number, String, Array };
vm.createContext(context);
vm.runInContext(js, context);
const reducer = process.env.STARLY_TEST_NATIVE === '1' ?
  new (require('./native-host.cjs')(context).load('NativeLiveTextReducer').NativeLiveTextReducer)() :
  new mod.exports.LiveTextReducer();
const base = '测试🙂'.repeat(100);
function detail(message) { return { id: 'thread', updateMode: 'delta', messages: [message] }; }
assert(reducer.apply(detail({ id: 'item', role: 'assistant', text: base })));
const next = { id: 'item', role: 'assistant', text: '', textAppend: '后续',
  textBaseLength: base.length, textBaseTail: Array.from(base).slice(-24).join('') };
assert(reducer.apply(detail(next)));
assert.equal(next.text, base + '后续');
const bad = { id: 'item', role: 'assistant', text: '', textAppend: '重复',
  textBaseLength: base.length, textBaseTail: 'bad' };
assert.equal(reducer.apply(detail(bad)), false, 'a gap or bad base must request resynchronization');
assert.equal(reducer.apply(detail(next)), false, 'a stale patch cannot apply after reset');
assert(reducer.apply(detail({ id: 'item', role: 'assistant', text: 'replacement' })));
reducer.clear();
assert.equal(reducer.apply(detail(next)), false, 'a new watch cannot reuse an older baseline');
const seed = () => reducer.apply(detail({id:'item',role:'assistant',text:base}));
const patch = {...next,text:''};
for (const invalid of [{textBaseTail:''},{textAppend:null},{textAppend:123},{textBaseLength:String(base.length)},
  {text:'both body and append'},{id:''},{role:'user'}]) {
  seed();
  assert.equal(reducer.apply(detail({...patch,...invalid})),false,JSON.stringify(invalid));
  assert.equal(reducer.apply(detail({...patch})),false,'bad patch invalidates the old baseline');
}
seed();
assert(reducer.apply({id:'thread',updateMode:'latest',messages:[{id:'other',role:'assistant',text:'new'}]}));
assert.equal(reducer.apply(detail({...patch})),false,'omitted rows cannot lend text to later deltas');
const corrected = '更正' + base.slice(2);
const anchored = {...patch,textBaseRenderKey:'prior',renderKey:'next'};
assert(reducer.apply(detail({id:'item',role:'assistant',text:corrected,renderKey:'corrected'})));
assert.equal(reducer.apply(detail({...anchored})),false,'same length and tail cannot join a corrected prefix');
seed();
assert.equal(reducer.apply(detail({...anchored})),false,'missing required base key');
assert(reducer.apply(detail({id:'item',role:'assistant',text:base,renderKey:'prior'})));
assert(reducer.apply(detail(anchored)));
const after = {...patch,textBaseLength:anchored.text.length,textBaseTail:anchored.text.slice(-12),
  textBaseRenderKey:'next',renderKey:'third',textAppend:'结尾'};
assert(reducer.apply(detail(after)));
assert.equal(after.text,base+'后续结尾');
const frame = (message, sequence) => ({ ...detail(message), contentSequence: sequence });
const batch = [frame({...bad}, 10),frame({...anchored,text:''}, 12),frame({...after,text:''}, 18)];
const untouched = JSON.stringify(batch);
assert(reducer.apply(detail({id:'item',role:'assistant',text:base,renderKey:'prior'})));
assert(!reducer.validateReplay([...batch,frame({...bad},20)],10));
assert(reducer.validateReplay(batch,10),'skip overlap and join dependent patches against a temporary baseline');
assert.equal(JSON.stringify(batch),untouched,'validation must not materialize partial wire data');
assert(reducer.apply(batch[1]) && reducer.apply(batch[2]),'validation must not change live baselines');
assert.equal(batch[2].messages[0].text,base+'后续结尾');
assert(!reducer.validateReplay([{contentSequence:25,messages:{}}],18));
console.log('PASS: streamed text patches, UTF-16, stale bases, gaps and reset');
