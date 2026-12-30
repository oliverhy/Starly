const assert = require('assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const ets = path.join(__dirname, '../main/ets');
const model = fs.readFileSync(path.join(ets, 'model/DeepSeekModels.ets'), 'utf8');
const mod = { exports: {} };
vm.runInNewContext(ts.transpileModule(model, { compilerOptions: { target: ts.ScriptTarget.ES2020,
  module: ts.ModuleKind.CommonJS } }).outputText, { exports: mod.exports, module: mod });
const { parseDeepSeekModelSelection: parse, deepSeekModelLabel: label } = mod.exports;
const pro = { provider: 'deepseek', model: 'deepseek-v4-pro' };
const flash = { provider: 'deepseek', model: 'deepseek-v4-flash' };
const unread = '模型跟随电脑 · 未读取到模型';
assert.equal(label(parse(undefined)), unread, 'older Bridge or missing projection');
assert.equal(label(parse({ asOfSeq: '12', next: pro })), unread, 'unsequenced data is not a real model');
assert.equal(label(parse({ asOfSeq: 12, next: { provider: 'deepseek', model: 'bad\nname' } })), unread);
assert.equal(label(parse({ asOfSeq: 12, next: null, lastUsed: pro })), '上次使用 · deepseek-v4-pro');
assert.equal(label(parse({ asOfSeq: 12, next: pro, lastUsed: pro })), '当前模型 · deepseek-v4-pro');
assert.equal(label(parse({ asOfSeq: 12, next: flash })), '下次使用 · deepseek-v4-flash');
assert.equal(label(parse({ asOfSeq: 12, next: flash, lastUsed: pro })),
  '下次使用 · deepseek-v4-flash　上次使用 · deepseek-v4-pro');
assert.equal(label(parse({ asOfSeq: 12, next: { ...pro, provider: 'account' }, lastUsed: pro })),
  '下次使用 · account/deepseek-v4-pro　上次使用 · deepseek/deepseek-v4-pro');
const workspace = fs.readFileSync(path.join(ets, 'component/DeepSeekWorkspace.ets'), 'utf8');
const metadata = workspace.match(/if \(type === 'dsh_model'\) \{([^}]+)\}/);
assert(metadata && metadata[1].includes('this.selectedReady') && metadata[1].includes('selection.asOfSeq >'));
assert(metadata[1].includes('return;') && !metadata[1].includes('scrollIfFollowing'),
  'model-only update must not consume the chat revision or move scroll position');
assert(workspace.indexOf("frame['watchId'] !== this.watch") < metadata.index,
  'model update must be scoped to the active session watch');
assert(!/session[/]selectModel|dsh_select_model/.test(workspace), 'no write affecting default models');
console.log('PASS: real session model labels, safe fallbacks, and watch-scoped display without scrolling');
