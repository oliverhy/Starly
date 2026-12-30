import { AttachmentReadSpec, codexInlineFrame } from '../model/CodexAttachmentRead';
import { CodexMessage, CodexResource } from '../model/CodexModels';
import remoteInputClient from './RemoteInputClient';

class ThumbnailRead {
  spec: AttachmentReadSpec = new AttachmentReadSpec();
  listeners: Map<string, (source: string) => void> = new Map();
  once: Set<string> = new Set();
  active: boolean = false;
  failed: boolean = false;
  refreshed: boolean = false;
}

// One small frame per attachment revision. Never retain originals, URLs or
// rollouts here, and leave the attachment reader free for taps and playback.
export class CodexThumbnailStore {
  private cache: Map<string, string> = new Map();
  private reads: Map<string, ThumbnailRead> = new Map();
  private active: number = 0;
  private origins: Map<string, string> = new Map();

  reset(): void {
    this.cache.clear();
    this.origins.clear();
    this.reads.forEach((read: ThumbnailRead): void => {
      if (read.active) remoteInputClient.closeAttachmentReads(read.spec.owner);
    });
    this.reads.clear();
  }

  remember(thread: string, rows: CodexMessage[]): void {
    rows.forEach((row: CodexMessage): void => {
      row.images.forEach((source: string): void => {
        const frame = codexInlineFrame(source);
        if (!frame || !row.id) return;
        const key = thread + ':' + frame.resource.resourceId;
        this.origins.delete(key);
        this.origins.set(key, row.id);
        if (this.origins.size > 2048) this.origins.delete(Array.from(this.origins.keys())[0]);
      });
    });
  }

  watchFrame(owner: string, thread: string, source: string, ready: (source: string) => void,
    once: boolean = false): void {
    const frame = codexInlineFrame(source);
    if (!frame || !thread) {
      ready('');
      return;
    }
    this.watch(owner, thread, frame.resource, ready, 'inlineFrame', once);
  }

  watch(owner: string, thread: string, resource: CodexResource, ready: (source: string) => void,
    mode: string = 'thumbnail', once: boolean = false): void {
    if (!resource.hasThumbnail || !resource.version || !resource.resourceId || !thread) return;
    const key = mode + ':' + thread + ':' + resource.resourceId + ':' + resource.version;
    const hit = this.cache.get(key);
    if (hit) {
      this.cache.delete(key);
      this.cache.set(key, hit);
      ready(hit);
      return;
    }
    let read = this.reads.get(key);
    if (!read) {
      read = new ThumbnailRead();
      read.spec.owner = 'thumbnail-' + key;
      read.spec.thread = thread;
      read.spec.resource = resource;
      read.spec.mode = mode;
      this.reads.set(key, read);
    }
    read.listeners.set(owner, ready);
    if (once) read.once.add(owner);
    else read.once.delete(owner);
    read.failed = false;
    this.pump();
  }

  unwatch(owner: string): void {
    this.reads.forEach((read: ThumbnailRead, key: string): void => {
      if (!read.listeners.delete(owner)) return;
      read.once.delete(owner);
      if (read.listeners.size > 0) return;
      this.reads.delete(key);
      if (read.active) remoteInputClient.closeAttachmentReads(read.spec.owner);
    });
  }

  // A cached row can paint before its JPEG has been registered by a restarted
  // Bridge. Retry only visible subscriptions, not a previous tap or a timer.
  retryVisible(thread: string): void {
    this.reads.forEach((read: ThumbnailRead): void => {
      if (read.spec.thread !== thread || read.listeners.size === read.once.size) return;
      if (read.active) read.refreshed = true;
      else read.failed = false;
    });
    this.pump();
  }

  private pump(): void {
    this.reads.forEach((read: ThumbnailRead, key: string): void => {
      if (read.active || read.failed || this.active >= 2) return;
      this.active++;
      read.active = true;
      read.refreshed = false;
      this.fetch(key, read);
    });
  }

  private async fetch(key: string, read: ThumbnailRead): Promise<void> {
    let source = '';
    try {
      if (read.spec.mode === 'inlineFrame') {
        read.spec.frameMessageId = this.origins.get(read.spec.thread + ':' + read.spec.resource.resourceId) ?? '';
      }
      const data = await remoteInputClient.readCodexAttachment(read.spec);
      source = 'data:image/jpeg;base64,' + data;
    } catch (_error) {
      // A disconnected route cancels reads. A fresh page or re-entry can retry.
    }
    try {
      if (this.reads.get(key) !== read) return;
      read.active = false;
      if (source) {
        this.reads.delete(key);
        this.cache.set(key, source);
        if (this.cache.size > 64) this.cache.delete(Array.from(this.cache.keys())[0]);
        read.listeners.forEach((ready: (source: string) => void): void => ready(source));
      } else {
        read.failed = !read.refreshed;
        read.once.forEach((owner: string): void => {
          const done = read.listeners.get(owner);
          read.listeners.delete(owner);
          done?.('');
        });
        read.once.clear();
        if (read.listeners.size === 0) this.reads.delete(key);
        else if (read.failed && read.spec.mode === 'inlineFrame') {
          read.listeners.forEach((ready: (source: string) => void): void => ready(''));
        }
      }
    } finally {
      this.active--;
      this.pump();
    }
  }
}

export const codexThumbnails: CodexThumbnailStore = new CodexThumbnailStore();
