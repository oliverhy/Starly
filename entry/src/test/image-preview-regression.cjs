// Execute the actual viewer math on the host; gesture/device checks are separate.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const viewer = fs.readFileSync(path.join(root, 'component/ChatImageViewer.ets'), 'utf8');
const page = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const markdown = fs.readFileSync(path.join(root, 'component/CodexMarkdownView.ets'), 'utf8');
const methods = viewer.slice(viewer.indexOf('  private resetView()'), viewer.indexOf('  @Builder\n  viewerHeader()'));
let nextTimer = 0;
const timers = new Map();
const context = {
  CodexImageViewerFrame: class {
    constructor(source, revision, direction) { Object.assign(this, { source, revision, direction }); }
  },
  codexFoldTiming: () => ({ duration: 225 }),
  setTimeout(fn) { timers.set(++nextTimer, fn); return nextTimer; },
  clearTimeout(id) { timers.delete(id); }
};
vm.createContext(context);
context.exports = {};
vm.runInContext(ts.transpileModule(fs.readFileSync(path.join(root,'model/CodexModels.ets'),'utf8'),
  {compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}}).outputText, context);
Object.assign(context, context.exports);
vm.runInContext(ts.transpileModule(`class Viewer {${methods}}; this.Viewer = Viewer;`, {
  compilerOptions: { target: ts.ScriptTarget.ES2020 }
}).outputText, context);
const v = new context.Viewer();
v.viewportWidth = 400;
v.viewportHeight = 700;
v.resetView();
assert.equal(v.zoom, 1);
assert.equal(v.clampOffset(150, 400), 0); // Unzoomed image cannot drift away.
v.updateZoom(3);
assert.equal(v.zoom, 3);
assert.equal(v.clampOffset(999, 400), 400);
assert.equal(v.clampOffset(-999, 400), -400);
v.updateZoom(99);
assert.equal(v.zoom, 6);
v.offsetX = 400;
v.offsetY = -700;
v.updateZoom(0.2);
assert.equal(v.zoom, 1);
assert.equal(v.offsetX, 0);
assert.equal(v.offsetY, 0);
v.zoom = 2;
v.startZoom = 2;
v.updateZoom(1.5);
assert.equal(v.zoom, 3); // Successive pinch gestures continue from current zoom.
v.resetView();
assert.equal(v.startZoom, 1);
assert.equal((page.match(/onOpenImage: \(source: string, event\?: ClickEvent\): void => this.openChatImage\(source, event\)/g) || []).length, 1,
  'both chat layouts share one image handler');
assert.equal((page.match(/\.onClick\(\(event: ClickEvent\) => this.openChatImage\(source, event\)\)/g) || []).length, 1,
  'the separate full-image view still opens the viewer');
const imageMethods = markdown.slice(markdown.indexOf('  private openMessageImage('),
  markdown.indexOf('  @Builder\n  messageThumbnail('));
vm.runInContext(ts.transpileModule(`class Thumbnails {${imageMethods}}; this.Thumbnails = Thumbnails;`, {
  compilerOptions: { target: ts.ScriptTarget.ES2020 }
}).outputText, context);
const thumbnails = new context.Thumbnails();
const events = [];
Object.assign(thumbnails, { images: ['synthetic-thumbnail'], resources: [], imageHeight: 300,
  imageRatios: [], contentWidth: 520,
  onOpenImage(source, tap) { events.push(['source', source, tap]); },
  onOpenResource(resource, preview, tap) { events.push(['resource', resource.resourceId, preview, tap]); }
});
const tap = { windowX: 100, windowY: 280 };
thumbnails.openMessageImage(0, -1, tap);
assert.deepEqual(events.pop(), ['source', 'synthetic-thumbnail', tap]);
const original = { kind: 'image', resourceId: 'registered', downloadable: true,
  previewUnavailableReason: '', unavailableReason: '', inlineRanges: [] };
thumbnails.resources = [original];
thumbnails.openMessageImage(0, -1, tap);
assert.deepEqual(events.pop(), ['resource', 'registered', true, tap]);
original.previewUnavailableReason = 'unsupported';
thumbnails.openMessageImage(0, -1);
assert.deepEqual(events.pop(), ['source', 'synthetic-thumbnail', undefined]);
thumbnails.rememberImageShape(0, 'synthetic-thumbnail', 1200, 600);
assert.equal(thumbnails.thumbnailHeight(0), 223, '455vp prototype thumbnail minus frame, preserve 2:1 image');
thumbnails.rememberImageShape(0, 'older-image', 200, 900);
assert.equal(thumbnails.thumbnailHeight(0), 223, 'ignore old load callbacks after attachment changes');
const opener = page.slice(page.indexOf('  private openChatImage('), page.indexOf('  private clearCodexImage('));
assert(opener.includes('this.pauseCodexChatFollowing()'));
assert(opener.includes('ChatImageViewer({'));
assert(opener.includes('initial.source = source'));
assert.match(opener,/onSave: \(value: string, name: string\): Promise<boolean> => this\.saveChatImage\(value, name\)/,
  'the registered original filename is carried into the explicit save');
assert(viewer.includes('accessibleTitle: \'关闭预览\''));
assert(viewer.includes('onActivate: (): void => this.onClose()'));
assert(!viewer.includes("if (this.isWebImage()) return '浏览器打开'"),'Save is explicit for both web and local images');
assert(viewer.includes('Math.round(this.zoom * 100)'));
assert(viewer.includes('codex_viewer_reset'));
assert(viewer.includes('PinchGesture({ fingers: 2 })'));
assert(viewer.includes('TapGesture({ count: 2 })'));

const saveStart = page.indexOf('  private async saveChatImage(');
const saveEnd = page.indexOf('\n  private ', saveStart + 1);
let resourceWrite = () => Promise.resolve('/fake/image.png');
context.codexResourceService = { saveImageSource: (_context, source) => resourceWrite(source) };
vm.runInContext(ts.transpileModule(`class SavePage { ${page.slice(saveStart, saveEnd)} }; this.SavePage=SavePage;`, {
  compilerOptions: { target: ts.ScriptTarget.ES2020 }
}).outputText, context);

function controls(source, name = '') {
  return Object.assign(new context.Viewer(), {
    presentation: { source, name, revision: 0, direction: 1 },
    frame: { revision: 0 }, mounted: true, saveEpoch: 0, saveFeedbackTimer: -1,
    saving: false, savedConfirmation: false,
    getUIContext: () => ({ animateTo: (_timing, callback) => callback() })
  });
}

(async () => {
  const pageSave = Object.assign(new context.SavePage(), { getContext: () => ({}) });
  assert.equal(await pageSave.saveChatImage('data:image/png;base64,AA=='), true, 'only a completed write is saved');
  resourceWrite = () => Promise.resolve('');
  assert.equal(await pageSave.saveChatImage('https://example.test/example.png'), false, 'browser handoff is not a saved file');
  resourceWrite = () => Promise.reject(new Error('已取消保存'));
  assert.equal(await pageSave.saveChatImage('data:image/png;base64,AA=='), false);
  assert.equal(pageSave.statusIsError, false);

  const image = 'data:image/png;base64,AA==';
  const actions = controls(image, 'C:\\project\\shot.png');
  assert.equal(actions.viewerFileName(), 'shot.png');
  let writes = 0;
  let finish;
  actions.onSave = () => { writes++; return new Promise(resolve => { finish = resolve; }); };
  const saving = actions.saveCurrentImage();
  assert.equal(actions.saveButtonLabel(), '保存中');
  await actions.saveCurrentImage();
  assert.equal(writes, 1, 'repeated taps do not open two system save dialogs');
  finish(true);
  await saving;
  assert.equal(actions.saveButtonLabel(), '已保存');
  const completeFeedback = timers.get(actions.saveFeedbackTimer);
  timers.delete(actions.saveFeedbackTimer);
  completeFeedback();
  assert.equal(actions.saveButtonLabel(), '保存');

  actions.onSave = () => Promise.resolve(false);
  await actions.saveCurrentImage();
  assert.equal(actions.saveButtonLabel(), '保存', 'cancel never shows a success indicator');
  actions.onSave = () => new Promise(resolve => { finish = resolve; });
  const previousPhoto = actions.saveCurrentImage();
  actions.presentation.source = 'data:image/png;base64,AQ==';
  actions.presentation.revision += 1;
  actions.onImageChanged();
  finish(true);
  await previousPhoto;
  assert.equal(actions.saveButtonLabel(), '保存', 'late success from another image never marks this one saved');

  const external = controls('https://example.test/preview.png');
  external.onSave = () => Promise.resolve(true);
  await external.saveCurrentImage();
  assert.equal(external.saveButtonLabel(), '已保存');
  assert.equal(external.savedConfirmation, true);
  const unsupported = controls('file://attached-example');
  unsupported.onSave = () => { throw new Error('unsupported local sources should not request save'); };
  assert.equal(unsupported.canSaveImage(), false);
  await unsupported.saveCurrentImage();

  console.log('PASS: chat image entry points, zoom and pan, safe save feedback, switch isolation and requested controls');
})().catch(error => { console.error(error); process.exitCode = 1; });
