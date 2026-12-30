import { CodexTask, CodexQueueItem } from './CodexModels';
import { CodexQuestionCardState } from './CodexQuestionFlow';

export interface WorkspaceApproval {
  id: string;
  threadId: string;
  method: string;
}

export class WorkspaceEvent {
  kind: string = '';
  id: string = '';
  threadId: string = '';
  label: string = '';
  caption: string = '';
  stamp: number = 0;
  done: boolean = false;
  action: boolean = false;
  title: string = '';

  constructor(kind: string, id: string, thread: string, label: string, caption: string) {
    this.kind = kind;
    this.id = id;
    this.threadId = thread;
    this.label = label;
    this.caption = caption;
  }
}

// One question can be present both in the approval snapshot and in the live question list.
// Retain each distinct question id, but route all queue controls through the existing task panel.
export function workspacePending(cards: CodexQuestionCardState[], approvals: WorkspaceApproval[],
  queue: CodexQueueItem[]): WorkspaceEvent[] {
  const result: WorkspaceEvent[] = [];
  const presented = new Set<string>();
  for (const card of cards) {
    if (!card.open() || !card.threadId || presented.has(card.id)) continue;
    presented.add(card.id);
    const label = card.phase === 'uncertain' ? '回答待核对' : card.phase === 'submitting' ? '正在提交' :
      card.canReply && card.supported() ? '等待回答' : '需要电脑处理';
    result.push(new WorkspaceEvent('question', card.id, card.threadId, label,
      card.supported() ? card.title() : '请在电脑端查看此问题'));
  }
  for (const entry of approvals) {
    if (presented.has(entry.id)) continue;
    presented.add(entry.id);
    const question = entry.method.includes('requestUserInput');
    result.push(new WorkspaceEvent('approval', entry.id, entry.threadId, question ? '等待回答' : '等待审批',
      question ? '打开查看问题和选项' : '查看电脑请求的操作'));
  }
  const groups = new Map<string, WorkspaceEvent>();
  const counts = new Map<string, number>();
  const seen = new Set<string>();
  for (const item of queue) {
    if (!item.threadId || !item.queueId || seen.has(item.queueId) ||
      !['queued', 'native_queued', 'native_submitting', 'waiting_user', 'waiting_unlock', 'failed'].includes(item.state)) continue;
    seen.add(item.queueId);
    const thread = item.threadId;
    const count = (counts.get(thread) ?? 0) + 1;
    counts.set(thread, count);
    const label = item.state === 'failed' ? '发送失败' : item.state === 'waiting_user' ? '待确认' :
      item.state === 'waiting_unlock' ? '等待解锁' : item.verifying || item.state === 'native_submitting' ? '正在核对' : '排队中';
    const existing = groups.get(thread);
    const event = existing ?? new WorkspaceEvent('queue', thread, thread, label, '');
    if (!existing || ['待确认', '等待解锁', '发送失败'].includes(label)) event.label = label;
    event.caption = count === 1 ? item.text.trim().slice(0, 150) || '查看指令与附件' : count + ' 条指令 · 进入任务查看队列';
    event.stamp = Math.max(event.stamp, item.enqueuedAt);
    groups.set(thread, event);
  }
  groups.forEach((event: WorkspaceEvent): void => { result.push(event); });
  result.forEach((event: WorkspaceEvent): void => { event.action = true; });
  return result;
}

export function workspaceFeed(pending: WorkspaceEvent[], tasks: CodexTask[], filter: string,
  search: string, statusFor: (task: CodexTask) => string): WorkspaceEvent[] {
  const result: WorkspaceEvent[] = [];
  const claimed = new Set<string>();
  const query = search.trim().toLowerCase();
  const byId = new Map<string, CodexTask>();
  for (const task of tasks) byId.set(task.id, task);
  for (const event of pending) {
    claimed.add(event.threadId);
    const task = byId.get(event.threadId);
    event.title = task?.title || 'Codex 任务';
    if (filter !== 'done' && (!query ||
      [event.title, task?.cwd ?? '', event.label, event.caption].join(' ').toLowerCase().includes(query))) {
      result.push(event);
    }
  }
  if (filter === 'action') return result;
  const recent = tasks.slice().sort((a: CodexTask, b: CodexTask): number => b.updatedAt - a.updatedAt);
  for (const task of recent) {
    if (claimed.has(task.id) || (query &&
      ![task.title, task.cwd, task.preview].join(' ').toLowerCase().includes(query))) continue;
    const status = statusFor(task);
    if (filter === 'done' && status !== 'idle') continue;
    const label = status === 'idle' ? '已完成' : status === 'active' ? '正在执行' :
      status === 'systemError' ? '执行异常' : status === 'interrupted' ? '已中断' : '状态待同步';
    const event = new WorkspaceEvent('task', task.id, task.id, label, task.preview.slice(0, 150));
    event.title = task.title || 'Codex 任务';
    event.stamp = task.updatedAt;
    event.done = status === 'idle';
    result.push(event);
  }
  return result;
}
