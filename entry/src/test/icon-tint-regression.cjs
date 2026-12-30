// The same glyph appears at different sizes and on different backgrounds.
// Exercise the real filter factory without loading the device graphics runtime.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.join(__dirname, '../main');
const read = name => fs.readFileSync(path.join(root, 'ets', name + '.ets'), 'utf8');
const drawing = {
  BlendMode: { SRC_IN: 5 },
  ColorFilter: { createBlendModeColorFilter: (argb, mode) => ({ argb, mode }) }
};
const scope = { exports: {}, require(id) { assert.equal(id, '@kit.ArkGraphics2D'); return { drawing }; } };
vm.runInNewContext(ts.transpileModule(read('component/CodexIconTint'), {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS }
}).outputText, scope);
const tint = scope.exports.codexIconTint;
assert.deepEqual(tint('#384459'), { argb: 0xff384459, mode: 5 });
assert.deepEqual(tint('#FF645CAD'), { argb: 0xff645cad, mode: 5 });
assert.deepEqual(tint('#FFFFFF'), { argb: 0xffffffff, mode: 5 });
assert.equal(tint('#72829A'), tint('#72829A'), 'reuse filters when rows are rebuilt');
assert.notEqual(tint('#6252B9'), tint('#72829A'), 'selected and idle colors must not share a mutable filter');

const views = {
  'pages/Index': 14,
  'component/CodexAttachmentChip': 1,
  'component/CodexMarkdownView': 1,
  'component/CodexQuestionCard': 1,
  'component/CodexSourceViewer': 2
};
for (const [name, expected] of Object.entries(views)) {
  const view = read(name);
  assert.doesNotMatch(view, /\.fillColor\s*\(/, name + ': do not close or fill SVG paths');
  const calls = view.match(/\.supportSvg2\(true\)\s*\.colorFilter\(codexIconTint\(/g) || [];
  assert.equal(calls.length, expected, name + ': check every outline tint');
}

// SRC_IN must receive a transparent mask even for icons used in only one state.
const masks = [
  'studio_search', 'studio_chat', 'studio_pulse', 'studio_spark', 'studio_folder',
  'studio_layers', 'studio_branch', 'codex_studio_queue', 'codex_composer_plus',
  'codex_composer_check', 'codex_execution_terminal', 'codex_execution_chevron',
  'codex_execution_image', 'codex_execution_file', 'codex_execution_web',
  'codex_execution_warning', 'codex_viewer_close'
];
for (const id of masks) {
  const svg = fs.readFileSync(path.join(root, 'resources/base/media', id + '.svg'), 'utf8');
  assert.match(svg, /<svg\b[^>]*\bfill="none"/, id);
  assert.match(svg, /\bstroke="#[\da-f]{6}"/i, id);
  assert.doesNotMatch(svg, /\bfill="(?!none")/, id);
}
const page = read('pages/Index');
assert.match(page, /codexIconTint\(this\.workspaceSearchOpen \? '#6252B9' : '#384459'\)/);
assert.match(page, /codexIconTint\(this\.workspaceSection === section \? this\.workspaceAccent\(\) : '#72829A'\)/);
assert.match(page, /codexIconTint\(terminal \? '#ADBCD0' : '#64798F'\)\)\s*\.rotate\(\{ angle: this\.reviewExpanded === message\.id \? 0 : -90 \}\)\s*\.animation\(codexFoldTiming\(\)\)/);
console.log('PASS: 19 outline tint sites, 17 SVG masks, palette, filter reuse and disclosure animation');
