import { media } from '@kit.MediaKit';
import { fileIo } from '@kit.CoreFileKit';
import { CodexResource, codexPreviewKind } from '../model/CodexModels';
import { AttachmentReadSpec } from '../model/CodexAttachmentRead';
import { CodexMediaSource } from '../service/CodexMediaSource';
import remoteInputClient from '../service/RemoteInputClient';

@Component
export struct CodexMediaPlayer {
  @Prop resource: CodexResource = new CodexResource();
  @Prop thread: string = '';
  @Prop cachedUri: string = '';
  @State private playing: boolean = false;
  @State private preparing: boolean = false;
  @State private buffering: boolean = false;
  @State private playhead: number = 0;
  @State private duration: number = 0;
  @State private problem: string = '';
  @State private surfaceReady: boolean = false;
  @State private poster: string = '';
  private controller: XComponentController = new XComponentController();
  private player?: media.AVPlayer;
  private stream?: CodexMediaSource;
  private file?: fileIo.File;
  private generation: number = 0;
  private posterOwner: string = '';
  private sliding: boolean = false;
  private timeout: number = -1;

  private video(): boolean {
    return codexPreviewKind(this.resource) === 'video';
  }

  aboutToAppear(): void {
    if (!this.video() || this.cachedUri) return;
    const spec = new AttachmentReadSpec();
    spec.owner = remoteInputClient.createRequestId();
    spec.thread = this.thread;
    spec.resource = this.resource;
    spec.mode = 'poster';
    this.posterOwner = spec.owner;
    remoteInputClient.readCodexAttachment(spec).then((jpeg: string): void => {
      if (this.posterOwner === spec.owner) this.poster = 'data:image/jpeg;base64,' + jpeg;
    }).catch((): void => {}); // A missing poster is not a playback failure.
  }

  private stopPoster(): void {
    if (this.posterOwner) remoteInputClient.closeAttachmentReads(this.posterOwner);
    this.posterOwner = '';
    this.poster = '';
  }

  private dispose(): void {
    ++this.generation;
    clearTimeout(this.timeout);
    this.stopPoster();
    this.stream?.release();
    this.stream = undefined;
    const player = this.player;
    const file = this.file;
    this.player = undefined;
    this.file = undefined;
    this.releasePlayer(player, file).catch((): void => {});
  }

  private async releasePlayer(player?: media.AVPlayer, file?: fileIo.File): Promise<void> {
    try {
      if (player) await player.release();
    } finally {
      if (file) await fileIo.close(file);
    }
  }

  aboutToDisappear(): void {
    this.dispose();
  }

  private fail(message: string): void {
    this.dispose();
    this.problem = message;
    this.preparing = false;
    this.playing = false;
    this.buffering = false;
    this.duration = 0;
    this.playhead = 0;
    this.sliding = false;
  }

  private async start(): Promise<void> {
    if (this.preparing || (this.video() && !this.surfaceReady)) return;
    const id = ++this.generation;
    const current = (): boolean => this.generation === id;
    const failed = (): void => {
      if (current()) this.fail(this.cachedUri ? '系统不支持此编码，可切换网页播放' :
        '播放失败，请检查连接或切换网页播放');
    };
    this.stopPoster();
    this.preparing = true;
    this.problem = '';
    this.timeout = setTimeout((): void => {
      if (current()) this.fail('加载超时，请检查连接后重试');
    }, 30000);
    try {
      const player = await media.createAVPlayer();
      if (!current()) { await player.release(); return; }
      this.player = player;
      player.on('error', failed);
      player.on('timeUpdate', (value: number): void => {
        if (current() && !this.sliding && value >= 0) this.playhead = value;
      });
      player.on('durationUpdate', (value: number): void => {
        if (current() && value > 0) this.duration = value;
      });
      player.on('bufferingUpdate', (type: media.BufferingInfoType): void => {
        if (!current()) return;
        if (type === media.BufferingInfoType.BUFFERING_START) this.buffering = true;
        if (type === media.BufferingInfoType.BUFFERING_END) this.buffering = false;
      });
      player.on('stateChange', (state: media.AVPlayerState): void => {
        if (!current()) return;
        this.playing = state === 'playing';
        if (state === 'initialized') {
          try {
            if (this.video()) player.surfaceId = this.controller.getXComponentSurfaceId();
            player.prepare().catch(failed);
          } catch (_) { failed(); }
        } else if (state === 'prepared') {
          if (player.duration > 0) this.duration = player.duration;
          player.play().catch(failed);
        } else if (state === 'playing' || state === 'paused' || state === 'completed') {
          clearTimeout(this.timeout);
          this.preparing = false;
          this.buffering = false;
          if (state === 'completed') this.playhead = 0;
        } else if (state === 'error') failed();
      });
      if (this.cachedUri) {
        const file = await fileIo.open(this.cachedUri, fileIo.OpenMode.READ_ONLY);
        if (!current()) { await fileIo.close(file); return; }
        this.file = file;
        player.fdSrc = { fd: file.fd, offset: 0, length: this.resource.size };
      } else {
        this.stream = new CodexMediaSource(this.resource, this.thread, (reason: string): void => {
          if (current()) this.fail(reason);
        });
        await player.setMediaSource(this.stream.create());
      }
    } catch (_) { failed(); }
  }

  private async toggle(): Promise<void> {
    if (this.preparing) return;
    const player = this.player;
    if (!player) { await this.start(); return; }
    try {
      if (this.playing) await player.pause();
      else await player.play();
    } catch (_) {
      if (this.player === player) this.fail('无法继续播放，请重试');
    }
  }

  private seek(value: number, mode: SliderChangeMode): void {
    if (!this.player || this.duration <= 0) return;
    this.playhead = Math.floor(value);
    this.sliding = mode === SliderChangeMode.Begin || mode === SliderChangeMode.Moving;
    if (this.sliding) return;
    try { this.player.seek(this.playhead, media.SeekMode.SEEK_CLOSEST); }
    catch (_) { this.fail('暂时无法跳到此位置，请重试'); }
  }

  private time(value: number): string {
    const seconds = Math.floor(value / 1000);
    return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
  }

  build() {
    Column({ space: 10 }) {
      Stack() {
        if (this.video()) {
          XComponent({ id: 'starly-attachment-player', type: XComponentType.SURFACE, controller: this.controller })
            .width('100%').height('100%')
            .onLoad((): void => { this.surfaceReady = true; })
          if (this.poster) {
            Image(this.poster).width('100%').height('100%').objectFit(ImageFit.Contain)
          }
        } else {
          Text(this.resource.name || '音频').fontSize(16).fontColor('#FFE8EAFC').maxLines(3)
            .textOverflow({ overflow: TextOverflow.Ellipsis }).textAlign(TextAlign.Center).padding(16)
        }
        if (this.video() && !this.problem && !this.preparing && !this.playing && this.duration === 0) {
          Button('播放视频').backgroundColor('#EF534B99').fontSize(14)
            .enabled(!this.video() || this.surfaceReady).onClick((): void => { this.toggle(); })
        }
      }.width('100%').layoutWeight(1).backgroundColor('#FF171A22').borderRadius(12).clip(true)
      if (this.problem || this.preparing || this.buffering) {
        Text(this.problem || (this.preparing ? '正在加载…' : '正在缓冲…')).fontSize(13)
          .fontColor(this.problem ? '#FFA44515' : '#FF53586D')
      }
      Row({ space: 6 }) {
        Button(this.problem ? '重试' : this.playing ? '暂停' : '播放').height(36).fontSize(14)
          .backgroundColor('#FF524B91').enabled(!this.preparing && (!this.video() || this.surfaceReady))
          .onClick((): void => { this.toggle(); })
        Slider({ value: this.playhead, min: 0, max: Math.max(1, this.duration) })
          .layoutWeight(1).enabled(this.duration > 0 && !this.preparing).selectedColor('#FF645CAD')
          .onChange((value: number, mode: SliderChangeMode): void => this.seek(value, mode))
        Text(this.time(this.playhead) + ' / ' + this.time(this.duration)).fontSize(11).fontColor('#FF525A70')
      }.width('100%')
    }.width('100%').height('100%')
  }
}
