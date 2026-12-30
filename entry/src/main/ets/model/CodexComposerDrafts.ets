// Session-only drafts: the active draft lives in the editor. Never serialize
// attachment data, or leave it available after changing computers.
export const CODEX_IMAGE_LIMIT: number = 9;
export const CODEX_IMAGE_BYTES: number = 12 * 1024 * 1024;
let imageSequence: number = 0;

export class CodexComposerImage {
  readonly key: number = ++imageSequence;
  uri: string = '';
  data: string = '';
  size: number = 0;
  fileName: string = '';
  transferId: string = '';
  isVideo: boolean = false;
  duration: string = '';
  poster: string = '';
  constructor(uri: string, data: string, size: number) {
    this.uri = uri;
    this.data = data;
    this.size = size;
  }
}

export class CodexComposerDraft {
  text: string = '';
  images: CodexComposerImage[] = [];

  constructor(text: string = '', images: CodexComposerImage[] = []) {
    this.text = text;
    this.images = images.slice();
  }

  imageChars(): number {
    return this.images.reduce((sum: number, image: CodexComposerImage): number =>
      sum + image.data.length + (image.poster?.length ?? 0), 0);
  }

  static sameImages(left: CodexComposerImage[], right: CodexComposerImage[]): boolean {
    return left.length === right.length &&
      left.every((image: CodexComposerImage, i: number): boolean => image.data === right[i].data &&
        ((!image.fileName && !right[i].fileName) || (!!image.transferId && image.transferId === right[i].transferId)));
  }

  // Request dedup is by content; clearing a draft requires the actual
  // selection that was sent, not a later re-selection of the same photos.
  static sameSelection(left: CodexComposerImage[], right: CodexComposerImage[]): boolean {
    return left.length === right.length && left.every((image: CodexComposerImage, i: number): boolean =>
      image.key === right[i].key && image.data === right[i].data);
  }
}

export class CodexComposerDrafts {
  private discard?: (images: CodexComposerImage[]) => void;
  constructor(discard?: (images: CodexComposerImage[]) => void) {
    this.discard = discard;
  }
  private saved: Map<string, CodexComposerDraft> = new Map();
  private imageChars: number = 0;

  private take(key: string): CodexComposerDraft | undefined {
    const draft = this.saved.get(key);
    if (draft) {
      this.saved.delete(key);
      this.imageChars -= draft.imageChars();
    }
    return draft;
  }

  swap(current: string, next: string, draft: CodexComposerDraft): CodexComposerDraft {
    const restored = this.take(next);
    this.take(current);
    if (current && (draft.text || draft.images.length)) {
      this.saved.set(current, draft);
      this.imageChars += draft.imageChars();
      // Evict whole drafts, never silently turn an image send into text only.
      while (this.saved.size > 24 || this.imageChars > 16 * 1024 * 1024 + 4096) {
        const keys = Array.from(this.saved.keys());
        const oldest = this.saved.size > 24 ? keys[0] :
          keys.find((key: string): boolean => !!this.saved.get(key)?.images.length) ?? keys[0];
        const evicted = this.take(oldest);
        if (evicted) this.discard?.(evicted.images);
      }
    }
    return restored ?? new CodexComposerDraft();
  }

  acknowledge(key: string, text: string, images: CodexComposerImage[]): void {
    const draft = this.saved.get(key);
    if (draft && draft.text.trim() === text && CodexComposerDraft.sameSelection(draft.images, images)) {
      this.take(key);
      this.discard?.(draft.images);
    }
  }
}
