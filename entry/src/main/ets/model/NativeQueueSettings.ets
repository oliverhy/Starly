// Native settings are a one-use edit of a shared thread. Never persist these
// drafts in the app's background-mode defaults or in a queued message.
export class NativeModel {
  model: string = '';
  displayName: string = '';
  efforts: string[] = [];
  defaultEffort: string = '';
  tiers: string[] = [];
}

export class NativeSelection {
  model: string = '';
  effort: string = '';
  serviceTier: string = '';
}

// Only display data is kept across page changes. A draft never carries a
// write ticket, connection scope, queued-message ID or temporary consent.
export class NativeTurnDraft extends NativeSelection {
  computer: string = '';
  threadId: string = '';
}

export class NativeSettingsView extends NativeSelection {
  threadId: string = '';
  queueId: string = '';
  // Bound locally after receipt. Never trust or echo this field from the wire.
  connectionScope: string = '';
  ticket: string = '';
  models: NativeModel[] = [];
  queued: boolean = false;
  temporary: boolean = false;
  readOnly: string = '';
  applied: boolean = false;
  error: string = '';
}

export function nativeSettingsError(message: string): NativeSettingsView {
  const value = new NativeSettingsView();
  value.error = message;
  return value;
}

function label(value: Object | undefined, limit: number = 96): string {
  if (typeof value !== 'string' || value.length > limit || /[\x00-\x1f\x7f]/.test(value)) return '';
  return value.trim();
}

function choices(value: Object | undefined, allowed: string[]): string[] {
  if (!Array.isArray(value) || value.length > 32) return [];
  return allowed.filter((key: string): boolean => (value as string[]).includes(key));
}

const LEVELS: string[] = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'];
const SPEEDS: string[] = ['default', 'priority', 'fast', 'ultrafast'];

export function readNativeDrafts(raw: string): NativeTurnDraft[] {
  const drafts: NativeTurnDraft[] = [];
  if (!raw || raw.length > 65536) return drafts;
  try {
    const rows = JSON.parse(raw) as Record<string, Object>[];
    if (!Array.isArray(rows) || rows.length > 32) return drafts;
    for (const row of rows) {
      if (!row || typeof row !== 'object') continue;
      const next = new NativeTurnDraft();
      next.computer = label(row['computer'], 256);
      next.threadId = label(row['threadId'], 64);
      next.model = label(row['model']);
      next.effort = label(row['effort'], 32);
      next.serviceTier = label(row['serviceTier'], 32);
      if (next.computer && next.threadId && next.model && LEVELS.includes(next.effort) &&
        (row['serviceTier'] === '' || SPEEDS.includes(next.serviceTier))) drafts.push(next);
    }
  } catch (_error) { return []; }
  return drafts;
}

export function parseNativeSettings(packet: Record<string, Object>, edit: boolean): NativeSettingsView {
  const invalid = nativeSettingsError(edit ? '结果待同步，请刷新核对，不会重复修改' : '电脑返回的设置不完整，请刷新');
  if (packet['error']) return nativeSettingsError(label(packet['error'], 160) || invalid.error);
  const result = new NativeSettingsView();
  result.threadId = label(packet['threadId'], 64);
  result.queueId = label(packet['queueId'], 256);
  result.model = label(packet['model']);
  result.effort = label(packet['effort'], 32);
  result.serviceTier = label(packet['serviceTier'], 32);
  const inherited = !edit && !!result.queueId && typeof packet['model'] === 'string' &&
    typeof packet['effort'] === 'string' && (packet['model'] === '' || !!result.model) &&
    (packet['effort'] === '' || !!result.effort);
  if (!result.threadId || (!inherited && (!result.model || !result.effort)) || typeof packet['serviceTier'] !== 'string' ||
    (packet['serviceTier'] !== '' && !SPEEDS.includes(result.serviceTier))) return invalid;
  if (edit) {
    if (packet['applied'] !== true || packet['readOnly'] !== undefined ||
      typeof packet['temporary'] !== 'boolean') return invalid;
    result.temporary = packet['temporary'] === true;
    result.applied = true;
    return result;
  }
  if (packet['readOnly'] !== undefined) {
    result.readOnly = label(packet['readOnly'], 160);
    if (!result.readOnly || packet['ticket'] !== undefined || result.queueId || packet['temporary'] === true)
      return invalid;
    if (packet['models'] === undefined) return result; // Earlier Bridge, display only.
  } else {
    result.ticket = label(packet['ticket'], 32);
    result.queued = packet['queued'] === true;
    result.temporary = packet['temporary'] === true;
    if (!/^[a-f0-9]{32}$/.test(result.ticket) || typeof packet['queued'] !== 'boolean' ||
      typeof packet['temporary'] !== 'boolean' || (result.queued && result.temporary)) return invalid;
  }
  const models = packet['models'];
  if (!Array.isArray(models) || models.length > 100) return invalid;
  for (let i = 0; i < models.length; i++) {
    const source = models[i] as Record<string, Object>;
    if (!source || typeof source !== 'object') continue;
    const option = new NativeModel();
    option.model = label(source['model']);
    option.displayName = label(source['displayName']) || option.model;
    option.efforts = choices(source['efforts'], LEVELS);
    option.tiers = choices(source['tiers'], SPEEDS);
    option.defaultEffort = label(source['defaultEffort'], 32);
    if (!option.model || !option.efforts.includes(option.defaultEffort) || !option.tiers.includes('default') ||
      result.models.some((other: NativeModel): boolean => other.model === option.model)) continue;
    result.models.push(option);
  }
  return result.models.length ? result : invalid;
}

export function nativeDraft(view: NativeSelection): NativeSelection {
  const selection = new NativeSelection();
  selection.model = view.model;
  selection.effort = view.effort;
  selection.serviceTier = view.serviceTier;
  return selection;
}

export function selectNativeModel(view: NativeSettingsView, option: NativeModel): NativeSelection {
  if (option.model === view.model) return nativeDraft(view);
  return nativeModelDefaults(option);
}

export function nativeModelDefaults(option: NativeModel): NativeSelection {
  const next = new NativeSelection();
  next.model = option.model;
  next.effort = option.defaultEffort;
  next.serviceTier = 'default';
  return next;
}

export function nativeChangeAllowed(view: NativeSettingsView, draft: NativeSelection): boolean {
  return !view.readOnly && !!view.ticket && nativeSelectionChanged(view, draft);
}

export function nativeSelectionChanged(view: NativeSettingsView, draft: NativeSelection): boolean {
  const option = view.models.find((item: NativeModel): boolean => item.model === draft.model);
  const same = view.model === draft.model;
  return !!option && option.efforts.includes(draft.effort) &&
    (option.tiers.includes(draft.serviceTier) || (same && !draft.serviceTier && !view.serviceTier)) &&
    (!same || view.effort !== draft.effort || view.serviceTier !== draft.serviceTier);
}

export function nativeSpeedKey(value: string): string {
  if (value === 'default') return 'standard';
  if (value === 'priority' || value === 'fast') return 'fast';
  return value === 'ultrafast' ? value : '';
}

export function nativeSpeedName(value: string): string {
  if (value === 'default') return '标准';
  if (value === 'priority' || value === 'fast') return '快速';
  if (value === 'ultrafast') return '超快';
  return '待同步';
}
