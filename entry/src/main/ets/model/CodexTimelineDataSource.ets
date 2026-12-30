import { CodexTimelineRow } from './CodexTimeline';

// Keep the native lazy List's index map in sync with the same projection
// used by history anchors and the jump-to-latest sentinel.
export class CodexTimelineDataSource implements IDataSource {
  private rows: CodexTimelineRow[] = [];
  private listeners: DataChangeListener[] = [];
  totalCount(): number { return this.rows.length; }
  getData(index: number): CodexTimelineRow { return this.rows[index]; }
  registerDataChangeListener(listener: DataChangeListener): void {
    if (!this.listeners.includes(listener)) this.listeners.push(listener);
  }
  unregisterDataChangeListener(listener: DataChangeListener): void {
    this.listeners = this.listeners.filter((value: DataChangeListener): boolean => value !== listener);
  }
  private notify(operations: DataOperation[]): void {
    this.listeners.forEach((listener: DataChangeListener): void => listener.onDatasetChange(operations));
  }

  update(rows: CodexTimelineRow[], start: number, removed: number,
    added: number, changed: number[], partial: boolean = false): void {
    if (!removed && !added && changed.length === 0) return;
    if (this.listeners.length === 0) {
      this.rows = rows.slice();
      return;
    }
    if (start < 0 || removed < 0 || added < 0 || start + removed > this.rows.length ||
      start + added > rows.length || this.rows.length - removed + added !== rows.length ||
      changed.some((i: number): boolean => i < 0 || i >= rows.length)) {
      this.rows = rows.slice();
      this.notify([{ type: DataOperationType.RELOAD }]);
      return;
    }
    // Snapshot the edit, not the entire observed list. Listener callbacks
    // still see the old summaries until the final CHANGE phase.
    const next = partial ? undefined : rows.slice();
    const inserts = added ? rows.slice(start, start + added) : [];
    const edits = partial ? changed.map((i: number): CodexTimelineRow => rows[i]) : [];
    // ArkUI ignores multiple operations for one index in the same batch.
    // Expose each phase's exact count, then change rows at their final indexes.
    // The phases run together before paint, without resetting measured rows.
    if (removed > 0) {
      this.rows.splice(start, removed);
      this.notify([{ type: DataOperationType.DELETE, index: start, count: removed }]);
    }
    if (added > 0) {
      this.rows.splice(start, 0, ...inserts);
      this.notify([{ type: DataOperationType.ADD, index: start, count: added }]);
    }
    if (next) this.rows = next;
    else changed.forEach((index: number, i: number): void => { this.rows[index] = edits[i]; });
    if (changed.length > 0) {
      this.notify(changed.map((index: number): DataOperation =>
        ({ type: DataOperationType.CHANGE, index: index })));
    }
  }
}
