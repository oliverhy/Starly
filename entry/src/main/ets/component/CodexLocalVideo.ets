import { media } from '@kit.MediaKit';
import { fileIo } from '@kit.CoreFileKit';

// Read the picker grant through its fd. Video({src}) expects a sandbox URI
// and copying a recording to the sandbox first can double disk usage.
@Component
export struct CodexLocalVideo {
  uri: string = '';
  dismiss: () => void = (): void => {};
  private controller: XComponentController = new XComponentController();
  private player?: media.AVPlayer;
  private source?: fileIo.File;
  private generation: number = 0;
  @State playing: boolean = false;
  @State playhead: number = 0;
  @State duration: number = 0;
  @State status: string = '正在打开视频…';

  private async open(): Promise<void> {
    const version = ++this.generation;
    const current = (): boolean => version === this.generation;
    const error = (): void => {
      if (current()) this.status = '本机无法播放此视频，仍可上传原件';
    };
    try {
      const source = await fileIo.open(this.uri, fileIo.OpenMode.READ_ONLY);
      if (!current()) { await fileIo.close(source); return; }
      this.source = source;
      const player = await media.createAVPlayer();
      if (!current()) { await player.release(); return; }
      this.player = player;
      player.on('error', error);
      player.on('timeUpdate', (value: number): void => {
        if (current()) this.playhead = value;
      });
      player.on('stateChange', (state: media.AVPlayerState): void => {
        if (!current()) return;
        this.playing = state === 'playing';
        if (state === 'initialized') {
          player.surfaceId = this.controller.getXComponentSurfaceId();
          player.prepare().catch(error);
        } else if (state === 'prepared') {
          this.duration = player.duration;
          this.status = '';
          player.play().catch(error);
        } else if (state === 'completed') {
          this.playhead = 0;
        } else if (state === 'error') {
          error();
        }
      });
      player.fdSrc = { fd: source.fd, offset: 0, length: fileIo.statSync(source.fd).size };
    } catch (_error) {
      error();
    }
  }

  private async close(): Promise<void> {
    ++this.generation;
    const player = this.player;
    const source = this.source;
    this.player = undefined;
    this.source = undefined;
    try {
      if (player) await player.release();
    } finally {
      if (source) await fileIo.close(source);
    }
  }

  aboutToDisappear(): void {
    this.close().catch((): void => {});
  }

  private async toggle(): Promise<void> {
    const player = this.player;
    if (!player) return;
    if (this.playing) await player.pause();
    else await player.play();
  }

  build() {
    Column() {
      Row() {
        Text('视频预览').fontSize(16).fontColor(Color.White)
        Blank()
        Button('关闭').backgroundColor('#FF303441').height(34).onClick(() => this.dismiss())
      }.width('100%').padding(16)
      Stack() {
        XComponent({ id: 'starly-composer-video', type: XComponentType.SURFACE, controller: this.controller })
          .width('100%').height('100%').onLoad(() => { this.open(); })
        if (this.status) {
          Text(this.status).fontSize(14).fontColor(Color.White)
        }
      }.width('100%').layoutWeight(1)
      Row({ space: 12 }) {
        Button(this.playing ? '暂停' : '播放').backgroundColor('#FF524B91').enabled(this.duration > 0)
          .onClick(() => { this.toggle().catch((): void => { this.status = '无法继续播放'; }); })
        Slider({ value: this.playhead, min: 0, max: Math.max(this.duration, 1) })
          .layoutWeight(1).enabled(this.duration > 0).selectedColor('#FFAEA7FF')
          .onChange((value: number, mode: SliderChangeMode): void => {
            if (mode === SliderChangeMode.End || mode === SliderChangeMode.Click) this.player?.seek(Math.floor(value));
          })
      }.width('100%').padding(16)
    }.width('100%').height('100%').backgroundColor('#FF13141B')
  }
}
