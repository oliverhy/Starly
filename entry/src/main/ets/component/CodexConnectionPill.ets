import { AnimatorResult } from '@kit.ArkUI';
import { accessibility } from '@kit.AccessibilityKit';
import {
  CODEX_CONNECTION_CANVAS_INSET, CODEX_CONNECTION_CANVAS_SIZE, CODEX_CONNECTION_GLYPH_SIZE,
  CODEX_CONNECTION_LABEL_GAP, CODEX_CONNECTION_LABEL_SIZE, CODEX_CONNECTION_PILL_HEIGHT,
  CODEX_CONNECTION_PILL_PADDING, CODEX_CONNECTION_PILL_WIDTH, CodexConnectionFrame, CodexConnectionMotion,
  codexConnectionFrame, codexConnectionMotion
} from '../model/CodexConnectionMotion';

const GLYPH_CENTER: number = CODEX_CONNECTION_GLYPH_SIZE / 2;
const DEGREE: number = Math.PI / 180;

@Component
export struct CodexConnectionPill {
  @Prop @Watch('onStatusChanged') label: string = '未配对';
  @Prop @Watch('syncMotion') motionAllowed: boolean = true;
  @StorageProp('starlyAppForeground') @Watch('syncMotion') private foreground: boolean = true;
  @StorageProp('starlyConnectionDark') @Watch('redraw') private dark: boolean = false;
  actionLabel: string = '连接状态';
  onOpen: () => void = (): void => {};
  private ctx: CanvasRenderingContext2D = new CanvasRenderingContext2D(new RenderingContextSettings(true));
  private spec: CodexConnectionMotion = codexConnectionMotion('未配对');
  private frame: CodexConnectionFrame = new CodexConnectionFrame();
  private driver: AnimatorResult | undefined = undefined;
  private progress: number = 0;
  private mounted: boolean = false;
  private ready: boolean = false;
  private visible: boolean = false;
  private reduced: boolean = false;
  private observing: boolean = false;
  private onReduceMotionChanged: (enabled: boolean) => void = (enabled: boolean): void => {
    if (!this.mounted || this.reduced === enabled) return;
    this.reduced = enabled;
    this.syncMotion();
  };

  aboutToAppear(): void {
    this.mounted = true;
    this.spec = codexConnectionMotion(this.label);
    try {
      this.reduced = accessibility.isAnimationReduceEnabledSync();
      accessibility.onAnimationReduceStateChange(this.onReduceMotionChanged);
      this.observing = true;
    } catch (_error) {
      // Some device types do not expose the accessibility switch.
    }
  }

  aboutToDisappear(): void {
    this.mounted = false;
    this.ready = false;
    this.visible = false;
    this.stopMotion();
    if (this.observing) {
      this.observing = false;
      try {
        accessibility.offAnimationReduceStateChange(this.onReduceMotionChanged);
      } catch (_error) {}
    }
  }

  private onStatusChanged(): void {
    const next = codexConnectionMotion(this.label);
    if (this.spec.kind === next.kind) return;
    this.stopMotion();
    this.spec = next;
    this.syncMotion();
  }

  private canAnimate(): boolean {
    return this.mounted && this.ready && this.visible && this.foreground && this.motionAllowed && !this.reduced;
  }

  private redraw(): void {
    if (this.ready) this.draw(this.progress, this.driver !== undefined && this.canAnimate());
  }

  private syncMotion(): void {
    if (!this.canAnimate()) {
      this.stopMotion();
      if (this.ready) this.draw(0, false);
      return;
    }
    if (this.driver !== undefined) return;
    this.draw(0, true);
    try {
      const driver = this.getUIContext().createAnimator({
        duration: this.spec.period, easing: 'linear', delay: 0, fill: 'none',
        direction: 'normal', iterations: -1, begin: 0, end: 1
      });
      this.driver = driver;
      driver.onFrame = (progress: number): void => {
        if (this.driver === driver && this.canAnimate()) this.draw(progress, true);
      };
      driver.play();
    } catch (_error) {
      this.stopMotion();
      this.draw(0, false);
    }
  }

  private stopMotion(): void {
    const driver = this.driver;
    this.driver = undefined;
    if (driver === undefined) return;
    driver.onFrame = (_progress: number): void => {};
    try { driver.finish(); } catch (_error) {}
  }

  private arc(x: number, y: number, rx: number, ry: number, angle: number,
    start: number, end: number, alpha: number, scale: number = 1): void {
    if (alpha <= 0) return;
    const c = this.ctx;
    c.save();
    c.translate(x, y);
    c.rotate(angle * DEGREE);
    c.scale(scale, scale);
    c.globalAlpha = alpha;
    c.beginPath();
    c.ellipse(0, 0, rx, ry, 0, start * DEGREE, end * DEGREE);
    c.stroke();
    c.restore();
  }

  private dash(x: number, y: number, width: number, rotation: number, alpha: number,
    scale: number, verticalScale: number = 1): void {
    if (alpha <= 0) return;
    const c = this.ctx;
    c.save();
    c.translate(x, y);
    c.rotate(rotation * DEGREE);
    c.scale(scale, verticalScale);
    c.globalAlpha = alpha;
    c.lineCap = 'round';
    c.beginPath();
    c.moveTo((1 - width) / 2, 0);
    c.lineTo((width - 1) / 2, 0);
    c.stroke();
    c.restore();
  }

  private draw(progress: number, animate: boolean): void {
    this.progress = progress;
    const spec = this.spec;
    const frame = codexConnectionFrame(spec, progress, animate, this.frame);
    const ink = this.dark ? spec.darkInk : spec.lightInk;
    const g = GLYPH_CENTER;
    const c = this.ctx;
    c.clearRect(0, 0, CODEX_CONNECTION_CANVAS_SIZE, CODEX_CONNECTION_CANVAS_SIZE);
    c.save();
    c.translate(CODEX_CONNECTION_CANVAS_INSET, CODEX_CONNECTION_CANVAS_INSET);
    c.fillStyle = ink;
    c.strokeStyle = ink;
    c.lineWidth = 1;
    c.lineCap = 'butt';
    if (spec.kind === 'lan') {
      // 31% ring anchored to the status dot on the original 16 vp monitor.
      this.arc(13.152, 10.64, 1.98, 1.98, 0, 0, 360, frame.alpha, frame.scaleX);
    } else if (spec.kind === 'wan') {
      this.arc(7.44, 7.76, 7.42, 7.26, frame.rotation, -135, -45, frame.alpha);
      this.arc(7.44, 7.76, 7.42, 7.26, frame.rotation, 135, 225, frame.alpha * .45);
    } else if (spec.kind === 'switching') {
      this.dash(g, 8.02, 4.48, 0, frame.trailAlpha, frame.trailScale);
    } else if (spec.kind === 'pc-off' && frame.alpha > 0) {
      c.save();
      c.translate(12.88, 10.64);
      c.scale(frame.scaleX, frame.scaleY);
      c.globalAlpha = frame.alpha;
      c.beginPath();
      c.ellipse(0, 0, 3.36, 2, 0, 0, 2 * Math.PI);
      c.fill();
      c.restore();
    } else if (spec.kind === 'relay-off') {
      this.dash(9.2 - frame.x, 8.18 - frame.y, 4, frame.rotation, frame.alpha, frame.scaleX, frame.scaleY);
      this.dash(9.2 + frame.x, 8.18 + frame.y, 4, frame.rotation, frame.alpha, frame.scaleX, frame.scaleY);
    } else if (spec.kind === 'unpaired') {
      this.arc(g, g, 4.94, 4.94, 0, 0, 360, frame.alpha, frame.scaleX);
    } else if (spec.kind === 'timeout') {
      this.arc(g, g, 6.86, 6.86, frame.rotation, -135, 45, frame.alpha);
    } else if (spec.kind === 'failed') {
      this.arc(g - frame.x, g, 5.74, 5.74, 0, 135, 225, frame.alpha, frame.scaleX);
      this.arc(g + frame.x, g, 5.74, 5.74, 0, -45, 45, frame.alpha, frame.scaleX);
    }
    if (spec.symbol.length > 0) {
      c.globalAlpha = 1;
      c.translate(g + (spec.kind === 'switching' ? frame.x : 0), g);
      if (spec.kind === 'auth' || spec.kind === 'switching') c.scale(frame.scaleX, frame.scaleY);
      c.font = 'normal 700 14vp sans-serif';
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      c.fillText(spec.symbol, 0, 0);
    }
    c.restore();
  }

  @Builder
  baseArtwork(art: Resource) {
    Image(art).width(CODEX_CONNECTION_GLYPH_SIZE).height(CODEX_CONNECTION_GLYPH_SIZE)
      .objectFit(ImageFit.Contain).brightness(this.dark ? 1.65 : 1)
      .accessibilityLevel('no').hitTestBehavior(HitTestMode.None)
  }

  @Builder
  connectionArtwork() {
    if (this.label === '局域网在线') {
      this.baseArtwork($r('app.media.studio_lan_online'))
    } else if (this.label === '公网在线') {
      this.baseArtwork($r('app.media.studio_wan_online'))
    } else if (this.label === '电脑离线') {
      this.baseArtwork($r('app.media.studio_pc_offline'))
    } else if (this.label === '中继未连接') {
      this.baseArtwork($r('app.media.studio_relay_disconnected'))
    }
  }

  build() {
    Button({ type: ButtonType.Normal, stateEffect: false }) {
      // The canvas is wider than the artwork to hold a pulse without
      // clipping. Subtract its inset so the artwork and label stay at the
      // same coordinates as in the approved 108 x 36 capsule.
      Row({ space: CODEX_CONNECTION_LABEL_GAP - CODEX_CONNECTION_CANVAS_INSET }) {
        Stack({ alignContent: Alignment.Center }) {
          this.connectionArtwork()
          Canvas(this.ctx).width(CODEX_CONNECTION_CANVAS_SIZE).height(CODEX_CONNECTION_CANVAS_SIZE)
            .onReady((): void => {
              this.ready = true;
              this.redraw();
              this.syncMotion();
            })
            .accessibilityLevel('no').hitTestBehavior(HitTestMode.None)
        }
        .width(CODEX_CONNECTION_CANVAS_SIZE).height(CODEX_CONNECTION_CANVAS_SIZE)
        .hitTestBehavior(HitTestMode.None)
        Text(this.label)
          .fontSize(CODEX_CONNECTION_LABEL_SIZE).fontWeight(FontWeight.Medium)
          .fontColor(this.dark ? '#F1F4FA' : '#101828').maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .width('100%').height('100%')
      .alignItems(VerticalAlign.Center)
      .padding({ left: CODEX_CONNECTION_PILL_PADDING - CODEX_CONNECTION_CANVAS_INSET,
        right: CODEX_CONNECTION_PILL_PADDING })
    }
    .width(CODEX_CONNECTION_PILL_WIDTH).height(CODEX_CONNECTION_PILL_HEIGHT).padding(0)
    .border({ width: 1, color: this.dark ? '#40516A' : '#D7E1F1' })
    .borderRadius(CODEX_CONNECTION_PILL_HEIGHT / 2)
    .backgroundColor(this.dark ? '#202B3E' : '#FFFFFF')
    .shadow({ radius: 7, color: this.dark ? '#5505101C' : '#153458A8', offsetY: 2 })
    .accessibilityText(this.actionLabel + '：' + this.label)
    .onVisibleAreaChange([0], (shown: boolean, ratio: number): void => {
      this.visible = shown && ratio > 0;
      this.syncMotion();
    })
    .onClick((): void => this.onOpen())
  }
}
