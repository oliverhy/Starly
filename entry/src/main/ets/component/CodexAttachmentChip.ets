import { CodexResource, canReadCodexTextResource, codexResourceAction,
  codexResourceUnavailableText, codexPreviewKind, hasCodexPreviewProtocol } from '../model/CodexModels';
import { codexIconTint } from './CodexIconTint';

@Component
export struct CodexAttachmentChip {
  @Prop resource: CodexResource = new CodexResource();
  @Prop activeId: string = '';
  onOpen: (event: ClickEvent) => void = (_event: ClickEvent): void => {};

  private caption(): string {
    const r = this.resource;
    if (r.unavailableReason && !hasCodexPreviewProtocol(r)) return codexResourceUnavailableText(r.unavailableReason);
    if (['audio','video'].includes(codexPreviewKind(r))) return '点播 · 按需读取';
    if (r.previewUnavailableReason) return '文件信息 · 可另存原件';
    if (r.line > 0) return `第 ${r.line} 行 · 只读`;
    if (canReadCodexTextResource(r)) return '文件预览 · 只读';
    if (r.kind === 'web') return '在当前任务查看网页';
    if (r.size >= 1048576) return `${(r.size / 1048576).toFixed(1)} MB`;
    if (r.size >= 1024) return `${Math.ceil(r.size / 1024)} KB`;
    return r.size > 0 ? `${r.size} B` : '任务附件';
  }

  build() {
    Button({ type: ButtonType.Normal }) {
      Row({ space: 9 }) {
        Image(this.resource.kind === 'web' ? $r('app.media.codex_execution_web') :
          (codexPreviewKind(this.resource) === 'image' ? $r('app.media.codex_execution_image') : $r('app.media.codex_execution_file')))
          .width(33).height(33).padding(7).backgroundColor('#FFEFEDFC').borderRadius(9)
          .supportSvg2(true).colorFilter(codexIconTint('#FF645CAD')).accessibilityLevel('no')
        Column({ space: 2 }) {
          Text(this.resource.title || this.resource.name || '附件').fontSize(14).fontWeight(FontWeight.Medium)
            .maxLines(2).fontColor('#FF202637').textOverflow({ overflow: TextOverflow.Ellipsis })
          Text(this.caption()).fontSize(12).fontColor(this.resource.unavailableReason && !hasCodexPreviewProtocol(this.resource) ?
            '#FF8A5312' : '#FF626C80')
            .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Text(codexResourceAction(this.resource, this.activeId).label).fontSize(13).fontColor('#FF5651A8')
      }.width('100%').padding({ left: 10, right: 10, top: 7, bottom: 7 })
    }.width('100%').constraintSize({ maxWidth: 455, minHeight: 48 }).padding(0)
      .backgroundColor(Color.White).border({ width: 1, color: '#FFE1E5ED' }).borderRadius(11)
      .enabled(codexResourceAction(this.resource, this.activeId).enabled)
      .onClick((event: ClickEvent): void => this.onOpen(event))
  }
}
