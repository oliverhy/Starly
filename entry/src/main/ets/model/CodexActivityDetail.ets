export class CodexChangedFile {
  name: string = '';
  change: string = '';
}

export class CodexActivityDetail {
  kind: string = '';
  status: string = '';
  exitCode?: number;
  durationMs: number = -1;
  outputLines: number = -1;
  outputCountPartial: boolean = false;
  changeCount: number = -1;
  files: CodexChangedFile[] = [];
}

export function parseCodexActivityDetail(wire: Record<string, Object>, threadId: string,
  turnId: string, activityId: string): CodexActivityDetail {
  if (wire['threadId'] !== threadId || wire['turnId'] !== turnId || wire['activityId'] !== activityId ||
    !wire['detail'] || typeof wire['detail'] !== 'object' || Array.isArray(wire['detail'])) {
    throw new Error('执行详情不属于当前记录');
  }
  const raw = wire['detail'] as Record<string, Object>;
  const kind = String(raw['kind'] ?? '');
  const status = String(raw['status'] ?? '');
  if (raw['version'] !== 1 || !['file', 'command'].includes(kind) ||
    !['running', 'completed', 'failed', 'incomplete'].includes(status)) {
    throw new Error('执行详情格式不支持');
  }
  const result = new CodexActivityDetail();
  result.kind = kind;
  result.status = status;
  result.durationMs = safeNumber(raw['durationMs'], 0, 604800000) ?? -1;
  if (kind === 'command') {
    result.exitCode = safeNumber(raw['exitCode'], -2147483648, 2147483647);
    result.outputLines = safeNumber(raw['outputLines'], 0, 65536) ?? -1;
    result.outputCountPartial = raw['outputCountPartial'] === true;
  } else {
    result.changeCount = safeNumber(raw['changeCount'], 0, Number.MAX_SAFE_INTEGER) ?? -1;
    if (Array.isArray(raw['files'])) {
      (raw['files'] as Object[]).slice(0, 12).forEach((value: Object): void => {
        if (value === null || typeof value !== 'object' || Array.isArray(value)) return;
        const file = value as Record<string, Object>;
        if (typeof file['name'] !== 'string' || !/^[A-Za-z0-9_\-. \u3400-\u9fff]{1,96}$/.test(file['name'])) return;
        const item = new CodexChangedFile();
        item.name = file['name'];
        item.change = String(file['change'] ?? '');
        result.files.push(item);
      });
    }
  }
  return result;
}

function safeNumber(value: Object | undefined, min: number, max: number): number | undefined {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max ? value : undefined;
}

export function codexActivityDetailLines(detail: CodexActivityDetail): string[] {
  const lines: string[] = [];
  if (detail.exitCode !== undefined) lines.push('退出码：' + detail.exitCode);
  if (detail.durationMs >= 0) lines.push('耗时：' + (detail.durationMs < 1000 ?
    detail.durationMs + ' ms' : (detail.durationMs / 1000).toFixed(1) + ' 秒'));
  if (detail.outputLines >= 0) {
    lines.push('返回文本：' + (detail.outputCountPartial ? '至少 ' : '') + detail.outputLines + ' 行（不传原文）');
  }
  if (detail.changeCount >= 0) {
    lines.push('文件变更：' + detail.changeCount + ' 项');
    detail.files.forEach((file: CodexChangedFile): void => {
      const verb = file.change === 'add' ? '新增' : file.change === 'delete' ? '删除' :
        file.change === 'update' ? '修改' : file.change === 'rename' ? '重命名' : '变更';
      lines.push(verb + ' · ' + file.name);
    });
    if (detail.changeCount > detail.files.length) lines.push('另有 ' + (detail.changeCount - detail.files.length) + ' 项未列出');
  }
  return lines;
}
