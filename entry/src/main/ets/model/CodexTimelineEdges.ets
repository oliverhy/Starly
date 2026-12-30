import { CodexMessage } from './CodexModels';
import { buildCodexTimeline, CodexArchiveWindow, CodexHistoryWindow, CodexTimelineRow,
  decorateCodexReadingRows } from './CodexTimeline';
import type { NativeHistory, HistoryUpdate } from '../service/NativeHistory';

// Index only immutable, unambiguous timelines. A different source, shared alias,
// queue placeholder or split/steered turn is always a full reconciliation.
const EDGE_LIMIT: number = 256;

class Keys {
  ids: Set<string> = new Set<string>();
  turns: Set<string> = new Set<string>();

  add(rows: CodexMessage[], prior?: Keys, sharedTurn: string = ''): boolean {
    let turn = '';
    for (const m of rows) {
      if (!m.turnId || !m.id || m.deliveryState || m.id.startsWith('local-') ||
        (m.id.length === 24 && /^[a-f0-9]+$/.test(m.id)) ||
        (m.role === 'user' && m.text.trimStart().startsWith('<external_codex_apps_open_page>'))) return false;
      if (turn !== m.turnId) {
        turn = m.turnId;
        if (this.turns.has(turn) || (turn !== sharedTurn && prior?.turns.has(turn))) return false;
        this.turns.add(turn);
      } else if (m.role === 'user') return false;
      if (this.ids.has(m.id) || prior?.ids.has(m.id)) return false;
      this.ids.add(m.id);
      for (const alias of m.aliases) {
        if (!alias || alias === m.id) continue;
        if (alias.startsWith('local-') || this.ids.has(alias) || prior?.ids.has(alias)) return false;
        this.ids.add(alias);
      }
    }
    return true;
  }

  extend(extra: Keys): void {
    extra.ids.forEach((id: string): void => { this.ids.add(id); });
    extra.turns.forEach((turn: string): void => { this.turns.add(turn); });
  }
}

export class CodexEdgeProjection {
  prefix: number = 0;
  end: number = 0; // old exclusive row bound, including sentinel for a tail change
  rows: CodexTimelineRow[] = [];
  atHead: boolean = false;
}

export class CodexTimelineEdges {
  private source?: CodexMessage[];
  // Plain reference to the very same array assigned to @State. Reading
  // the observed proxy once per slot for concat/slice crosses ArkUI for
  // every historical message. Never mutate either representation.
  private plain?: CodexMessage[];
  private active: string = '';
  private keys: Keys = new Keys();
  private plan?: CodexHistoryWindow;
  private extra?: Keys;
  private pending?: CodexMessage[];
  private headCount: number = 0;
  private year: number = 0;

  reset(rows: CodexMessage[], active: string, allow: boolean): void {
    this.source = undefined;
    this.plain = undefined;
    this.plan = undefined;
    this.extra = undefined;
    this.pending = undefined;
    this.keys = new Keys();
    if (!allow || rows.length < 48) return;
    const last = rows[rows.length - 1];
    if (last.deliveryState || last.id.startsWith('local-')) return;
    if (!this.keys.add(rows)) {
      this.keys = new Keys();
      return;
    }
    this.source = rows;
    this.active = active;
    this.year = new Date().getFullYear();
  }

  matches(rows: CodexMessage[]): boolean {
    return this.source !== undefined && this.source === rows;
  }

  items(rows: CodexMessage[]): CodexMessage[] {
    return this.matches(rows) && this.plain ? this.plain : rows;
  }

  // The old first turn may begin in this page. Never admit another user
  // boundary within that turn or any previously seen turn elsewhere.
  older(rows: CodexMessage[], page: CodexMessage[]): CodexHistoryWindow | undefined {
    if (!this.matches(rows) || !page.length || page.length > EDGE_LIMIT) return undefined;
    const first = rows[0];
    const shared = first.role !== 'user' && page[page.length - 1].turnId === first.turnId ? first.turnId : '';
    const extra = new Keys();
    if (!extra.add(page, this.keys, shared)) return undefined;
    const plan = new CodexHistoryWindow();
    plan.page = page;
    plan.additions = page;
    this.plan = plan;
    this.extra = extra;
    return plan;
  }

  cursor(rows: CodexMessage[], plan: CodexHistoryWindow, before: string): string {
    if (this.plan !== plan || !this.matches(rows)) return before;
    // Rust's unknown cursor and the first canonical item both mean slot 0.
    const key = before.replace(/^(native|rollout):/, '');
    return !this.keys.ids.has(key) || rows[0].id === key || rows[0].aliases.includes(key) ? '' : before;
  }

  prepend(rows: CodexMessage[], plan: CodexHistoryWindow, next: CodexMessage[]): boolean {
    if (this.plan !== plan || !this.matches(rows) || !this.extra ||
      next.length !== rows.length + plan.page.length || next[plan.page.length] !== rows[0] ||
      next[next.length - 1] !== rows[rows.length - 1]) return false;
    // There are no overlaps and a single insertion anchor. Confirm Rust
    // actually put the entire page at the front, not at an interior cursor.
    for (let i = 0; i < plan.page.length; i++) if (next[i] !== plan.page[i]) return false;
    this.pending = next;
    this.headCount = plan.page.length;
    return true;
  }

  latest(rows: CodexMessage[], page: CodexMessage[], kernel: NativeHistory): HistoryUpdate | undefined {
    if (!this.matches(rows) || page.length !== 1 || page[0].role !== 'assistant') return undefined;
    const last = rows[rows.length - 1];
    const next = page[0];
    const extra = new Keys();
    const replace = next.id === last.id;
    if (replace) {
      if (next.role !== last.role || next.turnId !== last.turnId || next.deliveryState ||
        next.aliases.length !== last.aliases.length ||
        next.aliases.some((key: string, i: number): boolean => key !== last.aliases[i])) return undefined;
    } else if (!extra.add(page, this.keys, last.turnId)) return undefined;
    // Keep Rust's resolution of a draft/final pair, including retained media.
    // No earlier identity, source pair or queue entry can match this item.
    const patch = kernel.latestEdge(last, next);
    if (replace && patch && !patch.changed) return patch;
    if (!patch || !patch.changed || patch.renamed.length || patch.rows.length !== (replace ? 1 : 2)) return undefined;
    const item = patch.rows[patch.rows.length - 1];
    if (item.id !== next.id || item.turnId !== next.turnId || item.role !== next.role || item.deliveryState ||
      item.aliases.length !== next.aliases.length ||
      item.aliases.some((key: string, i: number): boolean => key !== next.aliases[i]) ||
      (!replace && patch.rows[0] !== last)) return undefined;
    const merged = this.items(rows).slice();
    if (replace) merged[merged.length - 1] = item;
    else merged.push(item);
    patch.rows = merged;
    this.plan = undefined;
    this.pending = merged;
    this.headCount = 0;
    this.extra = extra;
    return patch;
  }

  // Called only after the existing live-text guard matched the previous ID,
  // aliases, turn and presentation. A continuation cannot change this index.
  continued(rows: CodexMessage[], updated: CodexMessage[], observed: CodexMessage[]): void {
    if (!this.matches(rows)) return;
    const previous = rows[rows.length - 1];
    const last = updated[updated.length - 1];
    if (observed.length !== rows.length || last !== observed[observed.length - 1] || last.id !== previous.id ||
      last.turnId !== previous.turnId || last.deliveryState || last.aliases.length !== previous.aliases.length ||
      last.aliases.some((id: string, i: number): boolean => id !== previous.aliases[i])) {
      this.reset(observed, this.active, false);
      return;
    }
    this.source = observed;
    this.plain = updated;
    this.pending = undefined;
    this.plan = undefined;
    this.extra = undefined;
  }

  project(property: string, rows: CodexMessage[], active: string, shown: CodexTimelineRow[]): CodexEdgeProjection | undefined {
    const old = this.source;
    if (!old || this.year !== new Date().getFullYear() || shown[shown.length - 1]?.kind !== 'tail') return undefined;
    const assignment = property === 'selectedCodexMessages';
    if (assignment) {
      const expected = this.pending;
      // @State wraps the assigned array. Compare the contents of the two
      // boundaries, then bind to the actual observed object for future calls.
      if (!expected || !this.extra || rows.length !== expected.length || rows[0] !== expected[0] ||
        rows[rows.length - 1] !== expected[expected.length - 1] ||
        rows[this.headCount] !== expected[this.headCount]) return undefined;
    } else if (rows !== old || (property !== 'selectedCodexActiveTurnId' && property !== 'codexChatUserBrowsing')) {
      return undefined;
    }
    const result = assignment && this.headCount > 0 ? this.head(old, rows, active, shown) :
      this.tail(old, rows, active, shown);
    if (result) {
      if (assignment && this.extra) {
        this.keys.extend(this.extra);
        this.plain = this.pending;
      }
      this.pending = undefined;
      this.extra = undefined;
      this.plan = undefined;
      this.active = active;
      this.source = rows;
    }
    return result;
  }

  private dated(item: CodexMessage): boolean {
    if (item.role === 'activity' || item.timestamp <= 0) return false;
    return Number.isFinite(new Date(item.timestamp > 100000000000 ? item.timestamp : item.timestamp * 1000).getTime());
  }

  private head(old: CodexMessage[], rows: CodexMessage[], active: string,
    shown: CodexTimelineRow[]): CodexEdgeProjection | undefined {
    if (this.active !== active || (active && this.extra?.turns.has(active))) return undefined;
    // Recompute through a complete dated turn so the day label and byline
    // converge even when a page cuts through the middle of an activity group.
    let n = 0;
    let dated = false;
    while (n < old.length && n < EDGE_LIMIT) {
      if (n && dated && old[n].turnId !== old[n - 1].turnId) break;
      if (old[n].turnId === active) return undefined;
      if (this.dated(old[n])) dated = true;
      n++;
    }
    if (!dated || n >= old.length || n >= EDGE_LIMIT) return undefined;
    let stop = 0;
    while (stop < shown.length && stop <= EDGE_LIMIT * 2 && shown[stop].items[0] !== old[n]) stop++;
    if (!stop || stop >= shown.length || stop > EDGE_LIMIT * 2) return undefined;
    const result = new CodexEdgeProjection();
    result.atHead = true;
    result.end = stop;
    result.rows = decorateCodexReadingRows(buildCodexTimeline(rows.slice(0, n + this.headCount), ''));
    return result;
  }

  private tail(old: CodexMessage[], rows: CodexMessage[], active: string,
    shown: CodexTimelineRow[]): CodexEdgeProjection | undefined {
    const lastTurn = old[old.length - 1].turnId;
    if ((this.active && this.active !== lastTurn && this.keys.turns.has(this.active)) ||
      (active && active !== lastTurn && this.keys.turns.has(active))) return undefined;
    let start = old.length - 1;
    while (start && old[start - 1].turnId === lastTurn && old.length - start <= EDGE_LIMIT) start--;
    if (!start || old.length - start > EDGE_LIMIT) return undefined;
    // Seed the decoration state from the nearest dated non-group row.
    // Turn IDs are unique and contiguous, so assistantShown resets here.
    let prefix = shown.length - 2;
    while (prefix > 0 && shown[prefix].items[0] !== old[start] && shown.length - prefix <= EDGE_LIMIT + 2) prefix--;
    if (!prefix || shown[prefix].items[0] !== old[start]) return undefined;
    const context = new CodexArchiveWindow(rows);
    for (let i = prefix - 1; i >= 0 && prefix - i <= EDGE_LIMIT; i--) {
      const row = shown[i];
      const m = row.items[0];
      if (!m || row.kind !== 'message' || row.dockedCommand || !(m.timestamp > 0)) continue;
      const d = new Date(m.timestamp > 100000000000 ? m.timestamp : m.timestamp * 1000);
      if (!Number.isFinite(d.getTime())) continue;
      context.previousDay = d.getFullYear() + '-' + (d.getMonth() + 1) + '-' + d.getDate();
      break;
    }
    if (!context.previousDay) return undefined;
    const result = new CodexEdgeProjection();
    result.prefix = prefix;
    result.end = shown.length;
    result.rows = decorateCodexReadingRows(buildCodexTimeline(rows.slice(start), active), undefined, context);
    return result;
  }
}
