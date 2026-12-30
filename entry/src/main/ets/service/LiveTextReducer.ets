// Applies append-only assistant text updates only against the exact expected
// in-memory base. A gap or stale base must trigger an authoritative snapshot.
class LiveTextBase {
  text: string;
  renderKey: string;

  constructor(text: string, renderKey: string) {
    this.text = text;
    this.renderKey = renderKey;
  }
}

export class LiveTextReducer {
  private texts: Map<string, LiveTextBase> = new Map<string, LiveTextBase>();

  clear(): void { this.texts.clear(); }

  // Only called for adjacent frames in an already validated replay, after
  // the current text was materialized. Live delivery never waits for a frame.
  canDeferReplayText(current: Record<string, Object>, next: Record<string, Object>): boolean {
    const turn = current['activeTurnId'];
    if (!turn || turn !== next['activeTurnId'] || current['status'] !== 'active' || next['status'] !== 'active' ||
      Number(current['revision'] ?? 0) > Number(next['revision'] ?? 0) ||
      (current['activities'] as Object[] | undefined)?.length ||
      (next['activities'] as Object[] | undefined)?.length) return false;
    const rows = current['messages'] as Record<string, Object>[] | undefined;
    const following = next['messages'] as Record<string, Object>[] | undefined;
    if (rows?.length !== 1 || following?.length !== 1) return false;
    const left = rows[0];
    const right = following[0];
    if (!left['id'] || left['id'] !== right['id'] || left['phase'] !== right['phase'] ||
      left['turnState'] !== right['turnState'] || left['timestamp'] !== right['timestamp']) return false;
    for (const row of [left, right]) {
      if (row['role'] !== 'assistant' || row['turnId'] !== turn ||
        (row['turnState'] && row['turnState'] !== 'active') || row['activityKind'] || row['deliveryState'] ||
        (row['aliases'] as Object[] | undefined)?.length || (row['resources'] as Object[] | undefined)?.length ||
        (row['images'] as Object[] | undefined)?.length || Number(row['imageCount'] ?? 0) > 0) return false;
    }
    const text = left['text'];
    const continuation = right['text'];
    if (typeof text !== 'string' || !text.trim() || text.trimStart().startsWith('::') ||
      (right['textAppend'] === undefined &&
        (typeof continuation !== 'string' || !continuation.startsWith(text)))) return false;
    for (const key of ['title', 'cwd', 'archived', 'model', 'effort', 'permissionMode', 'serviceTier',
      'completedTurnId', 'statusSource', 'statusEvent']) {
      if (current[key] !== next[key]) return false;
    }
    // Empty preview/time mean "unchanged" to the task list. In that case
    // the current frame may contain the only copy of the metadata.
    if ((current['preview'] && !next['preview']) ||
      (Number(current['updatedAt'] ?? 0) > 0 && !(Number(next['updatedAt'] ?? 0) > 0))) return false;
    return JSON.stringify(current['goal']) === JSON.stringify(next['goal']);
  }

  // A replay can contain appends based on earlier frames in the same batch.
  // Probe them on a private cache, leaving the live bases and wire data intact.
  validateReplay(updates: Record<string, Object>[], cursor: number): boolean {
    let hasAppend = false;
    for (const detail of updates) {
      if (Number(detail['contentSequence']) <= cursor) continue;
      const messages = detail['messages'];
      if (messages === undefined) continue;
      if (!Array.isArray(messages)) return false;
      for (const message of messages as Record<string, Object>[]) {
        if (!message || typeof message !== 'object') return false;
        if (message['textAppend'] !== undefined) hasAppend = true;
      }
    }
    if (!hasAppend) return true;
    const probe = new LiveTextReducer();
    probe.texts = new Map<string, LiveTextBase>(this.texts);
    for (const detail of updates) {
      if (Number(detail['contentSequence']) > cursor && !probe.apply(detail, true)) return false;
    }
    return true;
  }

  apply(detail: Record<string, Object>, validateOnly: boolean = false): boolean {
    const mode = String(detail['updateMode'] ?? 'latest');
    if (mode !== 'delta' && mode !== 'latest') return true;
    const threadId = String(detail['id'] ?? '');
    const rawMessages = detail['messages'];
    if (!Array.isArray(rawMessages) || threadId.length === 0) {
      if (mode === 'latest') this.clear();
      return true;
    }
    // A full read replaces the watched window. Do not let a later patch join
    // a baseline which was superseded by an intervening authoritative page.
    if (mode === 'latest') this.clear();
    const messages = rawMessages as Record<string, Object>[];
    for (let i = 0; i < messages.length; i++) {
      const message = messages[i];
      if (message === null || typeof message !== 'object') continue;
      const append = message['textAppend'];
      if (append !== undefined && (mode !== 'delta' || message['role'] !== 'assistant' ||
        typeof message['id'] !== 'string' || !message['id'] || typeof append !== 'string' ||
        typeof message['textBaseLength'] !== 'number' || typeof message['textBaseTail'] !== 'string' ||
        !message['textBaseTail'] || (message['text'] !== undefined && message['text'] !== ''))) {
        this.clear();
        return false;
      }
      if (message['role'] !== 'assistant') continue;
      const id = String(message['id'] ?? '');
      if (id.length === 0) continue;
      const key = `${threadId}\u0000${id}`;
      let text = String(message['text'] ?? '');
      if (append !== undefined) {
        const base = this.texts.get(key);
        const length = Number(message['textBaseLength'] ?? -1);
        const tail = String(message['textBaseTail'] ?? '');
        const addition = append as string;
        const expectedKey = message['textBaseRenderKey'];
        if (base === undefined || !Number.isSafeInteger(length) || base.text.length !== length ||
          (expectedKey !== undefined && (!base.renderKey || expectedKey !== base.renderKey)) ||
          !base.text.endsWith(tail) || addition.length === 0 || base.text.length + addition.length > 131072) {
          this.clear();
          return false;
        }
        text = base.text + addition;
        if (!validateOnly) message['text'] = text;
      }
      if (text.length <= 131072) {
        if (this.texts.size >= 64 && !this.texts.has(key)) {
          const oldest = this.texts.keys().next().value as string | undefined;
          if (oldest !== undefined) this.texts.delete(oldest);
        }
        this.texts.set(key, new LiveTextBase(text, String(message['renderKey'] ?? '')));
      } else {
        this.texts.delete(key);
      }
    }
    return true;
  }
}
