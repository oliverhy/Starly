import { cryptoFramework } from '@kit.CryptoArchitectureKit';
import { util } from '@kit.ArkTS';

export const IMAGE_CHUNK_CHARS: number = 256 * 1024;
const MAX_IMAGE_BYTES: number = 6 * 1024 * 1024;

export class PreparedImageChunks {
  mimeType: string = '';
  size: number = 0;
  digest: string = '';
  encoded: string = '';
  count: number = 0;
}

export class ImageChunkService {
  async prepare(dataUrl: string, mimeType: string, current?: () => boolean): Promise<PreparedImageChunks> {
    const marker = dataUrl.indexOf(',');
    const normalized = mimeType.toLowerCase();
    const header = marker >= 0 ? dataUrl.substring(0, marker).toLowerCase() : '';
    if (!['image/jpeg', 'image/png', 'image/webp', 'image/gif'].includes(normalized) ||
      header !== `data:${normalized};base64`) throw new Error('图片格式无效');
    const encoded = dataUrl.substring(marker + 1);
    if (encoded.length === 0 || encoded.length > Math.floor((MAX_IMAGE_BYTES + 2) / 3) * 4) {
      throw new Error('图片编码或大小无效');
    }
    const decoder = new util.Base64Helper();
    const md = cryptoFramework.createMd('SHA256');
    let size = 0;
    // Wire boundaries are complete base64 quartets. Feed the same digest
    // incrementally instead of decoding a second full-size photo on the UI thread.
    for (let start = 0; start < encoded.length; start += IMAGE_CHUNK_CHARS) {
      if (current && !current()) throw new Error('图片传输已中断');
      const end = Math.min(start + IMAGE_CHUNK_CHARS, encoded.length);
      const part = encoded.substring(start, end);
      if (!/^[A-Za-z0-9+/]*={0,2}$/.test(part) || (end < encoded.length && part.includes('='))) {
        throw new Error('图片编码或大小无效');
      }
      const decoded = decoder.decodeSync(part);
      size += decoded.length;
      if (decoded.length === 0 || size > MAX_IMAGE_BYTES) throw new Error('图片大小无效');
      await md.update({ data: decoded });
    }
    if (current && !current()) throw new Error('图片传输已中断');
    const bytes = (await md.digest()).data;
    let digest = '';
    for (let i = 0; i < bytes.length; i++) digest += bytes[i].toString(16).padStart(2, '0');
    const result = new PreparedImageChunks();
    result.mimeType = normalized;
    result.size = size;
    result.digest = digest;
    result.encoded = encoded;
    result.count = Math.ceil(encoded.length / IMAGE_CHUNK_CHARS);
    return result;
  }
}
