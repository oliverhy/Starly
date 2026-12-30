import { CodexSubmitSignal, IslandEntry, submitConfirmed, submitNeedsPanel } from './CodexSubmitMotion';
import { CodexQueueItem } from './CodexModels';

// Only known messages from existing Bridges qualify. Unknown errors, manual
// recovery and destructive decisions retain the detailed queue panel.
export function nativeIslandAction(item: CodexQueueItem, turn: string): string {
  if (item.deliveryMode !== 'native_queue' || item.canRestoreToQueue || item.canRetryNative) return '';
  if (item.state === 'waiting_user' && !item.startedAt && !item.receiptTurnId) return 'lookup';
  if (item.state === 'native_submitting' && item.verifying) return 'lookup';
  if (item.state !== 'native_queued') return '';
  if (item.verifying || item.error === '已入队，启动结果待核对；不会重发或再次启动' ||
    item.error === '已恢复会话，正在核对原指令是否开始；不会重发' ||
    item.error === '已入队，Codex 已接受启动，正在同步执行记录' ||
    item.error === '引导结果待核对；请勿重复发送' ||
    item.error === '原队列移出结果待核对；不会发送引导或重发' ||
    item.error === '已入队，无法确认能否自动开始；可等待或取消，不会自动重发') return 'lookup';
  if (item.error === '已入队，电脑正在使用此任务；请等待或在电脑查看') return 'occupied';
  if (item.canContinue && item.position === 1 && !item.steerTurnId) return 'activate';
  if (!item.canContinue && !item.hasImage && item.steerTurnId &&
    (!turn || item.steerTurnId === turn)) return 'steer';
  return '';
}

export class IslandQueueContext {
  turn: string = '';
  controlId: string = '';
  controlKind: string = '';
  checkId: string = '';
  cancelId: string = '';
  feedbackId: string = '';
  feedback: string = '';
  pendingReview: string = '';
}

export function islandEntryFor(item: CodexQueueItem, turn: string): IslandEntry {
  const action = nativeIslandAction(item, turn);
  const entry = new IslandEntry(item.threadId, item.queueId, item.text || (item.hasImage ? '图片指令' : '指令'),
    action, action === 'steer' ? item.steerTurnId : '');
  entry.editable = item.canEditText === true;
  entry.lane = item.canReorder ? item.state : '';
  entry.position = item.position;
  entry.textRevision = item.textRevision;
  return entry;
}

// The card lives independently of the short local submit animation. Reopening
// a task can expose controls but never replay a success or issue a command.
export function projectIsland(thread: string, flow: CodexSubmitSignal, queue: CodexQueueItem[],
  context: IslandQueueContext): CodexSubmitSignal {
  if (!thread || (flow.ticket !== 0 && flow.thread !== thread)) return flow;
  const entries: IslandEntry[] = [];
  let transient = '';
  for (const item of queue) {
    if (item.threadId !== thread || item.state === 'running') continue;
    const entry = islandEntryFor(item, context.turn);
    const controlling = item.queueId === context.controlId && item.state === 'native_queued';
    if (controlling) {
      transient = context.controlKind === 'steer' ? 'steering' : 'waking';
    } else if (item.queueId === context.cancelId && entry.action) {
      transient = 'canceling';
    } else if (item.queueId === context.feedbackId && item.state === 'native_queued') {
      if (context.feedback.includes('电脑正在使用此会话')) entry.action = 'occupied';
      else if (context.feedback.includes('未收到确认') || context.feedback.includes('结果待核对') ||
        context.feedback.includes('未确认') || context.feedback.includes('已恢复会话') ||
        context.feedback.includes('已接受启动') || context.feedback.includes('已引导当前轮')) entry.action = 'lookup';
    }
    if (item.deliveryMode !== 'native_queue' || item.canRestoreToQueue || item.canRetryNative) return flow;
    if (!entry.action && !controlling && submitNeedsPanel(item.state, item.error, item.verifying)) return flow;
    entries.push(entry);
  }
  if (context.pendingReview && !entries.some((e: IslandEntry): boolean => e.id === context.pendingReview)) {
    const review = new IslandEntry(thread, context.pendingReview, '本机待确认指令', 'lookup');
    review.cancelable = false;
    entries.push(review);
  }
  if (entries.length === 0) return flow;
  const head = entries[0];
  if (entries.some((e: IslandEntry): boolean => e.id === context.checkId)) transient = 'checking';
  if (flow.ticket && submitConfirmed(flow.phase)) {
    const landing = new CodexSubmitSignal(flow.ticket, thread, flow.request, flow.phase, flow.sawQueue);
    landing.entries = entries;
    return landing;
  }
  if (flow.ticket && !entries.some((e: IslandEntry): boolean => e.id === flow.request)) return flow;
  // The main button never points at an arbitrary later eligible item.
  let phase = entries.length > 1 ? 'multi:' + entries.length : head.action;
  if (transient) phase = transient;
  if (!phase) return flow;
  const signal = new CodexSubmitSignal(flow.ticket || -1, thread, flow.request || head.id, phase, flow.sawQueue);
  signal.entries = entries;
  return signal;
}
