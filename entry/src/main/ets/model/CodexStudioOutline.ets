import { CodexMessage, CodexResource, codexPreviewKind, isCodexTranscriptMessage } from './CodexModels';

export class StudioAttachment {
  key: string = '';
  label: string = '';
  image: string = '';
  resource?: CodexResource;
}

export class StudioOutline {
  firstId: string = '';
  activityId: string = '';
  attachmentId: string = '';
  files: StudioAttachment[] = [];
  sources: StudioAttachment[] = [];
  changes: CodexMessage[] = [];
  commands: CodexMessage[] = [];
}

function isReviewMessage(message: CodexMessage): boolean {
  // An optimistic bubble in the outbox is not a new server turn yet.
  return isCodexTranscriptMessage(message) && !message.id.startsWith('local-');
}

export function studioQuoteDraft(draft: string, name: string, line: number, text: string): string {
  if (!name || line < 1 || !Number.isInteger(line)) return draft;
  const label = name.replace(/[\r\n]/g, ' ').slice(0, 240);
  const excerpt = text.replace(/[\r\n]/g, ' ');
  const quote = excerpt.length > 600 ? excerpt.slice(0, 600) + '…' : excerpt;
  return draft + (draft && !draft.endsWith('\n') ? '\n' : '') + '> ' + label + ':' + line +
    (quote ? '  ' + quote : '') + '\n';
}

// Project the latest visible turn only. No history/network requests just to build navigation.
export function studioOutline(messages: CodexMessage[]): StudioOutline {
  const result = new StudioOutline();
  let last = messages.length - 1;
  while (last >= 0 && !isReviewMessage(messages[last])) last--;
  if (last < 0) return result;
  let start = last;
  let turn = messages[last].turnId;
  while (start > 0 && (!isReviewMessage(messages[start]) || messages[start].role !== 'user')) {
    const previous = messages[start - 1];
    if (isReviewMessage(previous) && turn && previous.turnId && previous.turnId !== turn) break;
    if (isReviewMessage(previous) && !turn) turn = previous.turnId;
    start--;
  }
  const seen = new Set<string>();
  const actions = new Map<string, CodexMessage>();
  for (let i = start; i <= last; i++) {
    const m = messages[i];
    if (!isReviewMessage(m)) continue;
    if (m.role === 'activity' && (m.activityKind === 'command' || m.activityKind === 'file')) {
      actions.set(m.id, m);
    }
    if (!result.firstId) result.firstId = m.id;
    if (!result.activityId && m.role === 'activity') result.activityId = m.id;
    if (!result.attachmentId && (m.images.length || m.resources.length)) result.attachmentId = m.id;
    m.resources.forEach((r: CodexResource, j: number): void => {
      if (r.kind === 'web') return;
      const key = r.resourceId || (m.id + '-file-' + j);
      if (seen.has(key)) return;
      seen.add(key);
      const f = new StudioAttachment();
      f.key = key; f.label = r.name || r.title || '附件'; f.resource = r;
      result.files.push(f);
      if (r.kind === 'file' && ['source', 'markdown'].includes(codexPreviewKind(r))) {
        result.sources.push(f);
      }
    });
    m.images.forEach((source: string, j: number): void => {
      if (!source) return;
      const f = new StudioAttachment();
      f.key = m.id + '-img-' + j; f.label = '对话图片 ' + (j + 1); f.image = source;
      result.files.push(f);
    });
  }
  actions.forEach((m: CodexMessage): void => {
    if (m.activityKind === 'file') result.changes.push(m);
    else result.commands.push(m);
  });
  return result;
}
