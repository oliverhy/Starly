import { pasteboard } from '@kit.BasicServicesKit';
import { NativeMarkdownStream } from '../service/NativeMarkdownStream';
import { CodexMarkdownBlock, CodexMarkdownSpan, CodexMarkdownTableRow,
  buildCodexMarkdownLayout, prepareCodexMarkdownPresentation, highlightCodexCode, parseCodexInline,
  codexMarkdownResourceKey, visibleCodexStreamText, CodexCodeHighlightStream } from '../model/CodexMarkdown';
import { CodexResource, canTransferCodexResource, codexResourceAction, codexResourceUnavailableText, codexPreviewKind, hasCodexPreviewProtocol } from '../model/CodexModels';
import { CodexTimelineText, isCodexTurnArtifact } from '../model/CodexTimeline';
import { CodexAttachmentChip } from './CodexAttachmentChip';
import { codexIconTint } from './CodexIconTint';
import { CodexInlinePreview, CodexTranscriptCard } from './CodexTranscriptCard';
import { codexInlineFrame } from '../model/CodexAttachmentRead';
import { CodexVisualizationFrame } from './CodexVisualizationFrame';
import { codexFoldTransition, codexPressTiming } from './CodexChatMotion';

@Component
export struct CodexMarkdownView {
  @Prop @Watch('refreshBlocks') source: string = '';
  @Prop @Watch('refreshBlocks') messageRole: string = '';
  @Prop foreground: string = '#FF202124';
  @Prop widthLimit: number = 0;
  @Prop @Watch('refreshBlocks') resources: CodexResource[] = [];
  @Prop @Watch('refreshImages') images: string[] = [];
  @Prop resourceDownloadingId: string = '';
  @Prop imageHeight: number = 300;
  @Prop indexedAttachments: boolean = false;
  @Prop transcript: boolean = false;
  @Prop threadId: string = '';
  @Prop @Watch('refreshBlocks') streaming: boolean = false;
  @Prop visualizationId: string = '';
  @Prop visualizationFragment: string = '';
  onOpenResource: (resource: CodexResource, previewImage: boolean, event?: ClickEvent) => void =
    (_resource: CodexResource, _previewImage: boolean, _event?: ClickEvent): void => {};
  onOpenImage: (source: string, event?: ClickEvent) => void = (_source: string, _event?: ClickEvent): void => {};
  onBodyTap: (event: ClickEvent) => void = (_event: ClickEvent): void => {};
  onCloseVisualization: () => void = (): void => {};
  onExpandVisualization: (title: string, event?: ClickEvent) => void = (_title: string, _event?: ClickEvent): void => {};
  @State private blocks: CodexMarkdownBlock[] = [];
  @State private consumedResources: number[] = [];
  @State private consumedImages: number[] = [];
  @State private inlineResources: CodexResource[] = [];
  @State private failedImages: number[] = [];
  @State private imageRatios: number[] = [];
  @State private contentWidth: number = 0;
  @State private pressedImageIndex: number = -1;
  private priorImageSources: string[] = [];
  @State private imageRevisions: number[] = [];
  private nextImageRevision: number = 0;
  private streamRenderer?: NativeMarkdownStream;
  private codeStream?: CodexCodeHighlightStream;

  aboutToDisappear(): void {
    this.streamRenderer = undefined;
    this.codeStream = undefined;
  }

  aboutToAppear(): void {
    this.refreshImages();
  }

  private refreshBlocks(): void {
    if (this.streaming && this.resources.length === 0 && this.images.length === 0) {
      if (this.inlineResources.length) this.inlineResources = [];
      if (this.consumedResources.length) this.consumedResources = [];
      if (this.consumedImages.length) this.consumedImages = [];
      if (!this.streamRenderer) this.streamRenderer = new NativeMarkdownStream();
      this.blocks = this.streamRenderer.render(this.source);
      if (this.blocks[this.blocks.length - 1]?.kind === 'code') {
        if (!this.codeStream) this.codeStream = new CodexCodeHighlightStream();
      } else {
        this.codeStream = undefined;
      }
      return;
    }
    this.streamRenderer = undefined;
    this.codeStream = undefined;
    const presentation = prepareCodexMarkdownPresentation(this.messageRole, this.source, this.resources);
    this.inlineResources = presentation.inlineResources;
    const layout = buildCodexMarkdownLayout(presentation.source, this.inlineResources, this.images.length);
    layout.blocks.forEach((block: CodexMarkdownBlock): void => {
      if (block.resourceIndex < 0) return;
      const resource = this.resources[block.resourceIndex];
      if (resource) block.key += '-' + codexMarkdownResourceKey(resource, block.resourceIndex);
      if (block.imageIndex >= 0) block.key += '-v' + this.imageRevisions[block.imageIndex];
    });
    this.blocks = layout.blocks;
    this.consumedResources = layout.consumedResources;
    this.consumedImages = layout.consumedImages;
  }

  private refreshImages(): void {
    const revisions: number[] = [];
    const ratios: number[] = [];
    const failures: number[] = [];
    this.images.forEach((source: string, index: number): void => {
      const keep = source === this.priorImageSources[index];
      // Never use a base64 payload as an ArkUI key, or remount its siblings.
      revisions.push(keep ? this.imageRevisions[index] : ++this.nextImageRevision);
      const preview = codexInlineFrame(source);
      ratios.push(preview ? preview.ratio : (keep ? (this.imageRatios[index] ?? 0) : 0));
      if (keep && this.failedImages.includes(index)) failures.push(index);
    });
    this.imageRatios = ratios;
    this.failedImages = failures;
    this.priorImageSources = [...this.images];
    this.imageRevisions = revisions;
    this.refreshBlocks();
  }

  private openMessageImage(index: number, resourceIndex: number, event?: ClickEvent): void {
    if (index < 0 || index >= this.images.length) return;
    const candidates = this.resources.filter((item: CodexResource): boolean => this.canPreviewOriginal(item));
    const resource = this.resources[resourceIndex] ?? candidates.find((item: CodexResource): boolean =>
      item.inlineRanges.some(range => range.kind === 'image' && range.imageIndex === index)) ??
      (this.images.length === 1 && candidates.length === 1 ? candidates[0] : undefined);
    if (resource !== undefined && this.canPreviewOriginal(resource)) {
      this.onOpenResource(resource, true, event);
    } else {
      this.onOpenImage(this.images[index], event);
    }
  }

  private canPreviewOriginal(resource: CodexResource): boolean {
    return codexPreviewKind(resource) === 'image' && (canTransferCodexResource(resource) || hasCodexPreviewProtocol(resource));
  }

  private rememberImageShape(index: number, source: string, width: number, height: number): void {
    if (width <= 0 || height <= 0 || this.images[index] !== source) return;
    const ratio = width / height;
    if (!Number.isFinite(ratio) || Math.abs((this.imageRatios[index] ?? 0) - ratio) < 0.01) return;
    const next = [...this.imageRatios];
    next[index] = ratio;
    this.imageRatios = next;
  }

  private thumbnailHeight(index: number): number {
    const ratio = this.imageRatios[index] ?? 0;
    return ratio > 0 ? Math.round(Math.max(90, Math.min(this.imageHeight,
      (Math.min(455, this.contentWidth || 340) - 10) / ratio))) : Math.min(this.imageHeight, 170);
  }

  private attachmentSize(size: number): string {
    if (size < 1024) return `${size} B`;
    if (size < 1048576) return `${(size / 1024).toFixed(0)} KB`;
    return `${(size / 1048576).toFixed(1)} MB`;
  }

  @Builder
  messageThumbnail(index: number, source: string, caption: string, resourceIndex: number) {
    if (this.failedImages.includes(index)) {
      Button(`${caption || '图片'} · 点击查看原图`)
        .fontSize(11).fontColor('#FFB54708').backgroundColor('#FFFFF7ED')
        .onClick((event: ClickEvent) => this.openMessageImage(index, resourceIndex, event))
    } else {
      Column({ space: 0 }) {
        Stack() {
          if (source.startsWith('starly-frame:')) {
            CodexInlinePreview({ threadId: this.threadId, source: source })
          } else {
            Image(source).width('100%').height('100%').objectFit(ImageFit.Contain)
              .onComplete((event): void => {
                if (event) this.rememberImageShape(index, source, event.width, event.height);
              })
              .onError((): void => {
                if (this.images[index] === source && !this.failedImages.includes(index)) {
                  this.failedImages = [...this.failedImages, index];
                }
              })
          }
        }
        .width('100%')
        .height(this.thumbnailHeight(index))
        .backgroundColor('#FFF7F8FC')
        .borderRadius(10).clip(true)
        .scale({ x: this.pressedImageIndex === index ? 0.975 : 1, y: this.pressedImageIndex === index ? 0.975 : 1 })
        .animation(codexPressTiming(this.pressedImageIndex === index))
        .onTouch((event: TouchEvent): void => {
          if (event.type === TouchType.Down) this.pressedImageIndex = index;
          else if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.pressedImageIndex = -1;
        })
        .accessibilityText(caption || '图片，点击放大')
        Row({ space: 5 }) {
          Image($r('app.media.codex_execution_image')).width(15).height(15)
            .supportSvg2(true).colorFilter(codexIconTint('#FF626C80'))
          Text(caption || this.resources[resourceIndex]?.name || '图片预览')
            .layoutWeight(1).fontSize(12).fontColor('#FF515A70').maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
          Text('放大').fontSize(12).fontColor('#FF5651A8')
        }.width('100%').padding({ left: 6, right: 6, top: 6, bottom: 5 })
      }.width('100%').constraintSize({ maxWidth: 455 }).padding(4)
        .borderRadius(13).backgroundColor(Color.White).border({ width: 1, color: '#FFE1E5ED' })
        .accessibilityText((caption || '图片预览') + '，点击放大')
        .onClick((event: ClickEvent) => this.openMessageImage(index, resourceIndex, event))
    }
  }

  private codeSpanColor(kind: string): string {
    if (kind === 'code_keyword') return '#FF6941C6';
    if (kind === 'code_string') return '#FF067647';
    if (kind === 'code_comment') return '#FF98A2B3';
    if (kind === 'code_number') return '#FFB54708';
    return '#FF344054';
  }

  private async copyCode(text: string, description: string = '代码'): Promise<void> {
    try {
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, text);
      const property = data.getProperty();
      property.shareOption = pasteboard.ShareOption.LOCALDEVICE;
      data.setProperty(property);
      await pasteboard.getSystemPasteboard().setData(data);
      this.getUIContext().getPromptAction().showToast({ message: `${description}已复制` });
    } catch (_error) {
      try {
        this.getUIContext().getPromptAction().showToast({ message: '复制失败，请长按选择文本' });
      } catch (_toastError) {}
    }
  }

  @Builder
  visualization(resource: CodexResource) {
    Column({ space: 0 }) {
      Row({ space: 8 }) {
        Text('▦').fontSize(18).fontColor('#FF175CD3')
        Column({ space: 2 }) {
          Text(resource.title || '交互预览').fontSize(12).fontWeight(FontWeight.Medium)
            .fontColor('#FF344054').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text('隔离运行，不访问网络或设备文件').fontSize(9).fontColor('#FF667085')
          if (resource.unavailableReason.length > 0) {
            Text(codexResourceUnavailableText(resource.unavailableReason)).fontSize(10).fontColor('#FFB54708')
          }
        }
        .layoutWeight(1)
        .alignItems(HorizontalAlign.Start)
        if (resource.resourceId.length > 0 && this.visualizationId === resource.resourceId && this.visualizationFragment.length > 0) {
          Button('展开').height(30).fontSize(10).fontColor('#FF175CD3').backgroundColor('#12175CD3')
            .onClick((event: ClickEvent) => this.onExpandVisualization(resource.title, event))
          Button('关闭').height(30).fontSize(10).fontColor('#FF475467').backgroundColor('#FFF2F4F7')
            .onClick(() => this.onCloseVisualization())
        } else if (canTransferCodexResource(resource)) {
          Button(codexResourceAction(resource, this.resourceDownloadingId).label)
            .height(30).fontSize(10).fontColor('#FF175CD3').backgroundColor('#12175CD3')
            .enabled(codexResourceAction(resource, this.resourceDownloadingId).enabled)
            .onClick((event: ClickEvent) => this.onOpenResource(resource, false, event))
        }
      }
      .width('100%')
      .padding({ left: 10, right: 8, top: 8, bottom: 8 })
      if (resource.resourceId.length > 0 && this.visualizationId === resource.resourceId && this.visualizationFragment.length > 0) {
        Column() {
          CodexVisualizationFrame({ fragment: this.visualizationFragment })
        }
        .width('100%')
        .transition(codexFoldTransition())
      }
    }
    .width('100%')
    .backgroundColor('#FFF8FAFC')
    .border({ width: 1, color: '#FFE4E7EC' })
    .borderRadius(12)
    .clip(true)
  }

  @Builder
  inlineSpans(parts: CodexMarkdownSpan[], bold: boolean, table: boolean) {
    ForEach(parts, (span: CodexMarkdownSpan) => {
      Span(span.text)
        .fontWeight(bold || span.kind === 'bold' ? FontWeight.Bold : FontWeight.Regular)
        .fontStyle(span.kind === 'italic' ? FontStyle.Italic : FontStyle.Normal)
        .fontFamily(span.kind === 'code' ? 'monospace' : 'sans-serif')
        .fontColor(span.kind === 'link' ? (!table && this.foreground === '#FFFFFFFF' ? '#FFB2DDFF' : '#FF175CD3') :
          (table || (span.kind === 'code' && this.foreground !== '#FFFFFFFF') ? '#FF344054' : this.foreground))
        .decoration({ type: span.kind === 'strike' ? TextDecorationType.LineThrough :
          (span.kind === 'link' ? TextDecorationType.Underline : TextDecorationType.None) })
        .onClick((event: ClickEvent): void => {
          if (span.resourceIndex >= 0 && span.resourceIndex < this.resources.length) {
            const resource = this.resources[span.resourceIndex];
            this.onOpenResource(resource, this.canPreviewOriginal(resource), event);
          } else if (span.kind !== 'link') {
            // Span owns the click even for plain text interleaved with links.
            this.onBodyTap(event);
          }
        })
    }, (span: CodexMarkdownSpan, index: number): string => `${index}-${span.kind}-${span.resourceIndex}`)
  }

  @Builder
  inlineText(block: CodexMarkdownBlock) {
    Text() {
      this.inlineSpans(parseCodexInline(block.text, block.offset, this.inlineResources), block.kind === 'heading', false)
    }
    .width('100%')
    .fontSize(block.kind === 'heading' ? (block.level <= 2 ? 20 : 17) : (this.transcript ? 15 : 16))
    .fontWeight(block.kind === 'heading' ? FontWeight.Bold : FontWeight.Regular)
    .lineHeight(block.kind === 'heading' ? 28 : (this.transcript ? 25 : 26))
    .fontColor(this.foreground)
    .copyOption(CopyOptions.LocalDevice)
  }

  build() {
    Column({ space: 8 }) {
      ForEach(this.blocks, (block: CodexMarkdownBlock) => {
        if (block.kind === 'visualization' && block.resourceIndex >= 0 &&
          block.resourceIndex < this.resources.length) {
          this.visualization(this.resources[block.resourceIndex])
        } else if (block.kind === 'image') {
          this.messageThumbnail(block.imageIndex, this.images[block.imageIndex], block.text, block.resourceIndex)
        } else if (block.kind === 'code') {
          Column({ space: 0 }) {
            Row() {
              Text(block.language.length > 0 ? block.language : '代码')
                .fontSize(10)
                .fontColor('#FF667085')
              Blank()
              Button('复制')
                .height(29)
                .fontSize(10)
                .fontColor('#FF475467')
                .backgroundColor(Color.Transparent)
                .onClick(() => this.copyCode(block.text))
            }
            .width('100%')
            .padding({ left: 12, right: 5, top: 2, bottom: 2 })
            .backgroundColor('#FFF2F4F7')
            Text() {
              ForEach(highlightCodexCode(block.text.length > 0 ? block.text : ' ', block.language,
                block.key === this.blocks[this.blocks.length - 1]?.key ? this.codeStream : undefined),
                (span: CodexMarkdownSpan, index: number) => {
                  Span(span.text).fontColor(this.codeSpanColor(span.kind))
                }, (_span: CodexMarkdownSpan, index: number): string => `${block.key}-code-${index}`)
            }
              .width('100%')
              .fontFamily('monospace')
              .fontSize(12)
              .lineHeight(20)
              .fontColor('#FF344054')
              .padding(12)
              .copyOption(CopyOptions.LocalDevice)
          }
          .width('100%')
          .backgroundColor('#FFF8F9FA')
          .border({ width: 1, color: '#FFE4E7EC' })
          .borderRadius(12)
          .clip(true)
        } else if (block.kind === 'table') {
          Column({ space: 0 }) {
            Row() {
              Text('表格 · 左右滑动查看')
                .fontSize(10)
                .fontColor('#FF667085')
              Blank()
              Button('复制')
                .height(29)
                .fontSize(10)
                .fontColor('#FF475467')
                .backgroundColor(Color.Transparent)
                .onClick(() => this.copyCode(block.text, '表格'))
            }
            .width('100%')
            .padding({ left: 10, right: 5 })
            .backgroundColor('#FFF2F4F7')
            Scroll() {
              Column() {
                ForEach(block.tableRows, (row: CodexMarkdownTableRow) => {
                  Row() {
                    ForEach(row.spans, (parts: CodexMarkdownSpan[]) => {
                      Text() {
                        this.inlineSpans(parts, row.header, true)
                      }
                        .width(128)
                        .fontSize(12)
                        .lineHeight(19)
                        .fontColor('#FF344054')
                        .padding(8)
                        .copyOption(CopyOptions.LocalDevice)
                    }, (_parts: CodexMarkdownSpan[], index: number): string => `${row.key}-${index}`)
                  }
                  .width('100%')
                  .alignItems(VerticalAlign.Top)
                  .backgroundColor(row.header ? '#FFF9FAFB' : '#FFFFFFFF')
                  .border({ width: { bottom: 1 }, color: '#FFE4E7EC' })
                }, (row: CodexMarkdownTableRow): string => row.key)
              }
              .width(block.tableWidth)
            }
            .width('100%')
            .scrollable(ScrollDirection.Horizontal)
            .scrollBar(BarState.Auto)
          }
          .width('100%')
          .border({ width: 1, color: '#FFE4E7EC' })
          .borderRadius(12)
          .clip(true)
        } else if (block.kind === 'list' || block.kind === 'listContinuation') {
          Row({ space: 6 }) {
            Text(block.marker)
              .width(26)
              .fontSize(this.transcript ? 15 : 16)
              .lineHeight(this.transcript ? 25 : 26)
              .textAlign(TextAlign.End)
              .fontColor(this.foreground)
            Column() { this.inlineText(block) }
              .layoutWeight(1)
          }
          .width('100%')
          .padding({ left: block.level * 12 })
          .alignItems(VerticalAlign.Top)
        } else if (block.kind === 'quote') {
          Row() {
            Column() { this.inlineText(block) }
              .layoutWeight(1)
              .padding({ left: 10 })
              .border({ width: { left: 3 }, color: '#FFD0D5DD' })
          }
          .width('100%')
        } else if (block.kind === 'divider') {
          Divider().color('#FFE4E7EC').strokeWidth(1)
        } else {
          this.inlineText(block)
        }
      }, (block: CodexMarkdownBlock): string => block.key)
      ForEach(this.images, (source: string, index: number) => {
        if (!this.consumedImages.includes(index)) {
          this.messageThumbnail(index, source, '', -1)
        }
      }, (_source: string, index: number): string => `fallback-image-${index}-${this.imageRevisions[index]}`)
      ForEach(this.resources, (resource: CodexResource, index: number) => {
        if (!this.consumedResources.includes(index) && resource.kind === 'visualization') {
          this.visualization(resource)
        } else if (this.transcript && this.threadId.length > 0 && this.images.length === 0 &&
          !this.consumedResources.includes(index) && resource.hasThumbnail && this.canPreviewOriginal(resource)) {
          CodexTranscriptCard({ title: resource.title || resource.name || '图片', browser: false,
            resource: resource, threadId: this.threadId, caption: '查看原图',
            onOpen: (event: ClickEvent): void => this.onOpenResource(resource, true, event) })
        } else if (this.transcript && !this.consumedResources.includes(index) && resource.kind === 'web') {
          CodexTranscriptCard({ title: resource.title || resource.url,
            onOpen: (event: ClickEvent): void => this.onOpenResource(resource, false, event) })
        } else if ((!this.indexedAttachments || !isCodexTurnArtifact(resource)) &&
          (!this.consumedResources.includes(index) || resource.unavailableReason.length > 0 ||
          resource.previewUnavailableReason.length > 0) && resource.kind !== 'inlineImage' &&
          resource.kind !== 'visualization') {
          CodexAttachmentChip({
            resource: resource, activeId: this.resourceDownloadingId,
            onOpen: (event: ClickEvent): void => this.onOpenResource(resource, this.canPreviewOriginal(resource), event)
          })
        }
      }, (resource: CodexResource, index: number): string =>
        `fallback-resource-${codexMarkdownResourceKey(resource, index)}`)
    }
    .width(this.widthLimit > 0 ? this.widthLimit : '100%')
    .alignItems(HorizontalAlign.Start)
    .onAreaChange((_previous: Area, next: Area): void => {
      const width = Math.round(Number(next.width));
      if (width > 0 && width !== this.contentWidth) this.contentWidth = width;
    })
  }
}

@Component
export struct CodexStreamingMarkdown {
  @ObjectLink stream: CodexTimelineText;
  @Prop transcript: boolean = false;
  @Prop foreground: string = '#FF343D50';
  onBodyTap: (event: ClickEvent) => void = (_event: ClickEvent): void => {};

  build() {
    CodexMarkdownView({ source: this.stream.pending ? visibleCodexStreamText(this.stream.text) : this.stream.text,
      streaming: true, messageRole: 'assistant', foreground: this.foreground,
      transcript: this.transcript, onBodyTap: this.onBodyTap })
  }
}
