const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const ets = path.join(__dirname, '../main/ets');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const read = file => fs.readFileSync(path.join(ets, file), 'utf8');
const compile = source => ts.transpileModule(source, {
  compilerOptions: {target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS}
}).outputText;
const scope = vm.createContext({exports: {}});
vm.runInContext(compile(read('model/CodexProcessingMotion.ets')), scope);
Object.assign(scope, scope.exports);
const {CODEX_PROCESSING_LABEL: label, CODEX_PROCESSING_PERIOD: period,
  codexProcessingDot: dot, codexProcessingSweepCenter: center} = scope.exports;
assert.equal(label, 'Codex 正在处理...');
assert.equal(period, 2800);
assert.equal(dot(252, 0).lift, 3);
assert.equal(dot(372, 1).lift, 3);
assert.equal(dot(492, 2).lift, 3);
assert.equal(dot(0, 2).lift, dot(period, 2).lift, 'loop does not jump');
assert(center(0, 100) < 0 && center(.70, 100) > 100);
assert(center(.50, 100) < 100 && center(.56, 100) > 100, 'highlight passes the last glyph');

const component = read('component/CodexProcessingIndicator.ets');
const methods = ['setupCanvas', 'syncAnimation', 'stopAnimation', 'paint'].map(name => {
  const start = component.indexOf('  private ' + name + '(');
  assert(start >= 0);
  return component.slice(start, component.indexOf('\n  }', start) + 4);
});
vm.runInContext(compile(component.slice(component.indexOf('const BASE'), component.indexOf('@Component')) +
  'class Harness {' + methods.join('\n') + '} this.Harness = Harness;'), scope);
let setupLabel, frames = [], starts = 0, finishes = 0;
const gradient = {stops: [], addColorStop(...args) {this.stops.push(args);}};
const ctx = {
  measureText(text) {setupLabel = text; return {width:100};},
  fillText(text,x,y) {frames.push({text, x, y, color:this.fillStyle});},
  createLinearGradient(){return gradient;}, clearRect(){}, save(){}, translate(){}, scale(){},
  beginPath(){}, arc(){}, fill(){}, restore(){}
};
const animator = () => ({
  play() {starts++;},
  finish() {finishes++; this.onFrame(1);}
});
const h = Object.assign(new scope.Harness(), {fontSize:12, rowHeight:24, ctx, rowVisible:false,
  appForeground:true, getUIContext:()=>({createAnimator:animator})});
h.setupCanvas();
assert.equal(ctx.font,'normal 500 12vp sans-serif','Canvas text scales with the display just like the status row');
assert.equal(setupLabel,label);
assert.equal(starts,0,'offscreen indicator never starts the animator');
h.rowVisible = true;
h.syncAnimation();
h.syncAnimation();
assert.equal(starts,1,'duplicate visible callbacks do not spawn extra animators');
h.animator.onFrame(.55);
assert.equal(frames.at(-1).text,label);
assert.equal(frames.at(-1).color,gradient,'the full string including punctuation uses one paint');
assert.deepEqual([frames[0].x,frames[0].y],[frames.at(-1).x,frames.at(-1).y]);
h.appForeground = false;
h.syncAnimation();
assert.equal(finishes,1);
assert.equal(frames.length,2,'finishing does not repaint a background component');
h.appForeground = true;
h.syncAnimation();
assert.equal(starts,2);
h.rowVisible = false;
h.syncAnimation();
assert.equal(finishes,2);
const page = read('pages/Index.ets');
assert.match(page, /if \(row\.kind === 'tail'\)[\s\S]+?this\.isSelectedCodexRunning\(\)[\s\S]+?CodexProcessingIndicator\(\)/);
assert.match(component, /\.onVisibleAreaChange/);
assert.match(component, /\.accessibilityText\(this.label\)/);
h.label='正在思考';
h.setupCanvas();
assert.equal(setupLabel,h.label);
assert.equal(frames.at(-1).text,h.label);
console.log('PASS: staggered stars, sweep reaches final dots, fixed glyph positions, visible-only animator and accessibility');
