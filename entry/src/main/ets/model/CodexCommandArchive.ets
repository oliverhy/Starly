import { CodexMessage } from './CodexModels';
import { codexTimelineItemIndex, isCodexArchivableCommand } from './CodexTimeline';

export const CODEX_COMMAND_HOLD_MS: number = 2800;
export const CODEX_COMMAND_ROW_GAP: number = 12;
export const CODEX_COMMAND_FOLD_MS: number = 398;
export const CODEX_COMMAND_FOLD_FRAME_MS: number = 34;
const MAX_RECENT_COMMANDS: number = 10;

// A reconnect can deliver dozens of completed commands against a long,
// paged timeline. Index only that batch, and only when actually consulted.
export class CodexCommandLookup {
  private rows: CodexMessage[];
  private batch: boolean;
  private ids: Map<string, number> = new Map<string, number>();
  private aliases: Map<string, number> = new Map<string, number>();
  private ready: boolean = false;

  constructor(rows: CodexMessage[], batch: boolean) {
    this.rows = rows;
    this.batch = batch;
  }

  slot(id: string): number {
    if (!this.batch) return codexTimelineItemIndex(this.rows, id);
    if (!this.ready) {
      this.rows.forEach((item: CodexMessage, index: number): void => {
        if (!this.ids.has(item.id)) this.ids.set(item.id, index);
        for (const alias of item.aliases) {
          if (!this.aliases.has(alias)) this.aliases.set(alias, index);
        }
      });
      this.ready = true;
    }
    return this.ids.get(id) ?? this.aliases.get(id) ?? -1;
  }

  previous(item: CodexMessage): CodexMessage | undefined {
    const slot = this.slot(item.id);
    if (slot >= 0) return this.rows[slot];
    if (!item.aliases.length) return undefined;
    if (!this.batch) return this.rows.find((row: CodexMessage): boolean => item.aliases.includes(row.id));
    // Match the earliest canonical row, regardless of incoming alias order.
    let first = this.rows.length;
    for (const alias of item.aliases) first = Math.min(first, this.ids.get(alias) ?? first);
    return first < this.rows.length ? this.rows[first] : undefined;
  }
}

export class CodexCommandFoldPose {
  id: string = '';
  sequence: number = 0;
  slotHeight: number = 0;
}

export function planCodexCommandFold(id: string, measuredHeight: number): CodexCommandFoldPose {
  const pose = new CodexCommandFoldPose();
  pose.id = id;
  // The native visible index can precede measurement during a relayout.
  // Use the collapsed command row's minimum height until we have its rect.
  pose.slotHeight = Number.isFinite(measuredHeight) && measuredHeight > CODEX_COMMAND_ROW_GAP ?
    measuredHeight : 44 + CODEX_COMMAND_ROW_GAP;
  return pose;
}

export function canPreviewCodexCommand(next: CodexMessage, previous: CodexMessage | undefined,
  fromDelta: boolean, now: number): boolean {
  if (!isCodexArchivableCommand(next) || !next.id || !next.turnId) return false;
  if (previous !== undefined) {
    // Completion of a visibly running command is live even if it started long ago.
    return previous.turnId === next.turnId && previous.role === 'activity' &&
      previous.activityKind === next.activityKind && previous.activityStatus === 'running';
  }
  const stamp = next.timestamp > 100000000000 ? next.timestamp : next.timestamp * 1000;
  // Replays and history snapshots must not replay old command entrances.
  return fromDelta && stamp > 0 && now - stamp <= 12000 && stamp - now <= 6000;
}

export class CodexCommandArchive {
  private deadlines: Map<string, number> = new Map<string, number>();

  hold(id: string, now: number): void {
    if (this.deadlines.size >= MAX_RECENT_COMMANDS || this.deadlines.has(id)) return;
    this.deadlines.set(id, now + CODEX_COMMAND_HOLD_MS);
  }

  due(now: number): string[] {
    const result: string[] = [];
    this.deadlines.forEach((at: number, id: string): void => {
      if (at <= now) result.push(id);
    });
    return result;
  }

  next(): number {
    let next = -1;
    this.deadlines.forEach((at: number): void => {
      if (next < 0 || at < next) next = at;
    });
    return next;
  }

  ids(): Set<string> { return new Set<string>(this.deadlines.keys()); }

  release(ids: string[]): void {
    ids.forEach((id: string): void => { this.deadlines.delete(id); });
  }

  clear(): void { this.deadlines.clear(); }
}
