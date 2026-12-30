import { fileIo } from '@kit.CoreFileKit';
import { util } from '@kit.ArkTS';
import { cryptoFramework } from '@kit.CryptoArchitectureKit';
import { CodexComposerImage } from '../model/CodexComposerDrafts';

const BLOCK_BYTES: number = 384 * 1024;

export class FileBlock {
  type: string = 'codex_file_stage';
  id: string = '';
  action: string;
  transferId: string;
  size: number;
  name: string = '';
  offset: number = 0;
  sha256: string = '';
  data: string = '';

  constructor(action: string, file: CodexComposerImage) {
    this.action = action;
    this.transferId = file.transferId;
    this.size = file.size;
  }
}

// The sender never retains the whole video. On resume re-hash the prefix
// locally, but send only the bytes beyond the receiver's durable offset.
export async function transferFile(file: CodexComposerImage, limit: number,
  send: (block: FileBlock) => Promise<number>, current: () => boolean,
  progress: (percent: number) => void): Promise<boolean> {
  if (!current()) return false;
  if (!file.size || file.size > limit) throw new Error('单文件限局域网 1 GB、公网 200 MB，且不能为空');
  const source = await fileIo.open(file.uri, fileIo.OpenMode.READ_ONLY);
  try {
    const initial = await fileIo.stat(source.fd);
    if (initial.size !== file.size) throw new Error('文件已变化，请重新选择');
    if (!current()) return false;
    const begin = new FileBlock('begin', file);
    begin.name = file.fileName;
    const resume = await send(begin);
    if (!Number.isInteger(resume) || resume < 0 || resume > file.size) throw new Error('附件续传位置无效');
    if (!current()) return false;
    progress(Math.floor(99 * resume / file.size));
    const md = cryptoFramework.createMd('SHA256');
    const encoder = new util.Base64Helper();
    const buffer = new ArrayBuffer(Math.min(BLOCK_BYTES, file.size));
    let cursor = 0;
    while (cursor < file.size) {
      if (!current()) return false;
      const length = Math.min(BLOCK_BYTES, (cursor < resume ? resume : file.size) - cursor);
      const count = await fileIo.read(source.fd, buffer, { length: length });
      if (count <= 0 || count > length) throw new Error('无法读取完整文件，请重新选择');
      const bytes = new Uint8Array(buffer, 0, count);
      await md.update({ data: bytes });
      if (cursor >= resume) {
        const part = new FileBlock('append', file);
        part.offset = cursor;
        part.data = await encoder.encodeToString(bytes);
        if (!current()) return false;
        if (await send(part) !== cursor + count) throw new Error('电脑分块确认异常，请重试');
        if (!current()) return false;
        progress(Math.floor(99 * (cursor + count) / file.size));
      }
      cursor += count;
    }
    const latest = await fileIo.stat(source.fd);
    if (latest.size !== file.size || initial.mtime !== latest.mtime) throw new Error('文件已变化，请重新选择');
    const finish = new FileBlock('finish', file);
    const digest = (await md.digest()).data;
    for (let i = 0; i < digest.length; i++) finish.sha256 += digest[i].toString(16).padStart(2, '0');
    return current() && await send(finish) === file.size && current();
  } finally {
    await fileIo.close(source);
  }
}
