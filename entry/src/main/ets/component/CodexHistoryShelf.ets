import { curves } from '@kit.ArkUI';
import { codexPressTiming, codexNavigationTransition } from './CodexChatMotion';

const INK = '#FF523C8D';
const QUIET = '#FF62577C';
const STROKE = '#FFE8E0F1';
const FIELD = '#FFFAF8FD';
const SUCCESS = '#FF35634E';

@Component
export struct CodexHistoryShelf {
  @Prop loading: boolean = false;
  @Prop armed: boolean = false;
  @Prop error: string = '';
  @Prop available: boolean = true;
  @Prop exhausted: boolean = false;
  @Prop count: number = 0;
  @Prop day: string = '';
  onLoad: () => void = (): void => {};
  onSeam: () => void = (): void => {};
  @State private pressed: boolean = false;

  build() {
    Button({ type: ButtonType.Normal, stateEffect: false }) {
      if (this.count > 0 && !this.loading && !this.armed) {
        Row({ space: 6 }) {
          Image($r('app.media.codex_history_loaded')).width(15).height(15)
            .supportSvg2(true).accessibilityLevel('no')
          Text('已载入 ' + this.count + ' 条对话')
            .fontSize(12).fontWeight(FontWeight.Medium).fontColor(SUCCESS).maxLines(1)
          Text('查看').fontSize(12).fontColor(INK)
        }.transition(codexNavigationTransition(true))
      } else {
        Row({ space: 6 }) {
          Image($r('app.media.codex_history_stack')).width(15).height(15)
            .supportSvg2(true).accessibilityLevel('no')
          Text(this.loading ? '正在读取更早记录…' :
            (this.exhausted ? '已到最早记录' : !this.available ? '电脑未连接' :
              this.armed ? '松手加载' : this.error ? '读取未完成 · 再下拉重试' : '再下拉加载更早记录'))
            .fontSize(12).fontWeight(FontWeight.Medium)
            .fontColor(this.available ? INK : QUIET).maxLines(1)
        }
      }
    }
    .height(36).padding({ left: 12, right: 12 })
    .backgroundColor(this.armed ? '#FFF3EDFF' : FIELD)
    .border({ width: 1, radius: 18, color: STROKE }).borderRadius(18)
    .scale({ x: this.pressed ? 0.94 : 1, y: this.pressed ? 0.94 : 1 })
    .animation(codexPressTiming(this.pressed))
    .enabled(!this.loading && (this.count > 0 || (this.available && !this.exhausted)))
    .accessibilityDescription(this.loading ? '正在加载，请稍候' : this.armed ? '松手加载' : this.count > 0 ?
      (this.day ? this.day + '，' : '') + '查看本次加载的 ' + this.count + ' 条对话' :
      this.error || '再次向下拉，或点按加载最多 15 条更早的对话')
    .onTouch((event: TouchEvent): void => {
      if (event.type === TouchType.Down && !this.loading) this.pressed = true;
      if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.pressed = false;
    })
    .onClick((): void => {
      if (this.loading || this.armed) return;
      if (this.count > 0) this.onSeam();
      else if (this.available && !this.exhausted) this.onLoad();
    })
  }
}

@Component
export struct CodexNewMessagePill {
  @Prop @Watch('animateCount') count: number = 0;
  @Prop @Watch('jumpChanged') jumping: boolean = false;
  onJump: () => void = () => {};
  @State private pressed: boolean = false;
  @State private numberScale: number = 1;
  @State private spinAngle: number = 0;
  @State private arrowY: number = 0;

  aboutToAppear(): void {
    if (this.jumping) this.jumpChanged();
    else this.getUIContext().keyframeAnimateTo({}, [
      { duration: 90, event: (): void => { this.arrowY = -5; } },
      { duration: 231, curve: Curve.EaseOut, event: (): void => { this.arrowY = 2; } },
      { duration: 104, event: (): void => { this.arrowY = 0; } }
    ]);
  }

  private jumpChanged(): void {
    this.arrowY = this.jumping ? -2 : 0;
    this.spinAngle = 0;
    if (!this.jumping) return;
    // Keep the two transforms on the render side while the lazy list
    // mounts the tail. Three pulses cover the bounded jump + retry.
    this.getUIContext().animateTo({ duration: 1680, curve: Curve.Linear }, (): void => {
      this.spinAngle = 720;
    });
    this.getUIContext().keyframeAnimateTo({ iterations: 3 }, [
      { duration: 280, curve: Curve.EaseInOut, event: (): void => { this.arrowY = 3; } },
      { duration: 280, curve: Curve.EaseInOut, event: (): void => { this.arrowY = -2; } }
    ]);
  }

  private animateCount(): void {
    if (this.count <= 0 || this.jumping) return;
    this.numberScale = 0.88;
    this.getUIContext().keyframeAnimateTo({}, [
      { duration: 147, curve: Curve.EaseOut, event: (): void => { this.numberScale = 1.15; } },
      { duration: 173, curve: Curve.EaseOut, event: (): void => { this.numberScale = 1; } }
    ]);
  }

  private openCount(): boolean {
    return this.count > 0 && !this.jumping;
  }

  build() {
    Button({ type: ButtonType.Normal, stateEffect: false }) {
      Stack({ alignContent: Alignment.End }) {
        if (this.openCount()) {
          Row({ space: 7 }) {
            Stack() {
              ForEach([Math.min(this.count, 100)], (value: number) => {
                Text(value > 99 ? '99+' : String(value))
                  .fontSize(12).fontWeight(FontWeight.Bold).fontColor(INK)
                  .transition(TransitionEffect.asymmetric(
                    TransitionEffect.translate({ y: 16 }).combine(TransitionEffect.opacity(0))
                      .animation({ duration: 274, curve: curves.cubicBezierCurve(0.22, 1.32, 0.36, 1) }),
                    TransitionEffect.translate({ y: -18 }).combine(TransitionEffect.opacity(0))
                      .animation({ duration: 195, curve: Curve.EaseOut })))
              }, (value: number): string => String(value))
            }
            .width(this.count > 99 ? 35 : 26).height(26).flexShrink(0).backgroundColor('#FFEEE6FA').borderRadius(9)
            .clip(true).scale({ x: this.numberScale, y: this.numberScale })
            Text('条新消息').fontSize(13).fontWeight(FontWeight.Medium).fontColor(INK).maxLines(1)
              .height(26).flexShrink(0)
          }.width(this.count > 99 ? 95 : 86).height(30).margin({ right: 41 })
          .transition(TransitionEffect.asymmetric(
            TransitionEffect.opacity(0).combine(TransitionEffect.translate({ x: 6 }))
              .animation({ duration: 295, delay: 66, curve: Curve.EaseOut }),
            TransitionEffect.opacity(0).combine(TransitionEffect.translate({ x: 5 }))
              .animation({ duration: 116, curve: Curve.EaseOut })))
        }
        Stack() {
          Circle().width(40).height(40).fill(Color.Transparent)
            .stroke('#FF9383CB').strokeWidth(2).strokeDashArray([30, 108])
            .strokeLineCap(LineCapStyle.Round).rotate({ angle: this.spinAngle })
            .opacity(this.jumping ? 1 : 0)
          Image($r('app.media.codex_history_latest')).supportSvg2(true).accessibilityLevel('no')
            .width(22).height(22).translate({ y: this.arrowY })
        }.width(44).height(44).borderRadius(22).backgroundColor('#FFFCFAFF')
      }.width('100%').height(44)
    }
    .height(44).padding(0).backgroundColor('#FFFCFAFF')
    .border({ width: 1, radius: 22, color: STROKE }).borderRadius(22)
    .shadow({ radius: 12, color: '#2054468F', offsetY: 3 })
    .width(this.openCount() ? (this.count > 99 ? 146 : 135) : 44)
    .animation({ duration: this.openCount() ? 385 : 235, delay: this.jumping ? 65 : 0,
      curve: curves.cubicBezierCurve(0.22, this.openCount() ? 1.32 : 0.75, 0.36, 1) })
    .scale({ x: this.pressed ? 0.88 : 1, y: this.pressed ? 0.88 : 1, centerX: '85%', centerY: '50%' })
    .animation(codexPressTiming(this.pressed))
    .accessibilityText((this.count > 0 ? this.count + ' 条新消息，' : '') + (this.jumping ? '正在定位' : '回到最新'))
    .onTouch((event: TouchEvent): void => {
      event.stopPropagation();
      if (event.type === TouchType.Down) this.pressed = true;
      if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.pressed = false;
    })
    .onClick((): void => { if (!this.jumping) this.onJump(); })
  }
}
