import { common } from '@kit.AbilityKit';
import { AnimatorResult } from '@kit.ArkUI';
import { CODEX_PROCESSING_LABEL, CODEX_PROCESSING_PERIOD,
  codexProcessingDot, codexProcessingSweepCenter } from '../model/CodexProcessingMotion';

const BASE: string = '#555E73';
const LIGHT: string = '#8050C8';
const STAR: string = '#6652A2';
const TEXT_X: number = 34;

@Component
export struct CodexProcessingIndicator {
  @Prop label: string = CODEX_PROCESSING_LABEL;
  @StorageProp('starlyAppForeground') @Watch('syncAnimation') private appForeground: boolean = true;
  @State private canvasPainted: boolean = false;
  @State private rowHeight: number = 24;
  @State private rowWidth: number = 138;
  private fontSize: number = 12;
  private ctx: CanvasRenderingContext2D = new CanvasRenderingContext2D(new RenderingContextSettings(true));
  private animator: AnimatorResult | undefined = undefined;
  private canvasReady: boolean = false;
  private rowVisible: boolean = false;
  private measuredTextWidth: number = 0;

  aboutToAppear(): void {
    const host = this.getUIContext().getHostContext() as common.UIAbilityContext;
    const fontScale = host?.config?.fontSizeScale ?? 1;
    this.fontSize = 12 * Math.max(1, Math.min(2, fontScale));
    this.rowHeight = Math.max(24, this.fontSize + 8);
  }

  aboutToDisappear(): void {
    this.canvasReady = false;
    this.rowVisible = false;
    this.stopAnimation();
  }

  private setupCanvas(): void {
    this.ctx.font = `normal 500 ${this.fontSize}vp sans-serif`;
    this.ctx.textAlign = 'left';
    this.ctx.textBaseline = 'middle';
    this.measuredTextWidth = this.ctx.measureText(this.label ?? CODEX_PROCESSING_LABEL).width;
    this.canvasReady = this.measuredTextWidth > 0;
    if (!this.canvasReady) return;
    this.rowWidth = Math.ceil(TEXT_X + this.measuredTextWidth + 3);
    this.paint(0);
    this.canvasPainted = true;
    this.syncAnimation();
  }

  private syncAnimation(): void {
    if (!this.canvasReady || !this.rowVisible || !this.appForeground) {
      this.stopAnimation();
      return;
    }
    if (this.animator !== undefined) return;
    try {
      const animation = this.getUIContext().createAnimator({
        duration: CODEX_PROCESSING_PERIOD, easing: 'linear', delay: 0, fill: 'none',
        direction: 'normal', iterations: -1, begin: 0, end: 1
      });
      this.animator = animation;
      animation.onFrame = (progress: number): void => {
        if (this.animator === animation && this.canvasReady && this.rowVisible && this.appForeground) {
          this.paint(progress);
        }
      };
      animation.play();
    } catch (_error) {
      this.stopAnimation();
      this.paint(0);
    }
  }

  private stopAnimation(): void {
    const animation = this.animator;
    this.animator = undefined;
    if (animation === undefined) return;
    animation.onFrame = (_progress: number): void => {};
    try { animation.finish(); } catch (_error) {}
  }

  private paint(progress: number): void {
    const width = this.measuredTextWidth;
    const centerY = this.rowHeight * 0.5;
    const elapsed = progress * CODEX_PROCESSING_PERIOD;
    this.ctx.clearRect(0, 0, Math.ceil(TEXT_X + width + 4), this.rowHeight);
    for (let i = 0; i < 3; i++) {
      const dot = codexProcessingDot(elapsed, i);
      this.ctx.save();
      this.ctx.translate(7 + i * 8, centerY - dot.lift);
      this.ctx.scale(dot.scaleX, dot.scaleY);
      this.ctx.globalAlpha = dot.opacity;
      this.ctx.fillStyle = STAR;
      this.ctx.beginPath();
      this.ctx.arc(0, 0, 2.5, 0, Math.PI * 2);
      this.ctx.fill();
      this.ctx.restore();
    }
    this.ctx.fillStyle = BASE;
    const halfBand = width * 0.235;
    const x = codexProcessingSweepCenter(progress, width);
    if (x + halfBand > 0 && x - halfBand < width) {
      const sheen = this.ctx.createLinearGradient(TEXT_X + x - halfBand, 0, TEXT_X + x + halfBand, 0);
      sheen.addColorStop(0, BASE);
      sheen.addColorStop(0.50, LIGHT);
      sheen.addColorStop(1, BASE);
      this.ctx.fillStyle = sheen;
    }
    this.ctx.fillText(this.label ?? CODEX_PROCESSING_LABEL, TEXT_X, centerY);
  }

  build() {
    Stack({ alignContent: Alignment.Start }) {
      if (!this.canvasPainted) {
        Text('···  ' + this.label).fontSize(12).fontColor(BASE).accessibilityLevel('no')
      }
      Canvas(this.ctx).width('100%').height(this.rowHeight)
        .onReady((): void => this.setupCanvas())
        .accessibilityLevel('no')
    }
    .width(this.rowWidth).height(this.rowHeight)
    .hitTestBehavior(HitTestMode.None)
    .accessibilityGroup(true).accessibilityText(this.label)
    .onVisibleAreaChange([0], (visible: boolean, ratio: number): void => {
      this.rowVisible = visible && ratio > 0;
      this.syncAnimation();
    })
  }
}
