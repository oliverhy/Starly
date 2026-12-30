import { webview } from '@kit.ArkWeb';
import webRtcService from '../service/WebRtcService';

@Component
export struct WebRtcHost {
  private controller: webview.WebviewController = new webview.WebviewController();
  private permission: string = '{"javascriptProxyPermission":{"urlPermissionList":[' +
    '{"scheme":"resource","host":"rawfile","port":"","path":"/starly-webrtc.html"}]}}';

  aboutToDisappear(): void {
    webRtcService.detach(this.controller);
    try { this.controller.deleteJavaScriptRegister('StarlyRtcNative'); } catch (_error) {}
  }

  build() {
    Web({ src: $rawfile('starly-webrtc.html'), controller: this.controller })
      .javaScriptAccess(true)
      .fileAccess(false)
      .domStorageAccess(false)
      .geolocationAccess(false)
      .javaScriptProxy({ object: webRtcService.proxy, name: 'StarlyRtcNative',
        methodList: ['emit'], controller: this.controller, permission: this.permission })
      .onPageEnd((): void => webRtcService.attach(this.controller))
      .onOverrideUrlLoading((): boolean => true)
      .width(1)
      .height(1)
      .opacity(0.01)
      .hitTestBehavior(HitTestMode.None)
  }
}
