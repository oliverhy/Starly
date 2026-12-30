import { CodexInlineRange, CodexMessage, CodexResource } from './CodexModels';

export const CODEX_DESKTOP_PREVIEW_KEY: string = 'desktop-live-preview';

export function isSettledCodexTurn(state: string): boolean {
  return state === 'completed' || state === 'failed' || state === 'interrupted' ||
    state === 'cancelled' || state === 'canceled';
}

// An overlap is both a deduplication match and an ordering anchor. Keep
// the two decisions together, scoped to a single version of the transcript.
export class CodexHistoryWindow {
  page: CodexMessage[] = [];
  additions: CodexMessage[] = [];
  positions: Map<string, number> = new Map<string, number>();
  linked: Map<number, CodexMessage> = new Map<number, CodexMessage>();
  repairedBody: boolean = false;
}

// Only reused aliases need extra slots. An old event can be attached to
// more than one reply, so its first owner alone is not a reliable index.
export class CodexMessageIndex {
  // Codex may assign the persisted msg_ record and the native user item two
  // different UUIDv7 tails. The former is recorded at materialisation, the
  // latter at turn start. Never use the prompt or a time window alone.
  static joinUserSources(rows: CodexMessage[],
    resolve: (live: CodexMessage, saved: CodexMessage) => CodexMessage): CodexMessage[] {
    if (rows.length < 2 || !rows.some((m: CodexMessage): boolean =>
      m.role === 'user' && m.id.startsWith('msg_'))) return rows;
    const live = new Map<string, number>();
    const saved = new Map<string, number>();
    const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (row.role !== 'user' || !row.turnId || !row.text || row.id.startsWith('local-')) continue;
      const disk = row.id.startsWith('msg_');
      const id = disk ? row.id.slice(4) : row.id;
      if (!uuid.test(id)) continue;
      const key = row.turnId + ':' + id.slice(0, 23);
      const table = disk ? saved : live;
      table.set(key, table.has(key) ? -1 : i);
    }
    let out: CodexMessage[] | undefined = undefined;
    const hidden = new Set<number>();
    for (const key of saved.keys()) {
      const a = live.get(key);
      const b = saved.get(key);
      if (a === undefined || b === undefined || a < 0 || b < 0) continue;
      const first = rows[a];
      const second = rows[b];
      if (first.text !== second.text || first.imageCount !== second.imageCount ||
        first.images.length !== second.images.length || first.resources.length !== second.resources.length ||
        first.images.some((uri: string, i: number): boolean => uri !== second.images[i]) ||
        (first.resources.length > 0 && JSON.stringify(first.resources) !== JSON.stringify(second.resources))) continue;
      if (!out) out = rows.slice();
      out[Math.min(a, b)] = resolve(first, second);
      hidden.add(Math.max(a, b));
    }
    return out ? out.filter((_item: CodexMessage, slot: number): boolean => !hidden.has(slot)) : rows;
  }

  positions: Map<string, number>;
  private alternatives: Map<string, number[]> = new Map<string, number[]>();

  constructor(positions: Map<string, number> = new Map<string, number>()) {
    this.positions = positions;
  }

  remember(item: CodexMessage, slot: number): void {
    this.positions.set(item.id, slot);
    for (const alias of item.aliases) {
      if (!alias) continue;
      const first = this.positions.get(alias);
      if (first === undefined) {
        this.positions.set(alias, slot);
      } else if (first !== slot) {
        const others = this.alternatives.get(alias) ?? [];
        if (!others.includes(slot)) others.push(slot);
        this.alternatives.set(alias, others);
      }
    }
  }

  find(rows: CodexMessage[], item: CodexMessage,
    equivalent: (left: CodexMessage, right: CodexMessage) => boolean): number | undefined {
    const slot = this.positions.get(item.id);
    if (slot !== undefined) return slot;
    // A direct link to a canonical ID outranks a shared event alias.
    for (const alias of item.aliases) {
      const direct = this.positions.get(alias);
      if (direct !== undefined && rows[direct].id === alias) return direct;
    }
    for (const alias of item.aliases) {
      const first = this.positions.get(alias);
      if (first === undefined) continue;
      if (equivalent(rows[first], item)) return first;
      const others = this.alternatives.get(alias);
      if (others) {
        for (const candidate of others) {
          if (equivalent(rows[candidate], item)) return candidate;
        }
      }
    }
    return undefined;
  }
}

export class CodexTurnArtifact {
  key: string = '';
  image: string = '';
  resource?: CodexResource;
}

@Observed
export class CodexTimelineText {
  text: string = '';
  pending: boolean = false;
}

// A presentation-only projection: never change or discard the original items.
export class CodexTimelineRow {
  kind: string = 'message';
  key: string = '';
  renderRevision: number = 0;
  items: CodexMessage[] = [];
  previewText: string = '';
  liveText?: CodexTimelineText;
  summary: string = '';
  hasFailure: boolean = false;
  failureCount: number = 0;
  finalReply: boolean = false;
  liveReplyVisible: boolean = false;
  thinking: boolean = false;
  hasArtifactShelf: boolean = false;
  artifacts: CodexTurnArtifact[] = [];
  dateLabel: string = '';
  dateAnchor: number = 0;
  dockedCommand: boolean = false;
  showByline: boolean = false;
}

export function isCodexArchivableCommand(message: CodexMessage): boolean {
  return message.role === 'activity' && (
    (message.activityStatus === 'completed' &&
      ['command', 'file', 'image', 'tool', 'web', 'browser'].includes(message.activityKind)) ||
    (message.activityKind === 'command' && message.activityStatus === 'failed'));
}

function isLiveArchiveCommand(message: CodexMessage, recentCommands: Set<string>): boolean {
  return (message.role === 'activity' && message.activityKind === 'command' && message.activityStatus === 'running') ||
    (isCodexArchivableCommand(message) &&
      (recentCommands.has(message.id) || message.aliases.some((alias: string): boolean => recentCommands.has(alias))));
}

function canFoldActivity(message: CodexMessage, recentCommands: Set<string>): boolean {
  // Only terminal commands gain the failure badge; approval and unknown states stay visible.
  return (isCodexArchivableCommand(message) && !isLiveArchiveCommand(message, recentCommands)) ||
    (message.role === 'activity' && message.activityStatus === 'completed' &&
      ['reasoning', 'plan'].includes(message.activityKind));
}

export function isCodexTurnArtifact(resource: CodexResource): boolean {
  // Source citations and viewed tool images remain attached to their source.
  return resource.line <= 0 && ['file', 'image', 'visualization'].includes(resource.kind);
}

function turnArtifacts(items: CodexMessage[]): CodexTurnArtifact[] {
  const artifacts: CodexTurnArtifact[] = [];
  const positions = new Map<string, number>();
  const imageSources = new Set<string>();
  items.forEach((message: CodexMessage): void => {
    if (message.role !== 'assistant') return;
    message.resources.forEach((resource: CodexResource, index: number): void => {
      if (!isCodexTurnArtifact(resource)) return;
      const identity = resource.resourceId || resource.url;
      const key = identity ? 'resource-' + identity : message.id + '-artifact-' + index;
      const previous = positions.get(key);
      const artifact = new CodexTurnArtifact();
      artifact.key = key;
      artifact.resource = resource;
      if (previous === undefined) {
        positions.set(key, artifacts.length);
        artifacts.push(artifact);
      } else if (!resource.unavailableReason &&
        (artifacts[previous].resource?.unavailableReason || resource.version)) {
        artifacts[previous] = artifact;
      }
    });
    // Generated/attached previews may have no downloadable original. Keep
    // those openable too. An original with an inline range already has an entry.
    message.images.forEach((source: string, index: number): void => {
      if (!source || imageSources.has(source) || message.resources.some((resource: CodexResource): boolean =>
        isCodexTurnArtifact(resource) &&
        resource.inlineRanges.some((range: CodexInlineRange): boolean => range.imageIndex === index))) return;
      imageSources.add(source);
      const artifact = new CodexTurnArtifact();
      artifact.key = message.id + '-image-' + index;
      artifact.image = source;
      artifacts.push(artifact);
    });
  });
  return artifacts;
}

export function removeShadowedCodexCommands(messages: CodexMessage[],
  reconcile?: (structured: CodexMessage, wrapper: CodexMessage) => CodexMessage): CodexMessage[] {
  const covered = new Map<string, CodexMessage>();
  messages.forEach((item: CodexMessage): void => {
    if (item.role !== 'activity' || item.activityKind !== 'command' || !item.id.startsWith('activity-item-')) return;
    item.aliases.forEach((id: string): void => {
      if (id.startsWith('activity-command-')) covered.set(id, item);
    });
  });
  if (covered.size === 0) return messages;
  // A snapshot can contain the wrapper's result before or after its structured
  // row. Keep the structured row's position, but reconcile before dropping it.
  const replacements = new Map<CodexMessage, CodexMessage>();
  const visible = messages.filter((item: CodexMessage): boolean => {
    if (item.role !== 'activity' || item.activityKind !== 'command') return true;
    const structured = covered.get(item.id);
    if (!structured) return true;
    if (reconcile && structured.activityStatus === 'running' && item.activityStatus !== 'running') {
      const result = reconcile(replacements.get(structured) ?? structured, item);
      if (result !== structured) replacements.set(structured, result);
    }
    return false;
  });
  if (replacements.size === 0) return visible;
  return visible.map((item: CodexMessage): CodexMessage => replacements.get(item) ?? item);
}

function summarizeActivityGroup(row: CodexTimelineRow): void {
  const captions: string[] = [];
  let commands = 0;
  let files = 0;
  let images = 0;
  let other = 0;
  let updates = 0;
  let failures = 0;
  row.items.forEach((message: CodexMessage): void => {
    if (message.role === 'assistant') {
      updates += 1;
      return;
    }
    if (message.activityKind === 'command') {
      if (message.activityStatus === 'failed') failures += 1;
      else {
        commands += 1;
        const caption = message.text.trim();
        if (caption.startsWith('已') && caption.length <= 18 &&
          !['已运行命令', '已完成 · 运行命令', '已完成'].includes(caption) && !captions.includes(caption)) {
          captions.push(caption);
        }
      }
    } else if (message.activityKind === 'file') files += 1;
    else if (message.activityKind === 'image') images += Math.max(1, message.imageCount);
    else other += 1;
  });
  const parts: string[] = [];
  if (files > 0) parts.push(files === 1 ? '编辑了文件' : `修改文件 · ${files} 项`);
  if (commands > 0) {
    if (row.key.startsWith('stage-') && captions.length > 0) {
      const first = captions[0];
      const action = captions.length > 1 ? first + '、' + captions[1].slice(1) : first;
      parts.push(commands === 1 ? action : action + (commands > Math.min(2, captions.length) ? '等' : '') +
        `（${commands} 条命令）`);
    } else {
      parts.push(commands === 1 ? '运行了命令' : `运行了 ${commands} 条命令`);
    }
  }
  if (images > 0) parts.push(`查看了 ${images} 张图片`);
  if (other > 0) parts.push(parts.length === 0 ? `${other} 项执行过程` : `另有 ${other} 项操作`);
  if (updates > 0) parts.push(`${updates} 条过程说明`);
  row.summary = parts.join(' · ');
  row.failureCount = failures;
  row.hasFailure = failures > 0;
}

function turnMessageRow(message: CodexMessage): CodexTimelineRow {
  const row = new CodexTimelineRow();
  row.key = `message-${message.id}`;
  row.items.push(message);
  row.hasFailure = message.role === 'activity' && message.activityStatus === 'failed';
  if (message.role === 'assistant' && message.images.length === 0 && message.resources.length === 0) {
    row.liveText = new CodexTimelineText();
    row.liveText.text = message.text;
  }
  return row;
}

// The native row and its Markdown component survive ordinary text deltas.
// Item or metadata corrections still use the normal structural update path.
export function updateCodexTimelineLiveText(current: CodexTimelineRow, next: CodexTimelineRow): boolean {
  if (current.key !== next.key || current.kind !== next.kind ||
    current.liveText === undefined || next.liveText === undefined ||
    current.dateLabel !== next.dateLabel || current.showByline !== next.showByline ||
    current.finalReply !== next.finalReply || current.hasArtifactShelf !== next.hasArtifactShelf ||
    !!current.previewText !== !!next.previewText) return false;
  const previous = current.items[0];
  const incoming = next.items[0];
  if (previous !== incoming) {
    if (previous === undefined || incoming === undefined || previous.id !== incoming.id ||
      previous.role !== incoming.role || previous.phase !== incoming.phase ||
      previous.turnId !== incoming.turnId || previous.turnState !== incoming.turnState ||
      previous.deliveryState !== incoming.deliveryState || previous.timestamp !== incoming.timestamp ||
      !!previous.text.trim() !== !!incoming.text.trim() ||
      previous.aliases.length !== incoming.aliases.length) return false;
    for (let i = 0; i < previous.aliases.length; i++) {
      if (previous.aliases[i] !== incoming.aliases[i]) return false;
    }
    current.items = next.items;
  }
  // The same message may still receive a new desktop preview or finish
  // streaming. Avoid writing unchanged @Observed fields on all older rows.
  if (current.previewText !== next.previewText) current.previewText = next.previewText;
  if (current.liveText.pending !== next.liveText.pending) current.liveText.pending = next.liveText.pending;
  if (current.liveText.text !== next.liveText.text) current.liveText.text = next.liveText.text;
  return true;
}

function appendCodexTurn(rows: CodexTimelineRow[], items: CodexMessage[], key: string, active: boolean,
  focus: boolean, visibleWhenBrowsing: Map<string, string>, recentCommands: Set<string>): void {
  let finalId = '';
  let lastReply: CodexMessage | undefined;
  let latestCommentaryId = '';
  let settled = false;
  let terminalIssue = '';
  items.forEach((message: CodexMessage): void => {
    if (isSettledCodexTurn(message.turnState)) settled = true;
    if (message.turnState === 'failed') terminalIssue = '本轮执行失败';
    if (message.turnState === 'interrupted') terminalIssue = '本轮已中断';
    if (message.turnState === 'cancelled' || message.turnState === 'canceled') terminalIssue = '本轮已取消';
    if (message.role !== 'assistant') return;
    if (message.phase === 'final_answer') finalId = message.id;
    if (message.phase !== 'commentary') lastReply = message;
    else latestCommentaryId = message.id;
  });
  if (!active && !finalId && settled && !terminalIssue) finalId = lastReply?.id ?? '';
  // Only fold contiguous settled operations. Real text (including progress),
  // pending requests and still-visible items are hard boundaries; timestamps
  // are not a valid ordering key because many native items share a second.
  if (!focus) {
    const stage: CodexMessage[] = [];
    const flush = (): void => {
      if (stage.length === 1) rows.push(turnMessageRow(stage[0]));
      if (stage.length > 1) {
        const group = new CodexTimelineRow();
        group.kind = 'process';
        group.key = 'stage-' + stage[0].id;
        group.items = stage.slice();
        group.dateAnchor = stage[0].timestamp;
        summarizeActivityGroup(group);
        rows.push(group);
      }
      stage.length = 0;
    };
    for (const message of items) {
      if (isCodexArchivableCommand(message) && !isLiveArchiveCommand(message, recentCommands)) {
        stage.push(message);
        continue;
      }
      flush();
      const row = turnMessageRow(message);
      row.finalReply = !active && message.id === finalId;
      rows.push(row);
    }
    flush();
    appendTurnIssue(rows, key, active, terminalIssue);
    return;
  }
  const artifacts = turnArtifacts(items);
  const folded = new CodexTimelineRow();
  folded.kind = 'process';
  folded.key = 'turn-process-' + key;
  const body: CodexTimelineRow[] = [];
  const docked: CodexTimelineRow[] = [];
  let endOfProcess = -1;
  for (const message of items) {
    const foldCommentary = message.role === 'assistant' && message.phase === 'commentary' &&
      ((!active && (settled || !!finalId)) || (focus && active && message.id !== latestCommentaryId)) &&
      visibleWhenBrowsing.get(message.id) !== 'visible';
    if (foldCommentary || canFoldActivity(message, recentCommands)) {
      folded.items.push(message);
    } else {
      const row = turnMessageRow(message);
      row.finalReply = !active && message.id === finalId;
      row.hasArtifactShelf = artifacts.length > 0 && message.role === 'assistant';
      if (isLiveArchiveCommand(message, recentCommands)) {
        row.dockedCommand = true;
        docked.push(row);
      } else {
        if (endOfProcess < 0 && message.role === 'assistant' &&
          (message.phase === 'final_answer' || message.id === finalId)) endOfProcess = body.length;
        body.push(row);
      }
    }
  }
  // The heading and the live batch form one stable turn section. Promoting a
  // command into the count must not move the section across visible prose.
  if (folded.items.length > 0 || docked.length > 0) {
    if (endOfProcess < 0) endOfProcess = body.length;
    rows.push(...body.slice(0, endOfProcess));
    folded.dateAnchor = items[0]?.timestamp ?? 0;
    summarizeActivityGroup(folded);
    rows.push(folded, ...docked, ...body.slice(endOfProcess));
  } else {
    rows.push(...body);
  }
  appendTurnIssue(rows, key, active, terminalIssue);
  if (artifacts.length > 0) {
    const shelf = new CodexTimelineRow();
    shelf.kind = 'artifacts';
    shelf.key = 'turn-artifacts-' + key;
    shelf.artifacts = artifacts;
    rows.push(shelf);
  }
}

function appendTurnIssue(rows: CodexTimelineRow[], key: string, active: boolean, issue: string): void {
  if (active || !issue) return;
  const status = new CodexTimelineRow();
  status.kind = 'turn-status';
  status.key = 'turn-status-' + key;
  status.summary = issue;
  status.hasFailure = true;
  rows.push(status);
}

// A fold changes only the grouping of already visible commands. Capture the
// exact turn boundary and the decoration state immediately before that turn.
// Do not retain a second copy of the timeline or any animation state.
export class CodexArchiveWindow {
  source: CodexMessage[];
  start: number = -1;
  prefix: number = 0;
  previousDay: string = '';
  assistantTurn: string = '';
  assistantShown: boolean = false;

  constructor(source: CodexMessage[]) {
    this.source = source;
  }

  tail(messages: CodexMessage[]): CodexMessage[] | undefined {
    if (this.start < 0 || this.source !== messages) return undefined;
    return messages.slice(this.start);
  }
}

export function buildCodexTimeline(messages: CodexMessage[], activeTurnId: string,
  freezeGroups: boolean = false, frozenGroups: Map<string, string> = new Map<string, string>(),
  focusReading: boolean = false, recentCommands: Set<string> = new Set<string>(),
  capture?: CodexArchiveWindow): CodexTimelineRow[] {
  const items = removeShadowedCodexCommands(messages);
  let last = items.length;
  if (capture) {
    capture.start = -1;
    while (last > 0 && items[last - 1].id.startsWith('local-')) last--;
  }
  const rows: CodexTimelineRow[] = [];
  const segments = new Set<string>();
  const visibleWhenBrowsing = freezeGroups ? frozenGroups : new Map<string, string>();
  let index = 0;
  while (index < items.length) {
    const message = items[index];
    const turn = message.turnId;
    if (!turn || message.id.startsWith('local-')) {
      // Do not guess a legacy message's turn or absorb a queued phone send.
      const row = turnMessageRow(message);
      row.finalReply = message.role === 'assistant' && message.phase === 'final_answer' && activeTurnId.length === 0;
      rows.push(row);
      index++;
      continue;
    }
    let end = index + 1;
    while (end < items.length && items[end].turnId === turn && !items[end].id.startsWith('local-') &&
      items[end].role !== 'user') end++;
    // A steer or an interleaved turn must not move actual messages across a
    // user prompt. The usual case has a single stable key for the whole turn.
    const key = segments.has(turn) ? turn + ':' + message.id : turn;
    // If wrappers were suppressed, a steer split this turn, or a queued fold
    // belongs to a previous turn, the complete projection is authoritative.
    if (capture && index > 0 && end === last && key === turn && !freezeGroups &&
      capture.source.length === items.length && recentCommands.size > 0) {
      let held = 0;
      for (let j = index; j < end; j++) if (recentCommands.has(items[j].id)) held++;
      if (held === recentCommands.size) {
        capture.start = index;
        capture.prefix = rows.length;
      }
    }
    segments.add(turn);
    appendCodexTurn(rows, items.slice(index, end), key, turn === activeTurnId, focusReading,
      visibleWhenBrowsing, recentCommands);
    index = end;
  }
  if (activeTurnId) {
    for (let i = rows.length - 1; i >= 0; i--) {
      const row = rows[i];
      const last = row.items[0];
      if (!last || last.id.startsWith('local-')) continue;
      if (row.liveText && last.turnId === activeTurnId && (!last.turnState || last.turnState === 'active')) {
        row.liveText.pending = true;
      }
      break;
    }
  }
  return rows;
}

export function codexTimelineGroupMembership(messages: CodexMessage[], activeTurnId: string,
  focusReading: boolean = false, recentCommands: Set<string> = new Set<string>()): Map<string, string> {
  const membership = new Map<string, string>();
  buildCodexTimeline(messages, activeTurnId, false, new Map<string, string>(), focusReading, recentCommands)
    .forEach((row: CodexTimelineRow): void => {
    if (row.kind === 'process') {
      row.items.forEach((item: CodexMessage): void => { membership.set(item.id, row.key); });
    } else if (row.items[0]?.phase === 'commentary') {
      membership.set(row.items[0].id, 'visible');
    }
  });
  return membership;
}

// Decorate the projection, not the authoritative messages or their stable list keys.
export function decorateCodexReadingRows(rows: CodexTimelineRow[], capture?: CodexArchiveWindow,
  resume?: CodexArchiveWindow): CodexTimelineRow[] {
  let previousDay = resume?.previousDay ?? '';
  let assistantTurn = resume?.assistantTurn ?? '';
  let assistantShown = resume?.assistantShown ?? false;
  const currentYear = new Date().getFullYear();
  rows.forEach((row: CodexTimelineRow, index: number): void => {
    if (capture && capture.start >= 0 && index === capture.prefix) {
      capture.previousDay = previousDay;
      capture.assistantTurn = assistantTurn;
      capture.assistantShown = assistantShown;
    }
    row.dateLabel = '';
    row.showByline = false;
    const first = row.items[0];
    // A grouped execution section can summarize earlier events. It must not
    // introduce a backwards day separator after a later visible message.
    const stamp = row.kind === 'process' || row.dockedCommand ?
      (previousDay ? 0 : row.dateAnchor || first?.timestamp || 0) : first?.timestamp ?? 0;
    if (stamp > 0 && Number.isFinite(stamp)) {
      const date = new Date(stamp > 100000000000 ? stamp : stamp * 1000);
      if (Number.isFinite(date.getTime())) {
        const year = date.getFullYear(), month = date.getMonth() + 1, day = date.getDate();
        const key = year + '-' + month + '-' + day;
        if (key !== previousDay) {
          row.dateLabel = (year === currentYear ? '' : year + ' 年 ') + month + ' 月 ' + day + ' 日';
          previousDay = key;
        }
      }
    }
    if (first === undefined || row.kind === 'process') return;
    if (first.role === 'user' || (first.turnId.length > 0 && first.turnId !== assistantTurn)) assistantShown = false;
    if (first.turnId.length > 0) assistantTurn = first.turnId;
    if (first.role === 'assistant') {
      row.showByline = !assistantShown;
      assistantShown = true;
    }
  });
  return rows;
}

// A tap can arrive after the live stream or the finger-down browse freeze has
// changed a group's render key. Use the tapped activity, not its transient key.
export function resolveCodexTimelineProcess(rows: CodexTimelineRow[],
  visible: CodexTimelineRow): CodexTimelineRow | undefined {
  const candidates = rows.filter((row: CodexTimelineRow): boolean => row.kind === 'process');
  const sameTurn = candidates.find((row: CodexTimelineRow): boolean => row.key === visible.key);
  if (sameTurn !== undefined) return sameTurn;
  for (let index = visible.items.length - 1; index >= 0; index -= 1) {
    const anchor = visible.items[index];
    const exact = candidates.find((row: CodexTimelineRow): boolean => row.items.some((item: CodexMessage): boolean =>
      item.turnId === anchor.turnId && item.id === anchor.id));
    if (exact !== undefined) return exact;
    const replacement = candidates.find((row: CodexTimelineRow): boolean =>
      row.items.some((item: CodexMessage): boolean => item.turnId === anchor.turnId &&
        (item.aliases.includes(anchor.id) || anchor.aliases.includes(item.id))));
    if (replacement !== undefined) return replacement;
  }
  return undefined;
}

export function codexTimelineIndexOf(rows: CodexTimelineRow[], messageId: string, start: number = 0): number {
  for (let index = start; index < rows.length; index += 1) {
    if (rows[index].key === messageId ||
      rows[index].items.some((message: CodexMessage): boolean => message.id === messageId)) return index;
  }
  return rows.findIndex((row: CodexTimelineRow): boolean =>
    row.items.some((message: CodexMessage): boolean => message.aliases.includes(messageId)));
}

// A transient "between steps" indicator, never a fabricated history item.
// The caller separately suppresses the tail for replies, forms and replay.
export function codexBetweenSteps(rows: CodexTimelineRow[], activeTurnId: string): boolean {
  if (!activeTurnId) return false;
  let seen = false;
  for (let index = rows.length - 1; index >= 0; index--) {
    const row = rows[index];
    const item = row.items[0];
    if (!item || item.id.startsWith('local-')) continue;
    if (item.turnId !== activeTurnId) break;
    if (['failed', 'completed', 'interrupted', 'cancelled', 'canceled'].includes(item.turnState) ||
      item.phase === 'final_answer' || (item.role === 'activity' &&
        ['running', 'pending'].includes(item.activityStatus))) return false;
    seen = true;
    if (item.role === 'user') break;
  }
  return seen;
}

export function codexTimelineLiveReplyVisible(rows: CodexTimelineRow[], activeTurnId: string): boolean {
  for (let index = rows.length - 1; index >= 0; index--) {
    const row = rows[index];
    if (row.kind === 'preview') return true;
    if (row.kind === 'artifacts' || row.kind === 'turn-status' || row.items[0]?.id.startsWith('local-')) continue;
    const item = row.items[0];
    return !!activeTurnId && item !== undefined && item.turnId === activeTurnId &&
      item.role === 'assistant' && item.phase !== 'commentary' && item.text.trim().length > 0;
  }
  return false;
}

export function codexTimelineItemIndex(messages: CodexMessage[], key: string): number {
  // Look up canonical IDs before aliases: an alias from a migrated item is
  // only a fallback, never more authoritative than a current exact match.
  const exact = messages.findIndex((message: CodexMessage): boolean => message.id === key);
  return exact >= 0 ? exact : messages.findIndex((message: CodexMessage): boolean => message.aliases.includes(key));
}

// Use the bridge's ordered snapshot to correct only the overlapping items.
// Previously paged history, local queued sends and live-only items stay put.
export function reconcileCodexSnapshotOrder(merged: CodexMessage[], snapshot: CodexMessage[]): CodexMessage[] {
  const identities = new Map<string, number>();
  merged.forEach((message: CodexMessage, index: number): void => {
    if (!message.id.startsWith('local-')) identities.set(message.id, index);
  });
  merged.forEach((message: CodexMessage, index: number): void => {
    if (message.id.startsWith('local-')) return;
    message.aliases.forEach((alias: string): void => {
      if (!identities.has(alias)) identities.set(alias, index);
    });
  });
  const slots = new Set<number>();
  snapshot.forEach((message: CodexMessage): void => {
    const index = identities.get(message.id);
    if (index !== undefined) slots.add(index);
  });
  const order = Array.from(slots);
  if (order.every((position: number, i: number): boolean => i === 0 || position > order[i - 1])) return merged;
  const positions = [...order].sort((a: number, b: number): number => a - b);
  const result = [...merged];
  positions.forEach((position: number, index: number): void => {
    result[position] = merged[order[index]];
  });
  return result;
}

export function isQueuedCodexPrompt(item?: CodexMessage): boolean {
  return item !== undefined && item.role === 'user' && item.id.startsWith('local-') &&
    (item.deliveryState === 'queued' || item.deliveryState === 'native_queued');
}

export function applyCodexDesktopPreview(rows: CodexTimelineRow[], source: string): CodexTimelineRow[] {
  const live = source.trim();
  if (live.length === 0) return rows;
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const row = rows[index];
    const message = row.items[0];
    if (row.kind !== 'message' || message.id.startsWith('local-') || message.role === 'activity') continue;
    if (message.role === 'user') break;
    if (message.role !== 'assistant') continue;
    const saved = message.text.trim();
    // CDP has no canonical item ID. Use it to extend the last compatible
    // reply, not as a second chat bubble alongside authoritative content.
    if (saved.length > 0 && live.length > saved.length && live.startsWith(saved) &&
      message.images.length === 0 && message.resources.length === 0) {
      row.previewText = live;
      if (row.liveText !== undefined) {
        row.liveText.pending = true;
        row.liveText.text = live;
      }
    }
    return rows;
  }
  const preview = new CodexTimelineRow();
  preview.kind = 'preview';
  preview.key = CODEX_DESKTOP_PREVIEW_KEY;
  preview.previewText = live;
  preview.liveText = new CodexTimelineText();
  preview.liveText.pending = true;
  preview.liveText.text = live;
  let slot = rows.length;
  while (slot > 0 && isQueuedCodexPrompt(rows[slot - 1].items[0])) slot--;
  return [...rows.slice(0, slot), preview, ...rows.slice(slot)];
}
