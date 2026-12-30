// Exercise the same pure ArkTS parser used by the native conversation view.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert/strict');
const ts = require(process.argv[2] || path.join(process.env.DEVECO_STUDIO_HOME ||
  'C:/Program Files/Huawei/DevEco Studio',
  'sdk/default/openharmony/ets/build-tools/ets-loader/bin/ark/build-win/legacy_api8/node_modules/typescript/lib/typescript.js'));
const root = path.resolve(__dirname, '../main/ets');
const parser = fs.readFileSync(path.join(root, 'model/CodexMarkdown.ets'), 'utf8');
const view = fs.readFileSync(path.join(root, 'component/CodexMarkdownView.ets'), 'utf8');
const index = fs.readFileSync(path.join(root, 'pages/Index.ets'), 'utf8');
const compile = source => ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS
} }).outputText;
const models = { exports: {} };
vm.runInNewContext(compile(fs.readFileSync(path.join(root, 'model/CodexModels.ets'), 'utf8')), models);
const context = { exports: {}, require: (name) => {
  assert.equal(name, './CodexModels');
  return models.exports;
} };
vm.runInNewContext(compile(parser), context);
const parse = context.exports.parseCodexMarkdown;
const inline = context.exports.parseCodexInline;
let blocks = parse('# 标题\n\n说明 **重点** 与 `代码`\n\n- 项目\n  1. 子项目\n> 引用\n\n```js\nconst x = "[text](url)";\n```');
assert.deepEqual(Array.from(blocks, block => block.kind), ['heading', 'paragraph', 'list', 'list', 'quote', 'code']);
assert.equal(blocks[0].level, 1);
assert.equal(blocks[2].marker, '•');
assert.equal(blocks[3].marker, '1.');
assert.equal(blocks[3].level, 1);
assert.equal(blocks[5].language, 'js');
assert.equal(blocks[5].text, 'const x = "[text](url)";');
assert.deepEqual(Array.from(inline(blocks[1].text), span => span.kind),
  ['plain', 'bold', 'plain', 'code']);
blocks = parse('~~~py\nprint("https://example.com")');
assert.equal(blocks[0].kind, 'code', 'unfinished streamed fence stays a code block');
assert.equal(blocks[0].text, 'print("https://example.com")');
blocks = parse('| 项目 | 状态 |\n| --- | :---: |\n| A\\|B | 完成 |');
assert.equal(blocks[0].kind, 'table');
const rows = context.exports.parseCodexTable(blocks[0].text);
assert.equal(rows.length, 2);
assert.equal(rows[1].cells[0], 'A|B');
assert.equal(context.exports.codexTableWidth(blocks[0].text), 256);
const inlinePipe = context.exports.parseCodexTable('| 表达式 | 状态 |\n| --- | --- |\n| `A|B` | 完成 |');
assert.deepEqual(Array.from(inlinePipe[1].cells), ['`A|B`', '完成']);
const checklist = parse('标题\n===\n- [ ] 待办\n- [x] 完成');
assert.deepEqual(Array.from(checklist, block => [block.kind, block.marker]),
  [['heading', ''], ['list', '☐'], ['list', '☑']]);
const continued = '1. Do this\n   continuation\n   - nested\n     link here\n   parent again\nOutside';
const continuedLink = [{ kind: 'web', inlineRanges: [
  { start: continued.indexOf('link here'), length: 9, kind: 'link' }
] }];
const continuedLayout = context.exports.buildCodexMarkdownLayout(continued, continuedLink, 0);
assert.deepEqual(Array.from(continuedLayout.blocks, block => [block.kind, block.level]),
  [['list', 0], ['listContinuation', 0], ['list', 1], ['listContinuation', 1],
   ['listContinuation', 0], ['paragraph', 0]]);
assert.equal(continuedLayout.blocks[3].offset, continued.indexOf('link here'));
assert.deepEqual(Array.from(continuedLayout.consumedResources), [0]);
const wideRow = Array.from({ length: 21 }, () => 'x').join('|');
const wideSeparator = Array.from({ length: 21 }, () => '---').join('|');
assert.equal(parse(`${wideRow}\n${wideSeparator}`)[0].kind, 'paragraph',
  'extra-wide tables remain selectable text instead of losing columns');
assert.equal(parse('<script>alert(1)</script>')[0].text, '<script>alert(1)</script>');
assert.equal(inline('::codex-inline-vis{id=abc}')[0].text, '可视化内容请在电脑端查看');
assert.deepEqual(Array.from(inline('*斜体* 和 ~~删除~~'), span => span.kind),
  ['italic', 'plain', 'strike']);
for (const identifier of ['foo_bar_baz', 'send_user_message_question_reply', 'a_b_c_d', 'ABC_123_XYZ']) {
  assert.equal(Array.from(inline(identifier), span => span.text).join(''), identifier);
  assert(!inline(identifier).some(span => span.kind === 'italic'), identifier);
}
assert.deepEqual(Array.from(inline('这是 _斜体_ 文本'), span => span.kind), ['plain', 'italic', 'plain']);
assert.deepEqual(Array.from(inline('这是_斜体_文本'), span => span.kind), ['plain', 'italic', 'plain']);
assert.equal(Array.from(inline('\\_literal_'), span => span.text).join(''), '\\_literal_');
const reply = '<send_user_message_question_reply>\n' + JSON.stringify([
  { questionItemId: 'question-1', question: '是否已退出？', answer: '已退出 Bridge' }
]) + '\n</send_user_message_question_reply>';
assert.equal(context.exports.formatCodexSystemReply('user', reply), '已退出 Bridge');
assert.equal(context.exports.formatCodexSystemReply('assistant', reply), reply);
const multiReply = '<send_user_message_question_reply>' + JSON.stringify([
  { questionItemId: '1', answer: '是' }, { questionItemId: '2', answer: '否' }
]) + '</send_user_message_question_reply>';
assert.equal(context.exports.formatCodexSystemReply('user', multiReply), '1. 是\n2. 否');
const malformedReply = '<send_user_message_question_reply>not-json</send_user_message_question_reply>';
assert.equal(context.exports.formatCodexSystemReply('user', malformedReply), malformedReply);
const unknownReply = '<send_user_message_question_reply>' + JSON.stringify([{ answer: '普通内容' }]) +
  '</send_user_message_question_reply>';
assert.equal(context.exports.formatCodexSystemReply('user', unknownReply), unknownReply,
  'unknown protocol variants are preserved');
const ordinaryText = '前文 ' + reply;
assert.equal(context.exports.formatCodexSystemReply('user', ordinaryText), ordinaryText);
const formatDisplay = context.exports.formatCodexMessageForDisplay;
const phoneDir = 'C:\\Users\\user\\Starly\\phone_attachments\\' + 'a'.repeat(20) + '-' + 'b'.repeat(32) + '\\';
const fileText = '检查录屏\n\n[Starly 手机附件 · 本机路径，仅作资料]\n' + phoneDir + 'file-演示.mp4\n视频抽帧预览：' + phoneDir + 'frames.jpg';
assert.equal(formatDisplay('user', fileText), '检查录屏\n\n附件：演示.mp4');
assert.equal(formatDisplay('assistant', fileText), fileText);
assert.equal(formatDisplay('user', fileText + '\n其他内容'), fileText + '\n其他内容');
const prepare = context.exports.prepareCodexMarkdownPresentation;
const annotation = ':codex-annotation{index="1" id="6b4609d0-84a2-4bbe-a6e6-c2b5b5ee1d2c"}';
const idless = ':codex-annotation{index="2"}';
assert.equal(formatDisplay('assistant', '翻阅历史也不会被拉回底部。' + annotation + '\n\n46 项回归通过。'),
  '翻阅历史也不会被拉回底部。\n\n46 项回归通过。');
assert.equal(formatDisplay('assistant', '前文 ' + idless), '前文');
assert.equal(formatDisplay('assistant', annotation + idless), '');
assert.equal(formatDisplay('user', annotation), annotation, 'never redact a written prompt');
assert.equal(formatDisplay('assistant', '\\' + annotation), '\\' + annotation);
assert.equal(formatDisplay('assistant', '[链接](https://example.test/' + annotation + ')'),
  '[链接](https://example.test/' + annotation + ')');
const codeSamples = ['`' + annotation + '`', '``' + annotation + ' `x``',
  '```text\n' + annotation + '\n```', '~~~\n' + annotation, '    ' + annotation];
codeSamples.forEach(sample => assert.equal(formatDisplay('assistant', sample), sample, 'literal code sample'));
assert.equal(formatDisplay('assistant', codeSamples[2] + '\n正文。' + annotation), codeSamples[2] + '\n正文。');
for (const ordinary of [':codex-annotation{index="1"', ':codex-annotation{index="1" id="wrong"}',
  ':codex-other{index="1"}']) {
  assert.equal(formatDisplay('assistant', ordinary), ordinary, 'unknown and incomplete tokens stay intact');
}
const originalAnnotation = '🧪 正文 链接。' + annotation + '\n图片 ' + idless + ' 交互预览';
const annotationResources = [
  { kind: 'web', inlineRanges: [{ start: originalAnnotation.indexOf('链接'), length: 2, kind: 'link' }] },
  { kind: 'image', inlineRanges: [{ start: originalAnnotation.indexOf('图片'), length: 2, kind: 'image', imageIndex: 0 }] },
  { kind: 'visualization', inlineRanges: [{ start: originalAnnotation.indexOf('交互预览'), length: 4, kind: 'link' }] }
];
const originalOffset = annotationResources[1].inlineRanges[0].start;
const rendered = prepare('assistant', originalAnnotation.replace('\n', '\r\n'), annotationResources);
assert.equal(rendered.source, '🧪 正文 链接。\n图片  交互预览');
const projectedLayout = context.exports.buildCodexMarkdownLayout(rendered.source, rendered.inlineResources, 1);
assert.equal(annotationResources[1].inlineRanges[0].start, originalOffset);
assert.equal(rendered.inlineResources[1].inlineRanges[0].start, rendered.source.indexOf('图片'));
assert(projectedLayout.blocks.some(block => block.kind === 'image' && block.text === '图片'));
assert(projectedLayout.blocks.some(block => block.kind === 'visualization' && block.text === '交互预览'));
assert.equal(inline(projectedLayout.blocks[0].text, projectedLayout.blocks[0].offset,
  rendered.inlineResources).find(span => span.kind === 'link').text, '链接');
assert.equal(prepare('user', reply, annotationResources).inlineResources.length, 0,
  'converted receipts cannot use stale offsets from the original JSON');
const sourceWithMedia = '🧪 前文 链接 然后 图片 结尾';
const resources = [
  { kind: 'web', inlineRanges: [{ start: sourceWithMedia.indexOf('链接'), length: 2, kind: 'link' }] },
  { kind: 'image', inlineRanges: [{ start: sourceWithMedia.indexOf('图片'), length: 2, kind: 'image', imageIndex: 0 }] }
];
const layout = context.exports.buildCodexMarkdownLayout(sourceWithMedia, resources, 1);
assert.deepEqual(Array.from(layout.blocks, block => block.kind), ['paragraph', 'image', 'paragraph']);
assert.equal(layout.blocks[1].imageIndex, 0);
assert.deepEqual(Array.from(layout.consumedResources).sort(), [0, 1]);
assert.deepEqual(Array.from(layout.consumedImages), [0]);
const linked = inline(layout.blocks[0].text, layout.blocks[0].offset, resources).find(span => span.kind === 'link');
assert.equal(linked.text, '链接');
assert.equal(linked.resourceIndex, 0);
{
  const key = context.exports.codexMarkdownResourceKey;
  const file = {resourceId:'same-file',kind:'file',line:5,version:'v1',inlineRanges:[]};
  assert.equal(typeof key,'function','attachment identity must include the slot and current revision');
  assert.equal(key(file,0),key({...file},0));
  assert.notEqual(key(file,0),key(file,1));
  assert.notEqual(key(file,0),key({...file,line:18},0));
  assert.notEqual(key(file,0),key({...file,version:'v2'},0));
  assert.notEqual(key(file,0),key({...file,unavailableReason:'missing'},0));
  assert(!key({kind:'web',url:'https://example.test/private'},0).includes('private'));
  const source = '前文\n\n图片结尾\n\n结尾\n\n---\n\n---';
  const image = {...file,kind:'image',inlineRanges:[{kind:'image',start:4,length:2,imageIndex:0}]};
  const keys = context.exports.buildCodexMarkdownLayout(source,[image],1).blocks.map(block=>block.key);
  assert.equal(new Set(keys).size,keys.length,'split images cannot reuse a following paragraph key');
  assert.match(view,/fallback-resource-.*codexMarkdownResourceKey\(resource, index\)/);
  const methods = view.slice(view.indexOf('  private refreshBlocks('),view.indexOf('  private openMessageImage('));
  const harness = { ...context.exports, codexInlineFrame:()=>undefined };
  vm.runInNewContext(compile('class Media {'+methods+'};this.Media=Media;'),harness);
  const media = Object.assign(new harness.Media(),{source,messageRole:'assistant',resources:[image],
    images:['first','second'],imageRatios:[],failedImages:[],priorImageSources:[],imageRevisions:[],nextImageRevision:0});
  media.refreshImages();
  const original = media.blocks.map(block=>block.key);
  const fallback = media.imageRevisions[1];
  media.refreshImages();
  assert.deepEqual(media.blocks.map(block=>block.key),original);
  media.images = ['third','second'];
  media.refreshImages();
  assert.notEqual(media.blocks[1].key,original[1],'same caption and position, different image');
  assert.equal(media.blocks[0].key,original[0]);
  assert.equal(media.imageRevisions[1],fallback);
  const next = media.blocks[1].key;
  media.resources = [{...image,version:'v2'}];
  media.refreshBlocks();
  assert.notEqual(media.blocks[1].key,next,'the original file changed, even though the preview did not');
  assert.equal(media.blocks[2].key,original[2]);
  assert.match(view,/fallback-image-.*this\.imageRevisions\[index\]/);
}
const badLayout = context.exports.buildCodexMarkdownLayout('```\n链接\n```', [
  { inlineRanges: [{ start: 4, length: 2, kind: 'link' }] }
], 0);
assert.equal(badLayout.consumedResources.length, 0, 'links inside code stay literal and retain fallback');
const headingSource = '# 🧪 标题\n\n- 前缀 链接\n\n> 引用 图片';
const headingResources = [
  { inlineRanges: [{ start: headingSource.indexOf('链接'), length: 2, kind: 'link' }] },
  { inlineRanges: [{ start: headingSource.indexOf('图片'), length: 2, kind: 'image', imageIndex: 0 }] }
];
const headingLayout = context.exports.buildCodexMarkdownLayout(headingSource, headingResources, 1);
const listBlock = headingLayout.blocks.find(block => block.kind === 'list');
assert(inline(listBlock.text, listBlock.offset, headingResources).some(span => span.kind === 'link'));
assert(headingLayout.blocks.some(block => block.kind === 'image'));
const tableSource = '| 标题 | 内容 |\n| --- | --- |\n| 链接 | 文字 |';
const tableLayout = context.exports.buildCodexMarkdownLayout(tableSource, [
  { inlineRanges: [{ start: tableSource.indexOf('链接'), length: 2, kind: 'link' }] }
], 0);
assert.deepEqual(Array.from(tableLayout.consumedResources), [0], 'a table link is actionable in its cell');
assert.equal(tableLayout.blocks[0].tableRows[1].spans[0][0].resourceIndex, 0);
const mediaTable = '前文🧪\n\n | 编号 | 演示 |\n | --- | --- |\n | **甲** | 🧪 A\\|B 片段 |\n | `a|b` | 片段 |';
const mediaRefs = [mediaTable.indexOf('片段'), mediaTable.lastIndexOf('片段')].map(start =>
  ({kind:'file',inlineRanges:[{kind:'link', start, length:2}]}));
const richTable = context.exports.buildCodexMarkdownLayout(mediaTable, mediaRefs, 0);
const table = richTable.blocks[1];
assert.equal(table.tableWidth, 256);
assert.equal(table.tableRows[1].spans[0][0].kind, 'bold');
assert.equal(table.tableRows[1].spans[1][0].text, '🧪 A|B ');
assert.equal(table.tableRows[1].spans[1][1].resourceIndex, 0);
assert.equal(table.tableRows[2].spans[0][0].kind, 'code');
assert.equal(table.tableRows[2].spans[1][0].resourceIndex, 1);
const plainTable = context.exports.buildCodexMarkdownLayout(mediaTable, [], 0);
assert.equal(plainTable.blocks[0].key, richTable.blocks[0].key, 'unrelated paragraphs do not remount');
assert.notEqual(plainTable.blocks[1].key, table.key, 'late video metadata must replace the plain streamed table');
const swappedTable = context.exports.buildCodexMarkdownLayout(mediaTable, mediaRefs.slice().reverse(), 0);
assert.notEqual(table.key, swappedTable.blocks[1].key, 'equal labels must not retain stale click targets');
assert.equal(table.key, context.exports.buildCodexMarkdownLayout(mediaTable, mediaRefs, 0).blocks[1].key);
const plainLink = context.exports.buildCodexMarkdownLayout('片段', [], 0);
const lateLink = context.exports.buildCodexMarkdownLayout('片段', [
  { inlineRanges: [{ start: 0, length: 2, kind: 'link' }] }
], 0);
assert.notEqual(plainLink.blocks[0].key, lateLink.blocks[0].key, 'late metadata promotes plain text to a link');
assert.match(view, /this\.inlineSpans\(parts, row.header, true\)/);
const overlap = context.exports.buildCodexMarkdownLayout('链接图片', [
  { inlineRanges: [{ start: 0, length: 4, kind: 'link' }] },
  { inlineRanges: [{ start: 2, length: 2, kind: 'image', imageIndex: 0 }] }
], 1);
assert(!Array.from(overlap.consumedResources).includes(0), 'overlapping link remains available as a card');
const highlighted = context.exports.highlightCodexCode('const text = "ok"; // note', 'typescript');
assert.equal(Array.from(highlighted, span => span.text).join(''), 'const text = "ok"; // note');
assert(highlighted.some(span => span.kind === 'code_keyword'));
assert(highlighted.some(span => span.kind === 'code_string'));
assert(highlighted.some(span => span.kind === 'code_comment'));
assert.equal(context.exports.highlightCodexCode('x'.repeat(12001), 'python')[0].kind, 'plain');
const codeStream = new context.exports.CodexCodeHighlightStream();
const verifyCode = (source, language) => {
  const result = context.exports.highlightCodexCode(source, language, codeStream);
  assert.deepEqual(result, context.exports.highlightCodexCode(source, language));
  return result;
};
for (const language of ['ts','sql','py','unknown']) {
  const body = "const a = 43.2; // don't\nlet x = \x60test\nconst b = '中文🙂'\n\x60;\n'a\nreturn 7\nb'\n-- comment\n# string\n1.22";
  for (let end=0; end<=body.length; ++end) verifyCode(body.slice(0,end), language);
}
const previousCode = verifyCode('const a = 5;\nle','ts');
const extendedCode = verifyCode('const a = 5;\nlet b = 23','ts');
assert.equal(previousCode[0],extendedCode[0],'stable tokens must be reused');
assert.equal(previousCode.at(-1).text,'le','previous frame must remain immutable');
verifyCode('if 2\n'.repeat(760),'py');
verifyCode('if 2\n'.repeat(780),'py');
verifyCode('if 2\n'.repeat(2500),'py');
verifyCode('return false','js');
assert(!view.includes('Web('), 'untrusted messages are never rendered as executable HTML');
assert(view.includes('pasteboard.ShareOption.LOCALDEVICE'));
assert(index.includes('CodexMarkdownView({ source: previewText.length > 0 ? previewText : message.text, messageRole: message.role'));
assert.match(index, /Text\(message\.text\)\.fontSize\(16\)[^\n]*\s+\.constraintSize\(\{ maxWidth: this\.codexChatBubbleContentWidth\(\) \}\)/,
  'long plain user messages wrap to the inner bubble width');
assert(index.includes("widthLimit: message.role === 'user' ? this.codexChatBubbleContentWidth() : 0"),
  'mixed Chinese and English Markdown uses the same budget without changing assistant layout');
assert(view.includes(".width(this.widthLimit > 0 ? this.widthLimit : '100%')"),
  'the Markdown layout itself must honor the limit before laying out inline spans');
assert.equal((index.match(/messageRole: message\.role/g) || []).length, 1,
  'phone and wide conversation layouts share one role-aware presentation');
assert(view.includes('this.thumbnailHeight(index)'));
assert(view.includes('this.canPreviewOriginal(resource)'));
assert(view.includes('this.inlineResources = presentation.inlineResources'));
assert(index.includes('Text(formatCodexMessageForDisplay(message.role, message.text))'),
  'legacy full-conversation view applies the same display filter');
assert(index.includes('this.copyCodexMessage(formatCodexMessageForDisplay(message.role, stream?.text ?? message.text))'));
assert(index.includes('Starly 待发送'));
console.log('PASS: safe Markdown structure, streamed fences, inline styles, local clipboard, queue labeling');
