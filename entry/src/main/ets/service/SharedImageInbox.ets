import { Want } from '@kit.AbilityKit';
import { uniformTypeDescriptor } from '@kit.ArkData';
import { systemShare } from '@kit.ShareKit';
import { CODEX_IMAGE_LIMIT } from '../model/CodexComposerDrafts';

type ShareListener = (uris: string[], error: string) => void;

// Keep only the current system grant in memory. This inbox never reads a file,
// selects a thread or contacts a computer; only the user can import the batch.
class SharedImageInbox {
  private listener?: ShareListener;
  private version: number = 0;
  private uris: string[] = [];
  private error: string = '';

  setListener(listener?: ShareListener): void {
    this.listener = listener;
    if (this.uris.length || this.error) this.notify();
  }

  accept(want: Want): boolean {
    if (want.action !== 'ohos.want.action.sendData') return false;
    this.dismiss();
    this.receive(want, this.version);
    return true;
  }

  dismiss(): void {
    this.version++;
    this.uris = [];
    this.error = '';
    this.notify();
  }

  private notify(): void {
    if (!this.listener) return;
    this.listener(this.uris.slice(), this.error);
    this.error = '';
  }

  private async receive(want: Want, version: number): Promise<void> {
    try {
      const records = (await systemShare.getSharedData(want)).getRecords();
      if (version !== this.version) return;
      if (records.length < 1 || records.length > CODEX_IMAGE_LIMIT) {
        this.error = '请从相册分享 1 到 ' + CODEX_IMAGE_LIMIT + ' 张图片';
      } else {
        const accepted: string[] = [];
        for (const record of records) {
          const uri = record.uri ?? '';
          if (!/^file:\/\/(media|docs)\/[^\s]/.test(uri) || uri.length > 4096 ||
            /[\\\x00-\x1f]|\/\.\.(\/|$)/.test(decodeURIComponent(uri)) ||
            !(record.utd === uniformTypeDescriptor.UniformDataType.IMAGE ||
            uniformTypeDescriptor.getTypeDescriptor(record.utd).belongsTo(uniformTypeDescriptor.UniformDataType.IMAGE))) {
            throw new Error('Invalid shared image');
          }
          if (!accepted.includes(uri)) accepted.push(uri);
        }
        this.uris = accepted;
      }
    } catch (_error) {
      if (version !== this.version) return;
      this.error = '无法读取分享内容，请从系统相册重新分享图片';
    }
    this.notify();
  }
}

export default new SharedImageInbox();
