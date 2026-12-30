import { create, CoreCall } from 'libstarly_core.so';
import { LiveTextReducer } from './LiveTextReducer';

export interface StreamDecision {
  accepted: boolean;
  id: string;
  seq: number;
  retired: string[];
  retry: boolean;
  recover: boolean;
}

interface TextFrame {
  id: string;
  updateMode: string;
  messages: Record<string, Object>[];
}

// Keep network, cursor delivery and recovery policy in the client. Only pass
// assistant text to the kernel, never thumbnails or unrelated tool payloads.
export class NativeLiveTextReducer extends LiveTextReducer {
  private kernel: CoreCall = create();
  // A single display reference, not a second reconciliation cache. The
  // kernel validates every delta and owns all replay/eviction decisions.
  private visibleThread: string = '';
  private visibleId: string = '';
  private visibleText: string = '';
  // Only memoize the kernel's stateless classification of a difference.
  // Never cache an accepted packet, an absolute cursor or a channel switch.
  private priorStep: number = 0;
  private priorProgress: string = '';

  private forgetVisible(): void {
    this.visibleId = '';
    this.visibleThread = '';
    this.visibleText = '';
  }

  sequence(active: string, last: number, retired: string[], stream: string, seq: number): StreamDecision | undefined {
    try {
      // The caller holds the cursor. On the same channel, stream IDs and
      // the retired set cannot change; avoid a JSON round trip per token.
      if (active && active === stream && last > 0 && seq > 0 && Number.isSafeInteger(seq)) {
        const step = seq - last;
        if (!this.priorProgress || this.priorStep !== step) {
          this.priorProgress = this.kernel('progress', String(step));
          this.priorStep = step;
        }
        const progress = this.priorProgress;
        const accepted = progress !== 'stale';
        return { accepted: accepted, id: active, seq: accepted ? seq : last, retired: retired,
          retry: false, recover: progress === 'gap' };
      }
      return JSON.parse(this.kernel('sequence', JSON.stringify([active, last, retired, stream, seq]))) as StreamDecision;
    } catch (_) {
      // Stateless: the original client still holds the full stream cursor.
      return undefined;
    }
  }

  clear(): void {
    this.forgetVisible();
    try {
      this.kernel('resetText', '');
    } catch (_) {
      this.kernel = create();
    }
  }

  private frame(detail: Record<string, Object>): TextFrame | undefined {
    const source = detail['messages'];
    const frame: TextFrame = { id: String(detail['id'] ?? ''), updateMode: String(detail['updateMode'] ?? 'latest'), messages: [] };
    if (!Array.isArray(source) || !frame.id) return frame;
    for (const row of source as Record<string, Object>[]) {
      const item: Record<string, Object> = {};
      if (row && typeof row === 'object') {
        const append = row['textAppend'];
        if (append !== undefined) {
          if (typeof append !== 'string' || typeof row['id'] !== 'string' ||
            typeof row['textBaseLength'] !== 'number' || !Number.isSafeInteger(row['textBaseLength']) ||
            typeof row['textBaseTail'] !== 'string' || (row['text'] !== undefined && row['text'] !== '') ||
            (row['textBaseRenderKey'] !== undefined && typeof row['textBaseRenderKey'] !== 'string')) return undefined;
          item['textAppend'] = append;
          item['textBaseLength'] = row['textBaseLength'];
          item['textBaseTail'] = row['textBaseTail'];
          if (row['textBaseRenderKey'] !== undefined) item['textBaseRenderKey'] = row['textBaseRenderKey'];
        }
        if (row['role'] === 'assistant') {
          item['role'] = 'assistant';
          item['id'] = String(row['id'] ?? '');
          item['renderKey'] = String(row['renderKey'] ?? '');
          if (append === undefined) item['text'] = String(row['text'] ?? '');
        }
      }
      frame.messages.push(item);
    }
    return frame;
  }

  validateReplay(updates: Record<string, Object>[], cursor: number): boolean {
    const frames: TextFrame[] = [];
    let hasAppend = false;
    for (const detail of updates) {
      if (Number(detail['contentSequence']) <= cursor) continue;
      const rows = detail['messages'];
      if (rows !== undefined) {
        if (!Array.isArray(rows)) return false;
        for (const m of rows as Record<string, Object>[]) {
          if (!m || typeof m !== 'object') return false;
          if (m['textAppend'] !== undefined) hasAppend = true;
        }
      }
    }
    if (!hasAppend) return true;
    for (const detail of updates) {
      if (!(Number(detail['contentSequence']) > cursor)) continue;
      const frame = this.frame(detail);
      if (!frame) return false;
      frames.push(frame);
    }
    try {
      return this.kernel('probe', JSON.stringify(frames)) === 'true';
    } catch (_) {
      return false;
    }
  }

  apply(detail: Record<string, Object>, validateOnly: boolean = false): boolean {
    const mode = String(detail['updateMode'] ?? 'latest');
    if (mode !== 'delta' && mode !== 'latest') return true;
    try {
      const messages = detail['messages'];
      const single = Array.isArray(messages) && messages.length === 1 ?
        messages[0] as Record<string, Object> : undefined;
      if (single && !validateOnly && mode === 'delta' && this.visibleId &&
        detail['id'] === this.visibleThread && single['id'] === this.visibleId && single['role'] === 'assistant') {
        const delta = single['textAppend'];
        const len = single['textBaseLength'];
        const tail = single['textBaseTail'];
        const key = single['textBaseRenderKey'];
        if (typeof delta === 'string' && len === this.visibleText.length && typeof tail === 'string' &&
          (key === undefined || typeof key === 'string') && (single['text'] === undefined || single['text'] === '')) {
          const request = JSON.stringify([this.visibleThread, this.visibleId, String(single['renderKey'] ?? ''),
            len, tail, key, delta]);
          if (this.kernel('extend', request) !== 'true') {
            this.forgetVisible();
            return false;
          }
          this.visibleText += delta;
          single['text'] = this.visibleText;
          return true;
        }
      }
      this.forgetVisible();
      const frame = this.frame(detail);
      if (!frame) {
        this.clear();
        return false;
      }
      const result = this.kernel('apply', JSON.stringify(frame));
      if (result === 'null') return false;
      if (!validateOnly && result !== '[]') {
        const rows = detail['messages'] as Record<string, Object>[];
        if (result.startsWith('+')) {
          rows[0]['text'] = result.substring(1);
        } else {
          const patches = JSON.parse(result) as (number | string)[][];
          for (const patch of patches) rows[patch[0] as number]['text'] = patch[1] as string;
        }
      }
      if (!validateOnly && single && single['role'] === 'assistant' && frame.id) {
        const text = single['text'];
        if (typeof text === 'string' && text.length <= 131072) {
          this.visibleThread = frame.id;
          this.visibleId = String(single['id'] ?? '');
          this.visibleText = text;
        }
      }
      return true;
    } catch (_) {
      // Never apply a patch on another reducer's stale copy of the text.
      this.clear();
      return false;
    }
  }
}
