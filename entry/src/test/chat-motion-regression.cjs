const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const page = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const sourceMotion = fs.readFileSync(path.join(root, 'component/CodexChatMotion.ets'), 'utf8');
const compile = source => ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const transitionNode = (type, value) => ({
  type, value, effects: [],
  combine(effect) { this.effects.push(effect); return this; },
  animation(timing) { this.timing = timing; return this; }
});
const ctx = { exports: {}, Curve: { Ease: 'ease', EaseOut: 'out', EaseIn: 'in' },
  require: () => ({ curves: {
    cubicBezierCurve: (...values) => values, interpolatingSpring: (...values) => values
  } }),
  TransitionEffect: {
    asymmetric: (enter, leave) => ({ enter, leave }),
    opacity: n => transitionNode('opacity', n), scale: v => transitionNode('scale', v),
    translate: v => transitionNode('translate', v)
  },
  DialogAlignment: { Center: 0 },
  CodexImagePresentation: class { source = ''; name = ''; index = 0; count = 1; direction = 1; revision = 0; }
};
ctx.codexThumbnails = { unwatch() {} };
vm.createContext(ctx);
vm.runInContext(compile(sourceMotion), ctx);
const motion = ctx.exports;
Object.assign(ctx, motion);
const click = motion.codexMotionOriginAt(110, 550, 400, 800);
assert.equal(click.x, '28%');
assert.equal(click.y, '69%');
assert.equal(motion.codexMotionOriginAt(0, 0, 400, 800).y, '72%', 'keyboard lacks a usable pointer anchor');
assert.equal(motion.codexMotionOriginAt(300, 30, Number.NaN, 800).x, '50%');
assert.equal(motion.codexMotionOriginAt(400, 800, 400, 800).x, '95%', 'an edge click has a bounded pivot');
const open = motion.codexViewerTransition(click);
assert.equal(open.enter.value.centerX, click.x);
assert.equal(open.leave.value.centerY, click.y);
assert(open.enter.timing.duration > open.leave.timing.duration, 'quick exit and slower spring entrance');
assert.equal(motion.codexPopupTransition(true).enter.value.centerY, '100%', 'the plus popup grows up from its source');
assert.equal(motion.codexGalleryTransition(-1).enter.value.x, -26);
assert.equal(motion.codexGalleryTransition(1).enter.value.x, 26);
assert.equal(motion.codexFoldTransition().enter.type, 'opacity', 'fold does not scale the transcript');
assert.equal(motion.codexReadingBarTransition(true).value.y, '-100%');
assert.equal(motion.codexReadingBarTransition(false).value.y, '100%');
assert.equal(motion.codexReadingTiming(true).duration, 240);
assert.equal(motion.codexReadingTiming(false).duration, 340);
assert(motion.codexReadingTiming(false).curve[1] > 1, 'restoring the bars has a small overshoot');
const arrivalTiming = motion.codexMessageArrivalTiming();
assert.equal(arrivalTiming.duration, 300);
assert(arrivalTiming.curve[1] > 1.5 && arrivalTiming.curve[1] < 1.8, 'visible but small message overshoot');

function method(name) {
  const candidate = new RegExp(`  private (?:async )?${name}\\(`);
  const start = page.search(candidate);
  assert(start >= 0, name);
  const rest = page.slice(start + 1);
  const end = rest.search(/\n  (?:private |@Builder)/);
  return end < 0 ? rest : page.slice(start, start + end + 1);
}
const names = ['releaseCodexChatViewer', 'closeCodexChatViewer', 'presentCodexChatViewer', 'showChatImage'];
vm.runInContext(compile(`class Harness { ${names.map(method).join('\n')} }; this.Harness = Harness;`), ctx);
const opened = [];
const closed = [];
const handle = {
  openCustomDialog(options) {
    const entry = { options };
    opened.push(entry);
    return new Promise(resolve => { entry.resolve = resolve; });
  },
  closeCustomDialog(id) { closed.push(id); }
};
const h = Object.assign(new ctx.Harness(), {
  codexChatViewerId: -1, codexChatViewerEpoch: 0, codexChatViewerKind: '',
  codexImagePresentation: new ctx.CodexImagePresentation(),
  codexImageGalleryResources: [{}, {}], codexImageGalleryIndex: 0,
  getUIContext() { return { getPromptAction: () => handle, animateTo: (_timing, change) => change() }; },
  pauseCodexChatFollowing() { this.paused = true; },
  closeCodexImageGallery() { this.galleryClosed = true; },
  buildCodexChatImageDialog(presentation) { this.rendered = presentation; }
});
(async () => {
  const first = h.presentCodexChatViewer('source', () => {}, click);
  const second = h.presentCodexChatViewer('visualization', () => {});
  opened[1].resolve(11);
  await second;
  opened[0].resolve(10);
  await first;
  assert.deepEqual(closed, [10], 'a late dialog must not remain above the current preview');
  opened[0].options.onDidDisappear();
  assert.equal(h.codexChatViewerId, 11, 'an old exit callback cannot reset the active dialog');
  h.closeCodexChatViewer();
  assert.deepEqual(closed, [10, 11]);

  h.showChatImage('first', true, click, 'first.png');
  assert.equal(h.paused, true);
  const galleryDialog = opened[2];
  galleryDialog.options.builder();
  galleryDialog.resolve(12);
  await Promise.resolve();
  assert.equal(h.rendered.source, 'first');
  assert.equal(h.rendered.name, 'first.png');
  h.codexImageGalleryIndex = 1;
  h.showChatImage('second', true, undefined, 'second.webp');
  assert.equal(opened.length, 3, 'gallery navigation does not replace the fullscreen overlay');
  assert.equal(h.rendered.source, 'second');
  assert.equal(h.rendered.name, 'second.webp');
  assert.equal(h.rendered.revision, 1);
  assert.equal(h.rendered.direction, 1);
  h.codexImageGalleryIndex = 0;
  h.showChatImage('first', true);
  assert.equal(h.rendered.direction, -1);
  galleryDialog.options.onWillDismiss({ dismiss() { h.dismissed = true; } });
  assert.equal(h.galleryClosed, true);
  assert.equal(h.dismissed, true);
  assert.equal(h.codexChatViewerKind, '');
  console.log('PASS: bounded tap anchors, fold and popup timing, stale dialogs, transitions and in-place gallery');
})().catch(error => { console.error(error); process.exitCode = 1; });
