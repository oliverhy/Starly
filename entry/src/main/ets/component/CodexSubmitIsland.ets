import { AnimatorResult, curves } from '@kit.ArkUI';
import { CodexQueueDragList } from './CodexQueueDragList';
import { CodexSubmitMotion, CodexSubmitSignal, SubmitPoint, submitFlight, submitLabel,
  IslandEntry, islandActionLabel, islandWidth, islandHeld, submitStep, submitSpring } from '../model/CodexSubmitMotion';
import { ISLAND_WIDTH, ISLAND_HEIGHT, paintSubmitIsland } from '../model/CodexSubmitPaint';

@Component
export struct CodexSubmitIsland {
  @Prop @Watch('sync') signal: CodexSubmitSignal;
  @Prop actionable: boolean = false;
  @Prop raised: boolean = false;
  @Prop sorting: boolean = false;
  onSort: (stamp: string, from: number, to: number) => void = () => {};
  onAction: (entry: IslandEntry, kind: string) => void = () => {};
  @State private buttonPhase: string = '';
  @State private expanded: boolean = false;
  private pressedAt: number = -1000;
  private awaitingRemoval: string = '';
  private toggledAt: number = -1000;
  private elapsed: number = 0;
  private frameMs: number = -1000;
  private owner: string = '';
  private lastPhase: string = '';
  onLand: (ticket: number) => void = () => {};
  onDismiss: (ticket: number) => void = () => {};
  @State private dx: number = 0;
  @State private dy: number = 0;
  @State private halo: number = 0;
  private ctx: CanvasRenderingContext2D = new CanvasRenderingContext2D(new RenderingContextSettings(true));
  private ready: boolean = false;
  private ticket: number = 0;
  private driver: AnimatorResult | undefined;
  private motion: CodexSubmitMotion | undefined;
  private target: SubmitPoint | undefined;
  private dockWidth: number = 382;
  private landed: boolean = false;
  private launched: boolean = false;
  private leaving: boolean = false;

  aboutToDisappear(): void {
    this.ready = false;
    this.stop();
  }

  private stop(): void {
    const driver = this.driver;
    this.driver = undefined;
    if (!driver) return;
    driver.onFrame = (_ms: number): void => {};
    driver.onFinish = (): void => {};
    try { driver.finish(); } catch (_error) {}
  }

  private sync(): void {
    if (!this.ready) return;
    const sameThread = this.owner === this.signal.thread;
    const face = this.signal.phase + ':' + (this.signal.entries[0]?.action ?? '');
    const handoff = sameThread && !!this.motion && islandHeld(this.motion.phase) &&
      (islandHeld(this.signal.phase) || this.signal.phase === 'running' || this.signal.phase === 'steered');
    if (!this.leaving && sameThread && (this.signal.ticket === this.ticket || handoff)) {
      this.ticket = this.signal.ticket;
      this.motion?.receive(this.signal);
      if (!this.signal.phase.startsWith('multi:') && this.expanded) this.showTray(false);
      if (!islandActionLabel(this.signal.phase)) this.buttonPhase = '';
      if (this.lastPhase !== face) {
        this.lastPhase = face;
        if (!this.driver) this.startClock();
      }
      return;
    }
    if (this.leaving && this.ticket === this.signal.ticket && sameThread &&
      !islandHeld(this.signal.phase)) return;
    this.stop();
    this.owner = this.signal.thread;
    this.awaitingRemoval = '';
    this.lastPhase = face;
    this.buttonPhase = '';
    this.expanded = false;
    this.frameMs = -1000;
    this.elapsed = 0;
    this.pressedAt = -1000;
    this.toggledAt = -1000;
    this.ticket = this.signal.ticket;
    this.landed = false;
    this.launched = false;
    this.leaving = false;
    this.target = undefined;
    this.halo = 0;
    this.dx = 0;
    this.dy = 0;
    this.ctx.clearRect(0, 0, ISLAND_WIDTH, ISLAND_HEIGHT);
    if (!this.ticket) return;
    this.motion = new CodexSubmitMotion(this.signal);
    this.startClock();
  }

  private startClock(): void {
    if (this.driver || !this.ready) return;
    const offset = this.elapsed || 0;
    try {
      const driver = this.getUIContext().createAnimator({
        duration: 15000, easing: 'linear', delay: 0, fill: 'none',
        direction: 'normal', iterations: 1, begin: 0, end: 15000
      });
      this.driver = driver;
      driver.onFrame = (ms: number): void => {
        if (this.driver === driver && this.ready) this.tick(ms + offset);
      };
      driver.onFinish = (): void => {
        if (this.driver !== driver) return;
        this.driver = undefined;
        // Long-lived actions can receive a real receipt at the clock boundary.
        // Only the flight/retreat timeline is allowed to finish that receipt.
        if (this.motion && this.ticket) this.startClock();
      };
      driver.play();
    } catch (_error) {
      this.stop();
      this.onDismiss(this.ticket);
    }
  }

  // Resolve at departure, after list layout and local-to-canonical replacement.
  // Coordinates come from this window, not guessed margins or the phone size.
  private destination(): SubmitPoint | undefined {
    try {
      const ui = this.getUIContext();
      const utils = ui.getComponentUtils();
      const origin = utils.getRectangleById('starly-submit-origin');
      const view = utils.getRectangleById('starly-submit-viewport');
      const mark = utils.getRectangleById('starly-receipt-' + this.signal.request);
      const x = mark.windowOffset.x + mark.size.width / 2;
      const y = mark.windowOffset.y + mark.size.height / 2;
      if (!(origin.size.width > 0 && mark.size.width > 0 && mark.size.height > 0 &&
        x > view.windowOffset.x && x < view.windowOffset.x + view.size.width &&
        y > view.windowOffset.y && y < view.windowOffset.y + view.size.height)) return undefined;
      this.dockWidth = Math.max(1, ui.px2vp(view.size.width) - 24);
      return new SubmitPoint(ui.px2vp(x - origin.windowOffset.x - origin.size.width / 2),
        ui.px2vp(y - origin.windowOffset.y - origin.size.height / 2));
    } catch (_error) {
      return undefined;
    }
  }

  private tick(ms: number): void {
    const motion = this.motion;
    if (!motion) return;
    this.elapsed = ms;
    if (!this.leaving) motion.advance(ms);
    const phase = motion.phase;
    const controls = islandActionLabel(phase) && phase === this.signal.phase && motion.elapsed(ms) > 95 &&
      ms >= 510 ? phase : '';
    if (this.buttonPhase !== controls) this.buttonPhase = controls;
    if (controls && this.awaitingRemoval && motion.elapsed(ms) >= 320 && ms - this.pressedAt >= 510) {
      const removed = !this.signal.entries.some((entry: IslandEntry): boolean => entry.id === this.awaitingRemoval);
      this.awaitingRemoval = '';
      if (removed && controls.startsWith('multi:') && !this.expanded) this.showTray(true);
    }
    const exit = motion.exit(ms);
    if (exit >= 0 && !this.leaving) {
      this.leaving = true;
      if (phase === 'running' || phase === 'steered') this.target = this.destination();
    }
    // A live paragraph can move the badge while the pill is folding.
    // Re-sample only at launch. If it left the screen, let the host fade
    // out the current frame instead of expanding the pill again.
    if (this.target && !this.launched && exit >= 210) {
      this.launched = true;
      this.target = this.destination();
      if (!this.target) {
        this.stop();
        this.onDismiss(this.ticket);
        return;
      }
    }
    if (this.target && exit >= 0) {
      const point = submitFlight(this.target, exit, this.dockWidth);
      this.dx = point.x;
      this.dy = point.y;
      if (exit >= 450) this.halo = submitStep(exit, 450, 875);
    }
    if (exit >= (this.target ? 449 : 150) && !this.landed) {
      this.landed = true;
      this.onLand(this.ticket);
    }
    const settled = controls && ms >= 875 && motion.elapsed(ms) >= 400 &&
      ms - this.toggledAt >= 335 && ms - this.pressedAt >= 195;
    if (settled && ms - this.frameMs < 32) return;
    this.frameMs = ms;
    const flip = submitSpring((ms - this.toggledAt) / 320);
    const press = Math.sin(Math.PI * submitStep(ms - this.pressedAt, 0, 180));
    paintSubmitIsland(this.ctx, motion, ms, this.target !== undefined, press,
      this.expanded ? flip : 1 - flip, this.signal.entries[0]?.action === 'steer');
    // Static choices are not 15-second toasts. Stop the clock and resume
    // from this frame on input or a new receipt. Only the amber dot breathes.
    if (settled && phase !== 'activate') {
      this.stop();
      return;
    }
    if (exit >= (this.target ? 875 : 350)) {
      this.stop();
      this.onDismiss(this.ticket);
    }
  }

  private showTray(value: boolean): void {
    this.toggledAt = this.elapsed;
    this.getUIContext().animateTo({ duration: value ? 390 : 232, curve: Curve.EaseOut }, (): void => {
      this.expanded = value;
    });
    this.startClock();
  }

  private invoke(entry: IslandEntry, kind: string): void {
    if (!this.buttonPhase || this.buttonPhase !== this.signal.phase) return;
    this.awaitingRemoval = kind === 'cancel' && this.expanded ? entry.id : '';
    if (this.expanded) this.showTray(false);
    this.pressedAt = this.elapsed;
    this.motion?.press(this.elapsed);
    this.startClock();
    this.onAction(entry, kind);
  }

  private entryKey(entry: IslandEntry): string {
    return JSON.stringify([entry.thread, entry.id, entry.turn, entry.action, entry.text, entry.cancelable,
      entry.editable, entry.textRevision]);
  }

  private primaryName(entry: IslandEntry): string {
    if (this.buttonPhase.startsWith('multi:') && entry.action !== 'steer') return '查看队列';
    return islandActionLabel(this.buttonPhase);
  }

  @Builder
  actionButtons(entry: IslandEntry) {
    Row() {
      Button({ type: ButtonType.Normal, stateEffect: false }) {}
        .layoutWeight(1).height(44).backgroundColor(Color.Transparent)
        .accessibilityText(submitLabel(this.buttonPhase) + '，查看排队详情')
        .onClick((): void => this.invoke(entry, 'details'))
      Button({ type: ButtonType.Normal, stateEffect: false }) {}
        .width(this.buttonPhase === 'occupied' ? 84 : 96).height(44)
        .backgroundColor(Color.Transparent).accessibilityText(this.primaryName(entry))
        .onClick((): void => {
          if (this.buttonPhase.startsWith('multi:') && entry.action !== 'steer') this.showTray(!this.expanded);
          else this.invoke(entry, entry.action);
        })
      if (this.buttonPhase.startsWith('multi:')) {
        Button({ type: ButtonType.Normal, stateEffect: false }) {}
          .width(44).height(44).backgroundColor(Color.Transparent)
          .accessibilityText(this.expanded ? '收起排队指令' : '展开排队指令')
          .onClick((): void => this.showTray(!this.expanded))
      }
    }.width(islandWidth(this.buttonPhase)).height(44)
  }


  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      if (this.expanded) {
        Column() {}.width('100%').height('100%')
          .linearGradient({ angle: 180, colors: [['#0AFFFFFF', 0], ['#99F6F6FF', 0.62], ['#DEFAF9FF', 1]] })
          .onClick((): void => this.showTray(false))
          .transition(TransitionEffect.OPACITY)
        Column() {
          CodexQueueDragList({
            items: this.signal.entries, saving: this.sorting,
            onAction: (entry: IslandEntry, kind: string): void => this.invoke(entry, kind),
            onMove: (stamp: string, from: number, to: number): void => this.onSort(stamp, from, to)
          })
        }.width('100%').constraintSize({ maxHeight: '95%' })
        .padding({ bottom: this.raised ? 120 : 65 }).alignItems(HorizontalAlign.Center)
        .hitTestBehavior(HitTestMode.Transparent)
      }
      Stack() {
        if (this.halo > 0 && this.halo < 1 && this.target) {
          // The seal is stationary even while the last part of the bead's
          // trajectory is still visible. Center the wave on the seal itself.
          Circle().width(9.8 + (1 - Math.pow(1 - this.halo, 3)) * 20.72)
            .aspectRatio(1).fill(Color.Transparent).stroke('#FF167653').strokeWidth(1.2)
            .opacity(Math.sin(Math.PI * this.halo) * 0.42)
            .translate({ x: this.target.x, y: this.target.y })
            .hitTestBehavior(HitTestMode.None).accessibilityLevel('no')
        }
        Canvas(this.ctx)
          .width(ISLAND_WIDTH).height(ISLAND_HEIGHT)
          .onReady((): void => { this.ready = true; this.sync(); })
          .translate({ x: this.dx, y: this.dy })
          .hitTestBehavior(HitTestMode.None)
          .accessibilityLevel('no')
        if (this.buttonPhase && this.signal.phase === this.buttonPhase) {
          ForEach(this.signal.entries.slice(0, 1), (entry: IslandEntry) => {
            this.actionButtons(entry)
          }, (entry: IslandEntry): string => this.entryKey(entry) + this.buttonPhase)
        } else if (this.actionable && !this.signal.entries.length) {
          Button({ type: ButtonType.Normal, stateEffect: false }) {}
            .width(140).height(44).borderRadius(22).padding(0).backgroundColor(Color.Transparent)
            .accessibilityText(submitLabel(this.signal.phase) + '，打开队列操作')
            .onClick((): void => this.onDismiss(this.ticket))
        }
      }.width(ISLAND_WIDTH).height(ISLAND_HEIGHT).id('starly-submit-origin')
      .hitTestBehavior(HitTestMode.Transparent)
      .accessibilityGroup(!this.actionable && !this.buttonPhase)
      .accessibilityText(submitLabel(this.signal.phase))
      .translate({ y: this.raised ? -55 : 0 })
      .animation({ duration: 320, curve: curves.cubicBezierCurve(0.2, 0.75, 0.26, 1) })
    }.width('100%').height('100%').hitTestBehavior(HitTestMode.Transparent)
  }
}
