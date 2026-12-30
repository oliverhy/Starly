import { AnimatorResult } from '@kit.ArkUI';
import { paintCodexTerminal, TERMINAL_PERIOD_MS } from '../model/CodexTerminalMotion';
import { CODEX_CHEVRON_SPRING, codexPressTiming } from './CodexChatMotion';

const EXECUTION_INK = '#FF526076';
const EXECUTION_ACTIVE_INK = '#FF2B5597';
const EXECUTION_WARNING_INK = '#FFB54708';
const EXECUTION_WARNING_WELL = '#FFFFEFDE';
const EXECUTION_TIME_INK = '#FF657289';
const EXECUTION_WELL = '#FFE9EDF3';
const EXECUTION_ACTIVE_WELL = '#FFD9E7FB';
const EXECUTION_ACTIVE_ROW = '#FFEAF1FB';
export const CODEX_EXECUTION_DETAIL_SURFACE = '#FFEEF1F6';
export const CODEX_EXECUTION_DETAIL_LINE = '#FFE2E7EE';
export const CODEX_EXECUTION_SUMMARY_HEIGHT: number = 40;

// The SVG strokes use #526076. Multiply only the RGB channels to retain the
// exact vector geometry and alpha in the quiet, active and warning states.
function executionIconTint(red: number, green: number, blue: number): ColorFilter {
  return new ColorFilter([
    red / 82, 0, 0, 0, 0,
    0, green / 96, 0, 0, 0,
    0, 0, blue / 118, 0, 0,
    0, 0, 0, 1, 0
  ]);
}

const QUIET_ICON = executionIconTint(82, 96, 118);
const ACTIVE_ICON = executionIconTint(43, 85, 151);
const WARNING_ICON = executionIconTint(181, 71, 8);

// Only mounted for a live terminal. Static history rows never own a canvas,
// an animator or a foreground subscription.
@Component
struct CodexRunningTerminal {
  @StorageProp('starlyAppForeground') @Watch('syncMotion') private foreground: boolean = true;
  private ctx: CanvasRenderingContext2D = new CanvasRenderingContext2D(new RenderingContextSettings(true));
  private motion: AnimatorResult | undefined = undefined;
  private ready: boolean = false;
  private visible: boolean = false;

  aboutToDisappear(): void {
    this.ready = false;
    this.visible = false;
    this.stopMotion();
  }

  private stopMotion(): void {
    const motion = this.motion;
    this.motion = undefined;
    if (!motion) return;
    motion.onFrame = (_progress: number): void => {};
    try { motion.finish(); } catch (_error) {}
  }

  private syncMotion(): void {
    if (!this.ready || !this.foreground || !this.visible) {
      this.stopMotion();
      return;
    }
    if (this.motion) return;
    try {
      const motion = this.getUIContext().createAnimator({
        duration: TERMINAL_PERIOD_MS, easing: 'linear', delay: 0, fill: 'none',
        direction: 'normal', iterations: -1, begin: 0, end: 1
      });
      this.motion = motion;
      let lastFrame = -1;
      motion.onFrame = (progress: number): void => {
        if (this.motion !== motion) return;
        const elapsed = progress * TERMINAL_PERIOD_MS;
        const frame = Math.floor(elapsed * 30 / 1000);
        if (frame === lastFrame) return;
        lastFrame = frame;
        paintCodexTerminal(this.ctx, elapsed);
      };
      motion.play();
    } catch (_error) {
      this.stopMotion();
      paintCodexTerminal(this.ctx, 0);
    }
  }

  build() {
    Canvas(this.ctx).width(16).height(16)
      .hitTestBehavior(HitTestMode.None).accessibilityLevel('no')
      .onReady((): void => {
        this.ready = true;
        paintCodexTerminal(this.ctx, 0);
        this.syncMotion();
      })
      .onVisibleAreaChange([0], (shown: boolean, ratio: number): void => {
        this.visible = shown && ratio > 0;
        this.syncMotion();
      })
  }
}

@Component
export struct CodexDisclosureChevron {
  @Prop expanded: boolean = false;
  @Prop compact: boolean = false;
  @Prop pressed: boolean = false;

  build() {
    Stack({ alignContent: Alignment.Center }) {
      Image($r('app.media.codex_execution_chevron'))
        .width(this.compact ? 14 : 17)
        .height(this.compact ? 14 : 17)
        .supportSvg2(true)
        .colorFilter(this.expanded ? ACTIVE_ICON : QUIET_ICON)
        .accessibilityLevel('no')
        .rotate({ z: 1, angle: this.expanded ? 180 : 0 })
        .animation({ duration: 315, curve: CODEX_CHEVRON_SPRING })
    }
    .width(this.compact ? 22 : 26)
    .height(this.compact ? 22 : 26)
    .borderRadius(this.compact ? 6 : 8)
    .backgroundColor(this.expanded ? EXECUTION_ACTIVE_WELL : EXECUTION_WELL)
    .animation({ duration: 160, curve: Curve.Ease })
    .scale({ x: this.pressed ? 0.92 : 1, y: this.pressed ? 0.92 : 1 })
    .animation(codexPressTiming(this.pressed))
  }
}

@Component
export struct CodexExecutionRow {
  @Prop title: string = '';
  @Prop kind: string = 'command';
  @Prop runningTerminal: boolean = false;
  @Prop timestamp: string = '';
  @Prop imageNote: string = '';
  @Prop summary: boolean = false;
  @Prop transcript: boolean = false;
  @Prop disclosure: boolean = false;
  @Prop expanded: boolean = false;
  @Prop failed: boolean = false;
  @Prop failureCount: number = 0;
  @Prop opensImage: boolean = false;
  @Prop hasImagePreview: boolean = false;
  onActivate: (event: ClickEvent) => void = (_event: ClickEvent): void => {};
  @State private pressed: boolean = false;
  @State private hovered: boolean = false;

  private kindIcon(): Resource {
    if (this.failed) return $r('app.media.codex_execution_warning');
    if (this.kind === 'image') return $r('app.media.codex_execution_image');
    if (this.kind === 'file') return $r('app.media.codex_execution_file');
    if (this.transcript) {
      if (this.kind === 'web') return $r('app.media.codex_log_globe');
      if (this.kind === 'browser') return $r('app.media.codex_log_browser');
      return $r('app.media.codex_log_terminal');
    }
    if (this.kind === 'web') return $r('app.media.codex_execution_web');
    return $r('app.media.codex_execution_terminal');
  }

  private titleInk(): string {
    if (this.failed) return EXECUTION_WARNING_INK;
    return this.expanded ? '#FF494486' : EXECUTION_INK;
  }

  private rowSurface(): ResourceColor {
    if (this.pressed) return CODEX_EXECUTION_DETAIL_SURFACE;
    if (this.expanded) return EXECUTION_ACTIVE_ROW;
    return this.hovered ? CODEX_EXECUTION_DETAIL_SURFACE : Color.Transparent;
  }

  private actionDescription(): string {
    if (this.disclosure) return this.expanded ? '已展开，点击收起' : '已收起，点击展开';
    return this.hasImagePreview ? '打开图片预览' : (this.imageNote || '图片不可用');
  }

  private rowAccessibilityText(): string {
    const failure = this.summary && this.failureCount > 0 ? '，' + this.failureCount + ' 条失败' : '';
    return this.title + failure + (this.timestamp.length > 0 ? '，' + this.timestamp : '');
  }

  @Builder
  private executionGlyph(size: number, tint: ColorFilter) {
    if (!this.failed && (this.kind === 'command' || this.kind === 'tool')) {
      if (this.runningTerminal && !this.summary) {
        CodexRunningTerminal()
      } else {
        Image($r('app.media.codex_log_terminal')).width(16).height(16).supportSvg2(true)
          .accessibilityLevel('no')
      }
    } else {
      Image(this.kindIcon()).width(size).height(size).supportSvg2(true)
        .colorFilter(this.failed ? WARNING_ICON : tint).accessibilityLevel('no')
    }
  }

  @Builder
  private transcriptContent() {
    Row({ space: 8 }) {
      this.executionGlyph(16, QUIET_ICON)
      Text(this.title).fontSize(13).lineHeight(21).flexShrink(1)
        .fontColor(this.failed ? EXECUTION_WARNING_INK :
          (this.expanded || this.pressed || this.hovered ? '#FF555960' : '#FF8D8F92'))
      if (this.failureCount > 0) {
        Text(this.failureCount + ' 条失败').fontSize(12).fontColor(EXECUTION_WARNING_INK)
          .flexShrink(0).accessibilityLevel('no')
      }
      if (this.disclosure && (this.summary || this.expanded || this.hovered || this.pressed)) {
        Image($r('app.media.codex_execution_chevron')).width(12).height(12).supportSvg2(true)
          .rotate({ z: 1, angle: this.expanded ? 0 : -90 }).accessibilityLevel('no')
          .animation({ duration: 220, curve: CODEX_CHEVRON_SPRING })
      }
    }.width('100%').constraintSize({ minHeight: 40 }).justifyContent(FlexAlign.Start)
  }

  @Builder
  private summaryContent() {
    Row({ space: 7 }) {
      this.executionGlyph(16, QUIET_ICON)
      Text(this.title)
        .fontSize(14).fontColor(this.titleInk()).flexShrink(1)
        .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
      if (this.failureCount > 0) {
        Text(this.failureCount + ' 条失败')
          .maxLines(1).flexShrink(0).fontSize(11).fontWeight(FontWeight.Medium)
          .fontColor(EXECUTION_WARNING_INK).backgroundColor(EXECUTION_WARNING_WELL)
          .padding({ left: 6, right: 6, top: 2, bottom: 2 }).borderRadius(6)
          .accessibilityLevel('no')
      }
      if (this.disclosure) {
        Image($r('app.media.codex_execution_chevron')).width(14).height(14)
          .supportSvg2(true).accessibilityLevel('no')
          .rotate({ z: 1, angle: this.expanded ? 0 : -90 })
          .animation({ duration: 220, curve: CODEX_CHEVRON_SPRING })
      }
    }
    .width('100%').constraintSize({ minHeight: CODEX_EXECUTION_SUMMARY_HEIGHT })
    .justifyContent(FlexAlign.Start).padding({ left: 2, right: 7, top: 3, bottom: 3 })
    .borderRadius(8)
    .backgroundColor(this.pressed || this.hovered ? '#FFF4F4FA' : Color.Transparent)
    .scale({ x: this.pressed ? 0.985 : 1, y: this.pressed ? 0.985 : 1 })
    .animation(codexPressTiming(this.pressed))
  }

  @Builder
  private rowContent() {
    Row({ space: this.summary ? 9 : 7 }) {
      Stack({ alignContent: Alignment.Center }) {
        this.executionGlyph(15, this.expanded ? ACTIVE_ICON : QUIET_ICON)
      }
      .width(this.summary ? 16 : 15)
      .height(16)

      Column({ space: 2 }) {
        Text(this.title)
          .width('100%')
          .fontSize(this.summary ? 14 : 13)
          .fontWeight(this.summary ? 550 : FontWeight.Regular)
          .fontColor(this.titleInk())
        if (this.imageNote.length > 0) {
          Text(this.imageNote)
            .width('100%')
            .fontSize(11)
            .fontColor(EXECUTION_TIME_INK)
        }
      }
      .layoutWeight(1)
      .alignItems(HorizontalAlign.Start)

      if (this.timestamp.length > 0) {
        Text(this.timestamp)
          .fontSize(12)
          .fontColor(EXECUTION_TIME_INK)
          .maxLines(1)
      }

      Stack({ alignContent: Alignment.Center }) {
        if (this.disclosure) {
          CodexDisclosureChevron({ expanded: this.expanded, compact: !this.summary, pressed: this.pressed })
        } else if (this.hasImagePreview) {
          // This opens the image viewer; it is not a disclosure control.
          Image($r('app.media.codex_execution_chevron'))
            .width(14)
            .height(14)
            .supportSvg2(true)
            .accessibilityLevel('no')
            .rotate({ z: 1, angle: -90 })
        }
      }
      .width(26)
      .height(this.summary ? 26 : 22)
    }
    .width('100%')
    .constraintSize({ minHeight: this.summary ? 48 : 44 })
    .padding({ left: this.summary ? 8 : 6, right: 8, top: this.summary ? 5 : 4, bottom: this.summary ? 5 : 4 })
    .borderRadius(this.summary ? 10 : 8)
    .backgroundColor(this.rowSurface())
    .animation({ duration: 160, curve: Curve.Ease })
    // Only the visual surface squeezes. The Button's hit box stays fixed.
    .scale({ x: this.pressed ? 0.975 : 1, y: this.pressed ? 0.975 : 1 })
    .animation(codexPressTiming(this.pressed))
  }

  build() {
    if (this.disclosure || this.opensImage) {
      Button({ type: ButtonType.Normal, stateEffect: false }) {
        if (this.transcript) {
          this.transcriptContent()
        } else if (this.summary) {
          this.summaryContent()
        } else {
          this.rowContent()
        }
      }
      .width('100%')
      .padding(0)
      .borderRadius(this.summary ? 10 : 8)
      .backgroundColor(Color.Transparent)
      .hoverEffect(HoverEffect.None)
      .onHover((hovered: boolean): void => { this.hovered = hovered; })
      .onTouch((event: TouchEvent): void => {
        if (event.type === TouchType.Down) this.pressed = true;
        else if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.pressed = false;
      })
      .accessibilityText(this.rowAccessibilityText())
      .accessibilityDescription(this.actionDescription())
      .onClick((event: ClickEvent): void => this.onActivate(event))
    } else if (this.transcript) {
      this.transcriptContent()
    } else if (this.summary) {
      this.summaryContent()
    } else {
      this.rowContent()
    }
  }
}
