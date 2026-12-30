import { webview } from '@kit.ArkWeb';
import { util } from '@kit.ArkTS';
import { common } from '@kit.AbilityKit';
import { fileUri } from '@kit.CoreFileKit';
import { CodexResource, codexPreviewKind, hasCodexPreviewProtocol } from '../model/CodexModels';
import { AttachmentReadSpec, attachmentRange } from '../model/CodexAttachmentRead';
import remoteInputClient from '../service/RemoteInputClient';
import files, { VIDEO_CACHE_LIMIT } from '../service/CodexResourceService';
import { CodexMediaPlayer } from './CodexMediaPlayer';

const READER = 'https://starly-attachment.invalid/';
const PRIVATE_POLICY = "default-src 'none'; img-src data: 'self'; style-src 'unsafe-inline'; media-src 'self'; form-action 'none'; base-uri 'none'; frame-src 'none'; connect-src 'none'; script-src 'none'";
interface DocumentPage { html: string; title: string; index: number; count: number; }

function inWeb(url: string): boolean {
  return /^https?:\/\/[^\s/?#@]+(?::[0-9]+)?(?:[/?#]|$)/i.test(url) &&
    !/[\\\u0000-\u001f]/.test(url) && !url.startsWith(READER);
}
function response(code: number, type: string, data: string): WebResourceResponse {
  const r = new WebResourceResponse();
  r.setResponseCode(code); r.setReasonMessage(code === 200 ? 'OK' : 'Unavailable');
  r.setResponseMimeType(type); r.setResponseEncoding('utf-8'); r.setResponseData(data);
  r.setResponseHeader([{headerKey:'Cache-Control',headerValue:'no-store'},
    {headerKey:'Content-Security-Policy',headerValue:PRIVATE_POLICY}]);
  return r;
}
function markup(content: string): string {
  return '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>' +
    'html{color-scheme:light dark}body{margin:16px;color:CanvasText;background:Canvas;font:16px/1.65 system-ui;overflow-wrap:anywhere}img,video,audio{max-width:100%;height:auto}video{width:100%;min-height:180px;background:#171a22}audio{width:100%}pre,table{display:block;overflow:auto}pre{padding:12px;background:#8787a51a;white-space:pre}table{border-collapse:collapse}td,th{border:1px solid #8886;padding:5px 10px;white-space:pre-wrap;min-width:2em}h1,h2{line-height:1.3}blockquote{border-left:3px solid #8886;padding-left:10px}small{opacity:.7}</style></head><body>' + content + '</body></html>';
}

@Component
export struct CodexAttachmentViewer {
  @Prop resource: CodexResource = new CodexResource();
  @Prop thread: string = '';
  onClose: () => void = (): void => {};
  onSaveLegacy: () => void = (): void => {};
  @State private status: string = '';
  @State private pageTitle: string = '';
  @State private page: number = 0;
  @State private count: number = 0;
  @State private busy: boolean = false;
  @State private saving: boolean = false;
  @State private ready: boolean = false;
  @State private expanded: boolean = false;
  @State private childURL: string = '';
  @State private failedPage: number = -1;
  @State private nativeMode: boolean = false;
  @State private webPlayback: boolean = false;
  @State private videoUri: string = '';
  @State private videoProgress: number = -1;
  private videoPath: string = '';
  onExpand: (expanded: boolean) => void = (_expanded: boolean): void => {};
  private controller: webview.WebviewController = new webview.WebviewController();
  private browser: webview.WebviewController = new webview.WebviewController();
  private base64: util.Base64Helper = new util.Base64Helper();
  private owner: string = '';
  private live: boolean = false;
  private html: string = '';
  private generation: number = 0;
  // Scoped to one open resource/version. No document previews are persisted.
  private documentPages: Map<number, DocumentPage> = new Map<number, DocumentPage>();

  aboutToAppear(): void {
    this.owner = remoteInputClient.createRequestId(); this.live = true;
    const k = this.kind();
    if (k === 'web') { this.ready = inWeb(this.resource.url); if (!this.ready) this.status = '不支持此网页地址'; }
    else if (k === 'info' || this.resource.size === 0) this.status = this.resource.size === 0 ? '空文件' : '此类型不执行或安装，仅显示文件信息。';
    else if (!hasCodexPreviewProtocol(this.resource)) this.status = '当前记录来自旧版 Bridge，请更新 Bridge 并刷新任务后预览。';
    else if (this.media()) {
      const tag = k === 'audio' ? 'audio' : 'video';
      const poster = k === 'video' ? ' poster="'+READER+'cover"' : '';
      this.html = markup('<'+tag+' controls preload="none" playsinline'+poster+' src="'+READER+'media"></'+tag+'><p><small>点播放后按需读取，可拖动进度。' +
        (this.canPlayNative() ? '播放卡住或黑屏时，可切换下方的兼容播放。' : '设备不支持此编码时，可另存原件。') +
        '</small></p>');
      this.ready = true;
    } else this.loadPage(0);
  }
  aboutToDisappear(): void {
    this.live = false; this.generation++; remoteInputClient.closeAttachmentReads(this.owner);
    this.releaseNativeVideo();
    this.documentPages.clear();
    this.html = '';
  }
  private kind(): string { return codexPreviewKind(this.resource); }
  private media(): boolean { return this.kind() === 'audio' || this.kind() === 'video'; }
  private canPlayNative(): boolean {
    return this.media() && hasCodexPreviewProtocol(this.resource) &&
      /\.(mp4|m4v|mov|webm|mp3|m4a|aac|wav|ogg|opus|flac)$/i.test(this.resource.name) && this.resource.size > 0 &&
      this.resource.size <= VIDEO_CACHE_LIMIT;
  }
  private switchStreaming(): void {
    if (!this.live || this.saving || this.nativeMode) return;
    ++this.generation;
    remoteInputClient.closeAttachmentReads(this.owner);
    this.status = '';
    this.webPlayback = !this.webPlayback;
  }
  private releaseNativeVideo(): void {
    this.videoUri = '';
    if (this.videoPath) files.releaseVideo(this.videoPath);
    this.videoPath = '';
    this.videoProgress = -1;
  }
  private async switchVideo(): Promise<void> {
    if (!this.live || this.saving || !this.canPlayNative()) return;
    const generation = ++this.generation;
    remoteInputClient.closeAttachmentReads(this.owner);
    this.status = '';
    this.releaseNativeVideo();
    this.webPlayback = false;
    this.nativeMode = !this.nativeMode;
    if (!this.nativeMode) return;
    this.videoProgress = 0;
    const active = (): boolean => this.live && this.nativeMode && generation === this.generation;
    try {
      const path = await files.stageVideo(this.getUIContext().getHostContext() as common.UIAbilityContext,
        this.resource.name, this.resource.size,
        (offset: number, length: number): Promise<string> => this.read('range', offset, length, 0),
        active, (percent: number): void => { if (active()) this.videoProgress = percent; });
      if (!active()) { files.releaseVideo(path); return; }
      this.videoPath = path;
      this.videoUri = fileUri.getUriFromPath(path);
      this.videoProgress = -1;
    } catch (_error) {
      if (!active()) return;
      this.releaseNativeVideo();
      this.nativeMode = false;
      this.status = '兼容播放准备失败，请检查连接、剩余空间或刷新任务后重试';
    }
  }
  private read(mode: string, offset: number, length: number, page: number): Promise<string> {
    const s = new AttachmentReadSpec();
    s.owner = this.owner; s.thread = this.thread; s.resource = this.resource;
    s.mode = mode; s.offset = offset; s.length = length; s.page = page;
    return remoteInputClient.readCodexAttachment(s);
  }
  private async loadPage(index: number): Promise<void> {
    if (!this.live || this.busy) return;
    this.status = ''; this.failedPage = -1;
    const cached = this.documentPages.get(index);
    if (cached !== undefined) {
      this.documentPages.delete(index);
      this.documentPages.set(index, cached);
      this.showDocumentPage(cached);
      return;
    }
    this.busy = true;
    const generation = ++this.generation;
    try {
      const raw = await this.read('document',0,0,index);
      if (!this.live || generation !== this.generation) return;
      const p = JSON.parse(files.decodeSource(raw)) as DocumentPage;
      if (p.index !== index || typeof p.html !== 'string' || typeof p.title !== 'string' ||
        !Number.isSafeInteger(p.count) || p.count <= index) throw new Error('无效的文档页');
      this.documentPages.set(index, p);
      if (this.documentPages.size > 3) {
        for (const oldest of this.documentPages.keys()) { this.documentPages.delete(oldest); break; }
      }
      this.showDocumentPage(p);
    } catch (e) {
      if (this.live && generation === this.generation) {
        this.status = String(e).replace(/^Error:\s*/,'');
        this.failedPage = index;
      }
    }
    finally { if (this.live && generation === this.generation) this.busy = false; }
  }
  private showDocumentPage(page: DocumentPage): void {
    this.html = markup(page.html || '<p>此页没有可显示的文字。</p>');
    this.page = page.index; this.count = page.count; this.pageTitle = page.title;
    if (this.ready) this.controller.loadUrl(READER+'view/'+page.index);
    this.ready = true;
  }
  private async fillRange(r: WebResourceResponse, start: number, end: number): Promise<void> {
    const generation = this.generation;
    try {
      const bytes = this.base64.decodeSync(await this.read('range',start,end-start+1,0));
      if (!this.live || generation !== this.generation || bytes.length !== end-start+1) throw new Error('片段已失效');
      r.setResponseData(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset+bytes.length));
    } catch (_error) {
      r.setResponseCode(503); r.setReasonMessage('Read interrupted'); r.setResponseHeader([]);
      r.setResponseData('');
      if (this.live && generation === this.generation) this.status = this.canPlayNative() ?
        '媒体片段读取失败，可切换兼容播放' : '媒体片段读取失败，请重新打开重试';
    } finally { r.setResponseIsReady(true); }
  }
  private async fillCover(r: WebResourceResponse): Promise<void> {
    const generation = this.generation;
    try {
      const bytes = this.base64.decodeSync(await this.read('poster',0,0,0));
      if (!this.live || this.nativeMode || generation !== this.generation) throw new Error('预览已关闭');
      r.setResponseData(bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.length));
    } catch (_error) { r.setResponseCode(404); r.setReasonMessage('No cover'); r.setResponseData(''); }
    finally { r.setResponseIsReady(true); }
  }
  private intercept(request: WebResourceRequest): WebResourceResponse | null {
    const url = request.getRequestUrl();
    if (this.nativeMode || !this.live) return response(403,'text/plain','');
    if (url.startsWith('data:image/')) return null;
    if (url === READER+'view/'+this.page) return response(200,'text/html',this.html);
    if (url === READER+'cover' && this.kind() === 'video' && this.live) {
      const cover = response(200,'image/jpeg',''); cover.setResponseIsReady(false);
      this.fillCover(cover); return cover;
    }
    if (url !== READER+'media' || !this.media() || !this.live) return response(403,'text/plain','');
    const total = this.resource.size;
    const method = request.getRequestMethod().toUpperCase();
    const hdr: Header[] = [{headerKey:'Accept-Ranges',headerValue:'bytes'}, {headerKey:'Cache-Control',headerValue:'no-store'}];
    if (method === 'HEAD') {
      const r = response(200,this.resource.mimeType,'');
      hdr.push({headerKey:'Content-Length',headerValue:String(total)}); r.setResponseHeader(hdr); return r;
    }
    if (method !== 'GET') return response(405,'text/plain','');
    const h = request.getRequestHeader().find((i: Header): boolean => i.headerKey.toLowerCase() === 'range');
    const range = attachmentRange(h?.headerValue ?? '',total);
    if (!range) {
      const r = response(416,'text/plain','');
      r.setResponseHeader([{headerKey:'Content-Range',headerValue:'bytes */'+total}]); return r;
    }
    const r = new WebResourceResponse(); r.setResponseIsReady(false);
    r.setResponseCode(206); r.setReasonMessage('Partial Content'); r.setResponseMimeType(this.resource.mimeType);
    hdr.push({headerKey:'Content-Range',headerValue:'bytes '+range.start+'-'+range.end+'/'+total});
    hdr.push({headerKey:'Content-Length',headerValue:String(range.end-range.start+1)}); r.setResponseHeader(hdr);
    this.fillRange(r,range.start,range.end);
    return r;
  }
  private async save(): Promise<void> {
    if (this.saving) return;
    if (this.videoProgress >= 0) return;
    if (!hasCodexPreviewProtocol(this.resource)) { this.onSaveLegacy(); return; }
    this.saving = true; this.status = '选择另存位置…';
    try {
      await files.saveRanges(this.getUIContext().getHostContext() as common.UIAbilityContext,
        this.resource.name,this.resource.size,(off: number,len: number): Promise<string> => this.read('range',off,len,0),
        (): boolean => this.live,(p: number): void => { if (this.live) this.status = '正在另存原件 '+p+'%'; });
      if (this.live) this.status = '原文件已保存';
    } catch (e) { if (this.live) this.status = String(e).replace(/^Error:\s*/,''); }
    finally { if (this.live) this.saving = false; }
  }

  @Builder private readerButton(label: string, action: () => void, enabled: boolean = true) {
    Button(label).height(34).fontSize(12).fontColor('#FF524C96').backgroundColor('#FFF0EEFA')
      .enabled(enabled).onClick((): void => action())
  }
  build() {
    Column({space:8}) {
      Row({space:6}) {
        Text(this.resource.title || this.resource.name || '网页').layoutWeight(1).fontSize(16).maxLines(2)
          .textOverflow({overflow:TextOverflow.Ellipsis}).fontWeight(FontWeight.Medium)
        if (this.kind() === 'web' || this.childURL) {
          if (this.childURL) {
            this.readerButton('返回附件', (): void => { this.childURL = ''; this.status = ''; })
          }
          this.readerButton('浏览器', (): void => {
            files.openWeb(this.getUIContext().getHostContext() as common.UIAbilityContext,this.childURL || this.resource.url)
              .catch((): void => { this.status = '无法打开系统浏览器'; });
          }, inWeb(this.childURL || this.resource.url))
        } else {
          this.readerButton('另存', (): void => { this.save(); }, !this.saving && this.videoProgress < 0 &&
            (hasCodexPreviewProtocol(this.resource) || this.resource.downloadable))
        }
        this.readerButton('关闭',this.onClose)
      }.width('100%')
      if (this.busy || this.status || this.pageTitle) {
        Row({ space: 8 }) {
          Text(this.busy ? '正在读取本页…' : this.status || this.pageTitle)
            .fontSize(12).fontColor('#FF626A7B').layoutWeight(1)
          if (!this.busy && this.failedPage >= 0) {
            this.readerButton('重试', (): void => { this.loadPage(this.failedPage); })
          }
        }.width('100%')
      }
      if ((this.kind() === 'web' && this.ready) || this.childURL) {
        Web({src:this.childURL || this.resource.url,controller:this.browser,incognitoMode:true})
          .fileAccess(false).javaScriptAccess(true).domStorageAccess(false).databaseAccess(false)
          .geolocationAccess(false).multiWindowAccess(false).mixedMode(MixedMode.None)
          .onPermissionRequest((e: OnPermissionRequestEvent): void => e.request.deny())
          .onScreenCaptureRequest((e: OnScreenCaptureRequestEvent): void => e.handler.deny())
          .onShowFileSelector((e: OnShowFileSelectorEvent): boolean => { e.result.handleFileList([]); return true; })
          .onOverrideUrlLoading((req: WebResourceRequest): boolean => !inWeb(req.getRequestUrl()))
          .onDownloadStart((): void => { this.status = '链接指向下载；若需保存，请在系统浏览器打开'; })
          .onErrorReceive((e: OnErrorReceiveEvent): void => { if (e.request.isMainFrame()) this.status = '网页加载失败，可在系统浏览器打开'; })
          .width('100%').layoutWeight(1)
      } else if (this.nativeMode) {
        if (this.videoUri.length > 0 && this.kind() === 'audio') {
          CodexMediaPlayer({ resource: this.resource, thread: this.thread, cachedUri: this.videoUri })
            .width('100%').layoutWeight(1)
        } else if (this.videoUri.length > 0) {
          Video({ src: this.videoUri })
            .controls(true).autoPlay(false).objectFit(ImageFit.Contain)
            .onError((): void => {
              if (this.live && this.nativeMode) this.status = '系统无法播放此编码，请切回分段播放或另存原件';
            })
            .width('100%').layoutWeight(1).backgroundColor('#FF171A22')
        } else {
          Column({ space: 10 }) {
            Text('正在准备兼容播放 · ' + this.videoProgress + '%').fontSize(14).fontColor('#FF41465A')
            Progress({ value: Math.max(0, this.videoProgress), total: 100, type: ProgressType.Linear })
              .width('75%').color('#FF645CAD')
          }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
        }
      } else if (this.ready && this.media() && !this.webPlayback) {
        CodexMediaPlayer({ resource: this.resource, thread: this.thread })
          .width('100%').layoutWeight(1)
      } else if (this.ready) {
        Web({src:READER+'view/'+this.page,controller:this.controller,incognitoMode:true})
          .javaScriptAccess(false).fileAccess(false).domStorageAccess(false).databaseAccess(false)
          .geolocationAccess(false).multiWindowAccess(false).mixedMode(MixedMode.None).mediaPlayGestureAccess(true)
          .onOverrideUrlLoading((req: WebResourceRequest): boolean => {
            const url = req.getRequestUrl();
            if (req.isMainFrame() && req.isRequestGesture() && inWeb(url)) this.childURL = url;
            return url !== READER+'view/'+this.page;
          })
          .onInterceptRequest((e: OnInterceptRequestEvent): WebResourceResponse | null => this.intercept(e.request))
          .width('100%').layoutWeight(1)
      } else {
        Column({space:8}) {
          Text(this.resource.name || this.resource.url).fontSize(16).maxLines(3)
          if (this.kind() !== 'web') { Text(this.resource.mimeType + ' · '+this.resource.size+' B').fontSize(12) }
        }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      }
      if (this.count > 1 || this.ready) {
        if (this.media() && this.canPlayNative()) {
          Text(this.nativeMode ? '临时缓存，关闭后清理' :
            '按需在线播放 · 兼容播放需临时缓存 ' + (this.resource.size / 1048576).toFixed(1) + ' MB')
            .fontSize(11).fontColor('#FF626A7B').width('100%')
        }
        Row({space:8}) {
          if (this.media() && !this.nativeMode) {
            this.readerButton(this.webPlayback ? '系统播放' : '网页播放',
              (): void => this.switchStreaming(), !this.saving)
          }
          if (this.canPlayNative()) {
            this.readerButton(this.nativeMode ? (this.videoProgress >= 0 ? '取消缓存' : '分段播放') : '兼容播放',
              (): void => { this.switchVideo(); }, !this.saving)
          }
          if (this.count > 1) {
            this.readerButton('上一页',(): void => { this.loadPage(this.page-1); },!this.busy && this.page>0)
            Text((this.page+1)+' / '+this.count).fontSize(12)
            this.readerButton('下一页',(): void => { this.loadPage(this.page+1); },!this.busy && this.page+1<this.count)
          }
          Blank()
          this.readerButton(this.expanded ? '还原' : '全屏',(): void => { this.expanded = !this.expanded; this.onExpand(this.expanded); })
        }.width('100%')
      }
    }.padding(12).width('100%').height('100%').backgroundColor('#FFFAFBFE')
  }
}
