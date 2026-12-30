import { IslandEntry } from './CodexSubmitMotion';

// Both labels can be identical. Never use text, timestamps or display indexes
// as identities; revisions and upstream positions guard changes during a drag.
export function orderStamp(items: IslandEntry[]): string {
  return JSON.stringify(items.map((e: IslandEntry): string =>
    JSON.stringify([e.thread, e.id, e.lane, e.position, e.textRevision])));
}

export function movableQueue(items: IslandEntry[]): boolean {
  if (items.length < 2 || items.length > 256 || !items[0].thread ||
    (items[0].lane !== 'native_queued' && items[0].lane !== 'queued')) return false;
  const seen = new Set<string>();
  let last = 0;
  for (const e of items) {
    if (!e.id || seen.has(e.id) || e.thread !== items[0].thread || e.lane !== items[0].lane ||
      !Number.isSafeInteger(e.position) || e.position <= last) return false;
    seen.add(e.id);
    last = e.position;
  }
  return true;
}

export function movedIds(items: IslandEntry[], stamp: string, from: number, to: number): string[] {
  if (from === to || from < 0 || from >= items.length || to < 0 || to >= items.length ||
    !Number.isInteger(from) || !Number.isInteger(to) || !movableQueue(items) || stamp !== orderStamp(items)) return [];
  const ids = items.map((e: IslandEntry): string => e.id);
  ids.splice(to, 0, ids.splice(from, 1)[0]);
  return ids;
}

export function dragSlot(from: number, delta: number, pitch: number, count: number): number {
  return Math.max(0, Math.min(count - 1, from + Math.round(delta / pitch)));
}

export function displaced(index: number, from: number, to: number): number {
  if (from < 0 || index === from) return 0;
  if (index > from && index <= to) return -1;
  if (index < from && index >= to) return 1;
  return 0;
}
