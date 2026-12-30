import { curves } from '@kit.ArkUI';
import { IslandEntry, islandActionLabel } from '../model/CodexSubmitMotion';
import { displaced, dragSlot, movableQueue, movedIds, orderStamp } from '../model/CodexQueueOrder';

const ROW_PITCH = 53;

@Component
export struct CodexQueueDragList {
  @Prop @Watch('syncOrder') items: IslandEntry[];
  @Prop @Watch('syncOrder') saving: boolean = false;
  @Prop compact: boolean = false;
  onAction: (entry: IslandEntry, kind: string) => void = () => {};
  onMove: (stamp: string, from: number, to: number) => void = () => {};
  @State private draggedId: string = '';
  @State private to: number = -1;
  @State private delta: number = 0;
  private scroller: Scroller = new Scroller();
  private from: number = -1;
  private stamp: string = '';
  private startY: number = 0;
  private dragY: number = 0;
  private initialScroll: number = 0;
  private edge: number = 0;
  private scrollTimer: number = -1;

  aboutToDisappear(): void {
    this.stopEdge();
  }

  private syncOrder(): void {
    if (this.draggedId && (this.stamp !== orderStamp(this.items) || !this.saving && this.released)) this.resetDrag();
  }

  private stopEdge(): void {
    if (this.scrollTimer >= 0) clearInterval(this.scrollTimer);
    this.scrollTimer = -1;
    this.edge = 0;
  }

  private released: boolean = false;

  private resetDrag(): void {
    this.stopEdge();
    this.draggedId = '';
    this.from = -1;
    this.to = -1;
    this.delta = 0;
    this.released = false;
    this.stamp = '';
  }

  private begin(entry: IslandEntry, event: GestureEvent): void {
    if (this.saving || this.draggedId || !movableQueue(this.items)) return;
    this.from = this.items.findIndex((e: IslandEntry): boolean => e.id === entry.id);
    if (this.from < 0) return;
    this.stamp = orderStamp(this.items);
    this.to = this.from;
    this.initialScroll = this.scroller.currentOffset().yOffset;
    this.draggedId = entry.id;
    this.startY = event.fingerList[0].globalY - event.offsetY;
    this.update(event);
  }

  private update(event: GestureEvent): void {
    if (!this.draggedId || this.released) return;
    this.dragY = event.fingerList[0].globalY;
    this.place();
    const y = this.from * ROW_PITCH + ROW_PITCH / 2 + this.dragY - this.startY - this.initialScroll;
    const height = this.listHeight;
    this.edge = height > 0 && y < 26 ? -1 : height > 0 && y > height - 26 ? 1 : 0;
    if (!this.edge) this.stopEdge();
    else if (this.scrollTimer < 0) {
      this.scrollTimer = setInterval((): void => {
        if (!this.draggedId || this.released) { this.stopEdge(); return; }
        this.scroller.scrollBy(0, this.edge * 6);
        this.place();
      }, 24);
    }
  }

  private listHeight: number = 0;

  private place(): void {
    const y = this.dragY - this.startY + this.scroller.currentOffset().yOffset - this.initialScroll;
    this.delta = Math.max(-this.from * ROW_PITCH, Math.min((this.items.length - 1 - this.from) * ROW_PITCH, y));
    this.to = dragSlot(this.from, this.delta, ROW_PITCH, this.items.length);
  }

  private finish(): void {
    if (!this.draggedId || this.released) return;
    this.stopEdge();
    if (movedIds(this.items, this.stamp, this.from, this.to).length === 0) {
      this.resetDrag();
      return;
    }
    this.released = true;
    this.delta = (this.to - this.from) * ROW_PITCH;
    this.onMove(this.stamp, this.from, this.to);
    // No pending state if the parent rejected a stale gesture.
    setTimeout((): void => {
      if (this.released && !this.saving) this.resetDrag();
    }, 160);
  }

  private shift(id: string): number {
    if (!this.draggedId) return 0;
    if (id === this.draggedId) return this.delta;
    return displaced(this.items.findIndex((e: IslandEntry): boolean => e.id === id), this.from, this.to) * ROW_PITCH;
  }

  private invoke(entry: IslandEntry, kind: string): void {
    if (!this.draggedId && !this.saving) this.onAction(entry, kind);
  }

  @Builder
  queueRow(entry: IslandEntry, index: number) {
    Row({ space: 6 }) {
      if (movableQueue(this.items)) {
        Column({ space: 3 }) {
          ForEach([0, 1, 2], (n: number) => {
            Row().width(n === 1 ? 13 : 16).height(1.6).borderRadius(1).backgroundColor('#786CA5')
          }, (n: number): string => n.toString())
        }.width(32).height(34).justifyContent(FlexAlign.Center).borderRadius(10)
          .backgroundColor(this.draggedId === entry.id ? '#E1DAFF' : '#F4F2FB')
          .accessibilityText('拖动排序：' + entry.text)
          .priorityGesture(PanGesture({ direction: PanDirection.Vertical, distance: 3 })
            .onActionStart((event: GestureEvent): void => this.begin(entry, event))
            .onActionUpdate((event: GestureEvent): void => this.update(event))
            .onActionEnd((): void => this.finish())
            .onActionCancel((): void => this.resetDrag()))
      }
      Text(entry.text).fontSize(13).fontColor('#FF303449').maxLines(1).layoutWeight(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .onClick((): void => this.invoke(entry, 'details'))
      if (!this.compact && entry.action) {
        Button(entry.action === 'steer' ? '引导' : islandActionLabel(entry.action))
          .height(32).padding({ left: 10, right: 10 }).fontSize(12)
          .fontColor('#FF544890').backgroundColor('#FFF1EFFB')
          .accessibilityDescription(entry.text).onClick((): void => this.invoke(entry, entry.action))
      }
      if (!this.compact && entry.editable) {
        Button('编辑').height(32).padding({ left: 9, right: 9 }).fontSize(12)
          .fontColor('#FF544890').backgroundColor('#FFF1EFFB')
          .accessibilityDescription('编辑排队指令：' + entry.text)
          .onClick((): void => this.invoke(entry, 'edit'))
      }
      if (!this.compact && entry.cancelable) {
        Button('取消').height(32).padding({ left: 10, right: 10 }).fontSize(12)
          .fontColor('#FF676D80').backgroundColor('#FFF4F5FA')
          .accessibilityDescription('取消排队：' + entry.text)
          .onClick((): void => this.invoke(entry, 'cancel'))
      }
    }
    .width('100%').height(48).padding({ left: 8, right: 8 })
    .border({ width: 1, radius: 17, color: '#FFE5E2F2' }).borderRadius(17)
    .backgroundColor(this.draggedId === entry.id ? '#F8F6FF' : Color.White)
    .shadow({ radius: 12, color: '#1239345E', offsetY: 4 })
    .zIndex(this.draggedId === entry.id ? 3 : 1)
    .translate({ y: this.shift(entry.id) })
    .animation({ duration: this.draggedId === entry.id ? 0 : 175, curve: Curve.EaseOut })

    .transition(TransitionEffect.asymmetric(
      TransitionEffect.translate({ y: 36 + Math.min(3, this.items.length - index - 1) * 52 })
        .combine(TransitionEffect.scale({ x: 0.82, y: 0.82 })).combine(TransitionEffect.opacity(0))
        .animation({ duration: 390, delay: Math.min(3, this.items.length - index - 1) * 44,
          curve: curves.cubicBezierCurve(0.22, 1.32, 0.36, 1) }),
      TransitionEffect.translate({ y: 36 + Math.min(3, this.items.length - index - 1) * 52 })
        .combine(TransitionEffect.scale({ x: 0.85, y: 0.85 })).combine(TransitionEffect.opacity(0))
        .animation({ duration: 220, delay: Math.min(3, index) * 28, curve: Curve.EaseOut })))
  }

  build() {
    Scroll(this.scroller) {
      Column({ space: 5 }) {
        ForEach(this.items, (entry: IslandEntry, index: number) => {
          this.queueRow(entry, index)
        }, (entry: IslandEntry): string => JSON.stringify([entry.thread, entry.id, entry.turn,
          entry.action, entry.text, entry.cancelable, entry.editable, entry.textRevision, entry.lane]))
      }.width('100%').padding({ left: 11, right: 11, top: 5, bottom: 6 })
    }.constraintSize({ maxHeight: this.compact ? 165 : '100%', maxWidth: 520 }).width('100%')
      .onAreaChange((_old: Area, area: Area): void => { this.listHeight = Number(area.height); })
      .enableScrollInteraction(!this.draggedId)
      .opacity(this.saving ? 0.75 : 1)
  }
}
