import { common } from '@kit.AbilityKit';
import { window } from '@kit.ArkUI';
import { codexConfirmationTransition, codexFoldTiming, codexGalleryTransition, codexPressTiming } from './CodexChatMotion';

const VIEWER_SURFACE = '#FF171B2A';
const VIEWER_PILL = '#FF2D3245';
const VIEWER_INK = '#FFEEF2F8';
const VIEWER_SECONDARY = '#FFB3BFD2';
const VIEWER_SEAM = '#23FFFFFF';
const VIEWER_SUCCESS = '#FF9CDCCC';

@Component
struct CodexViewerControl {
  @Prop icon: Resource = $r('app.media.codex_viewer_close');
  @Prop title: string = '';
  @Prop accessibleTitle: string = '';
  @Prop iconSize: number = 16;
  @Prop minWidth: number = 44;
  @Prop actionEnabled: boolean = true;
  @Prop success: boolean = false;
  onActivate: () => void = (): void => {};
  @State private pressed: boolean = false;
  @State private hovered: boolean = false;

  build() {
    Button({ type: ButtonType.Normal, stateEffect: false }) {
      Row({ space: 6 }) {
        if (this.success) {
          Image($r('app.media.codex_viewer_saved')).width(16).height(16).supportSvg2(true)
            .accessibilityLevel('no').transition(codexConfirmationTransition())
        } else {
          Image(this.icon).width(this.iconSize).height(this.iconSize).supportSvg2(true).accessibilityLevel('no')
        }
        if (this.title.length > 0) {
          Text(this.title).fontSize(13).fontColor(this.success ? VIEWER_SUCCESS : VIEWER_INK).maxLines(1)
        }
      }
      .justifyContent(FlexAlign.Center)
      .constraintSize({ minWidth: this.minWidth, minHeight: 44 })
      .padding({ left: this.title.length > 0 ? 8 : 0, right: this.title.length > 0 ? 8 : 0 })
      .borderRadius(23)
      .backgroundColor(this.actionEnabled && (this.pressed || this.hovered) ? '#FF303B4E' : Color.Transparent)
      // Keep the native tap target fixed during the Q-bounce.
      .scale({ x: this.pressed ? 0.93 : 1, y: this.pressed ? 0.93 : 1 })
      .animation(codexPressTiming(this.pressed))
    }
    .padding(0)
    .borderRadius(23)
    .backgroundColor(Color.Transparent)
    .enabled(this.actionEnabled)
    .opacity(this.actionEnabled ? 1 : 0.53)
    .hoverEffect(HoverEffect.None)
    .accessibilityText(this.accessibleTitle)
    .onHover((hovered: boolean): void => { this.hovered = hovered; })
    .onTouch((event: TouchEvent): void => {
      if (event.type === TouchType.Down) this.pressed = true;
      else if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.pressed = false;
    })
    .onClick(() => this.onActivate())
  }
}

@Observed
export class CodexImagePresentation {
  source: string = '';
  name: string = '';
  index: number = 0;
  count: number = 1;
  direction: number = 1;
  revision: number = 0;
}

class CodexImageViewerFrame {
  source: string;
  revision: number;
  direction: number;

  constructor(source: string = '', revision: number = 0, direction: number = 1) {
    this.source = source;
    this.revision = revision;
    this.direction = direction;
  }
}

@Component
export struct ChatImageViewer {
  @ObjectLink @Watch('onImageChanged') presentation: CodexImagePresentation;
  onSave: (source: string, name: string) => Promise<boolean> = async (_source: string, _name: string): Promise<boolean> => false;
  onClose: () => void = (): void => {};
  onPrevious: () => void = (): void => {};
  onNext: () => void = (): void => {};
  @State private safeTop: number = 32;
  @State private safeBottom: number = 12;
  @State zoom: number = 1;
  @State offsetX: number = 0;
  @State offsetY: number = 0;
  @State failed: boolean = false;
  @State private saving: boolean = false;
  @State private savedConfirmation: boolean = false;
  @State private frame: CodexImageViewerFrame = new CodexImageViewerFrame();
  private mounted: boolean = false;
  private saveEpoch: number = 0;
  private saveFeedbackTimer: number = -1;
  private startZoom: number = 1;
  private startX: number = 0;
  private startY: number = 0;
  private viewportWidth: number = 0;
  private viewportHeight: number = 0;

  aboutToAppear(): void {
    this.mounted = true;
    this.frame = new CodexImageViewerFrame(this.presentation.source, this.presentation.revision,
      this.presentation.direction);
    window.getLastWindow(this.getUIContext().getHostContext() as common.UIAbilityContext)
      .then((mainWindow: window.Window): void => {
        if (!this.mounted) return;
        const system = mainWindow.getWindowAvoidArea(window.AvoidAreaType.TYPE_SYSTEM);
        const cutout = mainWindow.getWindowAvoidArea(window.AvoidAreaType.TYPE_CUTOUT);
        const navigation = mainWindow.getWindowAvoidArea(window.AvoidAreaType.TYPE_NAVIGATION_INDICATOR);
        this.safeTop = Math.max(24, px2vp(Math.max(system.topRect.height, cutout.topRect.height)));
        this.safeBottom = Math.max(8, px2vp(Math.max(system.bottomRect.height, navigation.bottomRect.height)));
      }).catch((): void => {});
  }

  aboutToDisappear(): void {
    this.mounted = false;
    this.clearSaveFeedback();
  }

  private resetView(): void {
    this.zoom = 1;
    this.offsetX = 0;
    this.offsetY = 0;
    this.startZoom = 1;
    this.startX = 0;
    this.startY = 0;
  }

  private clampOffset(value: number, extent: number): number {
    const bound = Math.max(0, extent * (this.zoom - 1) / 2);
    if (bound === 0) return 0;
    return Math.max(-bound, Math.min(bound, value));
  }

  private updateZoom(scale: number): void {
    this.zoom = Math.max(1, Math.min(6, this.startZoom * scale));
    this.offsetX = this.clampOffset(this.offsetX, this.viewportWidth);
    this.offsetY = this.clampOffset(this.offsetY, this.viewportHeight);
  }

  private onImageChanged(): void {
    if (this.presentation.revision === this.frame.revision) return;
    this.frame = new CodexImageViewerFrame(this.presentation.source, this.presentation.revision,
      this.presentation.direction);
    this.failed = false;
    this.clearSaveFeedback();
    this.resetView();
  }

  private isWebImage(): boolean {
    return this.presentation.source.startsWith('https://') || this.presentation.source.startsWith('http://');
  }

  private viewerFileName(): string {
    const clean = this.presentation.name.trim().replace(/\\/g, '/').split('/').pop() ?? '';
    return clean || (this.isWebImage() ? '网页图片' : '图片附件');
  }

  private canSaveImage(): boolean {
    const source = this.presentation.source;
    return this.isWebImage() || (source.startsWith('data:image/') && source.indexOf(',') > 0);
  }

  private saveButtonLabel(): string {
    if (this.savedConfirmation) return '已保存';
    return this.saving ? '保存中' : '保存';
  }

  private clearSaveFeedback(): void {
    this.saveEpoch += 1;
    if (this.saveFeedbackTimer >= 0) clearTimeout(this.saveFeedbackTimer);
    this.saveFeedbackTimer = -1;
    this.saving = false;
    this.savedConfirmation = false;
  }

  private async saveCurrentImage(): Promise<void> {
    if (!this.mounted || this.saving || this.savedConfirmation || !this.canSaveImage()) return;
    const source = this.presentation.source;
    const revision = this.presentation.revision;
    const epoch = ++this.saveEpoch;
    this.saving = true;
    let written = false;
    try {
      written = await this.onSave(source,this.presentation.name);
    } catch (_error) {}
    if (!this.mounted || this.saveEpoch !== epoch || this.presentation.revision !== revision) return;
    this.saving = false;
    if (!written) return;
    this.getUIContext().animateTo(codexFoldTiming(), () => { this.savedConfirmation = true; });
    this.saveFeedbackTimer = setTimeout((): void => {
      if (!this.mounted || this.saveEpoch !== epoch) return;
      this.saveFeedbackTimer = -1;
      this.getUIContext().animateTo(codexFoldTiming(), () => { this.savedConfirmation = false; });
    }, 1450);
  }

  @Builder
  viewerHeader() {
    Row({ space: 10 }) {
      Column({ space: 2 }) {
        Text(this.presentation.count > 1 ?
          `图片 ${this.presentation.index + 1}/${this.presentation.count}` : '图片预览')
          .fontSize(15).fontWeight(FontWeight.Medium).fontColor(VIEWER_INK).maxLines(1)
        Text(this.viewerFileName())
          .fontSize(11).fontColor(VIEWER_SECONDARY).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .layoutWeight(1)
      .alignItems(HorizontalAlign.Start)
      Row() {
        CodexViewerControl({
          icon: $r('app.media.codex_viewer_download'),
          title: this.saveButtonLabel(),
          accessibleTitle: this.canSaveImage() ? this.saveButtonLabel() : '这张图片不能直接保存',
          minWidth: 78,
          actionEnabled: this.canSaveImage() && !this.saving,
          success: this.savedConfirmation,
          onActivate: (): void => { this.saveCurrentImage(); }
        })
        Row().width(1).height(18).backgroundColor(VIEWER_SEAM)
        CodexViewerControl({
          icon: $r('app.media.codex_viewer_close'),
          iconSize: 19,
          accessibleTitle: '关闭预览',
          onActivate: (): void => this.onClose()
        })
      }
      .padding({ left: 3, right: 3, top: 2, bottom: 2 })
      .backgroundColor(VIEWER_PILL)
      .border({ width: 1, color: VIEWER_SEAM })
      .borderRadius(27)
    }
    .width('100%')
    .padding({ left: 16, right: 16, top: 10, bottom: 9 })
  }

  @Builder
  viewerFooter() {
    Column({ space: 8 }) {
      Row() {
        Button('−').width(44).height(40).fontSize(20).backgroundColor(Color.Transparent)
          .fontColor(VIEWER_INK).enabled(this.zoom > 1).accessibilityText('缩小图片')
          .onClick(() => this.stepViewerZoom(-0.5))
        CodexViewerControl({
          icon: $r('app.media.codex_viewer_reset'),
          title: this.zoom <= 1 ? '适应' : `${Math.round(this.zoom * 100)}%`,
          accessibleTitle: '复位图片缩放和位置',
          minWidth: 69,
          onActivate: (): void => this.getUIContext().animateTo(codexFoldTiming(), () => this.resetView())
        })
        Button('＋').width(44).height(40).fontSize(19).backgroundColor(Color.Transparent)
          .fontColor(VIEWER_INK).enabled(this.zoom < 6).accessibilityText('放大图片')
          .onClick(() => this.stepViewerZoom(0.5))
      }
      .padding({ left: 3, right: 3, top: 2, bottom: 2 })
      .backgroundColor(VIEWER_PILL)
      .border({ width: 1, color: VIEWER_SEAM })
      .borderRadius(13)
      Text(this.zoom > 1 ? '拖动查看 · 点击复位回到原图' : '双击放大 · 双指缩放')
        .fontSize(11).fontColor(VIEWER_SECONDARY)
    }
    .width('100%')
    .padding({ top: 10, bottom: 14 })
  }

  private stepViewerZoom(delta: number): void {
    this.getUIContext().animateTo(codexFoldTiming(), () => {
      this.startZoom = this.zoom;
      this.updateZoom((this.zoom + delta) / this.startZoom);
    });
  }

  build() {
    Column() {
      this.viewerHeader()
      Stack() {
        ForEach([this.frame], (frame: CodexImageViewerFrame) => {
          Stack() {
            Image(frame.source)
              .width('100%')
              .height('100%')
              .objectFit(ImageFit.Contain)
              .draggable(false)
              .scale({ x: this.zoom, y: this.zoom })
              .translate({ x: this.offsetX, y: this.offsetY })
              .onError(() => {
                if (this.presentation.revision === frame.revision) this.failed = true;
              })
          }
          .width('100%')
          .height('100%')
          .transition(codexGalleryTransition(frame.direction))
        }, (frame: CodexImageViewerFrame): string => frame.revision.toString())
        if (this.failed) {
          Text('图片加载失败，请关闭后刷新对话重试')
            .fontSize(14)
            .fontColor(VIEWER_INK)
            .padding(24)
        }
      }
      .width('100%')
      .layoutWeight(1)
      .clip(true)
      .onAreaChange((_oldArea: Area, area: Area) => {
        this.viewportWidth = Number(area.width);
        this.viewportHeight = Number(area.height);
        this.offsetX = this.clampOffset(this.offsetX, this.viewportWidth);
        this.offsetY = this.clampOffset(this.offsetY, this.viewportHeight);
      })
      .gesture(
        GestureGroup(GestureMode.Exclusive,
          TapGesture({ count: 2 })
            .onAction(() => {
              this.getUIContext().animateTo(codexFoldTiming(), () => {
                if (this.zoom > 1) this.resetView();
                else this.zoom = 2;
              });
            }),
          GestureGroup(GestureMode.Parallel,
            PinchGesture({ fingers: 2 })
              .onActionStart(() => { this.startZoom = this.zoom; })
              .onActionUpdate((event: GestureEvent) => this.updateZoom(event.scale)),
            PanGesture({ fingers: 1, direction: PanDirection.All })
              .onActionStart(() => {
                this.startX = this.offsetX;
                this.startY = this.offsetY;
              })
              .onActionUpdate((event: GestureEvent) => {
                this.offsetX = this.clampOffset(this.startX + event.offsetX, this.viewportWidth);
                this.offsetY = this.clampOffset(this.startY + event.offsetY, this.viewportHeight);
              })
          )
        )
      )
      if (this.presentation.count > 1) {
        Row({ space: 14 }) {
          Button('上一张')
            .fontSize(13)
            .fontColor(VIEWER_INK)
            .backgroundColor(VIEWER_PILL)
            .height(44)
            .enabled(this.presentation.index > 0)
            .onClick(() => this.onPrevious())
          Text(`${this.presentation.index + 1} / ${this.presentation.count}`)
            .fontSize(12)
            .fontColor(VIEWER_SECONDARY)
          Button('下一张')
            .fontSize(13)
            .fontColor(VIEWER_INK)
            .backgroundColor(VIEWER_PILL)
            .height(44)
            .enabled(this.presentation.index + 1 < this.presentation.count)
            .onClick(() => this.onNext())
        }
        .justifyContent(FlexAlign.Center)
        .width('100%')
      }
      this.viewerFooter()
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.safeTop, bottom: this.safeBottom })
    .backgroundColor(VIEWER_SURFACE)
  }
}
