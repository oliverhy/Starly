import { util } from '@kit.ArkTS';
import { CodexMarkdownView } from './CodexMarkdownView';
import { formatCodexMessageForDisplay, visibleCodexStreamText } from '../model/CodexMarkdown';
import {
  DeepSeekModelSelection, DeepSeekPending, DeepSeekRequest, DeepSeekSession, DeepSeekText, deepSeekModelLabel,
  deepSeekProblem, mergeDeepSeekTexts, parseDeepSeekModelSelection, parseDeepSeekSessions, parseDeepSeekText,
  parseDeepSeekTexts, boundedDeepSeekText
} from '../model/DeepSeekModels';
import remoteInputClient from '../service/RemoteInputClient';
import deepSeekLabClient from '../service/DeepSeekLabClient';

// In-memory drafts and pending request IDs survive leaving the tab. No queued
// text is replayed on reconnect, relaunch, or route change.
const drafts: Map<string, string> = new Map<string, string>();
const submissions: Map<string, DeepSeekPending> = new Map<string, DeepSeekPending>();

@Component
export struct DeepSeekWorkspace {
  @Prop wide: boolean = false;
  @Prop computerOnline: boolean = false;
  @Prop labMode: boolean = false;
  @Prop composerMaxHeight: number = 160;
  onMessageHold: (text: string, event: GestureEvent) => void = (_text: string, _event: GestureEvent): void => {};
  @StorageProp('starlyConnectionDark') dark: boolean = false;
  @State private rows: DeepSeekSession[] = [];
  @State private selectedId: string = '';
  @State private history: DeepSeekText[] = [];
  @State private modelSelection: DeepSeekModelSelection = new DeepSeekModelSelection();
  @State private live: string = '';
  @State private liveTruncated: boolean = false;
  @State private busy: boolean = false;
  @State private draft: string = '';
  @State private notice: string = '';
  @State private warning: string = '';
  @State private search: string = '';
  @State private loading: boolean = false;
  @State private ready: boolean = false;
  @State private selectedReady: boolean = false;
  @State private pendingId: string = '';
  @State private pendingState: string = '';
  @State private more: boolean = false;
  @State private newBelow: boolean = false;
  @State private pageRequest: string = '';
  @State private tailProbeBefore: number = 0;
  private tailProbeStart: number = 0;
  @State private receiptCheckId: string = '';
  private receiptDeadline: number = 0;
  private route: string = '';
  private owner: string = '';
  private watch: string = '';
  private listRequest: string = '';
  private before: number = 0;
  private revision: number = 0;
  private attempt: string = '';
  private timer: number = -1;
  private listDeadline: number = 0;
  private watchDeadline: number = 0;
  private pageDeadline: number = 0;
  private emptyPageBudget: number = 0;
  private pageAnchorSeq: number = 0;
  private pageAnchorUntil: number = 0;
  private gapRetries: number = 0;
  private nextLabRetry: number = 0;
  private scrollTimer: number = -1;
  private followBottom: boolean = true;
  private scroller: Scroller = new Scroller();

  aboutToAppear(): void {
    remoteInputClient.setDeepSeekSink((frame: Record<string, Object>): void => {
      if (!this.labMode) this.receive(frame);
    });
    deepSeekLabClient.observe((frame: Record<string, Object>): void => {
      if (this.labMode) this.receive(frame);
    });
    this.tick();
    this.timer = setInterval((): void => this.tick(), 500);
  }

  aboutToDisappear(): void {
    this.cancelHistoryPage();
    this.unwatch();
    if (this.timer >= 0) clearInterval(this.timer);
    this.timer = -1;
    if (this.scrollTimer >= 0) clearTimeout(this.scrollTimer);
    this.scrollTimer = -1;
    remoteInputClient.setDeepSeekSink(null);
    deepSeekLabClient.observe(null);
    deepSeekLabClient.disconnect();
  }

  private request(type: string): DeepSeekRequest {
    const request = new DeepSeekRequest();
    request.type = type;
    request.id = util.generateRandomUUID(true);
    request.sessionId = this.selectedId;
    request.watchId = this.watch;
    return request;
  }

  private async send(request: DeepSeekRequest): Promise<boolean> {
    if (!this.routeIsCurrent()) return false;
    try {
      return this.labMode ? await deepSeekLabClient.send(request) : await remoteInputClient.sendDeepSeek(request);
    } catch (_error) {
      return false;
    }
  }

  private currentOwner(): string { return this.labMode ? 'lab' : remoteInputClient.deepSeekComputer(); }

  private routeIsCurrent(): boolean {
    // The UI timer polls at 500 ms. Validate synchronously before every I/O.
    return this.ready && this.owner === this.currentOwner() &&
      this.route === (this.labMode ? deepSeekLabClient.route() : remoteInputClient.deepSeekRoute());
  }

  private receiptKey(): string { return `${this.owner}|${this.selectedId}`; }

  private endSendWait(pending: DeepSeekPending): void {
    if (!this.labMode && remoteInputClient.withdrawUnsentGatewayFrame(pending.id)) {
      submissions.delete(this.receiptKey());
      this.warning = '公网发送超时，消息未发出，草稿已保留。';
    } else {
      pending.state = 'uncertain';
      if (!this.labMode) remoteInputClient.stopPendingGatewayRetry(pending.id);
    }
    this.updatePending();
  }

  private tick(): void {
    const now = Date.now();
    if (this.labMode && now >= this.nextLabRetry) {
      this.nextLabRetry = now + 2500;
      deepSeekLabClient.connect();
    }
    const route = this.labMode ? deepSeekLabClient.route() : remoteInputClient.deepSeekRoute();
    if (route !== this.route) {
      this.route = route;
      this.ready = route.length > 0;
      this.selectedReady = false;
      this.modelSelection = new DeepSeekModelSelection();
      this.attempt = '';
      this.busy = false;
      this.watch = '';
      this.listRequest = '';
      this.cancelHistoryPage();
      this.receiptCheckId = '';
      this.gapRetries = 0;
      this.loading = false;
      const pending = submissions.get(this.receiptKey());
      if (pending !== undefined && pending.state === 'sending') {
        this.endSendWait(pending);
      }
      if (this.ready) {
        const current = this.currentOwner();
        if (this.owner && current !== this.owner) {
          this.selectedId = '';
          this.live = '';
          this.history = [];
          this.rows = [];
          this.draft = '';
          this.search = '';
          this.notice = '';
          this.more = false;
          this.newBelow = false;
          this.followBottom = true;
          this.updatePending();
        }
        this.owner = current;
        this.refreshList();
      } else {
        this.warning = '';
      }
    }
    if (this.listRequest && now >= this.listDeadline) {
      this.listRequest = '';
      this.loading = false;
      this.warning = '会话列表读取超时，点刷新重试。';
    }
    if (this.watch && !this.selectedReady && this.watchDeadline > 0 && now >= this.watchDeadline) {
      this.watchDeadline = 0;
      this.warning = '会话同步超时，点刷新重试。';
    }
    if (this.pageRequest && now >= this.pageDeadline) {
      this.cancelHistoryPage(false);
      this.warning = '更早的消息暂未读取，点重试。';
    }
    if (this.receiptCheckId && now >= this.receiptDeadline) {
      this.receiptCheckId = '';
      this.warning = '核对超时，请稍后重试。指令不会重发。';
    }
    const pending = submissions.get(this.receiptKey());
    if (pending !== undefined && pending.state === 'sending' && now - pending.submittedAt >= 14000) {
      this.endSendWait(pending);
    }
  }

  private refreshList(): void {
    if (!this.ready || this.listRequest) return;
    const request = this.request('dsh_list');
    this.listRequest = request.id;
    this.listDeadline = Date.now() + 12000;
    this.loading = true;
    this.warning = '';
    this.send(request).then((sent: boolean): void => {
      if (sent || this.listRequest !== request.id) return;
      this.listRequest = '';
      this.loading = false;
      this.warning = '没能连接 DeepSeek 服务，请重试。';
    });
  }

  private select(session: DeepSeekSession): void {
    if (!this.routeIsCurrent()) return;
    if (session.id === this.selectedId && this.selectedReady) return;
    if (session.id === this.selectedId) {
      this.gapRetries = 0;
      this.follow();
      return;
    }
    if (this.scrollTimer >= 0) clearTimeout(this.scrollTimer);
    this.scrollTimer = -1;
    this.live = '';
    this.receiptCheckId = '';
    this.selectedId = session.id;
    this.history = [];
    this.more = false;
    this.before = 0;
    this.draft = drafts.get(this.receiptKey()) ?? '';
    this.notice = '';
    this.gapRetries = 0;
    this.followBottom = true;
    this.newBelow = false;
    this.updatePending();
    this.follow();
  }

  private follow(): void {
    if (!this.ready || !this.selectedId) return;
    const request = this.request('dsh_follow');
    this.watch = request.id;
    this.revision = 0;
    this.modelSelection = new DeepSeekModelSelection();
    this.watchDeadline = Date.now() + 12000;
    this.cancelHistoryPage();
    // Keep the last visible preview during a same-session gap. Only the new
    // watch's authoritative snapshot can resume it or replace it with history.
    this.attempt = '';
    this.busy = false;
    this.selectedReady = false;
    this.warning = '';
    this.send(request).then((sent: boolean): void => {
      if (!sent && this.watch === request.id && !this.selectedReady) {
        this.watchDeadline = 0;
        this.warning = '未能订阅会话。';
      }
    });
  }

  private unwatch(): void {
    if (this.watch) this.send(this.request('dsh_unfollow')).catch((): void => {});
    this.watch = '';
  }

  private leaveSession(): void {
    this.unwatch();
    if (this.scrollTimer >= 0) clearTimeout(this.scrollTimer);
    this.scrollTimer = -1;
    this.cancelHistoryPage();
    this.receiptCheckId = '';
    this.selectedId = '';
    this.selectedReady = false;
    this.notice = '';
    this.draft = '';
    this.updatePending();
    this.history = [];
    this.live = '';
    this.warning = '';
    this.refreshList();
  }

  private cancelHistoryPage(clearProbe: boolean = true): void {
    this.pageAnchorSeq = 0;
    this.emptyPageBudget = 0;
    if (clearProbe) {
      this.tailProbeBefore = 0;
      this.tailProbeStart = 0;
    }
    if (!this.pageRequest) return;
    if (!this.labMode) remoteInputClient.stopPendingGatewayRetry(this.pageRequest);
    this.pageRequest = '';
    this.pageDeadline = 0;
  }

  private loadOlder(): void {
    if (!this.selectedReady || (!this.tailProbeBefore && (!this.more || this.before < 1)) ||
      this.pageRequest || !this.routeIsCurrent()) return;
    if (!this.tailProbeBefore) this.followBottom = false;
    this.requestHistoryPage(3);
  }

  // A page can consist entirely of tool events. Limit each gesture to four
  // reads, and only chase a strictly decreasing cursor from this watch.
  private requestHistoryPage(remaining: number): void {
    const cursor = this.tailProbeBefore || (this.more ? this.before : 0);
    if (!this.selectedReady || cursor < 1 || this.pageRequest || !this.routeIsCurrent()) return;
    this.emptyPageBudget = remaining;
    const request = this.request('dsh_page');
    request.before = cursor;
    this.pageRequest = request.id;
    this.pageDeadline = Date.now() + 12000;
    this.send(request).then((sent: boolean): void => {
      if (!sent && this.pageRequest === request.id) {
        this.pageRequest = '';
        this.warning = '读取较早的消息失败。';
      }
    });
  }

  private validHistoryWindow(frame: Record<string, Object>, rows: DeepSeekText[]): boolean {
    const cursor = frame['before'];
    const records = frame['messages'];
    return typeof cursor === 'number' && Number.isSafeInteger(cursor) && cursor >= 0 &&
      typeof frame['hasMore'] === 'boolean' && (frame['hasMore'] !== true || cursor > 0) &&
      Array.isArray(records) && records.length === rows.length && rows.every((row: DeepSeekText, index: number): boolean =>
        index === 0 ? row.seq === cursor : row.seq > rows[index - 1].seq);
  }

  private applyHistoryTail(rows: DeepSeekText[], cursor: number, more: boolean): void {
    const incoming = mergeDeepSeekTexts([], rows, this.history);
    const first = incoming[0]?.seq ?? 0;
    const overlap = first > 0 ? this.history.findIndex((row: DeepSeekText): boolean => row.seq === first) : -1;
    // Only a shared message proves that the two transcript windows meet.
    // Keep the older-page cursor separate from a probe for the newest text.
    if (this.tailProbeStart) this.cancelHistoryPage();
    if (overlap > 0 && more) {
      this.history = this.history.slice(0, overlap).concat(incoming);
    } else {
      if (overlap !== 0 || !more || cursor !== this.before) this.cancelHistoryPage();
      this.history = incoming;
      this.before = cursor;
      this.more = more;
    }
  }

  private applyStreamMessage(row: DeepSeekText): void {
    // Snapshots and older pages are sorted and unique. New events normally
    // append; a correction only needs a lookup in the sorted sequence.
    let low = 0;
    let high = this.history.length;
    if (!high || this.history[high - 1].seq < row.seq) {
      this.history = this.history.concat([row]);
      return;
    }
    while (low < high) {
      const mid = Math.floor((low + high) / 2);
      if (this.history[mid].seq < row.seq) low = mid + 1;
      else high = mid;
    }
    const previous = this.history[low];
    if (previous.seq === row.seq) {
      const same = previous.role === row.role && previous.text === row.text && previous.truncated === row.truncated;
      if (same && previous.time === row.time) return;
      row.renderRevision = same ? previous.renderRevision : previous.renderRevision + 1;
    }
    const updated = this.history.slice();
    updated.splice(low, previous.seq === row.seq ? 1 : 0, row);
    this.history = updated;
  }

  private restorePageAnchor(seq: number, oldArea: Area, area: Area): void {
    if (seq !== this.pageAnchorSeq || this.followBottom || Date.now() > this.pageAnchorUntil) return;
    // Use the old first row's local displacement, not total content growth:
    // live output can grow at the other end in the same layout pass.
    const dy = Number(area.position.y) - Number(oldArea.position.y);
    if (!Number.isFinite(dy) || Math.abs(dy) < 0.5) return;
    this.pageAnchorSeq = 0;
    try { this.scroller.scrollBy(0, dy); } catch (_error) {}
  }

  private updatePending(): void {
    const pending = submissions.get(this.receiptKey());
    this.pendingId = pending?.id ?? '';
    this.pendingState = pending?.state ?? '';
  }

  private submit(): void {
    const text = this.draft.trim();
    if (!text || !this.selectedReady || !this.routeIsCurrent() || submissions.has(this.receiptKey())) return;
    const request = this.request('dsh_send');
    request.text = text;
    request.expiresAt = Date.now() + 20000;
    const key = this.receiptKey();
    const pending = new DeepSeekPending();
    pending.id = request.id;
    pending.state = 'sending';
    pending.submittedAt = Date.now();
    submissions.set(key, pending);
    this.updatePending();
    this.notice = '';
    this.warning = '';
    this.send(request).then((sent: boolean): void => {
      const item = submissions.get(key);
      if (!sent && item?.id === request.id) {
        item.state = 'uncertain';
        if (this.receiptKey() === key) this.updatePending();
      }
    });
  }

  private checkReceipt(): void {
    if (!this.routeIsCurrent() || !this.pendingId || this.receiptCheckId) return;
    const request = this.request('dsh_check');
    request.requestId = this.pendingId;
    this.receiptCheckId = request.id;
    this.receiptDeadline = Date.now() + 12000;
    this.warning = '';
    this.send(request).then((sent: boolean): void => {
      if (!sent && this.receiptCheckId === request.id) {
        this.receiptCheckId = '';
        this.warning = '核对请求未发送，请检查连接。';
      }
    });
  }

  private receive(frame: Record<string, Object>): void {
    if (!this.routeIsCurrent()) return;
    const type = String(frame['type'] ?? '');
    const id = String(frame['id'] ?? '');
    const sessionId = String(frame['sessionId'] ?? '');
    if (type === 'dsh_sessions' && id && id === this.listRequest) {
      this.listRequest = '';
      this.loading = false;
      this.rows = parseDeepSeekSessions(frame['sessions']);
      if (!this.selectedId) this.warning = '';
      if (this.selectedId && !this.watch) {
        if (!this.rows.some((row: DeepSeekSession): boolean => row.id === this.selectedId)) {
          this.warning = deepSeekProblem('unknown-session');
          return;
        }
        this.follow();
        if (this.pendingState === 'uncertain') this.checkReceipt();
      }
      return;
    }
    if (type === 'dsh_receipt' && sessionId) {
      const key = `${this.owner}|${sessionId}`;
      const pending = submissions.get(key);
      if (pending === undefined || pending.id !== String(frame['requestId'] ?? '')) return;
      const state = String(frame['status'] ?? '');
      const checking = !!id && id === this.receiptCheckId && sessionId === this.selectedId;
      if (checking) this.receiptCheckId = '';
      if (state === 'accepted' || state === 'rejected') {
        remoteInputClient.stopPendingGatewayRetry(pending.id);
        submissions.delete(key);
        if (state === 'accepted') drafts.delete(key);
        if (sessionId === this.selectedId) {
          if (state === 'accepted') {
            this.receiptCheckId = '';
            this.warning = '';
            this.draft = '';
            this.notice = 'DeepSeek 已接收';
            if (this.labMode) console.info('[StarlyDshLab] sendAccepted');
          } else {
            this.receiptCheckId = '';
            this.warning = deepSeekProblem(String(frame['code'] ?? ''));
          }
        }
      } else if (state === 'uncertain') {
        pending.state = 'uncertain';
        if (checking) this.warning = '电脑尚未确认收到，请稍后再核对。指令不会重发。';
      }
      if (sessionId === this.selectedId) this.updatePending();
      return;
    }
    if (type === 'dsh_error') {
      if (!id) return;
      // Pre-dispatch errors may omit sessionId. Only the exact outstanding
      // request can change the editor, never a stale error from another tab.
      let key = this.owner + '|' + (sessionId || this.selectedId);
      if (!sessionId && frame['operation'] === 'dsh_send') {
        // Bridge can reject a submission before it has resolved the
        // session. The user may already be looking at another conversation.
        submissions.forEach((item: DeepSeekPending, candidate: string): void => {
          if (item.id === id && candidate.startsWith(this.owner + '|')) key = candidate;
        });
      }
      if (submissions.get(key)?.id === id) {
        remoteInputClient.stopPendingGatewayRetry(id);
        submissions.delete(key);
        if (key !== this.receiptKey()) return;
        this.receiptCheckId = '';
        this.updatePending();
      } else if (id === this.listRequest) {
        this.listRequest = '';
        this.loading = false;
      } else if (sessionId && sessionId !== this.selectedId) {
        return;
      } else if (id === this.pageRequest) {
        this.pageRequest = '';
      } else if (id === this.receiptCheckId) {
        this.receiptCheckId = '';
      } else if (id === this.watch && !this.selectedReady) {
        this.watchDeadline = 0;
      } else {
        return;
      }
      this.warning = deepSeekProblem(String(frame['code'] ?? ''));
      return;
    }
    if (!this.watch || sessionId !== this.selectedId || frame['watchId'] !== this.watch) return;
    if (type === 'dsh_model') {
      const selection = parseDeepSeekModelSelection(frame['modelSelection']);
      if (this.selectedReady && selection.asOfSeq > this.modelSelection.asOfSeq) this.modelSelection = selection;
      return;
    }
    if (type === 'dsh_history') {
      if (!id || id !== this.pageRequest) return;
      this.pageRequest = '';
      this.pageDeadline = 0;
      const cursor = Number(frame['before']);
      const limit = this.tailProbeBefore || this.before;
      const older = parseDeepSeekTexts(frame['messages']);
      if (!this.validHistoryWindow(frame, older) || older.some((row: DeepSeekText): boolean => row.seq >= limit)) {
        this.warning = '较早的消息不完整，请重新读取。';
        return;
      }
      const more = frame['hasMore'] === true && cursor < limit;
      this.warning = '';
      if (this.tailProbeBefore) {
        if (older.length > 0 || !frame['hasMore']) {
          // Deltas can finish while the tail is being located. They belong
          // after the probed page, not in the old prefix or the scroll anchor.
          const newer = this.history.filter((row: DeepSeekText): boolean => row.seq >= this.tailProbeStart);
          const previousTail = this.history[this.history.length - 1]?.seq ?? 0;
          this.applyHistoryTail(older.concat(newer), cursor, more);
          if (this.followBottom || (this.history[this.history.length - 1]?.seq ?? 0) > previousTail) this.scrollIfFollowing();
        } else if (more) {
          this.tailProbeBefore = cursor;
          if (this.emptyPageBudget > 0) this.requestHistoryPage(this.emptyPageBudget - 1);
          else this.warning = '这几页只有过程记录，点“继续补读消息”查找正文。';
        } else {
          this.cancelHistoryPage();
          this.warning = '消息位置没有前移，请刷新会话。';
        }
        return;
      }
      this.more = more;
      if (this.more) this.before = cursor;
      if (older.length > 0) {
        this.pageAnchorSeq = this.followBottom ? 0 : (this.history[0]?.seq ?? 0);
        this.pageAnchorUntil = Date.now() + 500;
        this.history = mergeDeepSeekTexts(this.history, older);
        if (this.followBottom) this.scrollIfFollowing();
      } else if (this.more) {
        if (this.emptyPageBudget > 0) this.requestHistoryPage(this.emptyPageBudget - 1);
        else this.warning = '这几页只有过程记录，点“查看更早的消息”继续。';
      }
      return;
    }
    const seq = Number(frame['revision'] ?? 0);
    if (seq <= this.revision || !Number.isSafeInteger(seq)) return;
    if (seq !== this.revision + 1 || type !== 'dsh_snapshot' && !this.selectedReady) {
      this.recoverStream();
      return;
    }
    this.revision = seq;
    const previousTail = this.history[this.history.length - 1]?.seq ?? 0;
    const previousLive = this.live;
    if (type === 'dsh_snapshot') {
      const incoming = parseDeepSeekTexts(frame['messages']);
      if (!this.validHistoryWindow(frame, incoming)) {
        this.recoverStream();
        return;
      }
      const cursor = Number(frame['before']);
      const probe = !incoming.length && frame['hasMore'] === true;
      // Repeating a tool-only snapshot must not restart the read budget.
      const startProbe = probe && this.tailProbeStart !== cursor;
      if (startProbe) {
        this.cancelHistoryPage();
        this.tailProbeStart = cursor;
        this.tailProbeBefore = cursor;
      } else if (!probe) {
        this.applyHistoryTail(incoming, cursor, frame['hasMore'] === true);
      }
      this.modelSelection = parseDeepSeekModelSelection(frame['modelSelection']);
      this.attempt = String(frame['attempt'] ?? '');
      const preview = this.attempt && typeof frame['live'] === 'string' ? String(frame['live']) : '';
      this.live = boundedDeepSeekText(preview);
      this.liveTruncated = frame['truncated'] === true || this.live.length < preview.length;
      this.busy = this.attempt.length > 0;
      this.selectedReady = true;
      this.watchDeadline = 0;
      this.warning = '';
      if (startProbe) this.requestHistoryPage(3);
      if (this.labMode) console.info(`[StarlyDshLab] snapshot messages=${this.history.length}`);
    } else if (type === 'dsh_live_start') {
      if (!frame['attempt'] || this.attempt === frame['attempt']) return;
      this.gapRetries = 0;
      this.attempt = String(frame['attempt'] ?? '');
      this.live = '';
      this.liveTruncated = false;
      this.busy = true;
    } else if (type === 'dsh_delta' && this.attempt && this.attempt === frame['attempt']) {
      if (typeof frame['text'] !== 'string') {
        this.recoverStream();
        return;
      }
      this.gapRetries = 0;
      if (!this.liveTruncated) {
        const preview = this.live + String(frame['text']);
        this.live = boundedDeepSeekText(preview);
        this.liveTruncated = frame['truncated'] === true || this.live.length < preview.length;
      }
      if (this.labMode) console.info(`[StarlyDshLab] liveText=${this.live.length}`);
    } else if (type === 'dsh_live_end' && this.attempt === frame['attempt']) {
      this.attempt = '';
      this.live = '';
      this.busy = false;
    } else if (type === 'dsh_message') {
      const row = parseDeepSeekText(frame['message'] as Record<string, Object>);
      if (row === null) {
        this.recoverStream();
        return;
      }
      this.gapRetries = 0;
      this.applyStreamMessage(row);
      if (this.labMode) console.info(`[StarlyDshLab] message role=${row.role} seq=${row.seq}`);
      if (frame['settles'] === this.attempt && this.attempt &&
        row.role === 'assistant' && row.seq > previousTail) {
        this.attempt = '';
        this.live = '';
        this.busy = false;
      }
    } else if (type === 'dsh_stream_closed') {
      this.selectedReady = false;
      this.recoverStream();
      return;
    }
    // A replay, a model/status update or the end of a stream is not a new message.
    if ((this.history[this.history.length - 1]?.seq ?? 0) > previousTail ||
      (this.live.length > 0 && this.live !== previousLive) || (this.followBottom && type === 'dsh_snapshot')) {
      this.scrollIfFollowing();
    }
  }

  private recoverStream(): void {
    if (!this.ready || this.gapRetries >= 1) {
      this.warning = '实时同步暂停，点刷新重新连接。';
      this.selectedReady = false;
      return;
    }
    this.gapRetries++;
    this.follow();
  }

  private beginReading(offset: number, source: ScrollSource): void {
    // Stop a queued follow before the gesture ends. Scroller-initiated
    // movements and simple taps do not change the reading preference.
    if (offset === 0 || (source !== ScrollSource.DRAG && source !== ScrollSource.SCROLL_BAR &&
      source !== ScrollSource.OTHER_USER_INPUT)) return;
    this.followBottom = false;
    this.pageAnchorSeq = 0;
    if (this.scrollTimer >= 0) clearTimeout(this.scrollTimer);
    this.scrollTimer = -1;
  }

  private finishReading(): void {
    if (this.followBottom) return;
    this.followBottom = this.scroller.isAtEnd();
    this.newBelow = !this.followBottom;
  }

  private scrollIfFollowing(): void {
    if (!this.followBottom) { this.newBelow = true; return; }
    if (this.scrollTimer >= 0) return;
    this.scrollTimer = setTimeout((): void => {
      this.scrollTimer = -1;
      if (this.followBottom) this.scroller.scrollEdge(Edge.Bottom);
    }, 55);
  }

  private connectionLabel(): string {
    if (this.labMode) return this.ready ? '独立测试 · 已连接' : '正在连接独立测试 Bridge';
    if (!this.computerOnline) return '电脑未连接';
    return this.ready ? '当前电脑上的 Harness' : '请使用支持 DeepSeek 的新版 PC Bridge';
  }

  private selectedTitle(): string {
    return this.rows.find((row: DeepSeekSession): boolean => row.id === this.selectedId)?.title ?? 'DeepSeek 会话';
  }

  private visibleSessions(): DeepSeekSession[] {
    const filter = this.search.trim().toLowerCase();
    return filter ? this.rows.filter((row: DeepSeekSession): boolean =>
      `${row.title} ${row.project}`.toLowerCase().includes(filter)) : this.rows;
  }

  @Builder
  sessionList() {
    Column({ space: 8 }) {
      Row({ space: 8 }) {
        Text('DeepSeek 会话').fontSize(17).fontWeight(FontWeight.Bold).fontColor($r('app.color.text_primary')).layoutWeight(1)
        Button('刷新').type(ButtonType.Normal).height(32).fontSize(12).borderRadius(11)
          .backgroundColor($r('app.color.glass_surface')).fontColor($r('app.color.text_primary'))
          .enabled(this.ready && !this.loading).onClick((): void => this.refreshList())
      }.width('100%')
      Text(this.connectionLabel()).fontSize(12).fontColor($r('app.color.text_secondary')).width('100%')
      if (this.warning && (!this.selectedId || !this.wide)) {
        Text(this.warning).fontSize(12).fontColor('#B54708').width('100%')
      }
      if (this.rows.length > 0) {
        TextInput({ placeholder: '搜索会话', text: this.search }).height(36).fontSize(13)
          .onChange((value: string): void => { this.search = value; })
      }
      List({ space: 5 }) {
        ForEach(this.visibleSessions(), (row: DeepSeekSession) => {
          ListItem() {
            Row({ space: 8 }) {
              Column({ space: 4 }) {
                Text(row.title).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                  .fontSize(14).fontWeight(this.selectedId === row.id ? FontWeight.Medium : FontWeight.Regular)
                  .fontColor($r('app.color.text_primary')).width('100%')
                if (row.project) {
                  Text(row.project).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                    .fontSize(11).fontColor($r('app.color.text_secondary')).width('100%')
                }
              }.layoutWeight(1).alignItems(HorizontalAlign.Start)
              if (row.running) Text('执行中').fontSize(10).fontColor('#087443')
            }.width('100%').padding(10).borderRadius(11)
              .backgroundColor(this.selectedId === row.id ? '#1C6172F3' : Color.Transparent)
              .onClick((): void => this.select(row))
          }
        }, (row: DeepSeekSession): string => `${row.id}:${row.title}:${row.project}:${row.running}`)
      }.width('100%').layoutWeight(1)
      if (!this.loading && this.rows.length === 0 && this.ready && !this.warning) {
        Text('没有现有会话').fontColor($r('app.color.text_secondary')).fontSize(13)
      }
    }.padding(14).alignItems(HorizontalAlign.Start).height('100%')
      .borderRadius(18).backgroundColor($r('app.color.glass_surface_strong'))
  }

  @Builder
  conversation() {
    Column({ space: 7 }) {
      Row({ space: 10 }) {
        if (!this.wide) Button('‹ 会话').type(ButtonType.Normal).height(32).fontSize(12)
          .backgroundColor($r('app.color.glass_surface')).fontColor($r('app.color.text_primary'))
          .onClick((): void => this.leaveSession())
        Text(this.selectedTitle()).fontSize(17).fontWeight(FontWeight.Bold).layoutWeight(1)
          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).fontColor($r('app.color.text_primary'))
        Button('刷新').type(ButtonType.Normal).fontSize(12).height(32)
          .backgroundColor($r('app.color.glass_surface')).fontColor($r('app.color.text_primary'))
          .enabled(this.ready).onClick((): void => { this.gapRetries = 0; this.follow(); this.checkReceipt(); })
      }.width('100%')
      if (this.warning) Text(this.warning).fontSize(12).fontColor('#B54708').width('100%')
      Scroll(this.scroller) {
        Column({ space: 14 }) {
          if (this.more || this.tailProbeBefore > 0) Button(this.pageRequest ? '正在读取…' :
            (this.tailProbeBefore > 0 ? '继续补读消息' : '查看更早的消息')).type(ButtonType.Normal)
            .height(30).fontSize(12).backgroundColor($r('app.color.glass_surface')).fontColor($r('app.color.text_primary'))
            .enabled(this.selectedReady && !this.pageRequest).onClick((): void => this.loadOlder())
          ForEach(this.history, (item: DeepSeekText) => {
            Column({ space: 3 }) {
              if (item.role === 'user') {
                Text(item.text).fontSize(14).lineHeight(22).wordBreak(WordBreak.BREAK_ALL)
                  .fontColor($r('app.color.text_primary')).padding({ left: 12, right: 12, top: 8, bottom: 8 })
                  .constraintSize({ maxWidth: '88%' }).borderRadius(14).backgroundColor('#196172F3')
              } else {
                CodexMarkdownView({ source: item.text, messageRole: 'assistant',
                  foreground: this.dark ? '#FFE2E6F2' : '#FF202124' })
              }
              if (item.truncated) {
                Text('内容较长，仅显示前段，完整回复请在电脑查看').fontSize(12)
                  .fontColor($r('app.color.text_secondary')).width('100%')
              }
            }.width('100%').alignItems(item.role === 'user' ? HorizontalAlign.End : HorizontalAlign.Start)
              .onAreaChange((previous: Area, current: Area): void => this.restorePageAnchor(item.seq, previous, current))
              .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
                .onAction((event: GestureEvent): void =>
                  this.onMessageHold(formatCodexMessageForDisplay(item.role, item.text), event)))
          }, (item: DeepSeekText): string => `${this.owner}:${this.selectedId}:${item.seq}:${item.renderRevision}`)
          if (this.live) {
            Column() {
              CodexMarkdownView({ source: visibleCodexStreamText(this.live), streaming: true,
                messageRole: 'assistant', foreground: this.dark ? '#FFE2E6F2' : '#FF202124' })
              if (this.liveTruncated) {
                Text('内容较长，仅显示前段，完整回复请在电脑查看').fontSize(12)
                  .fontColor($r('app.color.text_secondary')).width('100%')
              }
            }.width('100%')
            .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
              .onAction((event: GestureEvent): void => this.onMessageHold(this.live, event)))
          }
          if (this.busy && !this.live) Text('DeepSeek 正在处理…').fontSize(12)
            .fontColor($r('app.color.text_secondary')).width('100%')
          if (!this.selectedReady && !this.history.length && !this.warning) Text('正在同步会话…')
            .fontSize(13).fontColor($r('app.color.text_secondary')).width('100%')
        }.width('100%').padding({ top: 10, bottom: 12, left: 5, right: 5 })
      }.width('100%').layoutWeight(1).align(Alignment.TopStart)
        .onWillScroll((_x: number, y: number, _state: ScrollState, source: ScrollSource): void =>
          this.beginReading(y, source))
        .onScrollStop((): void => this.finishReading())
      if (this.newBelow) Button('查看最新消息 ↓').height(28).fontSize(11)
        .onClick((): void => { this.pageAnchorSeq = 0; this.followBottom = true; this.newBelow = false; this.scrollIfFollowing(); })
      if (this.pendingState === 'uncertain') {
        Row({ space: 6 }) {
          Text('发送结果待确认，不会重发').fontSize(11).fontColor('#B54708').layoutWeight(1)
          Button(this.receiptCheckId ? '核对中…' : '核对').height(26).fontSize(11)
            .enabled(this.ready && !this.receiptCheckId).onClick((): void => this.checkReceipt())
        }.width('100%')
      } else if (this.pendingState === 'sending' || this.notice) {
        Text(this.pendingState === 'sending' ? '正在提交…' : this.notice).width('100%')
          .fontSize(11).fontColor($r('app.color.text_secondary'))
      }
      Row({ space: 8 }) {
        TextArea({ placeholder: '继续向 DeepSeek 提问…', text: this.draft })
          .constraintSize({ minHeight: Math.min(65, this.composerMaxHeight), maxHeight: this.composerMaxHeight })
          .wordBreak(WordBreak.BREAK_WORD).barState(BarState.Auto)
          .padding({ left: 12, right: 12, top: 8, bottom: 8 }).maxLength(8000).fontSize(14)
          .layoutWeight(1).enabled(!this.pendingId)
          .onChange((value: string): void => { this.draft = value; drafts.set(this.receiptKey(), value); })
        Button('发送').height(38).fontSize(13).backgroundColor('#4659BC').fontColor(Color.White)
          .enabled(this.ready && this.selectedReady && this.draft.trim().length > 0 && !this.pendingId)
          .onClick((): void => this.submit())
      }.width('100%')
      Text(this.selectedReady ? deepSeekModelLabel(this.modelSelection) : '模型跟随电脑')
        .fontSize(10).fontColor($r('app.color.text_secondary')).width('100%')
        .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
    }.width('100%').height('100%').padding(14).borderRadius(18).backgroundColor($r('app.color.glass_surface_strong'))
  }

  build() {
    Row({ space: 12 }) {
      if (this.wide || !this.selectedId) {
        Column() { this.sessionList(); }.width(this.wide ? 268 : '100%').height('100%')
      }
      if (this.selectedId || this.wide) {
        Column() {
          if (this.selectedId) {
            this.conversation();
          } else {
            Text('选择一个现有 DeepSeek 会话').fontSize(14).fontColor($r('app.color.text_secondary'))
          }
        }.height('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      }
    }.width('100%').height('100%')
  }
}
