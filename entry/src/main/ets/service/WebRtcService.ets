import { webview } from '@kit.ArkWeb';

export class WebRtcEvent {
  type: string = '';
  sessionId: string = '';
  data: string = '';
}

export class WebRtcIceServer {
  urls: string[] = [];
  username: string = '';
  credential: string = '';
}

class WebRtcProxy {
  private receiver: (raw: string) => void;
  constructor(receiver: (raw: string) => void) { this.receiver = receiver; }
  emit(raw: string): void { this.receiver(raw); }
}

class WebRtcService {
  private controller: webview.WebviewController | null = null;
  private listener: ((event: WebRtcEvent) => void) | null = null;
  readonly proxy: WebRtcProxy = new WebRtcProxy((raw: string): void => this.receive(raw));

  setListener(listener: (event: WebRtcEvent) => void): void { this.listener = listener; }

  attach(controller: webview.WebviewController): void {
    this.controller = controller;
    const event = new WebRtcEvent();
    event.type = 'hostReady';
    this.listener?.(event);
  }

  detach(controller: webview.WebviewController): void {
    if (this.controller !== controller) return;
    this.controller = null;
    const event = new WebRtcEvent();
    event.type = 'hostGone';
    this.listener?.(event);
  }

  private receive(raw: string): void {
    const controller = this.controller;
    if (controller === null || raw.length > 16384) return;
    try {
      // The proxy is available only to this bundled local page, never an
      // arbitrary page or iframe, even if a navigation is attempted.
      if (controller.getLastJavascriptProxyCallingFrameUrl() !==
        'resource://rawfile/starly-webrtc.html') return;
      const parsed = JSON.parse(raw) as Record<string, Object>;
      const type = String(parsed['type'] ?? '');
      const sessionId = String(parsed['sessionId'] ?? '');
      if (!['offer', 'fragment', 'open', 'close'].includes(type) || !/^[a-f0-9]{32}$/.test(sessionId)) return;
      const event = new WebRtcEvent();
      event.type = type;
      event.sessionId = sessionId;
      event.data = String(parsed['data'] ?? '');
      this.listener?.(event);
    } catch (_error) {
    }
  }

  async start(sessionId: string, iceServers: WebRtcIceServer[]): Promise<boolean> {
    const controller = this.controller;
    if (controller === null || !/^[a-f0-9]{32}$/.test(sessionId)) return false;
    try {
      await controller.runJavaScript(`window.StarlyRtc.start(${JSON.stringify(sessionId)},${JSON.stringify(iceServers)});`);
      return this.controller === controller;
    } catch (_error) { return false; }
  }

  async answer(sessionId: string, description: string): Promise<boolean> {
    const controller = this.controller;
    if (controller === null || !/^[a-f0-9]{32}$/.test(sessionId) || description.length > 65536) return false;
    try {
      const parsed = JSON.parse(description) as Record<string, Object>;
      if (String(parsed['type'] ?? '') !== 'answer' || typeof parsed['sdp'] !== 'string') return false;
      await controller.runJavaScript(`window.StarlyRtc.answer(${JSON.stringify(sessionId)},${JSON.stringify(parsed)});`);
      return this.controller === controller;
    } catch (_error) { return false; }
  }

  async send(sessionId: string, value: string): Promise<boolean> {
    const controller = this.controller;
    if (controller === null || !/^[a-f0-9]{32}$/.test(sessionId) || value.length > 16384) return false;
    try {
      const result = await controller.runJavaScript(
        `window.StarlyRtc.send(${JSON.stringify(sessionId)},${JSON.stringify(value)});`);
      return this.controller === controller && result === 'true';
    } catch (_error) { return false; }
  }

  stop(): void {
    this.controller?.runJavaScript('window.StarlyRtc.stop();').catch((): void => {});
  }
}

export default new WebRtcService();
