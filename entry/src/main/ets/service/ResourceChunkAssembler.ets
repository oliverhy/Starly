import { cryptoFramework } from '@kit.CryptoArchitectureKit';
import { util } from '@kit.ArkTS';
import { CodexResourcePayload } from '../model/CodexModels';

const MAX_RESOURCE_BYTES: number = 6 * 1024 * 1024;
const CHUNK_CHARS: number = 256 * 1024;
const MAX_PENDING: number = 4;
const MAX_AGE_MS: number = 30000;

class ResourceAssembly {
  resourceId: string = '';
  name: string = '';
  mimeType: string = '';
  size: number = 0;
  count: number = 0;
  digest: string = '';
  updatedAt: number = 0;
  parts: string[] = [];
  md: cryptoFramework.Md = cryptoFramework.createMd('SHA256');
  hashing: Promise<void> = Promise.resolve();
}

// Resource frames are already protected by the current transport. This
// additionally rejects incomplete, mismatched or corrupted assemblies before
// exposing any bytes to the viewer or file-saving code.
export class ResourceChunkAssembler {
  private pending: Map<string, ResourceAssembly> = new Map<string, ResourceAssembly>();
  private generation: number = 0;
  private base64: util.Base64Helper = new util.Base64Helper();

  clear(): void {
    this.generation += 1;
    this.pending.clear();
  }

  cancel(requestId: string): void {
    this.pending.delete(requestId);
  }

  private async hashPart(id: string, entry: ResourceAssembly, index: number): Promise<void> {
    if (this.pending.get(id) !== entry) return;
    const decoded = this.base64.decodeSync(entry.parts[index]);
    const blockBytes = CHUNK_CHARS / 4 * 3;
    if (decoded.length !== Math.min(blockBytes, entry.size - index * blockBytes)) {
      throw new Error('图片大小校验失败');
    }
    await entry.md.update({ data: decoded });
  }

  async accept(value: Record<string, Object>): Promise<CodexResourcePayload | null> {
    const id = String(value['id'] ?? '');
    const resourceId = String(value['resourceId'] ?? '');
    const name = String(value['name'] ?? '附件');
    const mimeType = String(value['mimeType'] ?? '').toLowerCase();
    const size = Number(value['size'] ?? 0);
    const index = Number(value['index'] ?? -1);
    const count = Number(value['count'] ?? 0);
    const digest = String(value['sha256'] ?? '').toLowerCase();
    const data = String(value['data'] ?? '');
    const expectedChars = Math.floor((size + 2) / 3) * 4;
    const expectedCount = Math.ceil(expectedChars / CHUNK_CHARS);
    if (id.length === 0 || resourceId.length === 0 || !mimeType.startsWith('image/') ||
      !Number.isSafeInteger(size) || size <= 0 || size > MAX_RESOURCE_BYTES ||
      !Number.isSafeInteger(index) || index < 0 || !Number.isSafeInteger(count) ||
      count < 2 || count !== expectedCount || index >= count ||
      !/^[a-f0-9]{64}$/.test(digest)) {
      this.pending.delete(id);
      throw new Error('图片分块信息无效');
    }
    const expectedChunkChars = index === count - 1 ? expectedChars - CHUNK_CHARS * index : CHUNK_CHARS;
    if (data.length !== expectedChunkChars || !/^[A-Za-z0-9+/]*={0,2}$/.test(data) ||
      (index < count - 1 && data.includes('='))) {
      this.pending.delete(id);
      throw new Error('图片分块长度或编码无效');
    }
    const now = Date.now();
    this.pending.forEach((entry: ResourceAssembly, key: string): void => {
      if (now - entry.updatedAt > MAX_AGE_MS) this.pending.delete(key);
    });
    let entry = this.pending.get(id);
    if (entry === undefined) {
      if (index !== 0 || this.pending.size >= MAX_PENDING) throw new Error('图片分块缺失或队列已满');
      entry = new ResourceAssembly();
      entry.resourceId = resourceId;
      entry.name = name;
      entry.mimeType = mimeType;
      entry.size = size;
      entry.count = count;
      entry.digest = digest;
      this.pending.set(id, entry);
    }
    if (entry.resourceId !== resourceId || entry.name !== name || entry.mimeType !== mimeType ||
      entry.size !== size || entry.count !== count || entry.digest !== digest) {
      this.pending.delete(id);
      throw new Error('图片分块信息不一致');
    }
    if (index < entry.parts.length) {
      if (entry.parts[index] === data) return null;
      this.pending.delete(id);
      throw new Error('图片分块重复且内容不一致');
    }
    if (index !== entry.parts.length) {
      this.pending.delete(id);
      throw new Error('图片分块缺失，请重试');
    }
    entry.updatedAt = now;
    entry.parts.push(data);
    // WebRTC and WebSocket callbacks can deliver the next chunk before
    // the previous asynchronous digest update is done. Reserve order now.
    const current = entry;
    const generation = this.generation;
    current.hashing = current.hashing.then((): Promise<void> => this.hashPart(id, current, index));
    try {
      await current.hashing;
      if (generation !== this.generation) throw new Error('图片传输已取消');
      if (index !== count - 1 || this.pending.get(id) !== current) return null;
      const bytes = (await current.md.digest()).data;
      if (generation !== this.generation) throw new Error('图片传输已取消');
      if (this.pending.get(id) !== current) return null;
      let actual = '';
      for (let i = 0; i < bytes.length; i++) actual += bytes[i].toString(16).padStart(2, '0');
      if (actual !== digest) throw new Error('图片完整性校验失败，请重试');
    } catch (error) {
      if (generation === this.generation && this.pending.get(id) !== current) return null;
      if (this.pending.get(id) === current) this.pending.delete(id);
      throw new Error(error instanceof Error ? error.message : '图片分块校验失败');
    }
    this.pending.delete(id);
    const resource = new CodexResourcePayload();
    resource.requestId = id;
    resource.resourceId = resourceId;
    resource.name = name;
    resource.mimeType = mimeType;
    resource.size = size;
    resource.data = current.parts.join('');
    return resource;
  }
}
