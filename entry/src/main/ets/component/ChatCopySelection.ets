// Keep one immutable plain-text buffer, even across streaming updates and
// Markdown block boundaries. The native Text handles selection and scrolling.
@Component
export struct ChatCopySelection {
  @Prop text: string = '';
  onDismiss: () => void = (): void => {};
  onConfirm: (value: string) => Promise<boolean> = async (_value: string): Promise<boolean> => false;
  @State private start: number = 0;
  @State private end: number = 0;
  @State private copying: boolean = false;
  private controller: TextController = new TextController();
  private visible: boolean = false;

  aboutToAppear(): void { this.visible = true; }
  aboutToDisappear(): void { this.visible = false; }

  private updateSelection(a: number, b: number): void {
    if (a < 0 || b < 0 || a === b || !Number.isInteger(a) || !Number.isInteger(b)) {
      this.start = this.end = 0;
      return;
    }
    let start = Math.min(a, b, this.text.length);
    let end = Math.min(Math.max(a, b), this.text.length);
    // Native offsets are UTF-16. Do not leave half an emoji on the clipboard.
    if (start < end && this.insidePair(start)) start -= 1;
    if (this.insidePair(end)) end += 1;
    this.start = start;
    this.end = end;
  }

  private insidePair(offset: number): boolean {
    const before = this.text.charCodeAt(offset - 1);
    const after = this.text.charCodeAt(offset);
    return before >= 0xD800 && before <= 0xDBFF && after >= 0xDC00 && after <= 0xDFFF;
  }

  private selectAll(): void {
    this.controller.setTextSelection(0, this.text.length, { menuPolicy: MenuPolicy.HIDE });
    this.updateSelection(0, this.text.length);
  }

  private async copySelected(): Promise<void> {
    if (this.copying || this.start >= this.end) return;
    this.copying = true;
    const copied = await this.onConfirm(this.text.substring(this.start, this.end));
    if (!this.visible) return;
    this.copying = false;
    if (copied) this.onDismiss();
  }

  build() {
    Stack() {
      Column().width('100%').height('100%').backgroundColor('#55202940').onClick(() => this.onDismiss())
      Column({ space: 12 }) {
        Row() {
          Text('选择性复制').fontSize(17).fontWeight(FontWeight.Bold).fontColor('#FF20263A')
          Blank()
          Button('关闭').height(34).fontSize(14).fontColor('#FF525F74').backgroundColor('#FFF2F4F8')
            .onClick(() => this.onDismiss())
        }.width('100%')
        Text('长按选词，拖动两端可跨段选择').width('100%').fontSize(13).fontColor('#FF667085')
        Scroll() {
          Text(this.text, { controller: this.controller })
            .width('100%').fontSize(16).lineHeight(26).fontColor('#FF293249')
            .wordBreak(WordBreak.BREAK_ALL)
            .copyOption(CopyOptions.LocalDevice)
            .textSelectable(TextSelectableMode.SELECTABLE_FOCUSABLE)
            .selectedBackgroundColor('#556A60CC')
            .onTextSelectionChange((a: number, b: number): void => this.updateSelection(a, b))
            .onCopy((): void => { if (this.visible) this.onDismiss(); })
        }.width('100%').layoutWeight(1).align(Alignment.TopStart).scrollBar(BarState.Auto)
          .padding(12).borderRadius(12).backgroundColor('#FFF7F8FB')
        Row({ space: 12 }) {
          Button('全选').height(42).fontSize(14).fontColor('#FF494280').backgroundColor('#FFF0EEFC')
            .onClick(() => this.selectAll())
          Button('复制所选').height(42).layoutWeight(1).fontSize(15).fontWeight(FontWeight.Medium)
            .fontColor(Color.White).backgroundColor('#FF514694')
            .enabled(this.end > this.start && !this.copying)
            .onClick(() => { this.copySelected(); })
        }.width('100%')
      }
      .width('92%').height('76%').constraintSize({ maxWidth: 620, maxHeight: 720 })
      .padding(18).backgroundColor(Color.White).borderRadius(22)
      .shadow({ radius: 28, color: '#23202B4D', offsetY: 8 })
      .transition(TransitionEffect.OPACITY.combine(TransitionEffect.scale({ x: 0.97, y: 0.97 }))
        .animation({ duration: 160, curve: Curve.FastOutSlowIn }))
    }.width('100%').height('100%').zIndex(135)
  }
}
