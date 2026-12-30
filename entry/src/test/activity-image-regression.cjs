// Exercise actual timeline decoding and the correlated image-preview flow.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(path.join(process.env.DEVECO_STUDIO_HOME || 'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.join(__dirname, '../main/ets');
const source = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const compile = text => ts.transpileModule(text, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
function method(name) {
  const start = source.indexOf(`  private ${name}(`);
  assert(start >= 0, name);
  const end = source.indexOf('\n  private ', start + 1);
  return source.slice(start, end);
}
const context = { exports: {}, clearTimeout() {}, setTimeout() { return 1; },
  codexThumbnails: { unwatch() {} },
  remoteInputClient: { cancelCodexResource() {} },
  codexResourceService: {}, makeCodexSourcePreview() {}, DialogAlignment: { Center: 0 },
  CodexSourceViewer() {}, CustomDialogController: class {} };
vm.createContext(context);
vm.runInContext(compile(fs.readFileSync(path.join(root, 'model/CodexModels.ets'), 'utf8')), context);
const detail = context.exports.parseCodexThread({ id: 'thread-1', messages: [{
  id: 'activity-image-1', role: 'activity', text: '已查看 2 张图像', activityKind: 'image',
  imageCount: 2, resources: [
    { kind: 'image', resourceId: 'r1', downloadable: true, mimeType: 'image/png', hasThumbnail:true, version:'one' },
    { kind: 'image', resourceId: 'r2', downloadable: true, mimeType: 'image/png', hasThumbnail:true, version:'two' }
  ]
}] });
const item = detail.messages[0];
assert.equal(item.role, 'activity');
assert.equal(item.activityKind, 'image');
assert.equal(item.imageCount, 2);
assert.equal(item.resources.length, 2);
const inlineDetail = context.exports.parseCodexThread({ id: 'thread-inline', messages: [{
  id: 'inline', role: 'assistant', text: '😀 链接 图片', images: ['https://example.com/x.png'],
  resources: [
    { kind: 'web', url: 'https://example.com/', inlineRanges: [{ start: 3, length: 2, kind: 'link' }] },
    { kind: 'inlineImage', inlineRanges: [{ start: 6, length: 2, kind: 'image', imageIndex: 0 }] },
    { kind: 'inlineImage', inlineRanges: [{ start: 999, length: 1, kind: 'image', imageIndex: 9 }] }
  ]
}] });
assert.equal(inlineDetail.messages[0].resources.length, 2);
assert.equal(inlineDetail.messages[0].resources[0].inlineRanges[0].start, 3);
assert.equal(inlineDetail.messages[0].resources[1].inlineRanges[0].imageIndex, 0);
let requested;
let shown;
let saved = 0;
vm.runInContext(compile(`class Harness {${method('openCodexInlineResource')}\n${method('openCodexActivityImages')}\n${method('availableCodexActivityImages')}\n${method('openCodexActivityImageAt')}\n${method('closeCodexImageGallery')}\n${method('clearCodexResourceRequest')}\n${method('receiveCodexResource')}}; this.Harness=Harness;`), context);
context.resolveCodexTimelineProcess=(rows,row)=>rows.find(x=>x.key===row.key);
vm.runInContext(compile(`class Stage extends Harness {${method('stageImages')}\n${method('openStageImage')}};this.Stage=Stage`), context);
const h = new context.Stage();
Object.assign(h, { codexImageGalleryResources: [], codexResourceRequestTimer: -1,
  selectedCodexTaskId: 'thread-1', codexResourceRequestId: '', codexResourceDownloadingId: '',
  codexResourcePreviewImage: false,
  codexMotionOriginFor(event) { return event?.origin; },
  openCodexResource(resource, preview, _fullscreen, origin) { requested = { resource, preview, origin }; },
  showChatImage(source, gallery, origin) { shown = { source, gallery, origin }; },
  saveCodexResource() { saved++; }, pauseCodexChatFollowing() {},
  getUIContext() { return { getPromptAction() { return { showToast() {} }; } }; } });
h.openCodexActivityImages(item);
assert.equal(requested.resource.resourceId, 'r1');
assert.equal(requested.preview, true);
h.openCodexActivityImageAt(1);
assert.equal(requested.resource.resourceId, 'r2');
const tapOrigin = { x: '29%', y: '62%' };
const group={key:'stage-1',items:[item,item]};
h.codexDisplayedRows=[group];
assert.equal(h.stageImages(group).length,2);
requested=undefined;
h.openStageImage(group, {...item.resources[1],version:'stale'}, {origin:tapOrigin});
assert.equal(requested,undefined);
h.openStageImage(group, item.resources[1], {origin:tapOrigin});
assert.equal(requested.resource.resourceId,'r2');
assert.equal(requested.origin,tapOrigin);
assert.equal(h.codexImageGalleryPendingIndex,1);
assert.equal(h.codexImageGalleryResources.length,2);
h.openCodexInlineResource(item.resources[1], true, { origin: tapOrigin });
assert.equal(h.codexImageGalleryResources.length, 1);
assert.equal(h.codexImageGalleryPendingIndex, 0);
assert.equal(requested.resource.resourceId, 'r2');
assert.equal(requested.origin, tapOrigin, 'the attachment tap anchors the requested image preview');
// Restore the multi-image fixture for the existing stale-response checks.
h.openCodexActivityImages(item);
h.openCodexActivityImageAt(1);
Object.assign(h, { codexResourceRequestId: 'req', codexResourceDownloadingId: 'r2',
  codexResourceRequestThreadId: 'thread-1', codexResourceRequestLine: 0,
  codexResourcePreviewImage: true, codexResourceMotionOrigin: tapOrigin });
h.receiveCodexResource({ requestId: 'req', resourceId: 'wrong', mimeType: 'image/png', data: 'YWJj' });
assert.equal(shown, undefined);
h.receiveCodexResource({ requestId: 'req', resourceId: 'r2', mimeType: 'image/png', data: 'YWJj' });
assert.equal(shown.source, 'data:image/png;base64,YWJj');
assert.equal(shown.gallery, true);
assert.equal(shown.origin, tapOrigin);
assert.equal(h.codexResourceMotionOrigin, undefined, 'cancel/completion clears the request-owned origin');
assert.equal(h.codexImageGalleryIndex, 1);
assert.equal(saved, 0); // Opening an image must not launch the save picker.
Object.assign(h, { codexResourceRequestId: 'req2', codexResourceDownloadingId: 'r1',
  codexResourceRequestThreadId: 'old-thread', codexResourcePreviewImage: true });
shown = undefined;
h.receiveCodexResource({ requestId: 'req2', resourceId: 'r1', mimeType: 'image/png', data: 'YWJj' });
assert.equal(shown, undefined);
assert(source.includes("row.items[0].role === 'activity'"));
assert(!source.includes('补充执行摘要'));
assert(source.includes('this.buildCodexInlineActivity(row.items[0])'),
  'the timeline must still use the image-aware activity row');
const unavailable = context.exports.parseCodexThread({ id: 'thread', messages: [{
  id: 'attachments', role: 'assistant', resources: [{ kind: 'image', unavailableReason: 'tooLarge' }]
}] }).messages[0];
assert.equal(unavailable.resources.length, 1);
assert.equal(unavailable.resources[0].unavailableReason, 'tooLarge');
const viewer = fs.readFileSync(path.join(root, 'component/ChatImageViewer.ets'), 'utf8');
assert(viewer.includes("Button('上一张')") && viewer.includes("Button('下一张')"));
console.log('PASS: timeline metadata, on-demand images, gallery navigation and stale-response isolation');
