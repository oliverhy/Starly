export class DeepSeekRequest {
  type: string = '';
  id: string = '';
  sessionId: string = '';
  watchId: string = '';
  requestId: string = '';
  text: string = '';
  before: number = 0;
  expiresAt: number = 0;
}

export class DeepSeekSession {
  id: string = '';
  title: string = '';
  project: string = '';
  running: boolean = false;
  updatedAt: number = 0;
}

export class DeepSeekText {
  seq: number = 0;
  renderRevision: number = 0;
  role: string = '';
  text: string = '';
  truncated: boolean = false;
  time: number = 0;
}

// The Bridge counts Unicode code points. Each one may occupy two UTF-16
// units; do not split a surrogate pair at the defensive client boundary.
export function boundedDeepSeekText(value: string): string {
  const limit = 2 * 128 * 1024;
  if (value.length <= limit) return value;
  const last = value.charCodeAt(limit - 1);
  return value.substring(0, last >= 0xD800 && last <= 0xDBFF ? limit - 1 : limit);
}

export class DeepSeekPending {
  id: string = '';
  state: string = '';
  submittedAt: number = 0;
}

export class DeepSeekModelRoute {
  provider: string = '';
  model: string = '';
}

export class DeepSeekModelSelection {
  asOfSeq: number = -1;
  next: DeepSeekModelRoute | null = null;
  lastUsed: DeepSeekModelRoute | null = null;
}

export type DeepSeekSink = (frame: Record<string, Object>) => void;

function modelIdentifier(value: Object): string {
  if (typeof value !== 'string' || value.length === 0 || value.length > 360 ||
    value !== value.trim() || /[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(value)) return '';
  return value;
}

function parseModelRoute(value: Object): DeepSeekModelRoute | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const raw = value as Record<string, Object>;
  const route = new DeepSeekModelRoute();
  route.provider = modelIdentifier(raw['provider']);
  route.model = modelIdentifier(raw['model']);
  return route.provider && route.model ? route : null;
}

export function parseDeepSeekModelSelection(value: Object): DeepSeekModelSelection {
  const selection = new DeepSeekModelSelection();
  if (!value || typeof value !== 'object' || Array.isArray(value)) return selection;
  const raw = value as Record<string, Object>;
  const seq = raw['asOfSeq'];
  if (typeof seq !== 'number' || !Number.isSafeInteger(seq) || seq < -1) return selection;
  selection.asOfSeq = seq;
  selection.next = parseModelRoute(raw['next']);
  selection.lastUsed = parseModelRoute(raw['lastUsed']);
  return selection;
}

export function deepSeekModelLabel(selection: DeepSeekModelSelection): string {
  const next = selection.next;
  const used = selection.lastUsed;
  if (next === null) {
    return used === null ? '模型跟随电脑 · 未读取到模型' : '上次使用 · ' + used.model;
  }
  if (used === null) return '下次使用 · ' + next.model;
  if (next.provider === used.provider && next.model === used.model) return '当前模型 · ' + next.model;
  // Identical model IDs may refer to different configured providers.
  if (next.model === used.model) {
    return '下次使用 · ' + next.provider + '/' + next.model + '　上次使用 · ' + used.provider + '/' + used.model;
  }
  return '下次使用 · ' + next.model + '　上次使用 · ' + used.model;
}

export function parseDeepSeekSessions(value: Object): DeepSeekSession[] {
  if (!Array.isArray(value)) return [];
  const source = value as Record<string, Object>[];
  const sessions: DeepSeekSession[] = [];
  const ids: Set<string> = new Set<string>();
  source.slice(0, 160).forEach((raw: Record<string, Object>): void => {
    if (!raw || typeof raw !== 'object') return;
    const row = new DeepSeekSession();
    row.id = String(raw['id'] ?? '');
    if (!/^[A-Za-z0-9._:-]{1,180}$/.test(row.id) || ids.has(row.id)) return;
    ids.add(row.id);
    row.title = String(raw['title'] ?? '未命名会话').slice(0, 160);
    row.project = String(raw['project'] ?? '').slice(0, 100);
    row.running = raw['running'] === true;
    row.updatedAt = Number(raw['updatedAt'] ?? 0);
    sessions.push(row);
  });
  return sessions;
}

export function parseDeepSeekText(raw: Record<string, Object>): DeepSeekText | null {
  if (!raw || typeof raw !== 'object') return null;
  const item = new DeepSeekText();
  item.seq = Number(raw['seq'] ?? 0);
  item.role = String(raw['role'] ?? '');
  if (!Number.isSafeInteger(item.seq) || item.seq < 1 || (item.role !== 'user' && item.role !== 'assistant') ||
    typeof raw['text'] !== 'string') return null;
  const text = String(raw['text']);
  item.text = boundedDeepSeekText(text);
  item.truncated = raw['truncated'] === true || item.text.length < text.length;
  item.time = Number(raw['time'] ?? 0);
  return item.text.trim().length ? item : null;
}

export function parseDeepSeekTexts(value: Object): DeepSeekText[] {
  if (!Array.isArray(value)) return [];
  const result: DeepSeekText[] = [];
  (value as Record<string, Object>[]).slice(0, 28).forEach((raw: Record<string, Object>): void => {
    const row = parseDeepSeekText(raw);
    if (row !== null) result.push(row);
  });
  return result;
}

export function mergeDeepSeekTexts(base: DeepSeekText[], added: DeepSeekText[],
  previous: DeepSeekText[] = base): DeepSeekText[] {
  const rows = new Map<number, DeepSeekText>();
  base.forEach((row: DeepSeekText): void => { rows.set(row.seq, row); });
  const prior = new Map<number, DeepSeekText>();
  if (previous !== base) previous.forEach((row: DeepSeekText): void => { prior.set(row.seq, row); });
  added.forEach((row: DeepSeekText): void => {
    const old = rows.get(row.seq) ?? prior.get(row.seq);
    if (old !== undefined) {
      const same = old.role === row.role && old.text === row.text && old.truncated === row.truncated;
      row.renderRevision = same ? old.renderRevision : old.renderRevision + 1;
    }
    rows.set(row.seq, row);
  });
  return Array.from(rows.values()).sort((a: DeepSeekText, b: DeepSeekText): number => a.seq - b.seq);
}

export function deepSeekProblem(code: string): string {
  if (code === 'authorization-required') return '请在电脑 PC Bridge 的「DeepSeek 接入」授权当前 Harness。';
  if (code === 'pairing-required') return '当前连接未通过设备核验，请检查配对。';
  if (code === 'harness-offline') return '电脑仍可连接，但 DeepSeek Harness 未在线；请检查 dsh web 后重新授权。';
  if (code === 'unknown-session') return '这个会话已不可读取，请刷新会话列表。';
  if (code === 'request-expired') return '这条提交已过期，未发送。';
  if (code === 'request-conflict') return '发送编号对应不同正文，已阻止重复提交。';
  if (code === 'session/writer-held') return '此会话正由另一个 Harness 实例使用，未发送。';
  if (code === 'watch-required') return '会话尚未同步，请刷新后再发送。';
  if (code === 'lab-session-not-idle') return '测试会话须已加载且空闲，未发送。';
  if (code === 'lab-send-restricted') return '独立 Bridge 只允许一次固定的无操作测试消息。';
  if (code === 'stream-gap' || code === 'stream-ended' || code === 'stream-overflow') return '实时同步已断开，请刷新会话。';
  return 'DeepSeek Harness 暂时无法响应，请刷新后重试。';
}
