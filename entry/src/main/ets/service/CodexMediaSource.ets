import { media } from '@kit.MediaKit';
import { util } from '@kit.ArkTS';
import { AttachmentReadSpec, ATTACHMENT_RANGE_BYTES } from '../model/CodexAttachmentRead';
import { CodexResource, codexPreviewKind, hasCodexPreviewProtocol } from '../model/CodexModels';
import remoteInputClient from './RemoteInputClient';

class MediaRead {
  request: media.MediaSourceLoadingRequest;
  owner: string;
  generation: number = 0;
  sentHeader: boolean = false;

  constructor(request: media.MediaSourceLoadingRequest, owner: string) {
    this.request = request;
    this.owner = owner;
  }
}

// The URL only identifies a single in-memory MediaKit source. Never give the
// player a PC path, gateway credentials, or an arbitrary URL from an attachment.
export class CodexMediaSource {
  private readonly resource: CodexResource;
  private readonly thread: string;
  private readonly failed: (message: string) => void;
  private readonly url: string;
  private readonly decoder: util.Base64Helper = new util.Base64Helper();
  private readonly reads: Map<number, MediaRead> = new Map<number, MediaRead>();
  private nextId: number = 0;
  private closed: boolean = false;

  constructor(resource: CodexResource, thread: string, failed: (message: string) => void) {
    this.resource = resource;
    this.thread = thread;
    this.failed = failed;
    const suffix = /\.(mp3|m4a|aac|wav|ogg|opus|flac|mp4|m4v|mov|webm)$/i.exec(resource.name);
    this.url = 'https://starly-attachment.invalid/media' + (suffix ? suffix[0].toLowerCase() : '');
  }

  create(): media.MediaSource {
    const kind = codexPreviewKind(this.resource);
    if (this.closed || !this.thread || !hasCodexPreviewProtocol(this.resource) ||
      (kind !== 'audio' && kind !== 'video') || !Number.isSafeInteger(this.resource.size) || this.resource.size <= 0) {
      throw new Error('附件已失效，请刷新任务');
    }
    const loader: media.MediaSourceLoader = {
      open: (request: media.MediaSourceLoadingRequest): number => {
        if (this.closed || request.url !== this.url || this.reads.size >= 4) return 0;
        const id = ++this.nextId;
        this.reads.set(id, new MediaRead(request, remoteInputClient.createRequestId()));
        return id;
      },
      read: (id: number, offset: number, length: number): void => {
        const item = this.reads.get(id);
        if (!item) return;
        // A seek supersedes any outstanding bytes for this handle only.
        const generation = ++item.generation;
        if (generation > 1) remoteInputClient.closeAttachmentReads(item.owner);
        Promise.resolve().then((): Promise<void> => this.push(item, id, generation, offset, length))
          .catch((error: Error): void => {
            if (this.reads.get(id) !== item || generation !== item.generation) return;
            this.close(id);
            try { item.request.finishLoading(id, media.LoadingRequestError.LOADING_ERROR_NO_RESOURCE); } catch (_) {}
            this.failed(error.message || '媒体读取失败，请重试');
          });
      },
      close: (id: number): void => this.close(id)
    };
    const source = media.createMediaSourceWithUrl(this.url);
    source.setMediaResourceLoaderDelegate(loader);
    return source;
  }

  private async push(item: MediaRead, id: number, generation: number, offset: number, length: number): Promise<void> {
    const active = (): boolean => this.reads.get(id) === item && item.generation === generation;
    if (!active()) return;
    const total = this.resource.size;
    if (!Number.isSafeInteger(offset) || offset < 0 || offset > total ||
      !Number.isSafeInteger(length) || length < -1) throw new Error('播放位置无效');
    const end = length === -1 ? total : offset + Math.min(length, total - offset);
    if (!item.sentHeader) {
      const mime = this.resource.mimeType;
      const headers: Record<string, string> = {
        'Accept-Ranges': 'bytes', 'Content-Length': String(total),
        'Content-Type': /^(audio|video)\/[\w.+-]+$/i.test(mime) ? mime : 'application/octet-stream'
      };
      item.sentHeader = true;
      item.request.respondHeader(id, headers);
    }
    while (active() && offset < end) {
      const spec = new AttachmentReadSpec();
      spec.owner = item.owner;
      spec.thread = this.thread;
      spec.resource = this.resource;
      spec.mode = 'range';
      spec.offset = offset;
      spec.length = Math.min(ATTACHMENT_RANGE_BYTES, end - offset);
      const raw = await remoteInputClient.readCodexAttachment(spec);
      if (!active()) return;
      const bytes = this.decoder.decodeSync(raw);
      if (bytes.byteLength !== spec.length) throw new Error('媒体片段不完整，请刷新任务');
      let used = 0;
      while (active() && used < bytes.byteLength) {
        const data = bytes.buffer.slice(bytes.byteOffset + used, bytes.byteOffset + bytes.byteLength);
        const n = item.request.respondData(id, offset, data);
        // MediaKit issues another read after a seek (-2) or buffer pressure (-3).
        if (n === -2 || n === -3) return;
        if (!Number.isSafeInteger(n) || n <= 0 || n > data.byteLength) throw new Error('播放器无法接收媒体数据');
        offset += n;
        used += n;
      }
    }
    if (active() && offset === total) {
      item.request.finishLoading(id, media.LoadingRequestError.LOADING_ERROR_SUCCESS);
    }
  }

  private close(id: number): void {
    const item = this.reads.get(id);
    if (!item) return;
    this.reads.delete(id);
    remoteInputClient.closeAttachmentReads(item.owner);
  }

  release(): void {
    this.closed = true;
    this.reads.forEach((_item: MediaRead, id: number): void => this.close(id));
  }
}
