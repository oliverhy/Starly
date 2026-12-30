export class CodexMetrics {
  threadId: string = '';
  cpuPercent: number = -1;
  memoryPercent: number = -1;
  totalTokens: number = -1;
  inputTokens: number = -1;
  outputTokens: number = -1;
  tokensPerSecond: number = -1;
  latestResponseAt: number = 0;
  usageSource: string = '';
  model: string = '';
  effort: string = '';
  speedTier: string = '';
  settingsSource: string = '';
  turnId: string = '';
  turnModel: string = '';
  turnEffort: string = '';
  turnSpeedTier: string = '';
}

function numberOrMissing(value: Object | undefined, max: number, integer: boolean = false): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > max) return -1;
  return integer && !Number.isSafeInteger(value) ? -1 : value;
}

function shortSetting(value: Object | undefined, limit: number): string {
  return typeof value === 'string' ? value.trim().slice(0, limit) : '';
}

export function parseCodexMetrics(wire: Record<string, Object>): CodexMetrics {
  const value = new CodexMetrics();
  const host = (wire['host'] ?? {}) as Record<string, Object>;
  const usage = (wire['usage'] ?? {}) as Record<string, Object>;
  const settings = (wire['queueSettings'] ?? {}) as Record<string, Object>;
  const turn = (wire['turnSettings'] ?? {}) as Record<string, Object>;
  if (turn['source'] === 'lastTurn') {
    value.turnId = shortSetting(turn['turnId'], 128);
    value.turnModel = shortSetting(turn['model'], 96);
    value.turnEffort = shortSetting(turn['effort'], 32);
    value.turnSpeedTier = shortSetting(turn['speedTier'], 16);
  }
  value.threadId = shortSetting(wire['threadId'], 64);
  value.cpuPercent = numberOrMissing(host['cpuPercent'], 100);
  value.memoryPercent = numberOrMissing(host['memoryPercent'], 100);
  value.totalTokens = numberOrMissing(usage['totalTokens'], Number.MAX_SAFE_INTEGER, true);
  value.inputTokens = numberOrMissing(usage['inputTokens'], Number.MAX_SAFE_INTEGER, true);
  value.outputTokens = numberOrMissing(usage['outputTokens'], Number.MAX_SAFE_INTEGER, true);
  value.tokensPerSecond = numberOrMissing(usage['outputTokensPerSecond'], 1000000);
  value.latestResponseAt = Math.max(0, numberOrMissing(usage['latestResponseAt'], Number.MAX_SAFE_INTEGER, true));
  value.usageSource = shortSetting(usage['usageSource'], 16);
  const source = shortSetting(settings['source'], 16);
  if (['desktop', 'daemon', 'saved', 'lastTurn'].includes(source)) {
    value.settingsSource = source;
    value.model = shortSetting(settings['model'], 96);
    value.effort = shortSetting(settings['effort'], 32);
    value.speedTier = shortSetting(settings['speedTier'], 16);
  }
  return value;
}

export function codexMetricPercent(value: number): string {
  return value < 0 ? '—' : Math.round(value) + '%';
}

export function codexTokenCount(value: number, compact: boolean = false): string {
  if (value < 0) return '—';
  if (compact && value >= 10000000) return (value / 1000000).toFixed(1) + 'M';
  return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

export function codexOutputSpeed(value: number): string {
  return value < 0 ? '暂无测速' : '≈' + value.toFixed(1) + ' tok/s';
}

export function codexQueueModelLabel(value: string): string {
  if (!value) return '模型—';
  const gpt = /^gpt-(\d+(?:\.\d+)?)[- ]?(.*)$/i.exec(value);
  if (!gpt) return value;
  return gpt[1] + (gpt[2] ? ' ' + gpt[2].replace(/-/g, ' ').replace(/\b\w/g,
    (letter: string): string => letter.toUpperCase()) : '');
}

export function codexQueueEffortLabel(value: string): string {
  switch (value.toLowerCase()) {
    case 'none': return '无';
    case 'minimal': return '极低';
    case 'light':
    case 'low': return '低';
    case 'medium': return '中';
    case 'high': return '高';
    case 'xhigh':
    case 'extra_high':
    case 'extra-high': return '超高';
    case 'max': return '最大';
    case 'ultra': return 'Ultra';
    default: return value || '思考—';
  }
}

export function codexQueueSpeedLabel(value: string): string {
  switch (value) {
    case 'standard': return '标准';
    case 'fast': return 'Fast';
    case 'ultrafast': return 'Ultra Fast';
    case 'auto': return '自动';
    case 'flex': return 'Flex';
    default: return '速度—';
  }
}

export function nativeQueueSpeedText(metrics: CodexMetrics): string {
  if (!['daemon', 'desktop', 'saved'].includes(metrics.settingsSource)) return '待同步';
  if (metrics.speedTier === 'standard') return '标准';
  if (metrics.speedTier === 'fast') return '快速';
  if (metrics.speedTier === 'ultrafast') return '超快';
  return '待同步';
}
