import { webview } from '@kit.ArkWeb';
import { util } from '@kit.ArkTS';
import { makeCodexVisualizationDocument } from '../model/CodexVisualization';

@Component
export struct CodexVisualizationFrame {
  @Prop fragment: string = '';
  @Prop fullscreen: boolean = false;
  @State private failure: string = '';
  private controller: webview.WebviewController = new webview.WebviewController();
  private ready: boolean = false;
  private alive: boolean = false;
  private documentText: string = '';
  private sent: boolean = false;

  aboutToAppear(): void {
    this.alive = true;
    this.prepare().catch((): void => { if (this.alive) this.failure = '预览组件加载失败'; });
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.documentText = '';
  }

  private async prepare(): Promise<void> {
    const bytes = await this.getUIContext().getHostContext()?.resourceManager
      .getRawFileContent('visualization-lucide.min.js');
    if (!this.alive || bytes === undefined) return;
    const icons = util.TextDecoder.create('utf-8', { fatal: true }).decodeToString(bytes);
    this.documentText = makeCodexVisualizationDocument(this.fragment, icons);
    await this.load();
  }

  private async load(): Promise<void> {
    if (!this.alive || !this.ready || this.sent || this.documentText.length === 0) return;
    this.sent = true;
    try {
      await this.controller.runJavaScript(`window.StarlyVisualization.load(${JSON.stringify(this.documentText)});`);
    } catch (_error) {
      if (this.alive) this.failure = '交互预览无法加载，请在电脑端查看';
    }
  }

  build() {
    Stack() {
      Web({ src: $rawfile('starly-visualization-host.html'), controller: this.controller })
        .javaScriptAccess(true)
        .fileAccess(false)
        .domStorageAccess(false)
        .databaseAccess(false)
        .geolocationAccess(false)
        .blockNetwork(true)
        .multiWindowAccess(false)
        .mixedMode(MixedMode.None)
        .onPermissionRequest((event: OnPermissionRequestEvent): void => event.request.deny())
        .onScreenCaptureRequest((event: OnScreenCaptureRequestEvent): void => event.handler.deny())
        .onShowFileSelector((event: OnShowFileSelectorEvent): boolean => {
          event.result.handleFileList([]);
          return true;
        })
        .onOverrideUrlLoading((): boolean => true)
        .onPageEnd((): void => {
          if (!this.ready) {
            this.ready = true;
            this.load().catch((): void => { if (this.alive) this.failure = '预览组件加载失败'; });
          }
        })
        .width('100%')
        .height('100%')
      if (this.failure.length > 0) {
        Text(this.failure).fontSize(12).fontColor('#FFB42318').padding(16).backgroundColor('#FFFFFFFF')
      }
    }
    .width('100%')
    .height(this.fullscreen ? '100%' : 360)
    .backgroundColor('#FFFFFFFF')
    .clip(true)
  }
}
