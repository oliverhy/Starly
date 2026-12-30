import { CodexSourceLine, CodexSourcePreview } from '../model/CodexSourcePreview';
import { codexIconTint } from './CodexIconTint';

@Component
export struct CodexSourceViewer {
  @Prop name: string = '';
  @Prop @Watch('onPreviewChanged') preview: CodexSourcePreview = new CodexSourcePreview();
  @Prop compact: boolean = false;
  onSave: () => void = (): void => {};
  onClose: () => void = (): void => {};
  onPage: (line: number) => void = (_line: number): void => {};
  onQuote: (line: number, text: string) => void = (_line: number, _text: string): void => {};
  @State private marked: number = 0;
  @State private highlight: boolean = true;
  private scroller: Scroller = new Scroller();
  private scrollTimer: number = -1;

  private onPreviewChanged(): void {
    this.marked = 0;
    if (this.scrollTimer >= 0) clearTimeout(this.scrollTimer);
    const index = this.preview.lines.findIndex((row: CodexSourceLine): boolean => row.number === this.preview.targetLine);
    this.scrollTimer = setTimeout((): void => {
      this.scrollTimer = -1;
      try { this.scroller.scrollToIndex(Math.max(0, index), false, ScrollAlign.CENTER); } catch (_error) {}
    }, 48);
  }

  aboutToAppear(): void { this.onPreviewChanged(); }

  aboutToDisappear(): void { if (this.scrollTimer >= 0) clearTimeout(this.scrollTimer); }

  @Builder
  tab(label: string, highlight: boolean) {
    Button(label, { type: ButtonType.Normal })
      .layoutWeight(1).height(34).fontSize(14)
      .fontColor(this.highlight === highlight ? '#FF202637' : '#FF626C80')
      .backgroundColor(this.highlight === highlight ? Color.White : Color.Transparent).borderRadius(9)
      .onClick(() => { this.highlight = highlight; })
  }

  build() {
    Column({ space: 0 }) {
      if (this.compact) {
        Row().width(34).height(4).borderRadius(2).backgroundColor('#FFC1C6D3').margin({ top: 8 })
      }
      Row() {
        Text('文件查看').fontSize(14).fontColor('#FF626C80').layoutWeight(1)
        Button({ type: ButtonType.Normal }) {
          Image($r('app.media.codex_viewer_close')).width(18).height(18)
            .supportSvg2(true).colorFilter(codexIconTint('#FF566176'))
        }.width(40).height(36).borderRadius(10).padding(0).backgroundColor(Color.Transparent)
        .accessibilityText('关闭文件').onClick(() => this.onClose())
      }.width('100%').padding({ left: 16, right: 8, top: this.compact ? 2 : 8, bottom: 4 })
      Divider().color('#FFE1E5ED')
      Row({ space: 9 }) {
        Image($r('app.media.codex_execution_file')).width(33).height(33).padding(7)
          .supportSvg2(true).colorFilter(codexIconTint('#FF645CAD'))
          .backgroundColor('#FFEFEDFC').borderRadius(9).accessibilityLevel('no')
        Column({ space: 1 }) {
          Text(this.name || '附件').fontSize(16).fontWeight(FontWeight.Medium).fontColor('#FF202637')
            .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text('任务附件 · 只读').fontSize(12).fontColor('#FF626C80')
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Button('保存').height(34).fontSize(13).fontColor('#FF5651A8').backgroundColor('#FFEFEDFC')
          .accessibilityText('保存原始文件').onClick(() => this.onSave())
      }.width('100%').padding(14)
      if (this.preview.unifiedDiff) {
        Row({ space: 2 }) { this.tab('改动对比', true); this.tab('原始补丁', false) }
          .width('92%').padding(3).borderRadius(10).backgroundColor('#FFECEEF5').margin({ bottom: 8 })
      }
      if (this.preview.error.length > 0 || !this.preview.found) {
        Text(this.preview.error || '原文件中没有引用的目标行，可保存后核对原文。')
          .width('100%').fontSize(13).fontColor('#FF8A5312').padding({ left: 14, right: 14, bottom: 8 })
      }
      if (this.preview.hasBefore || this.preview.hasAfter) {
        Row({ space: 4 }) {
          Text('分段预览').layoutWeight(1).fontSize(12).fontColor('#FF626C80')
          Button('上一段').height(32).fontSize(12).enabled(this.preview.hasBefore)
            .fontColor('#FF5651A8').backgroundColor('#FFEFEDFC')
            .onClick(() => this.onPage(Math.max(1, this.preview.lines[0].number - 41)))
          Button('下一段').height(32).fontSize(12).enabled(this.preview.hasAfter)
            .fontColor('#FF5651A8').backgroundColor('#FFEFEDFC')
            .onClick(() => this.onPage(this.preview.lines[this.preview.lines.length - 1].number + 41))
        }.width('100%').padding({ left: 14, right: 14, bottom: 4 })
      }
      List({ space: 0, scroller: this.scroller }) {
        ForEach(this.preview.lines, (line: CodexSourceLine) => {
          ListItem() {
            Row({ space: 6 }) {
              Text(`${line.number}`).width(48).textAlign(TextAlign.End).fontFamily('monospace')
                .fontSize(12).fontColor(this.marked === line.number ? '#FF225DBA' : '#FF737989')
              Text(line.text || ' ').layoutWeight(1).fontFamily('monospace').fontSize(13).lineHeight(20)
                .fontColor('#FF343D50').copyOption(CopyOptions.LocalDevice)
            }.width('100%').padding({ top: 2, bottom: 2, right: 7 }).alignItems(VerticalAlign.Top)
            .backgroundColor(this.marked === line.number ? '#FFDCEBFF' :
              this.highlight && line.change === 'add' ? '#FFE8F5EE' :
              (this.highlight && line.change === 'remove' ? '#FFFCECEF' :
                (line.number === this.preview.targetLine ? '#FFF1EFFA' : Color.White)))
            .onClick(() => {
              this.getUIContext().animateTo({ duration: 165, curve: Curve.EaseOut }, () => {
                this.marked = this.marked === line.number ? 0 : line.number;
              });
            })
          }
        }, (line: CodexSourceLine): string => JSON.stringify([line.number, line.text, line.change]))
      }.width('92%').layoutWeight(1).border({ width: 1, color: '#FFE1E5ED' }).borderRadius(9).clip(true)
        .backgroundColor(Color.White).scrollBar(BarState.Auto)
      Row({ space: 8 }) {
        Text(this.marked > 0 ? '只加入草稿，不会发送' : '只读预览 · 点选一行可引用到对话')
          .layoutWeight(1).fontSize(12).fontColor('#FF626C80')
        if (this.marked > 0) {
          Button('引用第 ' + this.marked + ' 行').height(34).fontSize(13).backgroundColor('#FF2563C5')
            .onClick(() => {
              const row = this.preview.lines.find((line: CodexSourceLine): boolean => line.number === this.marked);
              if (row) this.onQuote(row.number, row.text);
            })
        }
      }.width('100%').height(52).padding({ left: 14, right: 14 })
    }.width('100%').height('100%').backgroundColor('#FFFAFBFE')
  }
}
