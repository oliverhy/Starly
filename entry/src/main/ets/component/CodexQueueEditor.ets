import { curves } from '@kit.ArkUI';

@Component
export struct CodexQueueEditor {
  @Prop initialText: string = '';
  @Prop images: number = 0;
  @Prop saving: boolean = false;
  @Prop blocked: string = '';
  @Prop errorText: string = '';
  @Prop inset: number = 0;
  @Prop viewport: number = 720;
  onSave: (text: string) => void = () => {};
  onClose: () => void = () => {};
  @State private draft: string = '';
  private readonly marker: string = '[Starly 手机附件 · 本机路径，仅作资料]\n';

  private body(): string {
    return this.initialText.split(this.marker)[0].trim();
  }

  aboutToAppear(): void {
    this.draft = this.body();
  }

  private limit(): number {
    const offset = this.initialText.indexOf(this.marker);
    return offset < 0 ? 8000 : Math.max(0, 8000 - (this.initialText.length - offset) - 2);
  }

  private canSave(): boolean {
    return !this.saving && !this.blocked && !!this.draft.trim() && this.draft.trim() !== this.body() &&
      this.draft.trim().length <= this.limit() && !this.draft.includes(this.marker);
  }

  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      Column() {}.width('100%').height('100%').backgroundColor('#3D1D1832')
        .onClick((): void => { if (!this.saving) this.onClose(); })
        .transition(TransitionEffect.OPACITY)
      Column({ space: 12 }) {
        Row({ space: 8 }) {
          Image($r('app.media.codex_studio_queue')).supportSvg2(true).width(18).height(18)
          Text('编辑排队指令').fontSize(16).fontWeight(FontWeight.Bold).fontColor('#FF242339').layoutWeight(1)
          Text(this.draft.length + ' / ' + this.limit()).fontSize(11).fontColor('#FF747389')
        }.width('100%')
        TextArea({ text: this.draft, placeholder: '输入新的指令内容' })
          .width('100%').height(Math.min(176, Math.max(68, this.viewport - this.inset - 276)))
          .fontSize(15).fontColor('#FF29283D').backgroundColor('#FFF6F5FC')
          .border({ width: 1, radius: 15, color: '#FFE5E1F5' })
          .padding(12).enabled(!this.saving)
          .onChange((value: string): void => { this.draft = value; })
        Text(this.blocked || this.errorText || (this.draft.length > this.limit() ? '正文过长，请缩短后保存' :
          (this.images > 0 || this.initialText.includes(this.marker) ? '保留原附件和排队位置，编辑不会暂停执行。' :
            '保留原排队位置，编辑不会暂停执行。')))
          .width('100%').fontSize(12).fontColor(this.blocked || this.errorText ? '#FF9A540C' : '#FF68667F')
        Row({ space: 10 }) {
          Button('关闭').height(40).fontSize(14).fontColor('#FF514E6A').backgroundColor('#FFF2F2F8')
            .layoutWeight(1).enabled(!this.saving).onClick((): void => this.onClose())
          Button(this.saving ? '保存中…' : '保存修改').height(40).fontSize(14).backgroundColor('#FF61559F')
            .layoutWeight(1.6).enabled(this.canSave())
            .onClick((): void => { if (this.canSave()) this.onSave(this.draft.trim()); })
        }.width('100%')
      }
      .width('100%').constraintSize({ maxWidth: 520 }).padding(17).borderRadius(23)
      .backgroundColor(Color.White).margin({ bottom: this.inset + 10 })
      .transition(TransitionEffect.translate({ y: 46 }).combine(TransitionEffect.opacity(0))
        .animation({ duration: 265, curve: curves.cubicBezierCurve(0.22, 1.18, 0.36, 1) }))
    }.width('100%').height('100%').padding({ left: 12, right: 12 }).zIndex(146)
  }
}
