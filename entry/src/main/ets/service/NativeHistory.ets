import { create, CoreCall } from 'libstarly_core.so';
import { CodexMessage, CodexResource } from '../model/CodexModels';
import { CodexHistoryWindow, codexTimelineItemIndex } from '../model/CodexTimeline';

interface RowKeys {
  ids: string[];
  aliases: string[];
  owners: number[];
  buckets: string[];
  split?: number;
  isolated?: number[];
}

interface ProjectedRow {
  id: string;
  aliases: string[];
  role: string;
  phase: string;
  text: string;
  turnId: string;
  turnState: string;
  deliveryState: string;
  timestamp: number;
  renderKey: string;
  retainedMedia: boolean;
  activityKind: string;
  activityStatus: string;
  activityDetail: string;
  activityDetailVersion: number;
  imageCount: number;
  images: number[];
  resources: number[];
}

interface Batch {
  rows: ProjectedRow[];
  indices: number[];
  count: number;
  base: number;
  split: number;
  protected: string[];
  authoritative: boolean;
}

interface Plan {
  edits: ProjectedRow[];
  order: number[];
  tail: string[];
  renamed: string[][];
  changed: boolean;
  additions: number[];
  linked: number[][];
  positions: (string | number)[][];
  repairedBody: boolean;
}

interface Placement {
  allow_prefix: boolean;
  count: number;
  before: number;
  anchors: number[];
  additions: number[];
}

export interface HistoryUpdate {
  rows: CodexMessage[];
  tail: string[];
  renamed: string[][];
  changed: boolean;
}

// Scope IDs to one synchronous call. Index the original media and command
// output so large previews and terminal results never enter the JSON payload.
class Projection {
  private strings: string[] = [];
  private ids: Map<string, number> = new Map<string, number>();
  private resources: CodexResource[] = [];
  private citations: Map<string, number> = new Map<string, number>();

  private ref(value: string): number {
    const id = this.ids.get(value);
    if (id !== undefined) return id;
    this.strings.push(value);
    this.ids.set(value, this.strings.length - 1);
    return this.strings.length - 1;
  }

  private cite(resource: CodexResource): number {
    const key = JSON.stringify(resource);
    const id = this.citations.get(key);
    if (id !== undefined) return id;
    this.resources.push(resource);
    this.citations.set(key, this.resources.length - 1);
    return this.resources.length - 1;
  }

  compact(m: CodexMessage): ProjectedRow {
    return {
      id: m.id, aliases: m.aliases.slice(), role: m.role, phase: m.phase, text: m.text,
      turnId: m.turnId, turnState: m.turnState, deliveryState: m.deliveryState, timestamp: m.timestamp,
      renderKey: m.renderKey, retainedMedia: !!m.retainedMedia, activityKind: m.activityKind,
      activityStatus: m.activityStatus, activityDetail: m.activityDetail ? String(this.ref(m.activityDetail)) : '',
      activityDetailVersion: m.activityDetailVersion, imageCount: m.imageCount,
      images: m.images.map((s: string): number => this.ref(s)),
      resources: m.resources.map((r: CodexResource): number => this.cite(r))
    };
  }

  restore(p: ProjectedRow): CodexMessage {
    const m = new CodexMessage();
    m.id = p.id;
    m.aliases = p.aliases;
    m.role = p.role;
    m.phase = p.phase;
    m.text = p.text;
    m.turnId = p.turnId;
    m.turnState = p.turnState;
    m.deliveryState = p.deliveryState;
    m.timestamp = p.timestamp;
    m.renderKey = p.renderKey;
    if (p.retainedMedia) m.retainedMedia = true;
    m.activityKind = p.activityKind;
    m.activityStatus = p.activityStatus;
    m.activityDetail = p.activityDetail ? this.strings[Number(p.activityDetail)] : '';
    m.activityDetailVersion = p.activityDetailVersion;
    m.imageCount = p.imageCount;
    m.images = p.images.map((n: number): string => this.strings[n]);
    m.resources = p.resources.map((n: number): CodexResource => this.resources[n]);
    return m;
  }
}

function equalList<T>(a: T[], b: T[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

// The UI can mutate receipts and thumbnail references in place. Equality
// must compare the captured fields, never just the reactive object identity.
function unchanged(a: ProjectedRow, b: ProjectedRow): boolean {
  return a.id === b.id && a.role === b.role && a.phase === b.phase && a.text === b.text &&
    a.turnId === b.turnId && a.turnState === b.turnState && a.timestamp === b.timestamp &&
    a.deliveryState === b.deliveryState && a.retainedMedia === b.retainedMedia && a.renderKey === b.renderKey &&
    a.activityKind === b.activityKind && a.activityStatus === b.activityStatus && a.activityDetail === b.activityDetail &&
    a.activityDetailVersion === b.activityDetailVersion && a.imageCount === b.imageCount &&
    equalList(a.aliases, b.aliases) && equalList(a.images, b.images) && equalList(a.resources, b.resources);
}

// A generation refers to exactly one native row table. Keep small window
// patches out of the archive table even when both use the 'latest' opcode.
class HistoryLane {
  call: CoreCall = create();
  base: number = 0;
  prior: ProjectedRow[] = [];
}

export class NativeHistory {
  private archive: HistoryLane = new HistoryLane();
  private window?: HistoryLane;

  reset(): void {
    this.archive = new HistoryLane();
    this.window = undefined;
  }

  constructor(privateIds: () => string[]) {
    this.protectedIds = privateIds;
  }

  private protectedIds: () => string[];

  private project(op: string, current: CodexMessage[], page: CodexMessage[], authoritative: boolean,
    older?: CodexHistoryWindow, smallPatch: boolean = false): HistoryUpdate | undefined {
    try {
      const index = new Projection();
      const source = page.length ? current.concat(page) : current;
      const transient = op === 'resolve';
      let lane = this.archive;
      if (smallPatch && source.length <= 256) {
        if (!this.window) this.window = new HistoryLane();
        lane = this.window;
      }
      const batch: Batch = {
        rows: [], count: source.length, indices: [], base: transient ? 0 : lane.base,
        split: current.length, protected: this.protectedIds(), authoritative: authoritative
      };
      const next: ProjectedRow[] = [];
      for (let i = 0; i < source.length; i++) {
        const row = index.compact(source[i]);
        next.push(row);
        if (batch.base && lane.prior[i] && unchanged(row, lane.prior[i])) continue;
        batch.indices.push(i);
        batch.rows.push(row);
      }
      const plan = JSON.parse(lane.call(op, JSON.stringify(batch))) as Plan;
      if (!transient) {
        lane.prior = next;
        lane.base = batch.base + 1;
      }
      const edits = plan.edits.map((p: ProjectedRow): CodexMessage => index.restore(p));
      const get = (i: number): CodexMessage => {
        const item = i < 0 ? edits[-1 - i] : source[i];
        if (!item) throw new Error('Invalid history index');
        return item;
      };
      const rows = plan.order.map(get);
      if (older) {
        older.page = rows;
        older.additions = plan.additions.map((i: number): CodexMessage => rows[i]);
        for (const pair of plan.linked) older.linked.set(pair[0], get(pair[1]));
        for (const entry of plan.positions) older.positions.set(entry[0] as string, entry[1] as number);
        older.repairedBody = plan.repairedBody;
      }
      return { rows: rows, changed: plan.changed, tail: plan.tail, renamed: plan.renamed };
    } catch (_) {
      this.reset();
      console.warn('[StarlyCore] history projection unavailable, using compatibility path');
      return undefined;
    }
  }

  private overlaps(rows: CodexMessage[], split?: number): number[][] | undefined {
    const keys: RowKeys = { ids: [], aliases: [], owners: [], buckets: [], split: split };
    let legacy = false;
    let protectedIds: Set<string> | undefined;
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (row.role === 'user' && row.text.trimStart().startsWith('<external_codex_apps_open_page>')) return undefined;
      // Keep real indices (including the queue) for anchors and animation.
      // A pending/recovered receipt or alias is never a detached placeholder.
      if (row.id.startsWith('local-')) {
        if (split === undefined || i >= split || row.role !== 'user' || row.aliases.length ||
          (row.deliveryState !== 'queued' && row.deliveryState !== 'native_queued')) return undefined;
        if (!protectedIds) protectedIds = new Set<string>(this.protectedIds());
        if (!protectedIds.has(row.id)) return undefined;
        if (!keys.isolated) keys.isolated = [];
        keys.isolated.push(i);
      }
      keys.ids.push(row.id);
      if (!legacy && row.id.length === 24 && /^[a-f0-9]+$/.test(row.id)) legacy = true;
      for (const alias of row.aliases) {
        keys.aliases.push(alias);
        keys.owners.push(i);
      }
    }
    if (legacy) {
      for (const row of rows) {
        keys.buckets.push(row.role === 'activity' || row.timestamp <= 0 ? '' :
          row.role + ':' + row.turnId + ':' + row.timestamp);
      }
    }
    try {
      const matches = this.archive.call('overlaps', JSON.stringify(keys));
      return matches === 'null' ? undefined : JSON.parse(matches) as number[][];
    } catch (_) {
      return undefined;
    }
  }

  dedup(rows: CodexMessage[]): CodexMessage[] | undefined {
    if (rows.length >= 16) {
      const pairs = this.overlaps(rows);
      if (pairs && pairs.length === 0) return rows.slice();
      if (pairs && pairs.length * 3 < rows.length) {
        // Only independent canonical duplicates remain. Keep the first
        // occurrence's position, but resolve each group in arrival order.
        const first = new Map<number, number>();
        const drop = new Set<number>();
        const subset: CodexMessage[] = [];
        for (const pair of pairs) {
          if (!first.has(pair[0])) {
            first.set(pair[0],first.size);
            subset.push(rows[pair[0]]);
          }
          subset.push(rows[pair[1]]);
          drop.add(pair[1]);
        }
        const merged = this.project('dedup', subset, [], false, undefined, true)?.rows;
        if (merged && merged.length === first.size) {
          const output: CodexMessage[] = [];
          for (let i = 0; i < rows.length; i++) {
            if (drop.has(i)) continue;
            const index = first.get(i);
            output.push(index === undefined ? rows[i] : merged[index]);
          }
          return output;
        }
      }
    }
    return this.project('dedup', rows, [], false)?.rows;
  }

  resolve(previous: CodexMessage, next: CodexMessage): CodexMessage | undefined {
    return this.project('resolve', [previous, next], [], false)?.rows[0];
  }

  // Only the reader's proven single-row edge can be merged in isolation.
  // A streaming patch must not evict the full snapshot's row generation.
  latestEdge(last: CodexMessage, next: CodexMessage): HistoryUpdate | undefined {
    return this.project('latest', [last], [next], false, undefined, true);
  }

  latest(current: CodexMessage[], page: CodexMessage[], authoritative: boolean): HistoryUpdate | undefined {
    // A refresh often revises a small contiguous window. Only isolate it
    // after Rust ruled out queue entries, alias cross-links and reordering.
    if (page.length > 0 && current.length >= 64 && page.length * 3 < current.length) {
      const pairs = this.overlaps(current.concat(page), current.length);
      if (pairs && pairs.length === page.length) {
        const start = pairs[0][0];
        let contiguous = true;
        for (let i = 0; i < pairs.length; i++) {
          if (pairs[i][0] !== start + i || pairs[i][1] !== current.length + i) {
            contiguous = false;
            break;
          }
        }
        if (contiguous) {
          const patch = this.project('latest', current.slice(start, start + page.length), page, authoritative, undefined, true);
          if (patch && !patch.changed) return patch;
          if (patch && patch.rows.length === page.length && !patch.renamed.length && !patch.tail.length) {
            const rows = current.slice();
            for (let i = 0; i < patch.rows.length; i++) rows[start + i] = patch.rows[i];
            patch.rows = rows;
            return patch;
          }
        }
      }
    }
    return this.project('latest', current, page, authoritative);
  }

  older(current: CodexMessage[], page: CodexMessage[]): CodexHistoryWindow | undefined {
    if (current.length + page.length >= 16) {
      const pairs = this.overlaps(current.concat(page), current.length);
      if (pairs) {
        const fast = new CodexHistoryWindow();
        const slots: number[] = [];
        const repairs: CodexMessage[] = [];
        let complete = true;
        for (const pair of pairs) {
          const live = current[pair[0]];
          const item = page[pair[1] - current.length];
          if (!equalList(live.aliases, item.aliases)) {
            complete = false;
            break;
          }
          if ((live.role === 'activity' && live.activityStatus === 'running' &&
            ['completed', 'failed', 'incomplete'].includes(item.activityStatus)) ||
            (live.role === 'assistant' && live.turnState === 'active' && item.turnState === 'completed')) {
            slots.push(pair[0]);
            repairs.push(item);
          }
          fast.positions.set(item.id,pair[0]);
        }
        if (complete) {
          // Unique IDs and identical aliases: only the rows needing repair
          // cross the native boundary. Positions still refer to the full list.
          if (slots.length > 0) {
            const part = new CodexHistoryWindow();
            const rows = slots.map((slot: number): CodexMessage => current[slot]);
            if (!this.project('older', rows, repairs, false, part, true)) return undefined;
            part.linked.forEach((row: CodexMessage, index: number): void => {
              fast.linked.set(slots[index],row);
            });
            fast.repairedBody = part.repairedBody;
          }
          fast.page = page;
          fast.additions = page.filter((row: CodexMessage): boolean => !fast.positions.has(row.id));
          return fast;
        }
      }
    }
    const window = new CodexHistoryWindow();
    return this.project('older', current, page, false, window) ? window : undefined;
  }

  insert(current: CodexMessage[], plan: CodexHistoryWindow, before: string): CodexMessage[] | undefined {
    try {
      const added = new Set<CodexMessage>(plan.additions);
      const cursor = before.replace(/^(native|rollout):/, '');
      const args: Placement = { count: current.length, allow_prefix: plan.linked.size === 0,
        before: plan.positions.get(cursor) ?? (cursor ? Math.max(0,codexTimelineItemIndex(current, cursor)) : 0),
        anchors: plan.page.map((m: CodexMessage): number => plan.positions.get(m.id) ?? -1),
        additions: [] };
      plan.page.forEach((m: CodexMessage, i: number): void => {
        if (added.has(m)) args.additions.push(i);
      });
      const encoded = this.archive.call('insert', JSON.stringify(args));
      if (encoded === 'prefix' && plan.linked.size === 0) return plan.additions.concat(current);
      const order = JSON.parse(encoded) as number[];
      return order.map((i: number): CodexMessage => i < 0 ? plan.page[-1 - i] : (plan.linked.get(i) ?? current[i]));
    } catch (_) {
      console.warn('[StarlyCore] history ordering unavailable, using compatibility path');
      return undefined;
    }
  }
}
