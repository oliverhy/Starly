import { common } from '@kit.AbilityKit';
import { fileIo, picker } from '@kit.CoreFileKit';
import { util } from '@kit.ArkTS';
import { http } from '@kit.NetworkKit';
import { ATTACHMENT_RANGE_BYTES } from '../model/CodexAttachmentRead';

export const VIDEO_CACHE_LIMIT: number = 128 * 1024 * 1024;

class CodexResourceService {
  private base64: util.Base64Helper = new util.Base64Helper();

  async openWeb(context: common.UIAbilityContext, url: string): Promise<void> {
    const normalized = url.trim();
    if (!normalized.startsWith('https://') && !normalized.startsWith('http://')) {
      throw new Error('链接地址无效');
    }
    await context.startAbility({
      action: 'ohos.want.action.viewData',
      uri: normalized,
      entities: ['entity.system.browsable']
    });
  }

  async saveBase64(context: common.UIAbilityContext, name: string, data: string): Promise<string> {
    if (data.length === 0) {
      throw new Error('电脑没有返回附件内容');
    }
    return await this.saveBytes(context, name, this.base64.decodeSync(data));
  }

  async saveText(context: common.UIAbilityContext, name: string, text: string): Promise<string> {
    return await this.saveBytes(context, name, new util.TextEncoder().encodeInto(text));
  }

  // Called only from the explicit Save original control. Keep an incomplete
  // transfer private; never publish half an attachment to the chosen URI.
  async saveRanges(context: common.UIAbilityContext, name: string, total: number,
    read: (offset: number, length: number) => Promise<string>, alive: () => boolean,
    progress: (percent: number) => void): Promise<void> {
    const options = new picker.DocumentSaveOptions();
    options.newFileNames = [this.safeFileName(name)];
    const uris = await new picker.DocumentViewPicker(context).save(options);
    if (!uris.length || !alive()) throw new Error('已取消保存');
    const temp = context.cacheDir + '/starly-export-' + util.generateRandomUUID(true);
    try {
      await this.stageRanges(temp, total, read, alive, progress);
      if (!alive()) throw new Error('已取消保存');
      const dest = fileIo.openSync(uris[0], fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.CREATE | fileIo.OpenMode.TRUNC);
      try { await fileIo.copyFile(temp, dest.fd); } finally { fileIo.closeSync(dest); }
    } finally {
      try { fileIo.unlinkSync(temp); } catch (_ignored) {}
    }
  }

  // Only requested by the compatibility player. Never use attachment paths or
  // names in a local URI, and never publish a partial file to the decoder.
  async stageVideo(context: common.UIAbilityContext, name: string, total: number,
    read: (offset: number, length: number) => Promise<string>, alive: () => boolean,
    progress: (percent: number) => void): Promise<string> {
    const extension = /\.(mp4|m4v|mov|webm|mp3|m4a|aac|wav|ogg|opus|flac)$/i.exec(name);
    if (!extension || !Number.isSafeInteger(total) || total <= 0 || total > VIDEO_CACHE_LIMIT) {
      throw new Error('此媒体请使用分段播放');
    }
    const temp = context.cacheDir + '/starly-video-' + util.generateRandomUUID(true) + extension[0].toLowerCase();
    try {
      await this.stageRanges(temp, total, read, alive, progress);
      if (!alive()) throw new Error('已停止读取');
      return temp;
    } catch (_error) {
      this.releaseVideo(temp);
      throw new Error('媒体缓存未完成');
    }
  }

  releaseVideo(path: string): void {
    if (!path) return;
    try { fileIo.unlinkSync(path); } catch (_ignored) {}
  }

  private async stageRanges(temp: string, total: number, read: (offset: number, length: number) => Promise<string>,
    alive: () => boolean, progress: (percent: number) => void): Promise<void> {
    const stage = fileIo.openSync(temp, fileIo.OpenMode.CREATE | fileIo.OpenMode.READ_WRITE);
    try {
      let done = 0;
      while (done < total) {
        if (!alive()) throw new Error('已停止读取');
        const len = Math.min(ATTACHMENT_RANGE_BYTES, total - done);
        const bytes = this.base64.decodeSync(await read(done, len));
        if (bytes.length !== len || !alive()) throw new Error('附件传输中断，请重试');
        let pos = 0;
        while (pos < len) {
          const n = await fileIo.write(stage.fd, bytes.buffer.slice(bytes.byteOffset+pos,bytes.byteOffset+len));
          if (n <= 0) throw new Error('暂存空间不足');
          if (!alive()) throw new Error('已停止读取');
          pos += n;
        }
        done += len; progress(Math.floor(done * 100 / total));
      }
    } finally {
      fileIo.closeSync(stage);
    }
  }

  private async saveBytes(context: common.UIAbilityContext, name: string, bytes: Uint8Array): Promise<string> {
    const options = new picker.DocumentSaveOptions();
    options.newFileNames = [this.safeFileName(name)];
    const uris = await new picker.DocumentViewPicker(context).save(options);
    if (uris.length === 0) {
      throw new Error('已取消保存');
    }
    const target = fileIo.openSync(
      uris[0], fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.CREATE | fileIo.OpenMode.TRUNC);
    try {
      let written = 0;
      while (written < bytes.length) {
        const size = fileIo.writeSync(target.fd, bytes.buffer.slice(bytes.byteOffset + written,
          bytes.byteOffset + bytes.length));
        if (size <= 0) throw new Error('文件写入未完成');
        written += size;
      }
    } finally {
      fileIo.closeSync(target);
    }
    return uris[0];
  }

  decodeSource(data: string): string {
    if (data.length === 0 || data.length > 9 * 1024 * 1024) {
      throw new Error('源码内容为空或超过预览上限');
    }
    const bytes = this.base64.decodeSync(data);
    if (bytes.length > 6 * 1024 * 1024) throw new Error('源码超过预览上限');
    const encoding = bytes[0] === 0xFF && bytes[1] === 0xFE ? 'utf-16le' :
      bytes[0] === 0xFE && bytes[1] === 0xFF ? 'utf-16be' : 'utf-8';
    const text = util.TextDecoder.create(encoding, { fatal: true }).decodeToString(bytes);
    if (text.includes('\u0000')) throw new Error('该文件不是可预览的 UTF-8 文本');
    return text;
  }

  async saveImageSource(context: common.UIAbilityContext, source: string, originalName: string = ''): Promise<string> {
    if (source.startsWith('https://') || source.startsWith('http://')) {
      const request = http.createHttp();
      let bytes: Uint8Array;
      try {
        const result = await request.request(source, {method:http.RequestMethod.GET,usingCache:false,
          expectDataType:http.HttpDataType.ARRAY_BUFFER,connectTimeout:8000,readTimeout:20000,maxLimit:12*1024*1024});
        if (result.responseCode !== 200 || !(result.result instanceof ArrayBuffer)) throw new Error('图片读取失败');
        bytes = new Uint8Array(result.result);
      } catch (_error) { throw new Error('无法取得网页原图；网络异常、站点限制或原图超过 12 MiB'); }
      finally { request.destroy(); }
      const ext = this.imageExtension(bytes);
      if (!ext) throw new Error('网页没有返回支持的图片，不会保存为图片');
      return this.saveBytes(context,this.imageFileName(originalName,ext),bytes);
    }
    if (!source.startsWith('data:image/') || !source.includes(',')) {
      throw new Error('当前图片不能直接保存');
    }
    const header = source.substring(0, source.indexOf(','));
    const mime = /^data:image\/(png|webp|gif|bmp|jpeg)(?:;|$)/i.exec(header);
    if (!mime) throw new Error('不支持保存此图片格式');
    const extension = mime[1].toLowerCase() === 'jpeg' ? 'jpg' : mime[1].toLowerCase();
    return await this.saveBase64(
      context, this.imageFileName(originalName,extension), source.substring(source.indexOf(',') + 1));
  }

  private imageFileName(name: string, ext: string): string {
    const leaf = name.replace(/\\/g,'/').split('/').pop() || '';
    return leaf ? leaf.replace(/\.[A-Za-z0-9]{1,8}$/,'')+'.'+ext : 'Starly-'+Date.now()+'.'+ext;
  }
  private imageExtension(b: Uint8Array): string {
    if (b.length < 12) return '';
    if (b[0]===137 && b[1]===80 && b[2]===78 && b[3]===71 && b[4]===13 && b[5]===10 && b[6]===26 && b[7]===10) return 'png';
    if (b[0]===255 && b[1]===216 && b[2]===255) return 'jpg';
    if (b[0]===71 && b[1]===73 && b[2]===70 && b[3]===56 && (b[4]===55 || b[4]===57) && b[5]===97) return 'gif';
    if (b[0]===82 && b[1]===73 && b[2]===70 && b[3]===70 && b[8]===87 && b[9]===69 && b[10]===66 && b[11]===80) return 'webp';
    return b[0]===66 && b[1]===77 ? 'bmp' : '';
  }

  private safeFileName(value: string): string {
    const trimmed = value.trim().replace(/[\\/:*?"<>|]/g, '_');
    return trimmed.length > 0 ? trimmed.substring(0, 120) : `Starly-${Date.now()}.bin`;
  }
}

export default new CodexResourceService();
