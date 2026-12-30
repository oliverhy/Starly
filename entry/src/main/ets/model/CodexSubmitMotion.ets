// Older Bridges send both normal dispatch progress and actionable warnings
// in "error". Only these exact transitional notices belong to the island.
// A missing receipt is not proof of execution. Use the original queue phase
// until a matching running/completed receipt arrives or the notice times out.
export function submitNeedsPanel(state: string, notice: string, verifying: boolean): boolean {
  if (state === 'native_queued') {
    return !!notice && notice !== '已入队，正在确认任务状态' &&
      notice !== '已入队，正在核对是否已开始执行' &&
      notice !== '已入队，Codex 已接受启动，正在同步执行记录';
  }
  return !!notice || (verifying && state !== 'native_submitting');
}

// A button carries the exact identity that was visible at press time.
export class IslandEntry {
  thread: string;
  id: string;
  text: string;
  action: string;
  turn: string;
  cancelable: boolean = true;
  editable: boolean = false;
  lane: string = '';
  position: number = 0;
  textRevision: number = 0;

  constructor(thread: string, id: string, text: string, action: string, turn: string = '') {
    this.thread = thread;
    this.id = id;
    this.text = text;
    this.action = action;
    this.turn = turn;
  }
}

// Only a local send or deliberate action can own a receipt animation.
// Replayed snapshots may supply controls, but cannot invent a submission.
export class CodexSubmitSignal {
  ticket: number;
  thread: string;
  request: string;
  phase: string;
  sawQueue: boolean;
  entries: IslandEntry[] = [];

  constructor(ticket: number = 0, thread: string = '', request: string = '',
    phase: string = '', sawQueue: boolean = false) {
    this.ticket = ticket;
    this.thread = thread;
    this.request = request;
    this.phase = phase;
    this.sawQueue = sawQueue;
  }
}

export class CodexSubmitFlow {
  private serial: number = 0;
  private current: CodexSubmitSignal = new CodexSubmitSignal();

  private publish: (signal: CodexSubmitSignal) => void;

  constructor(publish: (signal: CodexSubmitSignal) => void) {
    this.publish = publish;
  }

  begin(thread: string, request: string, uploading: boolean = false): void {
    if (!request) return;
    this.emit(new CodexSubmitSignal(++this.serial, thread, request, !thread ? 'creating' :
      (uploading ? 'upload' : 'submit')));
  }

  private emit(next: CodexSubmitSignal): void {
    this.current = next;
    this.publish(next);
  }

  reset(ticket: number = this.current.ticket): void {
    if (ticket && this.current.ticket === ticket) this.emit(new CodexSubmitSignal());
  }

  // Selecting a newly-created thread clears the old draft and all transient UI.
  // Carry across only that exact creation, never a later submission or a replay.
  created(signal: CodexSubmitSignal, request: string, thread: string): void {
    if (!signal.ticket || signal.ticket !== this.serial || signal.request !== request ||
      signal.phase !== 'creating' || this.current.ticket || !thread) return;
    this.emit(new CodexSubmitSignal(signal.ticket, thread, request, 'created'));
  }

  control(thread: string, request: string, phase: string): void {
    if (!request || !thread) return;
    const same = this.current.thread === thread && this.current.request === request;
    this.emit(new CodexSubmitSignal(same ? this.current.ticket : ++this.serial, thread, request, phase));
  }

  receipt(thread: string, request: string, state: string, blocked: boolean = false,
    notice: string = '', canAct: boolean = false): void {
    const current = this.current;
    if (!current.ticket || current.thread !== thread || current.request !== request) return;
    const queued = state === 'native_queued';
    const steered = state === 'running' && notice === '已引导当前轮，等待同步执行记录';
    const phase = steered ? 'steered' : state === 'running' || state === 'completed' || state === 'created' ? state :
      (queued ? 'queued' : (state === 'sent' || state === 'queued' || state === 'native_submitting' ? 'accepted' : ''));
    if (!phase || (blocked && !steered && !(canAct && queued))) {
      this.reset();
      return;
    }
    if (phase === current.phase || current.phase === 'completed' || current.phase === 'created' ||
      ((current.phase === 'running' || current.phase === 'steered') && phase !== 'completed') ||
      (current.phase === 'queued' && phase === 'accepted')) return;
    this.emit(new CodexSubmitSignal(current.ticket, thread, request, phase, current.sawQueue || queued));
  }
}

export function submitLabel(phase: string): string {
  if (phase.startsWith('multi:')) return phase.substring(6) + ' 条排队中';
  switch (phase) {
    case 'steer': return '排队中';
    case 'activate': return '待激活';
    case 'occupied': return '电脑占用中';
    case 'lookup': return '等待确认';
    case 'checking': return '正在核对';
    case 'steering': return '正在引导';
    case 'waking': return '正在激活';
    case 'steered': return '已引导本轮';
    case 'canceling': return '正在取消';
    case 'upload': return '正在上传';
    case 'creating': return '正在创建';
    case 'created': return '已创建任务';
    case 'accepted': return '电脑已接收';
    case 'queued': return '已加入队列';
    case 'running': return '正在执行';
    case 'completed': return '已完成';
    default: return '正在提交';
  }
}

export function submitConfirmed(phase: string): boolean {
  return phase === 'running' || phase === 'steered' || phase === 'created' || phase === 'completed';
}

export function islandActionLabel(phase: string): string {
  if (phase === 'steer' || phase.startsWith('multi:')) return '引导插队';
  if (phase === 'activate') return '激活执行';
  if (phase === 'occupied') return '重新检查';
  if (phase === 'lookup') return '查回执';
  return '';
}

export function islandHeld(phase: string): boolean {
  return !!islandActionLabel(phase) || phase === 'checking' || phase === 'steering' ||
    phase === 'waking' || phase === 'canceling';
}

export function islandWidth(phase: string): number {
  if (phase.startsWith('multi:')) return 253;
  if (phase === 'steer' || phase === 'lookup') return 196;
  if (phase === 'activate') return 192;
  if (phase === 'occupied') return 204;
  if (islandHeld(phase)) return 132;
  return 126 + 14 * (submitLabel(phase).length - 4);
}

export function submitStep(t: number, a: number, b: number): number {
  return Math.min(1, Math.max(0, (t - a) / (b - a)));
}

export function submitEase(t: number, a: number, b: number): number {
  const u = submitStep(t, a, b);
  return u * u * (3 - 2 * u);
}

// A CSS timing curve maps elapsed time to x, not directly to the Bezier
// parameter. Both prototype x-curves have strictly positive derivatives.
function islandCurve(t: number, x1: number, y1: number, x2: number): number {
  if (t <= 0 || t >= 1) return t <= 0 ? 0 : 1;
  const a = 1 + 3 * (x1 - x2);
  const b = 3 * (x2 - 2 * x1);
  const c = 3 * x1;
  let u = t;
  for (let i = 0; i < 5; i++) {
    const error = ((a * u + b) * u + c) * u - t;
    if (Math.abs(error) < 0.000001) break;
    u -= error / ((3 * a * u + 2 * b) * u + c);
  }
  return 3 * (1 - u) * (1 - u) * u * y1 + (3 - 2 * u) * u * u;
}

export function submitSpring(t: number): number {
  return islandCurve(t, 0.22, 1.32, 0.36);
}

export function submitSoft(t: number): number {
  return islandCurve(t, 0.21, 0.72, 0.21);
}

// A compact timeline, advanced by the component's frame clock. Time may
// retire a notice; it never upgrades an ACK to a queue or execution receipt.
export class CodexSubmitMotion {
  previous: string = '';
  phase: string;
  private changed: number = 0;
  private pending: string;
  private feedback: string = '';
  private queueFirst: boolean = false;
  private earliest: number = 1250;
  private leaveAt: number = 4600;

  constructor(signal: CodexSubmitSignal) {
    this.phase = !signal.thread || signal.phase === 'created' ? 'creating' :
      (signal.phase === 'upload' ? 'upload' : 'submit');
    if (islandHeld(signal.phase) && !signal.sawQueue) {
      this.phase = signal.phase;
      this.earliest = 0;
      this.leaveAt = Number.POSITIVE_INFINITY;
    }
    this.pending = this.phase;
    this.receive(signal);
  }

  receive(signal: CodexSubmitSignal): void {
    this.pending = signal.phase;
    if (islandActionLabel(this.phase) && (signal.phase === 'steering' || signal.phase === 'waking' ||
      signal.phase === 'checking' || signal.phase === 'canceling')) this.feedback = signal.phase;
    if (signal.sawQueue && this.phase !== 'queued' && !islandHeld(this.phase) &&
      !submitConfirmed(this.phase)) this.queueFirst = true;
  }

  press(ms: number): void {
    this.earliest = Math.max(this.earliest, ms + 180);
  }

  advance(ms: number): void {
    // A quick ACK is internal to the submit step. The prototype's middle
    // step is the native queue, not the PC transport acknowledgement.
    if (this.pending === 'accepted' && ms < 3300) return;
    if (ms < this.earliest || (this.phase === this.pending && !this.feedback)) return;
    this.previous = this.phase;
    this.phase = this.feedback || (this.queueFirst && (this.pending === 'running' || islandHeld(this.pending)) ?
      'queued' : this.pending);
    this.feedback = '';
    this.queueFirst = false;
    this.changed = ms;
    const action = this.phase === 'steering' || this.phase === 'waking' || this.phase === 'checking';
    this.earliest = ms + (this.phase === 'queued' ? 1050 : (action ? 1190 : (islandHeld(this.phase) ? 310 : 525)));
    this.leaveAt = islandHeld(this.phase) ? Number.POSITIVE_INFINITY :
      ms + (submitConfirmed(this.phase) ? 1040 : (this.phase === 'queued' ? 3450 : 2360));
  }

  roll(ms: number): number {
    return this.previous ? submitSoft((ms - this.changed) / 290) : 1;
  }

  elapsed(ms: number): number {
    return ms - this.changed;
  }

  exit(ms: number): number {
    return ms - this.leaveAt;
  }
}

export class SubmitPoint {
  x: number;
  y: number;

  constructor(x: number, y: number) {
    this.x = x;
    this.y = y;
  }
}

// Offsets are relative to the resting capsule's centre, in vp.
export function submitFlight(target: SubmitPoint, ms: number, width: number = 382): SubmitPoint {
  const p = submitEase(ms, 210, 612);
  const arc = Math.sin(Math.PI * p);
  return new SubmitPoint(target.x * p + arc * Math.min(23, width * 0.055), target.y * p - arc * 9 +
    submitEase(ms, 0, 350) * 3 * (1 - p));
}
