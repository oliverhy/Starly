import { util } from '@kit.ArkTS';

const FRAGMENT_BYTES: number = 8 * 1024;
const MAX_RESPONSE_BYTES: number = 9 * 1024 * 1024;
const MAX_TRANSFERS: number = 2;
const MAX_AGE_MS: number = 30000;

class RtcAssembly {
  size: number = 0;
  count: number = 0;
  updatedAt: number = 0;
  parts: Uint8Array[] = [];
}

// Experimental only: the session ID must come from authenticated signaling.
export class WebRtcFragments {
  private sessionId: string = '';
  private pending: Map<string, RtcAssembly> = new Map<string, RtcAssembly>();
  private base64: util.Base64Helper = new util.Base64Helper();

  reset(sessionId: string = ''): void {
    if (sessionId.length > 0 && !/^[a-f0-9]{32}$/.test(sessionId)) throw new Error('直连会话编号无效');
    this.sessionId = sessionId;
    this.pending.clear();
  }

  accept(frame: Record<string, Object>): string | null {
    const session = String(frame['sessionId'] ?? '');
    const id = String(frame['transferId'] ?? '');
    const index = Number(frame['index'] ?? -1);
    const count = Number(frame['count'] ?? 0);
    const size = Number(frame['size'] ?? 0);
    const data = String(frame['data'] ?? '');
    if (session !== this.sessionId || session.length === 0 || !/^[a-f0-9]{32}$/.test(id) ||
      !Number.isSafeInteger(size) || size <= 0 || size > MAX_RESPONSE_BYTES ||
      !Number.isSafeInteger(count) || count !== Math.ceil(size / FRAGMENT_BYTES) ||
      !Number.isSafeInteger(index) || index < 0 || index >= count ||
      data.length > Math.ceil(FRAGMENT_BYTES / 3) * 4 || !/^[A-Za-z0-9+/]*={0,2}$/.test(data)) {
      this.pending.delete(id);
      throw new Error('直连数据片段无效');
    }
    const bytes = this.base64.decodeSync(data);
    const expected = index === count - 1 ? size - (count - 1) * FRAGMENT_BYTES : FRAGMENT_BYTES;
    if (bytes.length !== expected) {
      this.pending.delete(id);
      throw new Error('直连数据片段长度无效');
    }
    const now = Date.now();
    this.pending.forEach((entry: RtcAssembly, key: string): void => {
      if (now - entry.updatedAt > MAX_AGE_MS) this.pending.delete(key);
    });
    let entry = this.pending.get(id);
    if (entry === undefined) {
      if (index !== 0 || this.pending.size >= MAX_TRANSFERS) throw new Error('直连数据片段缺失');
      entry = new RtcAssembly();
      entry.size = size;
      entry.count = count;
      this.pending.set(id, entry);
    }
    if (entry.size !== size || entry.count !== count || index !== entry.parts.length) {
      this.pending.delete(id);
      throw new Error('直连数据片段顺序不一致');
    }
    entry.updatedAt = now;
    entry.parts.push(bytes);
    if (entry.parts.length < count) return null;
    this.pending.delete(id);
    const joined = new Uint8Array(size);
    let offset = 0;
    entry.parts.forEach((part: Uint8Array): void => { joined.set(part, offset); offset += part.length; });
    return util.TextDecoder.create('utf-8', { fatal: true }).decodeToString(joined);
  }
}
