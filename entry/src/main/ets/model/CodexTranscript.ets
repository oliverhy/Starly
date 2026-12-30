import { CodexMessage, CodexResource } from './CodexModels';

// Prefer the title published by the host, not an inferred description of its output.
export function transcriptActivityTitle(message: CodexMessage): string {
  const title = message.text.trim();
  if (message.activityKind === 'reasoning') {
    const summary = message.activityDetail.trim().split('\n')[0].replace(/^\*\*([^*]+)\*\*$/, '$1');
    if (summary) return summary.length > 100 ? summary.substring(0, 100) + '…' : summary;
    if (message.activityStatus === 'running') return '正在思考';
  }
  if (message.activityKind === 'command' && message.activityStatus === 'completed' &&
    ['已运行命令', '已完成 · 运行命令', '运行命令', ''].includes(title)) return '运行了命令';
  if (message.activityKind === 'file' && message.activityStatus === 'completed' &&
    ['文件修改完成', '已完成 · 文件修改', '文件修改', ''].includes(title)) return '编辑了文件';
  if (message.activityKind === 'web' && message.activityStatus === 'completed' &&
    ['网页搜索完成', '已完成 · 网页搜索'].includes(title)) return '搜索了网页';
  return title || transcriptActivityState(message);
}

export function transcriptActivityState(message: CodexMessage): string {
  let kind = '执行记录';
  switch (message.activityKind) {
    case 'command': kind = '运行命令'; break;
    case 'file': kind = '文件修改'; break;
    case 'browser': kind = '应用内浏览器'; break;
    case 'web': kind = '网页操作'; break;
    case 'image': kind = '查看图片'; break;
    case 'plan': kind = '执行计划'; break;
    case 'reasoning': kind = '公开摘要'; break;
  }
  switch (message.activityStatus) {
    case 'failed': return kind + ' · 失败';
    case 'completed': return kind + ' · 已完成';
    case 'running': return kind + ' · 进行中';
    case 'incomplete': return kind + ' · 未完成';
    case 'pending': return kind + ' · 待确认';
    default: return kind;
  }
}

export function transcriptWebResources(message: CodexMessage): CodexResource[] {
  return message.resources.filter((r: CodexResource): boolean => r.kind === 'web' && /^https?:\/\//i.test(r.url));
}

// Only an existing local frame is a thumbnail. Don't visit URLs or transfer
// full-size images as rows enter the viewport.
export function transcriptThumbnail(message: CodexMessage): string {
  return message.images.find((image: string): boolean =>
    /^data:image\/(?:png|jpeg|webp|gif);base64,/i.test(image)) ?? '';
}

export function transcriptTurnStart(messages: CodexMessage[], turn: string): number {
  if (!turn) return 0;
  for (const message of messages) {
    if (message.turnId !== turn || message.id.startsWith('local-') || message.role !== 'user') continue;
    const stamp = message.timestamp;
    if (Number.isFinite(stamp) && stamp > 0) return stamp < 100000000000 ? stamp * 1000 : stamp;
  }
  return 0;
}

export function transcriptElapsed(start: number, now: number): string {
  if (!start || now < start) return '';
  const seconds = Math.floor((now - start) / 1000);
  return Math.floor(seconds / 60) + '分钟 ' + String(seconds % 60).padStart(2, '0') + '秒';
}

export function transcriptTurnItems(messages: CodexMessage[], turn: string): CodexMessage[] {
  if (!turn) return [];
  return messages.filter((m: CodexMessage): boolean => m.turnId === turn &&
    !m.id.startsWith('local-') && (m.role === 'assistant' || m.role === 'activity'));
}
