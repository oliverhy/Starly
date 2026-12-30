import { CodexComposerImage } from '../model/CodexComposerDrafts';

export interface ImageStageTransport {
  canStageImages(): boolean;
  canStageFiles(): boolean;
  stageFile(file: CodexComposerImage, progress: (percent: number) => void, current: () => boolean): Promise<boolean>;
  imageStageEpoch(): number;
  createRequestId(): string;
  stageImage(id: string, data: string, progress: (percent: number) => void): Promise<boolean>;
  releaseImage(id: string, epoch: number): void;
}

class UploadJob {
  key: number = 0;
  id: string = '';
  data: string = '';
  epoch: number = 0;
  percent: number = 0;
  expires: number = 0;
  timer: number = -1;
  file?: CodexComposerImage;
  batch: number[] = [];
  photo?: CodexComposerImage;
  error: string = '';
}

// Keep the identity separate from the URI: two drafts may attach the same photo.
export class CodexImageUploads {
  private jobs: Map<number, UploadJob> = new Map();
  private waiting: UploadJob[] = [];
  private active: number = 0;
  private transport: ImageStageTransport;
  private changed: () => void;

  constructor(transport: ImageStageTransport, changed: () => void) {
    this.transport = transport;
    this.changed = changed;
  }

  // -2: legacy on-send upload; -1: retry; 0..99: queued/receiving; 100: verified.
  progress(image: CodexComposerImage): number {
    const job = this.jobs.get(image.key);
    if (!job) return image.fileName ? -1 : -2;
    if (job.epoch !== this.transport.imageStageEpoch() ||
      (job.expires > 0 && Date.now() >= job.expires)) return -1;
    return job.percent;
  }

  references(images: CodexComposerImage[]): string[] | undefined {
    if (!images.some((image: CodexComposerImage): boolean => !!image.fileName || this.jobs.has(image.key))) return [];
    const refs: string[] = [];
    for (const image of images) {
      const job = this.jobs.get(image.key);
      if (!job || this.progress(image) !== 100) return undefined;
      refs.push(job.id);
    }
    return refs;
  }

  start(images: CodexComposerImage[]): void {
    if (!this.transport.canStageImages()) return;
    for (const image of images) {
      if (this.jobs.has(image.key)) continue;
      const job = new UploadJob();
      job.key = image.key;
      job.epoch = this.transport.imageStageEpoch();
      if (image.fileName) {
        job.file = image;
        job.id = image.transferId;
      } else {
        job.photo = image;
        job.id = this.transport.createRequestId();
      }
      job.data = image.data;
      this.jobs.set(image.key, job);
      this.waiting.push(job);
    }
    if (images.length > 1) {
      const batch = images.map((image: CodexComposerImage): number => image.key);
      for (const image of images) {
        const job = this.jobs.get(image.key);
        if (job?.file) job.batch = batch;
      }
    }
    this.changed();
    this.pump();
  }

  failure(image: CodexComposerImage): string {
    return this.jobs.get(image.key)?.error ?? '';
  }

  resumeBatch(images: CodexComposerImage[]): void {
    if (!images.some((image: CodexComposerImage): boolean => !!image.fileName) || !this.transport.canStageFiles()) return;
    const epoch = this.transport.imageStageEpoch();
    const stale = images.filter((image: CodexComposerImage): boolean => this.jobs.get(image.key)?.epoch !== epoch);
    if (!stale.length) return;
    this.remove(stale);
    this.start(images);
  }

  retry(image: CodexComposerImage): void {
    if (this.progress(image) !== -1 || !this.transport.canStageImages()) return;
    const batch = this.jobs.get(image.key)?.batch ?? [];
    this.remove([image]);
    this.start([image]);
    const job = this.jobs.get(image.key);
    if (job) job.batch = batch;
  }

  // A create RPC may already have consumed the references even if its receipt
  // never arrived. Keep the local bytes and require an explicit retry.
  invalidate(images: CodexComposerImage[]): void {
    let changed = false;
    for (const image of images) {
      const job = this.jobs.get(image.key);
      if (!job || job.percent !== 100) continue;
      if (job.timer >= 0) clearTimeout(job.timer);
      job.timer = -1;
      job.percent = -1;
      changed = true;
    }
    if (changed) this.changed();
  }

  remove(images: CodexComposerImage[]): void {
    for (const image of images) this.drop(image.key);
    this.changed();
  }

  clear(): void {
    Array.from(this.jobs.keys()).forEach((key: number): void => this.drop(key));
    this.waiting = [];
    this.changed();
  }

  private drop(key: number): void {
    const job = this.jobs.get(key);
    if (!job) return;
    this.jobs.delete(key);
    job.data = '';
    if (job.timer >= 0) clearTimeout(job.timer);
    if (!job.file) this.transport.releaseImage(job.id, job.epoch);
  }

  private pump(): void {
    while (this.active < 2 && this.waiting.length) {
      const job = this.waiting.shift();
      if (!job || this.jobs.get(job.key) !== job) continue;
      this.active++;
      this.run(job).finally((): void => {
        this.active--;
        this.pump();
      });
    }
  }

  private async run(job: UploadJob): Promise<void> {
    const current = (): boolean => this.jobs.get(job.key) === job;
    let ok = false;
    try {
      if (job.epoch === this.transport.imageStageEpoch() && this.transport.canStageImages()) {
        const report = (percent: number): void => {
          if (!current() || job.percent < 0 || job.epoch !== this.transport.imageStageEpoch()) return;
          if (percent <= job.percent) return;
          job.percent = Math.max(job.percent, Math.min(99, percent));
          this.changed();
        };
        if (job.file) {
          if (!this.transport.canStageFiles()) throw new Error('请连接支持附件的新版 PC Bridge');
          ok = await this.transport.stageFile(job.file, report, current);
        } else {
          ok = await this.transport.stageImage(job.id, job.data, report);
        }
      }
    } catch (_error) {
      if (job.file) job.error = (_error as Error).message || '文件读取失败';
      ok = false;
    }
    job.data = '';
    if (!current()) return;
    job.percent = ok && job.epoch === this.transport.imageStageEpoch() ? 100 : -1;
    if (job.percent === 100 && !job.file) {
      // Expire locally ahead of Bridge's ten-minute window.
      job.expires = Date.now() + 540000;
      job.timer = setTimeout((): void => {
        if (current()) {
          job.percent = -1;
          this.changed();
        }
      }, 540000);
    } else if (!job.file) {
      this.transport.releaseImage(job.id, job.epoch);
    } else if (job.percent === 100 && job.batch.length) {
      // Renew expired companions once when a slow recording finishes, not
      // indefinitely on a timer while a user leaves a draft in the editor.
      for (const key of job.batch) {
        const other = this.jobs.get(key);
        if (other?.photo && other.epoch === job.epoch && other.expires > 0 && Date.now() >= other.expires) {
          this.retry(other.photo);
        }
      }
    }
    this.changed();
  }
}
