// Exercise the same pure parser and document wrapper used by the app.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const main = path.resolve(__dirname, '../main');
function load(relative) {
  const context = { exports: {}, require: name => {
    assert.equal(name, './CodexModels');
    return load('model/CodexModels.ets');
  } };
  vm.createContext(context);
  const source = fs.readFileSync(path.join(main, 'ets', relative), 'utf8');
  vm.runInContext(ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
  } }).outputText, context);
  return context.exports;
}
const markdown = load('model/CodexMarkdown.ets');
const wrapper = load('model/CodexVisualization.ets');
const source = '前文 🧪 交互预览 后文 图片';
const resources = [
  { kind: 'visualization', inlineRanges: [{ start: source.indexOf('交互预览'), length: 4, kind: 'link' }] },
  { kind: 'image', inlineRanges: [{ start: source.indexOf('图片'), length: 2, kind: 'image', imageIndex: 0 }] }
];
const layout = markdown.buildCodexMarkdownLayout(source, resources, 1);
assert.deepEqual(Array.from(layout.blocks, b => b.kind), ['paragraph', 'visualization', 'paragraph', 'image']);
assert.equal(layout.blocks[1].resourceIndex, 0);
assert.equal(layout.blocks[0].text, '前文 🧪 ');
assert.equal(layout.blocks[2].text, ' 后文 ');
assert.deepEqual(Array.from(layout.consumedResources).sort(), [0, 1]);
assert.deepEqual(Array.from(layout.consumedImages), [0]);
const code = markdown.buildCodexMarkdownLayout('```\n交互预览\n```', [
  { kind: 'visualization', inlineRanges: [{ start: 4, length: 4, kind: 'link' }] }
], 0);
assert.equal(code.blocks[0].kind, 'code');
assert.equal(code.consumedResources.length, 0);
const doc = wrapper.makeCodexVisualizationDocument('<button>预览</button>', '/* </script> */');
assert(doc.includes('<button>预览</button>'));
assert(doc.includes('<\\/script>'), 'vendored runtime cannot close its script element');
for (const directive of ["default-src 'none'", "connect-src 'none'", "frame-src 'none'",
  "form-action 'none'", "object-src 'none'", "base-uri 'none'"]) assert(doc.includes(directive));
assert.throws(() => wrapper.makeCodexVisualizationDocument('', ''), /可视化内容/);
assert.throws(() => wrapper.makeCodexVisualizationDocument('x\0', ''), /可视化内容/);
assert.throws(() => wrapper.makeCodexVisualizationDocument('x'.repeat(1_000_001), ''), /可视化内容/);
const host = fs.readFileSync(path.join(main, 'resources/rawfile/starly-visualization-host.html'), 'utf8');
const frame = fs.readFileSync(path.join(main, 'ets/component/CodexVisualizationFrame.ets'), 'utf8');
assert(host.includes('sandbox="allow-scripts"'));
assert(!host.includes('allow-same-origin'));
for (const guard of ['.blockNetwork(true)', '.fileAccess(false)', '.domStorageAccess(false)',
  '.onPermissionRequest', '.onScreenCaptureRequest', '.onShowFileSelector']) assert(frame.includes(guard));
assert(!frame.includes('.javaScriptProxy('));
console.log('visualization regression: passed');
