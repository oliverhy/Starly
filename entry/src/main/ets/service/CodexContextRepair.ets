import { CodexMessage, CodexThreadDetail, isCodexHistoryTextMessage } from '../model/CodexModels';
import remoteInputClient from './RemoteInputClient';

// The first snapshot can be sparse. Walk ONLY its missing interval on a
// separate request lane; never advance the user's history or live watermarks.
export class CodexContextRepair {
  private thread: string = '';
  private key: string = '';
  private session: string = '';
  private latest: string = '';
  private suspended: boolean = false;
  private before: string = '';
  private retryOnReconnect: string = '';
  private stopIds: string[] = [];
  private bodyIds?: Set<string>;
  private deferred?: CodexThreadDetail;
  private deferredTail: string[] = [];
  private requestId: string = '';
  private timer: number = -1;
  private retries: number = 0;
  private visited: Set<string> = new Set();
  private pending?: CodexThreadDetail;
  private ready: () => boolean;
  private commit: (rows: CodexMessage[], before: string) => boolean;

  constructor(ready: () => boolean, commit: (rows: CodexMessage[], before: string) => boolean) {
    this.ready = ready;
    this.commit = commit;
  }

  reset(): void {
    if (this.requestId) remoteInputClient.cancelCodexThreadRead(this.requestId);
    if (this.timer >= 0) clearTimeout(this.timer);
    this.timer = -1;
    this.thread = '';
    this.key = '';
    this.session = '';
    this.latest = '';
    this.requestId = '';
    this.pending = undefined;
    this.deferred = undefined;
    this.deferredTail = [];
    this.before = '';
    this.retryOnReconnect = '';
    this.stopIds = [];
    this.bodyIds = undefined;
    this.retries = 0;
    this.visited.clear();
  }

  setConnected(connected: boolean): void {
    if (this.suspended === !connected) return;
    this.suspended = !connected;
    if (!connected) {
      if (this.requestId) remoteInputClient.cancelCodexThreadRead(this.requestId);
      if (this.timer >= 0) clearTimeout(this.timer);
      this.timer = -1;
      this.requestId = '';
      this.pending = undefined;
      return;
    }
    // A refreshed snapshot alone must not restart a timed-out loop. A real
    // transport recovery can resume the exact unfinished page, however.
    if (!this.before) this.before = this.retryOnReconnect;
    this.retryOnReconnect = '';
    this.retries = 0;
    if (this.before) this.schedule(600);
  }

  observe(detail: CodexThreadDetail, previousIds: string[] = []): void {
    const previousTail = previousIds[0] ?? '';
    const rows = detail.messages;
    if (detail.updateMode !== 'latest') return;
    if (this.thread !== detail.id || this.session !== detail.syncSession) this.reset();
    if (!rows.length) return;
    const first = rows[0].id;
    const last = rows[rows.length - 1].id;
    // Older Bridges didn't include contextCursor. The 64 non-body cutoff
    // is an indication of a sparse page, not an invitation to load all history.
    const sparse = detail.contextCursor || (!detail.contextCursorKnown &&
      rows.length - rows.filter(isCodexHistoryTextMessage).length >= 64 ?
      last : '');
    const cursor = sparse || (previousTail ? detail.historyCursor || first : '');
    const target = previousTail || first;
    const anchor = cursor.replace(/^(rollout|native):/, '');
    const start = rows.findIndex((row: CodexMessage): boolean => row.id === anchor || row.aliases.includes(anchor));
    if (!cursor || start < 0 || anchor === target || (!previousTail && start === 0)) return;
    const key = JSON.stringify([detail.id, detail.syncSession, first, cursor]);
    if (this.key === key) return;
    if (this.thread === detail.id && this.session === detail.syncSession) {
      // The previous tail is still visible in the contiguous end of a
      // refresh. Appending one row must not replay hundreds of earlier rows.
      if (!previousTail && this.latest && start >= 0 && rows.slice(start).some((row: CodexMessage): boolean =>
        row.id === this.latest || row.aliases.includes(this.latest))) {
        this.key = key;
        this.latest = last;
        return;
      }
      if (this.before) {
        // Serialize overlapping refreshes. Keep only the newest right edge,
        // but never lose an earlier disjoint interval while it is queued.
        this.deferred = detail;
        if (!this.deferredTail.length) this.deferredTail = previousIds;
        return;
      }
    }
    this.reset();
    this.key = key;
    this.thread = detail.id;
    this.session = detail.syncSession;
    this.latest = last;
    this.before = cursor;
    const stop = rows.find((row: CodexMessage): boolean => row.id === target || row.aliases.includes(target));
    this.stopIds = stop ? [stop.id, ...stop.aliases] : [...previousIds];
    // Sparse snapshots omit tools, not conversation bodies. A disjoint
    // refresh while reading history may also need intervening text.
    if (!previousTail) {
      const ids = new Set<string>();
      rows.slice(0, start).filter(isCodexHistoryTextMessage).forEach((row: CodexMessage): void => {
        ids.add(row.id);
        row.aliases.forEach((id: string): void => { ids.add(id); });
      });
      this.bodyIds = ids;
    }
    this.schedule(320);
  }

  private finish(): void {
    if (this.timer >= 0) clearTimeout(this.timer);
    this.timer = -1;
    this.requestId = '';
    this.before = '';
    const next = this.deferred;
    const tail = this.deferredTail;
    this.deferred = undefined;
    this.deferredTail = [];
    if (next) this.observe(next, tail);
  }

  private schedule(delay: number): void {
    if (this.suspended) return;
    if (this.timer >= 0) clearTimeout(this.timer);
    const scheduled: number = setTimeout((): void => {
      if (this.timer !== scheduled || this.suspended || this.requestId) return;
      this.timer = -1;
      if (!this.before) return;
      if (!this.ready()) {
        this.schedule(450);
        return;
      }
      if (this.pending) {
        this.consume(this.pending);
        return;
      }
      const id = 'context-' + remoteInputClient.createRequestId();
      this.requestId = id;
      this.timer = setTimeout((): void => { this.fail(id); }, 15000);
      remoteInputClient.requestCodexThread(this.thread, this.before, 15, id).then((ok: boolean): void => {
        if (!ok) this.fail(id);
      }).catch((): void => { this.fail(id); });
    }, delay);
    this.timer = scheduled;
  }

  fail(id: string): void {
    if (!id || id !== this.requestId) return;
    remoteInputClient.cancelCodexThreadRead(id);
    this.requestId = '';
    if (++this.retries <= 2) this.schedule(this.retries * 1200);
    else {
      this.retryOnReconnect = this.before;
      this.finish();
    }
  }

  accept(page: CodexThreadDetail, id: string): void {
    if (!id || id !== this.requestId || page.id !== this.thread) return;
    if (this.session && page.syncSession && this.session !== page.syncSession) {
      this.finish();
      return;
    }
    if (page.updateMode !== 'older' || page.historyCursorStale || !page.messages.length) {
      this.fail(id);
      return;
    }
    clearTimeout(this.timer);
    this.timer = -1;
    this.requestId = '';
    this.retries = 0;
    this.pending = page;
    this.schedule(0);
  }

  private consume(page: CodexThreadDetail): void {
    this.pending = undefined;
    const index = page.messages.findIndex((row: CodexMessage): boolean =>
      this.stopIds.some((id: string): boolean => id === row.id || row.aliases.includes(id)));
    const rows = index < 0 ? page.messages : page.messages.slice(index);
    const known = this.bodyIds;
    if (index < 0 && known && rows.some((row: CodexMessage): boolean =>
      isCodexHistoryTextMessage(row) && !known.has(row.id) && !row.aliases.some((id: string): boolean => known.has(id)))) {
      this.finish();
      return;
    }
    if (this.commit(rows, this.before) === false) {
      this.finish();
      return;
    }
    this.visited.add(this.before);
    const next = page.historyCursor;
    if (index >= 0 || !page.hasMoreBefore || !next || this.visited.has(next) || this.visited.size >= 64) {
      this.finish();
      return;
    }
    this.before = next;
    this.schedule(100);
  }
}
