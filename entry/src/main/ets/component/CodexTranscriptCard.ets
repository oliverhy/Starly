import { codexPressTiming } from './CodexChatMotion';
import { CodexResource } from '../model/CodexModels';
import { codexThumbnails } from '../service/CodexThumbnailStore';

let frameSequence: number = 0;

@Component
export struct CodexInlinePreview {
  @Prop @Watch('reload') threadId: string = '';
  @Prop @Watch('reload') source: string = '';
  @Prop cover: boolean = false;
  @State private frame: string = '';
  @State private failed: boolean = false;
  private owner: string = 'inline-' + String(++frameSequence);
  private visible: boolean = false;

  private reload(): void {
    codexThumbnails.unwatch(this.owner);
    this.frame = '';
    this.failed = false;
    if (this.visible) this.load();
  }

  private load(): void {
    if (this.frame || !this.source.startsWith('starly-frame:')) return;
    this.failed = false;
    codexThumbnails.watchFrame(this.owner, this.threadId, this.source, (src: string): void => {
      this.frame = src;
      this.failed = !src;
    });
  }

  aboutToDisappear(): void {
    this.visible = false;
    codexThumbnails.unwatch(this.owner);
  }

  build() {
    Stack() {
      if (!this.source.startsWith('starly-frame:') || this.frame) {
        Image(this.frame || this.source).width('100%').height('100%')
          .objectFit(this.cover ? ImageFit.Cover : ImageFit.Contain)
      } else if (this.failed && !this.cover) {
        Text('预览暂不可用，点按重试').fontSize(12).fontColor('#FF626C80')
      } else {
        Image($r('app.media.codex_execution_image')).width(18).height(18).opacity(0.45)
      }
    }.width('100%').height('100%').backgroundColor('#FFF7F8FC')
      .onVisibleAreaChange([0], (visible: boolean, ratio: number): void => {
        this.visible = visible && ratio > 0;
        if (this.visible) this.load();
        else codexThumbnails.unwatch(this.owner);
      })
  }
}

@Component
export struct CodexTranscriptFrame {
  @Prop @Watch('load') threadId: string = '';
  @Prop @Watch('load') resource: CodexResource | undefined = undefined;
  @Prop @Watch('load') source: string = '';
  @Prop browser: boolean = false;
  @State private frame: string = '';
  private owner: string = 'transcript-' + String(++frameSequence);
  private visible: boolean = false;

  private load(): void {
    codexThumbnails.unwatch(this.owner);
    this.frame = this.source;
    if (this.visible && !this.source && this.resource !== undefined) {
      codexThumbnails.watch(this.owner, this.threadId, this.resource, (src: string): void => {
        this.frame = src;
      });
    }
  }

  aboutToDisappear(): void {
    this.visible = false;
    codexThumbnails.unwatch(this.owner);
  }

  build() {
    Stack() {
      if (this.frame) {
        Image(this.frame).width(58).height(38).objectFit(ImageFit.Cover)
          .onError((): void => { this.frame = ''; })
      } else {
        Image(this.browser ? $r('app.media.codex_log_globe') : $r('app.media.codex_execution_image'))
          .width(19).height(19)
      }
    }.width(58).height(38).borderRadius(9).clip(true).backgroundColor('#FFF4F5F6').accessibilityLevel('no')
      .onVisibleAreaChange([0], (visible: boolean, ratio: number): void => {
        this.visible = visible && ratio > 0;
        if (this.visible) this.load();
        else codexThumbnails.unwatch(this.owner);
      })
  }
}

@Component
export struct CodexTranscriptCard {
  @Prop title: string = '';
  @Prop caption: string = '应用内浏览器';
  @Prop thumbnail: string = '';
  @Prop threadId: string = '';
  @Prop resource: CodexResource | undefined = undefined;
  @Prop browser: boolean = true;
  @State private pressed: boolean = false;
  onOpen: (event: ClickEvent) => void = (_event: ClickEvent): void => {};

  build() {
    Button({ type: ButtonType.Normal, stateEffect: false }) {
      Row({ space: 11 }) {
        CodexTranscriptFrame({ threadId: this.threadId, resource: this.resource, source: this.thumbnail, browser: this.browser })
        Column({ space: 1 }) {
          Text(this.title).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
            .fontSize(14).lineHeight(18).fontWeight(FontWeight.Medium).fontColor('#FF1A1C1F')
          Row({ space: 4 }) {
            Image(this.browser ? $r('app.media.codex_log_browser') : $r('app.media.codex_execution_image'))
              .width(12).height(12).accessibilityLevel('no')
            Text(this.caption).fontColor('#FF74777C').fontSize(12).lineHeight(17)
              .maxLines(2).flexShrink(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          }
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      }.width('100%').padding(13)
    }
    .width('100%').padding(0).border({ width: 1, color: '#FFEDEDEE', radius: 10 })
    .backgroundColor(this.pressed ? '#FFFAFAFA' : Color.White)
    .scale({ x: this.pressed ? 0.994 : 1, y: this.pressed ? 0.994 : 1 })
    .animation(codexPressTiming(this.pressed))
    .onTouch((event: TouchEvent): void => {
      if (event.type === TouchType.Down) this.pressed = true;
      if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.pressed = false;
    })
    .accessibilityText(this.title + '，' + this.caption)
    .onClick((event: ClickEvent): void => this.onOpen(event))
  }
}
