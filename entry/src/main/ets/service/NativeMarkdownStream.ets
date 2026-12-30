import { create, CoreCall } from 'libstarly_core.so';
import { CodexMarkdownBlock, CodexMarkdownStream } from '../model/CodexMarkdown';

interface MarkdownPatch {
  keep: number;
  blocks?: CodexMarkdownBlock[];
  codeKey?: string;
  paragraphKey?: string;
}

export class NativeMarkdownStream {
  private call?: CoreCall;
  private previous: string = '';
  private blocks: CodexMarkdownBlock[] = [];

  reset(): void {
    this.call = undefined;
    this.previous = '';
    this.blocks = [];
  }

  render(source: string): CodexMarkdownBlock[] {
    const text = source.replace(/\r\n?/g, '\n');
    if (text === this.previous) return this.blocks;
    // Do not commit U+FFFD to the UTF-8 baseline when a UTF-16 typing
    // animation cuts a surrogate pair in half. Rejoin it on the next frame.
    const end = text.charCodeAt(text.length - 1);
    if (end >= 0xD800 && end <= 0xDBFF) return new CodexMarkdownStream().render(text);
    try {
      if (!this.call) this.call = create();
      const append = this.previous.length > 0 && text.startsWith(this.previous);
      const input = append ? text.substring(this.previous.length) : text;
      const patch = JSON.parse(this.call(append ? 'appendMarkdown' : 'markdown', input)) as MarkdownPatch;
      const next = this.blocks.slice(0, patch.keep);
      const extendedKey = patch.paragraphKey ?? patch.codeKey;
      if (extendedKey) {
        const old = this.blocks[patch.keep];
        const block = new CodexMarkdownBlock();
        block.kind = old.kind;
        block.offset = old.offset;
        block.language = old.language;
        block.text = old.text + input;
        block.key = extendedKey;
        next.push(block);
      } else if (patch.blocks) {
        for (const block of patch.blocks) next.push(block);
      } else {
        throw new Error('Incomplete Markdown patch');
      }
      this.previous = text;
      this.blocks = next;
      return next;
    } catch (_) {
      this.reset();
      return new CodexMarkdownStream().render(text);
    }
  }
}
