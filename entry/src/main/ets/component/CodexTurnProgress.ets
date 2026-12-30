import { transcriptElapsed } from '../model/CodexTranscript';

// Keep the clock independent of the animated glyphs and the virtual list.
@Component
export struct CodexTurnProgress {
  @Prop @Watch('syncTimer') startedAt: number = 0;
  @StorageProp('starlyAppForeground') @Watch('syncTimer') private foreground: boolean = true;
  @State private now: number = Date.now();
  private timer: number = -1;
  private visible: boolean = false;

  aboutToDisappear(): void {
    this.visible = false;
    this.syncTimer();
  }

  private syncTimer(): void {
    if (this.timer >= 0) clearInterval(this.timer);
    this.timer = -1;
    if (!this.foreground || !this.visible || !this.startedAt) return;
    this.now = Date.now();
    this.timer = setInterval((): void => { this.now = Date.now(); }, 1000);
  }

  build() {
    Text(transcriptElapsed(this.startedAt, this.now)).fontSize(12).fontColor('#FF737C8D')
      .fontFeature('"tnum" 1').maxLines(1).flexShrink(1)
      .onVisibleAreaChange([0], (visible: boolean, ratio: number): void => {
        this.visible = visible && ratio > 0;
        this.syncTimer();
      })
  }
}
