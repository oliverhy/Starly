export class CodexQuota {
  remainingPercent: number = -1;
  usedPercent: number = -1;
  resetAt: number = 0;
  windowMinutes: number = 0;
  secondaryRemainingPercent: number = -1;
  secondaryResetAt: number = 0;
  plan: string = '';
  credits: string = '';
  resetCredits: number = -1;
  lifetimeTokens: number = 0;
}

export class CodexTask {
  id: string = '';
  title: string = '';
  preview: string = '';
  status: string = 'notLoaded';
  cwd: string = '';
  updatedAt: number = 0;
  archived: boolean = false;
  revision: number = 0;
  syncSession: string = '';
  statusSource: string = '';
  statusObservedAt: number = 0;
  statusEvent: string = '';
}

export class CodexReasoningOption {
  effort: string = '';
  description: string = '';
}

export class CodexModelOption {
  id: string = '';
  model: string = '';
  displayName: string = '';
  description: string = '';
  isDefault: boolean = false;
  defaultReasoningEffort: string = 'medium';
  supportedReasoningEfforts: CodexReasoningOption[] = [];
  serviceTiers: string[] = [];
}

export class CodexMessage {
  renderKey: string = '';
  // A text-only continuation can reuse media from a previous frame. Keep
  // that distinction in the phone cache so replaying the frame is idempotent.
  retainedMedia?: boolean;
  id: string = '';
  aliases: string[] = [];
  role: string = '';
  phase: string = '';
  text: string = '';
  images: string[] = [];
  resources: CodexResource[] = [];
  activityKind: string = '';
  activityStatus: string = '';
  activityDetail: string = '';
  activityDetailVersion: number = 0;
  imageCount: number = 0;
  timestamp: number = 0;
  turnId: string = '';
  turnState: string = '';
  deliveryState: string = '';
}

// Closing an uncertain receipt ends tracking, not necessarily execution. Neither
// it nor a canceled receipt is a conversation turn; real Codex messages remain.
export function isClosedCodexQueueReceipt(state: string): boolean {
  return state === 'canceled' || state === 'unconfirmed' || state === 'delivered';
}

export function isCodexTranscriptMessage(message: CodexMessage): boolean {
  return !message.id.startsWith('local-') || !isClosedCodexQueueReceipt(message.deliveryState);
}

// Match the Bridge's history quota. Inline attachments store their display
// labels in text with UTF-16 ranges; the labels are not conversation bodies.
export function isCodexHistoryTextMessage(message: CodexMessage): boolean {
  if (message.id.startsWith('local-') || (message.role !== 'user' && message.role !== 'assistant') ||
    message.phase === 'commentary') return false;
  const text = message.text;
  if (!text.trim() || (message.role === 'assistant' && text.trim() === '生成的图片')) return false;
  const spans: CodexInlineRange[] = [];
  message.resources.forEach((resource: CodexResource): void => {
    const isAttachment = ['image', 'inlineImage', 'file', 'visualization'].includes(resource.kind);
    resource.inlineRanges.forEach((span: CodexInlineRange): void => {
      if (span.kind === 'image' || isAttachment) spans.push(span);
    });
  });
  spans.sort((a: CodexInlineRange, b: CodexInlineRange): number => a.start - b.start);
  let cursor = 0;
  for (const span of spans) {
    if (text.slice(cursor, span.start).trim()) return true;
    cursor = Math.max(cursor, span.start + span.length);
  }
  return text.slice(cursor).trim().length > 0;
}

// Match the conversation quota of the Bridge's opening window when
// showing a saved task before its network snapshot arrives.
export function recentCodexConversationMessages(messages: CodexMessage[]): CodexMessage[] {
  const newest: CodexMessage[] = [];
  let bodies = 0;
  let context = 0;
  for (let i = messages.length - 1; i >= 0 && bodies < 15; i -= 1) {
    const message = messages[i];
    if (!isCodexTranscriptMessage(message)) continue;
    if (isCodexHistoryTextMessage(message)) bodies += 1;
    else if (context >= 64) continue;
    else context += 1;
    newest.push(message);
  }
  return newest.reverse();
}

export class CodexResource {
  kind: string = 'file';
  title: string = '';
  url: string = '';
  resourceId: string = '';
  name: string = '';
  mimeType: string = '';
  size: number = 0;
  downloadable: boolean = false;
  unavailableReason: string = '';
  previewUnavailableReason: string = '';
  previewProtocol: number = 0;
  hasThumbnail: boolean = false;
  previewKind: string = '';
  version: string = '';
  line: number = 0;
  inlineRanges: CodexInlineRange[] = [];
}

export interface CodexResourceAction {
  label: string;
  enabled: boolean;
}

export function hasCodexPreviewProtocol(r: CodexResource): boolean {
  return r.previewProtocol === 1 && !!r.version && !!r.resourceId &&
    (!r.unavailableReason || r.unavailableReason === 'tooLarge' || r.unavailableReason === 'empty');
}

export function codexPreviewKind(r: CodexResource): string {
  if (r.kind === 'web' || r.kind === 'visualization') return r.kind;
  // Older Bridge snapshots flagged Markdown video embeds as undecodable images.
  // The versioned reader type comes from the registered file, not the label.
  if (hasCodexPreviewProtocol(r) && (r.previewKind === 'video' || r.previewKind === 'audio')) return r.previewKind;
  if (r.previewUnavailableReason) return 'info';
  if (r.line > 0) return 'source';
  if (r.previewKind) return r.previewKind;
  if (r.kind === 'image' || /\.(png|jpe?g|gif|webp|bmp)$/i.test(r.name)) return 'image';
  if (/\.(mp4|m4v|mov|webm)$/i.test(r.name)) return 'video';
  if (/\.(mp3|m4a|aac|wav|ogg|opus|flac)$/i.test(r.name)) return 'audio';
  if (/\.md(?:own|x)?$|\.markdown$/i.test(r.name)) return 'markdown';
  if (/\.(csv|tsv)$/i.test(r.name)) return 'table';
  if (/\.html?$/i.test(r.name)) return 'html';
  if (/\.(pdf|docx|pptx|xlsx|zip|7z|svg)$/i.test(r.name)) return 'document';
  return canReadCodexTextResource(r) ? 'source' : 'info';
}

export function canTransferCodexResource(resource: CodexResource): boolean {
  // Missing files are valid history records, but have no transferable identity.
  return resource.kind !== 'web' && resource.downloadable && resource.resourceId.trim().length > 0 &&
    resource.unavailableReason.length === 0;
}

// No guessing for binary downloads or formats explicitly marked unsupported.
export function canReadCodexTextResource(resource: CodexResource): boolean {
  if (resource.kind !== 'file' || resource.previewUnavailableReason) return false;
  return resource.line > 0 || (resource.mimeType ?? '').toLowerCase().startsWith('text/') ||
    /\.(ets|ts|tsx|[cm]?js|jsx|json5?|jsonl|ndjson|md|txt|csv|tsv|log|ini|conf|cfg|env|properties|ps1|psm1|psd1|cmd|bat|bash|zsh|ya?ml|toml|xml|css|html?|py|rs|go|java|kt|cpp|cc|c|hpp|h|cs|sh|sql|diff|patch)$/i.test(resource.name);
}

export function codexResourceAction(resource: CodexResource, activeId: string): CodexResourceAction {
  if (resource.kind === 'web') return { label: '打开', enabled: true };
  if (!canTransferCodexResource(resource) && !hasCodexPreviewProtocol(resource)) return { label: '不可用', enabled: false };
  if (activeId === resource.resourceId) {
    return { label: resource.kind === 'visualization' ? '加载中' : '传输中', enabled: false };
  }
  const kind = codexPreviewKind(resource);
  const label = kind === 'visualization' ? '加载预览' : kind === 'image' ? '查看原图' :
    (kind === 'video' || kind === 'audio' ? '播放' : kind === 'info' ? '文件信息' : '查看');
  return { label: label, enabled: activeId.length === 0 };
}

export function codexResourceUnavailableText(reason: string): string {
  if (reason === 'missing') return '原文件已移走、删除或暂不可访问';
  if (reason === 'tooLarge') return '超过 6 MB，无法传输原文件';
  if (reason === 'visualizationTooLarge') return '超过交互预览的大小上限';
  if (reason === 'unsupported') return '当前设备不支持预览此格式';
  if (reason === 'outsideScope') return '此内容不在当前任务可预览范围内';
  if (reason === 'empty') return '原文件为空';
  return '此附件暂不可用';
}

export class CodexInlineRange {
  start: number = 0;
  length: number = 0;
  kind: string = 'link';
  imageIndex: number = -1;
}

export class CodexResourcePayload {
  requestId: string = '';
  resourceId: string = '';
  name: string = '';
  mimeType: string = '';
  size: number = 0;
  data: string = '';
}

export class CodexActivity {
  id: string = '';
  kind: string = 'tool';
  title: string = '';
  text: string = '';
  status: string = 'completed';
  timestamp: number = 0;
  turnId: string = '';
}

export class CodexQueueItem {
  queueId: string = '';
  threadId: string = '';
  text: string = '';
  hasImage: boolean = false;
  imageCount: number = 0;
  deliveryMode: string = 'background';
  state: string = 'queued';
  position: number = 0;
  canContinue: boolean = false;
  steerTurnId: string = '';
  receiptTurnId: string = '';
  verifying: boolean = false;
  canEditSettings: boolean = false;
  canEditText: boolean = false;
  canReorder: boolean = false;
  textRevision: number = 0;
  canRestoreToQueue: boolean = false;
  canRetryNative: boolean = false;
  enqueuedAt: number = 0;
  startedAt: number = 0;
  completedAt: number = 0;
  error: string = '';
}

// Queue metadata may arrive before the actual preview frames.
export function codexMessageImageCount(message: CodexMessage): number {
  return Math.max(message.imageCount ?? 0, message.images?.length ?? 0);
}

export function codexQueueMatchesContent(item: CodexQueueItem, message: CodexMessage): boolean {
  const count = item.hasImage ? Math.max(1, item.imageCount ?? 0) : 0;
  return message.role === 'user' && item.text.trim() === message.text.trim() &&
    codexMessageImageCount(message) === count;
}

// History can reach the list before the queue ACK (including during an ArkUI
// @Watch callback). Only mask an echo for rendering. Never settle a send, move
// a cancel/steer target or modify the persisted transcript from a visual match.
export function codexVisibleTranscript(messages: CodexMessage[], threadId: string,
  queue: CodexQueueItem[], replacements?: Set<string>): CodexMessage[] {
  const visible = messages.filter(isCodexTranscriptMessage);
  if (!threadId || !visible.some((m: CodexMessage): boolean => m.id.startsWith('local-'))) return visible;
  const echoes = visible.filter((m: CodexMessage): boolean => m.role === 'user' && m.id.startsWith('local-'));
  const items = queue.filter((item: CodexQueueItem): boolean => item.threadId === threadId);
  const hidden = new Set<string>();
  for (const echo of echoes) {
    const id = echo.id.substring('local-'.length);
    const item = items.find((q: CodexQueueItem): boolean => q.queueId === id);
    const state = item?.state || echo.deliveryState;
    if (!['sending', 'sent', 'queued', 'native_submitting', 'native_queued', 'running'].includes(state)) continue;
    const turn = item?.receiptTurnId;
    const text = (item?.text ?? echo.text).trim();
    const count = item ? (item.hasImage ? Math.max(1, item.imageCount ?? 0) : 0) : codexMessageImageCount(echo);
    const stamp = item?.enqueuedAt || echo.timestamp;
    const since = stamp > 100000000000 ? Math.floor(stamp / 1000) : stamp;
    if (!turn && (!text || !(since > 0) || (!item && count > 0))) continue;
    let candidate: CodexMessage | undefined;
    for (const row of visible) {
      if (row.role !== 'user' || row.id.startsWith('local-')) continue;
      if (turn ? row.turnId !== turn : !(row.timestamp >= since && row.timestamp <= since + 180)) continue;
      if (row.text.trim() !== text || codexMessageImageCount(row) !== count) continue;
      if (candidate) { candidate = undefined; break; }
      candidate = row;
    }
    if (!candidate) continue;
    const original = candidate;
    if (!turn && echoes.some((other: CodexMessage): boolean => other.id !== echo.id &&
      other.text.trim() === text && codexMessageImageCount(other) === count)) continue;
    if (items.some((other: CodexQueueItem): boolean => {
      if (other.queueId === id || isClosedCodexQueueReceipt(other.state) || other.state === 'completed' ||
        !codexQueueMatchesContent(other, original)) return false;
      if (other.receiptTurnId) return other.receiptTurnId === original.turnId;
      const stamp = other.enqueuedAt || other.startedAt;
      const age = original.timestamp - (stamp > 100000000000 ? Math.floor(stamp / 1000) : stamp);
      return !turn && stamp > 0 && age >= -2 && age <= 180;
    })) continue;
    hidden.add(echo.id);
    replacements?.add(original.id);
  }
  return hidden.size ? visible.filter((m: CodexMessage): boolean => !hidden.has(m.id)) : visible;
}

export class CodexGoal {
  goalId: string = '';
  objective: string = '';
  status: string = '';
  tokenBudget: number = 0;
  tokensUsed: number = 0;
  timeUsedSeconds: number = 0;
  createdAt: number = 0;
  updatedAt: number = 0;
}

export class CodexSnapshot {
  section: string = 'all';
  includesArchived: boolean = false;
  quotaUpdated: boolean = true;
  modelsUpdated: boolean = true;
  available: boolean = false;
  error: string = '';
  warning: string = '';
  quota: CodexQuota = new CodexQuota();
  threads: CodexTask[] = [];
  models: CodexModelOption[] = [];
}

export class CodexThreadDetail extends CodexTask {
  messages: CodexMessage[] = [];
  activities: CodexActivity[] = [];
  activeTurnId: string = '';
  completedTurnId: string = '';
  hasMoreBefore: boolean = false;
  historyCursor: string = '';
  contextCursor: string = '';
  contextCursorKnown: boolean = false;
  historyCursorStale: boolean = false;
  timelineVersion: number = 0;
  updateMode: string = 'latest';
  // Local delivery state only: a usable page can trail a newer live event.
  contentCatchUp: string = '';
  archivedKnown: boolean = true;
  statusKnown: boolean = true;
  goalKnown: boolean = true;
  serviceTierKnown: boolean = true;
  model: string = '';
  effort: string = '';
  permissionMode: string = '';
  serviceTier: string = '';
  goal: CodexGoal = new CodexGoal();
}

export function isCodexTerminalStatus(status: string): boolean {
  return status === 'idle' || status === 'systemError' || status === 'interrupted';
}

export function resolveCodexDisplayStatus(status: string, isPending: boolean): string {
  if (isPending && !isCodexTerminalStatus(status)) {
    return 'active';
  }
  return status;
}

export function normalizeCodexDetailStatus(status: string, activeTurnId: string): string {
  if (status === 'interrupted') return status;
  if (activeTurnId.length > 0) {
    return 'active';
  }
  // A detail without an active turn is authoritative. Older bridge builds
  // could leave a stale in-memory "active" status after the rollout completed.
  return status === 'active' ? 'idle' : status;
}

function recordValue(value: Object | undefined): Record<string, Object> {
  return (value ?? {}) as Record<string, Object>;
}

function numeric(value: Object | undefined): number {
  return Number(value ?? 0);
}

export function parseCodexTask(value: Object): CodexTask {
  const source = recordValue(value);
  const task = new CodexTask();
  task.id = String(source['id'] ?? '');
  task.title = String(source['title'] ?? 'Codex 任务');
  task.preview = String(source['preview'] ?? '');
  task.status = String(source['status'] ?? 'notLoaded');
  task.cwd = String(source['cwd'] ?? '');
  task.updatedAt = numeric(source['updatedAt']);
  task.archived = Boolean(source['archived'] ?? false);
  task.revision = numeric(source['revision']);
  task.syncSession = String(source['syncSession'] ?? '');
  task.statusSource = String(source['statusSource'] ?? '');
  task.statusObservedAt = numeric(source['statusObservedAt']);
  task.statusEvent = String(source['statusEvent'] ?? '');
  return task;
}

export function parseCodexQueueItem(value: Object | undefined): CodexQueueItem | undefined {
  const source = recordValue(value);
  if (typeof source['queueId'] !== 'string' || !String(source['queueId']).trim() ||
    typeof source['threadId'] !== 'string' || !String(source['threadId']).trim() ||
    typeof source['state'] !== 'string' || !['queued', 'running', 'waiting_unlock', 'waiting_user',
      'native_submitting', 'native_queued', 'completed', 'failed', 'canceled', 'unconfirmed', 'delivered']
      .includes(String(source['state']))) return undefined;
  const item = new CodexQueueItem();
  item.queueId = String(source['queueId'] ?? '');
  item.threadId = String(source['threadId'] ?? '');
  item.text = String(source['text'] ?? '');
  item.hasImage = Boolean(source['hasImage'] ?? false);
  item.imageCount = item.hasImage ? Math.max(1, numeric(source['imageCount'])) : 0;
  item.deliveryMode = String(source['deliveryMode'] ?? 'background');
  item.state = String(source['state'] ?? 'queued');
  item.verifying = source['verifying'] === true && item.deliveryMode === 'native_queue' &&
    (item.state === 'native_submitting' || item.state === 'native_queued');
  const receipt = source['receiptTurnId'];
  if (item.deliveryMode === 'native_queue' && source['deliveryConfirmed'] === true &&
    typeof receipt === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(receipt)) item.receiptTurnId = receipt;
  if (item.state === 'unconfirmed' && source['deliveryConfirmed'] === true) {
    item.state = 'delivered';
  }
  item.position = numeric(source['position']);
  item.canContinue = source['canContinue'] === true;
  item.steerTurnId = typeof source['steerTurnId'] === 'string' ? String(source['steerTurnId']) : '';
  item.canRestoreToQueue = source['canRestoreToQueue'] === true;
  item.canRetryNative = source['canRetryNative'] === true;
  item.enqueuedAt = numeric(source['enqueuedAt']);
  item.startedAt = numeric(source['startedAt']);
  const revision = source['textRevision'];
  if (typeof revision === 'number' && Number.isSafeInteger(revision) && revision >= 0) {
    item.textRevision = revision;
    item.canEditText = source['canEditText'] === true && !item.verifying && !item.receiptTurnId &&
      ((item.state === 'queued' && !item.startedAt) ||
        (item.state === 'native_queued' && item.deliveryMode === 'native_queue'));
    item.canReorder = item.canEditText && source['canReorder'] === true &&
      Number.isSafeInteger(item.position) && item.position > 0;
  }
  item.canEditSettings = source['canEditSettings'] === true && item.deliveryMode === 'background' &&
    item.state === 'queued' && !item.startedAt;
  item.completedAt = numeric(source['completedAt']);
  item.error = String(source['error'] ?? '');
  return item;
}

export function parseCodexQueueItems(value: Object | undefined): CodexQueueItem[] | undefined {
  // Only a complete snapshot can retire missing rows. Never silently turn a
  // malformed frame or a partially decoded list into an authoritative [].
  if (!Array.isArray(value)) return undefined;
  const result: CodexQueueItem[] = [];
  const ids = new Set<string>();
  for (const raw of value as Object[]) {
    const item = parseCodexQueueItem(raw);
    if (!item || ids.has(item.queueId)) return undefined;
    ids.add(item.queueId);
    result.push(item);
  }
  return result;
}

// Validate the entire list before the first row can switch the live stream's
// session or advance a revision. Older Bridges only tag individual rows.
// An empty string is a valid legacy session; undefined is a broken snapshot.
export function codexListSession(message: Record<string, Object>): string | undefined {
  const header = message['syncSession'];
  const sequence = message['listSequence'];
  if (header !== undefined && typeof header !== 'string') return undefined;
  if (sequence !== undefined && (typeof sequence !== 'number' || !Number.isSafeInteger(sequence) ||
    sequence < 1 || !header)) return undefined;
  if (typeof message['available'] !== 'boolean' || message['section'] === 'catalog') return undefined;
  const rows = message['threads'];
  if (rows === undefined && message['available'] === false) return String(header ?? '');
  if (!Array.isArray(rows)) return undefined;
  let session = String(header ?? '');
  const ids = new Set<string>();
  for (const row of rows as Record<string, Object>[]) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) return undefined;
    const id = row['id'];
    if (typeof id !== 'string' || !id.trim() || ids.has(id)) return undefined;
    if (row['threadId'] !== undefined && row['threadId'] !== id) return undefined;
    const revision = row['revision'];
    if (revision !== undefined && (typeof revision !== 'number' || !Number.isSafeInteger(revision) ||
      revision < 0)) return undefined;
    const stamp = row['updatedAt'];
    if (stamp !== undefined && (typeof stamp !== 'number' || !Number.isFinite(stamp))) return undefined;
    const tag = row['syncSession'] ?? header ?? '';
    if (typeof tag !== 'string') return undefined;
    if (!ids.size && header === undefined) session = tag;
    if (tag !== session) return undefined;
    ids.add(id);
  }
  return session;
}

export function parseCodexSnapshot(message: Record<string, Object>): CodexSnapshot {
  const snapshot = new CodexSnapshot();
  snapshot.section = message['type'] === 'codex_catalog' ? 'catalog' : String(message['section'] ?? 'all');
  const quota = message['quota'];
  snapshot.quotaUpdated = (message['quotaUpdated'] ?? true) === true && !!quota &&
    typeof quota === 'object' && !Array.isArray(quota);
  snapshot.modelsUpdated = (message['modelsUpdated'] ?? true) === true && Array.isArray(message['models']);
  snapshot.available = Boolean(message['available'] ?? false);
  snapshot.error = String(message['error'] ?? '');
  snapshot.warning = String(message['warning'] ?? '');
  const quotaSource = recordValue(message['quota']);
  snapshot.quota.remainingPercent = numeric(quotaSource['remainingPercent'] ?? -1);
  snapshot.quota.usedPercent = numeric(quotaSource['usedPercent'] ?? -1);
  snapshot.quota.resetAt = numeric(quotaSource['resetAt']);
  snapshot.quota.windowMinutes = numeric(quotaSource['windowMinutes']);
  snapshot.quota.secondaryRemainingPercent = numeric(quotaSource['secondaryRemainingPercent'] ?? -1);
  snapshot.quota.secondaryResetAt = numeric(quotaSource['secondaryResetAt']);
  snapshot.quota.plan = String(quotaSource['plan'] ?? '');
  snapshot.quota.credits = String(quotaSource['credits'] ?? '');
  snapshot.quota.resetCredits = numeric(quotaSource['resetCredits'] ?? -1);
  snapshot.quota.lifetimeTokens = numeric(quotaSource['lifetimeTokens']);
  const rawThreads = snapshot.section !== 'catalog' && Array.isArray(message['threads']) ?
    message['threads'] as Object[] : [];
  snapshot.threads = rawThreads.map((value: Object): CodexTask => parseCodexTask(value));
  const rawModels = Array.isArray(message['models']) ? message['models'] as Object[] : [];
  snapshot.models = rawModels.map((value: Object): CodexModelOption => {
    const source = recordValue(value);
    const model = new CodexModelOption();
    model.id = String(source['id'] ?? source['model'] ?? '');
    model.model = String(source['model'] ?? source['id'] ?? '');
    model.displayName = String(source['displayName'] ?? model.model);
    model.description = String(source['description'] ?? '');
    model.isDefault = Boolean(source['isDefault'] ?? false);
    model.defaultReasoningEffort = String(source['defaultReasoningEffort'] ?? 'medium');
    const rawEfforts = Array.isArray(source['supportedReasoningEfforts']) ?
      source['supportedReasoningEfforts'] as Object[] : [];
    model.supportedReasoningEfforts = rawEfforts.map((item: Object): CodexReasoningOption => {
      const effortSource = recordValue(item);
      const option = new CodexReasoningOption();
      option.effort = String(effortSource['reasoningEffort'] ?? effortSource['effort'] ??
        effortSource['value'] ?? '');
      option.description = String(effortSource['description'] ?? '');
      return option;
    }).filter((option: CodexReasoningOption): boolean => option.effort.length > 0);
    const rawTiers = Array.isArray(source['serviceTiers']) ? source['serviceTiers'] as Object[] : [];
    model.serviceTiers = rawTiers.map((item: Object): string => {
      const tier = recordValue(item);
      return String(tier['id'] ?? tier['serviceTier'] ?? item);
    }).filter((tier: string): boolean => tier.length > 0);
    return model;
  }).filter((model: CodexModelOption): boolean => model.model.length > 0);
  return snapshot;
}

// Validate wire collections before committing a content cursor. Treating a
// malformed message list as an empty page could erase the visible history.
export function canDecodeCodexThread(source: Record<string, Object>, sequenced: boolean = false): boolean {
  if ((source['syncSession'] !== undefined && typeof source['syncSession'] !== 'string') ||
    (source['activeTurnId'] !== undefined && typeof source['activeTurnId'] !== 'string') ||
    (source['completedTurnId'] !== undefined && typeof source['completedTurnId'] !== 'string') ||
    (source['threadId'] !== undefined && source['threadId'] !== source['id'])) return false;
  const revision = source['revision'];
  const sequence = source['contentSequence'];
  const base = source['contentBase'];
  if (revision !== undefined && (typeof revision !== 'number' || !Number.isSafeInteger(revision) || revision < 0)) return false;
  if (sequence !== undefined && (typeof sequence !== 'number' || !Number.isSafeInteger(sequence) || sequence < 0)) return false;
  if (base !== undefined && (typeof base !== 'number' || !Number.isSafeInteger(base) || base < 0)) return false;
  const activities = source['activities'];
  if (activities !== undefined && (!Array.isArray(activities) ||
    (activities as Object[]).some((a: Object): boolean => !a || typeof a !== 'object' || Array.isArray(a)))) return false;
  const messages = source['messages'];
  // Only an explicit [] can replace a sequenced window with an empty one.
  // Status-only deltas, summaries and legacy peers may omit this field.
  if (messages === undefined && typeof sequence === 'number' && sequence > 0 &&
    (source['updateMode'] === 'latest' || source['updateMode'] === undefined)) return false;
  // The journal is global, so a link may skip numbers but must point backwards.
  // Old Bridges omit both counters; status-only updates still do so today.
  const delta = source['updateMode'] === 'delta';
  if (delta && typeof sequence === 'number' && sequence > 0) {
    if (typeof base !== 'number' || base >= sequence) return false;
  } else if (delta && typeof base === 'number' && base > 0) return false;
  if (sequenced && !sequence && (source['updateMode'] === 'latest' || source['updateMode'] === undefined ||
    (delta && ((Array.isArray(messages) && messages.length > 0) ||
      (Array.isArray(activities) && activities.length > 0))))) return false;
  if (messages === undefined) return true;
  if (!Array.isArray(messages)) return false;
  for (const item of messages as Record<string, Object>[]) {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return false;
    if ((item['id'] !== undefined && typeof item['id'] !== 'string') ||
      (item['role'] !== undefined && typeof item['role'] !== 'string') ||
      (item['turnId'] !== undefined && typeof item['turnId'] !== 'string') ||
      (item['text'] !== undefined && typeof item['text'] !== 'string')) return false;
    const aliases = item['aliases'];
    if (aliases !== undefined && (!Array.isArray(aliases) ||
      (aliases as Object[]).some((alias: Object): boolean => typeof alias !== 'string'))) return false;
    const images = item['images'];
    if (images !== undefined && (!Array.isArray(images) ||
      (images as Object[]).some((image: Object): boolean => typeof image !== 'string'))) return false;
    const resources = item['resources'];
    if (resources === undefined) continue;
    if (!Array.isArray(resources)) return false;
    for (const resource of resources as Record<string, Object>[]) {
      if (!resource || typeof resource !== 'object' || Array.isArray(resource)) return false;
      const ranges = resource['inlineRanges'];
      if (ranges !== undefined && (!Array.isArray(ranges) ||
        (ranges as Object[]).some((r: Object): boolean => !r || typeof r !== 'object' || Array.isArray(r)))) return false;
    }
  }
  return true;
}

function codexBrowserCaptionBody(source: string): string {
  const text = source.trimStart();
  if (!text.startsWith(':')) return '';
  const start = source.length - text.length;
  if (start > 0) {
    const indent = source.slice(source.lastIndexOf('\n', start - 1) + 1, start);
    if (indent.length >= 4 || indent.includes('\t')) return ''; // indented Markdown code
  }
  return text;
}

export function isPendingCodexBrowserCaption(source: string): boolean {
  const text = codexBrowserCaptionBody(source);
  return text.length > 0 && ('::browser-complete{title="'.startsWith(text) ||
    /^::browser-complete\{title="[^"\r\n]{0,160}"?$/.test(text));
}

export function parseCodexThread(value: Object, summaryOnly: boolean = false): CodexThreadDetail {
  const source = recordValue(value);
  const basic = parseCodexTask(value);
  const detail = new CodexThreadDetail();
  detail.id = basic.id;
  detail.title = basic.title;
  detail.preview = basic.preview;
  detail.status = basic.status;
  detail.cwd = basic.cwd;
  detail.updatedAt = basic.updatedAt;
  detail.archived = basic.archived;
  detail.revision = basic.revision;
  detail.syncSession = basic.syncSession;
  detail.statusSource = basic.statusSource;
  detail.statusObservedAt = basic.statusObservedAt;
  detail.statusEvent = basic.statusEvent;
  detail.activeTurnId = String(source['activeTurnId'] ?? '');
  detail.completedTurnId = String(source['completedTurnId'] ?? '');
  detail.hasMoreBefore = Boolean(source['hasMoreBefore'] ?? false);
  detail.timelineVersion = Math.max(0, Math.floor(numeric(source['timelineVersion'])));
  detail.historyCursor = String(source['historyCursor'] ?? '');
  detail.contextCursor = String(source['contextCursor'] ?? '');
  detail.contextCursorKnown = typeof source['contextCursor'] === 'string';
  detail.historyCursorStale = source['historyCursorStale'] === true;
  detail.updateMode = summaryOnly ? 'summary' : String(source['updateMode'] ?? 'latest');
  if (detail.updateMode === 'delta' || detail.updateMode === 'summary') {
    if (typeof source['title'] !== 'string') detail.title = '';
    detail.archivedKnown = typeof source['archived'] === 'boolean';
    detail.statusKnown = typeof source['status'] === 'string' || detail.activeTurnId.length > 0 ||
      detail.completedTurnId.length > 0;
    if (detail.completedTurnId && !detail.activeTurnId && typeof source['status'] !== 'string') detail.status = 'idle';
    detail.goalKnown = source['goal'] !== undefined;
    detail.serviceTierKnown = source['serviceTier'] !== undefined;
  }
  detail.model = String(source['model'] ?? '');
  detail.effort = String(source['effort'] ?? '');
  detail.permissionMode = String(source['permissionMode'] ?? '');
  detail.serviceTier = String(source['serviceTier'] ?? '');
  const goalSource = recordValue(source['goal']);
  detail.goal.goalId = String(goalSource['goalId'] ?? '');
  detail.goal.objective = String(goalSource['objective'] ?? '');
  detail.goal.status = String(goalSource['status'] ?? '');
  detail.goal.tokenBudget = numeric(goalSource['tokenBudget']);
  detail.goal.tokensUsed = numeric(goalSource['tokensUsed']);
  detail.goal.timeUsedSeconds = numeric(goalSource['timeUsedSeconds']);
  detail.goal.createdAt = numeric(goalSource['createdAt']);
  detail.goal.updatedAt = numeric(goalSource['updatedAt']);
  if (summaryOnly) return detail;
  const rawMessages = (source['messages'] ?? []) as Object[];
  detail.messages = rawMessages.map((item: Object, index: number): CodexMessage => {
    const raw = recordValue(item);
    const message = new CodexMessage();
    message.id = String(raw['id'] ?? '');
    message.aliases = ((raw['aliases'] ?? []) as Object[]).map(
      (value: Object): string => String(value));
    message.role = String(raw['role'] ?? '');
    const phase = String(raw['phase'] ?? '');
    message.phase = message.role === 'assistant' && (phase === 'commentary' || phase === 'final_answer') ? phase : '';
    message.text = String(raw['text'] ?? '');
    message.renderKey = String(raw['renderKey'] ?? '');
    if (raw['retainedMedia'] === true) message.retainedMedia = true;
    message.images = (raw['images'] ?? []) as string[];
    const rawResources = (raw['resources'] ?? []) as Object[];
    message.resources = rawResources.map((value: Object): CodexResource => {
      const resourceSource = recordValue(value);
      const resource = new CodexResource();
      resource.kind = String(resourceSource['kind'] ?? 'file');
      resource.title = String(resourceSource['title'] ?? resourceSource['name'] ?? '附件');
      resource.url = String(resourceSource['url'] ?? '');
      resource.resourceId = String(resourceSource['resourceId'] ?? '');
      resource.name = String(resourceSource['name'] ?? resource.title);
      resource.mimeType = String(resourceSource['mimeType'] ?? 'application/octet-stream');
      resource.size = numeric(resourceSource['size']);
      resource.downloadable = Boolean(resourceSource['downloadable'] ?? false);
      resource.unavailableReason = String(resourceSource['unavailableReason'] ?? '');
      resource.previewUnavailableReason = String(resourceSource['previewUnavailableReason'] ?? '');
      resource.previewProtocol = Math.floor(numeric(resourceSource['previewProtocol']));
      resource.hasThumbnail = resourceSource['hasThumbnail'] === true;
      resource.previewKind = String(resourceSource['previewKind'] ?? '');
      resource.version = String(resourceSource['version'] ?? '');
      resource.line = Math.max(0, Math.floor(numeric(resourceSource['line'])));
      const rawRanges = (resourceSource['inlineRanges'] ?? []) as Object[];
      resource.inlineRanges = rawRanges.slice(0, 128).map((range: Object): CodexInlineRange => {
        const sourceRange = recordValue(range);
        const result = new CodexInlineRange();
        result.start = Math.floor(numeric(sourceRange['start']));
        result.length = Math.floor(numeric(sourceRange['length']));
        result.kind = String(sourceRange['kind'] ?? '');
        result.imageIndex = Math.floor(numeric(sourceRange['imageIndex'] ?? -1));
        return result;
      }).filter((range: CodexInlineRange): boolean => range.start >= 0 && range.length > 0 &&
        range.start + range.length <= message.text.length &&
        (range.kind === 'link' || (range.kind === 'image' && range.imageIndex >= 0 &&
          range.imageIndex < message.images.length)));
      return resource;
    }).filter((resource: CodexResource): boolean =>
      (resource.kind === 'web' && resource.url.length > 0) || resource.resourceId.length > 0 ||
        resource.unavailableReason.length > 0 ||
        (resource.kind === 'inlineImage' && resource.inlineRanges.length > 0));
    message.timestamp = numeric(raw['timestamp']);
    message.turnId = String(raw['turnId'] ?? '');
    message.turnState = String(raw['turnState'] ?? '');
    message.deliveryState = String(raw['deliveryState'] ?? '');
    message.activityKind = String(raw['activityKind'] ?? '');
    message.activityStatus = String(raw['activityStatus'] ?? '');
    message.activityDetail = String(raw['activityDetail'] ?? '');
    message.activityDetailVersion = message.role === 'activity' && raw['activityDetailVersion'] === 1 ? 1 : 0;
    message.imageCount = Math.max(0, Math.floor(numeric(raw['imageCount'])));
    // A standalone browser completion is a visible tool caption, not a new
    // assistant paragraph. Never interpret quoted examples or user messages.
    if (message.role === 'assistant' && message.phase === 'commentary' &&
      message.images.length === 0 && message.resources.length === 0) {
      const marker = codexBrowserCaptionBody(message.text).trimEnd().match(/^::browser-complete\{title="([^"\r\n]{1,160})"\}$/);
      if (marker && marker[1].trim()) {
        message.role = 'activity';
        message.phase = '';
        message.activityKind = 'browser';
        message.activityStatus = 'completed';
        message.text = marker[1].trim();
      }
    }
    if (message.id.length === 0) {
      message.id = `${message.role}-${message.turnId}-${message.timestamp}-${index}`;
    }
    // Old per-thread caches can contain queue echoes or badges on genuine history.
    // Normalize before matching, unread accounting and timeline/date grouping.
    if (!message.id.startsWith('local-') && isClosedCodexQueueReceipt(message.deliveryState)) {
      message.deliveryState = '';
    }
    return message;
  }).filter((message: CodexMessage): boolean => {
    if (!isCodexTranscriptMessage(message)) return false;
    // Keep partial directives in the wire reducer, not in unread counts or
    // row identity matching. The completed caption may use a different id.
    return !(message.role === 'assistant' && message.phase === 'commentary' &&
      (message.turnState === 'active' || (!message.turnState && !!detail.activeTurnId &&
        message.turnId === detail.activeTurnId)) && message.images.length === 0 &&
      message.resources.length === 0 && isPendingCodexBrowserCaption(message.text));
  });
  const rawActivities = (source['activities'] ?? []) as Object[];
  detail.activities = rawActivities.map((item: Object, index: number): CodexActivity => {
    const raw = recordValue(item);
    const activity = new CodexActivity();
    activity.id = String(raw['id'] ?? `activity-${index}`);
    activity.kind = String(raw['kind'] ?? 'tool');
    activity.title = String(raw['title'] ?? '执行进度');
    activity.text = String(raw['text'] ?? '');
    activity.status = String(raw['status'] ?? 'completed');
    activity.timestamp = numeric(raw['timestamp']);
    activity.turnId = String(raw['turnId'] ?? '');
    return activity;
  });
  return detail;
}
