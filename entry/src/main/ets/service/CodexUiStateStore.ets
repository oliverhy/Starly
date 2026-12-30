import { preferences } from '@kit.ArkData';
import { common } from '@kit.AbilityKit';
import { fileIo } from '@kit.CoreFileKit';
import { cryptoFramework } from '@kit.CryptoArchitectureKit';
import { util } from '@kit.ArkTS';

const STORE_NAME = 'starly_codex_ui_state';
const COMPUTER_STATES_KEY = 'computerStates';

export class CodexUiState {
  openReceipts: CodexReceiptRef[] = [];
  receiptReadFailed: boolean = false;
  selectedThreadId: string = '';
  mainSection: string = 'voice';
  lastSeenMessageIds: Record<string, string> = {};
  unreadCounts: Record<string, number> = {};
  pinnedThreadIds: string[] = [];
  selectedModel: string = '';
  selectedEffort: string = 'medium';
  permissionMode: string = 'default';
  selectedServiceTier: string = '';
  deliveryMode: string = 'background';
  desktopSubmitMode: string = 'enter';
  cachedSnapshotJson: string = '';
  cachedThreadJson: string = '';
  cachedThreads: Record<string, string> = {};
  cacheSavedAt: number = 0;
}

export interface CodexReceiptRef {
  requestId: string;
  threadId: string;
  startedAt: number;
}

class CodexUiStateStore {
  private receiptChain: Promise<void> = Promise.resolve();
  private saveChain: Promise<void> = Promise.resolve();
  private devicePreferenceSaveChain: Promise<void> = Promise.resolve();
  private fileNames: Map<string, string> = new Map<string, string>();
  // Only retain the most recent file's immutable strings, not reactive
  // objects or a second serialized copy of the entire conversation cache.
  private savedParts: string[] = [];
  private savedAt: number = 0;
  private savedSection: string = '';

  // A reading preference belongs to this display, not to the paired computer
  // or a task snapshot. It neither enters the bridge payload nor rewrites history.
  async loadFocusReading(context: common.UIAbilityContext): Promise<boolean> {
    const store = await preferences.getPreferences(context, STORE_NAME);
    return (await store.get('deviceFocusReading', false)) === true;
  }

  saveFocusReading(context: common.UIAbilityContext, value: boolean): Promise<void> {
    return this.saveDevicePreference(context, 'deviceFocusReading', value);
  }

  async loadComposerPredictions(context: common.UIAbilityContext): Promise<boolean> {
    const store = await preferences.getPreferences(context, STORE_NAME);
    return (await store.get('deviceCodexPredictions', false)) === true;
  }

  saveComposerPredictions(context: common.UIAbilityContext, value: boolean): Promise<void> {
    return this.saveDevicePreference(context, 'deviceCodexPredictions', value);
  }

  async loadProjectsCollapsed(context: common.UIAbilityContext): Promise<boolean> {
    const store = await preferences.getPreferences(context, STORE_NAME);
    return (await store.get('deviceCodexProjectsCollapsed', false)) === true;
  }

  async loadPhoneWait(context: common.UIAbilityContext): Promise<number> {
    await this.devicePreferenceSaveChain;
    const store = await preferences.getPreferences(context, STORE_NAME);
    const value = await store.get('phoneQuestionMinutes', '2');
    return typeof value === 'string' && ['2','5','10','30','0'].includes(value) ? Number(value) : 2;
  }

  savePhoneWait(context: common.UIAbilityContext, minutes: number): Promise<void> {
    return this.saveDevicePreference(context, 'phoneQuestionMinutes', minutes.toString());
  }

  saveProjectsCollapsed(context: common.UIAbilityContext, value: boolean): Promise<void> {
    return this.saveDevicePreference(context, 'deviceCodexProjectsCollapsed', value);
  }

  async loadNativeDrafts(context: common.UIAbilityContext): Promise<string> {
    await this.devicePreferenceSaveChain;
    const store = await preferences.getPreferences(context, STORE_NAME);
    return await store.get('nativeTurnDrafts', '') as string;
  }

  saveNativeDrafts(context: common.UIAbilityContext, value: string): Promise<void> {
    return this.saveDevicePreference(context, 'nativeTurnDrafts', value);
  }

  private saveDevicePreference(context: common.UIAbilityContext, key: string, value: boolean | string): Promise<void> {
    const write = async (): Promise<void> => {
      const store = await preferences.getPreferences(context, STORE_NAME);
      await store.put(key, value);
      await store.flush();
    };
    const next = this.devicePreferenceSaveChain.then(write, write);
    this.devicePreferenceSaveChain = next.catch((): void => {});
    return next;
  }

  private async stateFile(context: common.UIAbilityContext, computerKey: string): Promise<string> {
    let name = this.fileNames.get(computerKey);
    if (name === undefined) {
      const digest = cryptoFramework.createMd('SHA256');
      await digest.update({ data: new util.TextEncoder().encodeInto(computerKey) });
      const bytes = (await digest.digest()).data;
      name = Array.from(bytes).map((value: number): string => value.toString(16).padStart(2, '0')).join('');
      this.fileNames.set(computerKey, name);
    }
    return `${context.filesDir}/starly-codex-state-${name}.json`;
  }

  async load(context: common.UIAbilityContext, computerKey: string): Promise<CodexUiState> {
    await this.saveChain;
    this.savedParts = [];
    this.savedSection = '';
    const state = new CodexUiState();
    await this.receiptChain;
    try {
      const path = (await this.stateFile(context, computerKey)) + '.receipts';
      if (fileIo.accessSync(path)) {
        const entries = JSON.parse(await fileIo.readText(path)) as CodexReceiptRef[];
        if (!Array.isArray(entries) || entries.length > 128 || !entries.every((entry: CodexReceiptRef): boolean =>
          !!entry && typeof entry.requestId === 'string' && !!entry.requestId && entry.requestId.length <= 256 &&
          typeof entry.threadId === 'string' && !!entry.threadId && entry.threadId.length <= 128 &&
          Number.isSafeInteger(entry.startedAt) && entry.startedAt > 0)) throw new Error('回执记录无效');
        state.openReceipts = entries;
      }
    } catch (_error) {
      state.receiptReadFailed = true;
    }
    try {
      const store = await preferences.getPreferences(context, STORE_NAME);
      const section = await store.get('mainSection', 'voice') as string;
      state.mainSection = section === 'codex' ? 'codex' : 'voice';
      try {
        const serialized = await fileIo.readText(await this.stateFile(context, computerKey));
        this.applySerializedState(state, serialized);
        return state;
      } catch (_error) {
        // Migrate the former Preferences record on the next successful save.
      }
      const computerStates = this.parseStringRecord(
        await store.get(COMPUTER_STATES_KEY, '{}') as string);
      const serialized = computerStates[computerKey] ?? '';
      if (serialized.length > 0) {
        this.applySerializedState(state, serialized);
      }
      // The original single-PC preferences have no owner. Do not replay
      // their conversation IDs or unread counts into another pairing.
    } catch (_error) {
      // UI recovery is best effort and must never block pairing or reconnect.
    }
    return state;
  }

  async save(context: common.UIAbilityContext, computerKey: string,
    state: CodexUiState): Promise<void> {
    const work = (): Promise<void> => this.writeState(context, computerKey, state);
    const next = this.saveChain.then(work, work);
    this.saveChain = next.catch((): void => {});
    return await next;
  }

  private async writeState(context: common.UIAbilityContext, computerKey: string,
    state: CodexUiState): Promise<void> {
    const path = await this.stateFile(context, computerKey);
    // The current conversation is usually the newest entry in cachedThreads.
    // Store its large body only once. Keep standalone records for old callers.
    const shared = state.selectedThreadId.length > 0 &&
      state.cachedThreadJson === state.cachedThreads[state.selectedThreadId];
    const fields: Record<string, Object> = {
      'selectedThreadId': state.selectedThreadId,
      'lastSeenMessageIds': state.lastSeenMessageIds,
      'unreadCounts': state.unreadCounts,
      'pinnedThreadIds': state.pinnedThreadIds,
      'selectedModel': state.selectedModel,
      'selectedEffort': state.selectedEffort,
      'permissionMode': state.permissionMode,
      'selectedServiceTier': state.selectedServiceTier,
      'deliveryMode': state.deliveryMode,
      'desktopSubmitMode': state.desktopSubmitMode
    };
    const standalone = shared ? '' : state.cachedThreadJson;
    const parts: string[] = [path, JSON.stringify(fields), state.cachedSnapshotJson, standalone];
    // Preserve the iteration order as it determines the next LRU eviction.
    for (const id of Object.keys(state.cachedThreads)) parts.push(id, state.cachedThreads[id]);
    const age = state.cacheSavedAt - this.savedAt;
    const same = age >= 0 && age < 300000 && parts.length === this.savedParts.length &&
      parts.every((part: string, index: number): boolean => part === this.savedParts[index]);
    if (!same) {
      fields['cachedSnapshotJson'] = state.cachedSnapshotJson;
      fields['cachedThreadJson'] = standalone;
      fields['cachedThreads'] = state.cachedThreads;
      fields['cacheSavedAt'] = state.cacheSavedAt;
      const stamp = state.cacheSavedAt;
      await this.writeAtomic(path, JSON.stringify(fields));
      this.savedParts = parts;
      this.savedAt = stamp;
    }
    const section = state.mainSection === 'codex' ? 'codex' : 'voice';
    if (section !== this.savedSection) {
      this.savedSection = '';
      const store = await preferences.getPreferences(context, STORE_NAME);
      await store.put('mainSection', section);
      await store.flush();
      this.savedSection = section;
    }
  }

  saveReceipts(context: common.UIAbilityContext, computerKey: string, items: CodexReceiptRef[]): Promise<void> {
    // Never persist a replayable payload, staged image references, or draft text.
    const body = JSON.stringify(items.map((item: CodexReceiptRef): CodexReceiptRef => {
      return { requestId: item.requestId, threadId: item.threadId, startedAt: item.startedAt };
    }));
    const work = async (): Promise<void> => {
      await this.writeAtomic((await this.stateFile(context, computerKey)) + '.receipts', body);
    };
    const next = this.receiptChain.then(work, work);
    this.receiptChain = next.catch((): void => {});
    return next;
  }

  private async writeAtomic(path: string, serialized: string): Promise<void> {
    const temporary = `${path}.tmp`;
    const bytes = new util.TextEncoder().encodeInto(serialized);
    const target = await fileIo.open(temporary,
      fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.CREATE | fileIo.OpenMode.TRUNC);
    let committed = false;
    try {
      try {
        let offset = 0;
        let windowSize = bytes.byteLength;
        while (offset < bytes.byteLength) {
          // Usually the encoder owns the full buffer. On short writes, adapt
          // to the accepted size instead of copying the entire remaining file.
          const begin = bytes.byteOffset + offset;
          const end = bytes.byteOffset + Math.min(bytes.byteLength, offset + windowSize);
          const chunk = begin === 0 && end === bytes.buffer.byteLength ?
            bytes.buffer : bytes.buffer.slice(begin, end);
          const written = await fileIo.write(target.fd, chunk);
          if (!Number.isSafeInteger(written) || written <= 0 || written > chunk.byteLength) {
            throw new Error('缓存写入未完成');
          }
          offset += written;
          windowSize = written < chunk.byteLength ? written : written * 2;
        }
      } finally {
        await fileIo.close(target);
      }
      await fileIo.rename(temporary, path);
      committed = true;
    } finally {
      if (!committed) {
        try { fileIo.unlinkSync(temporary); } catch (_ignored) {}
      }
    }
  }

  private applySerializedState(state: CodexUiState, value: string): void {
    try {
      const source = JSON.parse(value) as Record<string, Object>;
      state.selectedThreadId = String(source['selectedThreadId'] ?? '');
      state.lastSeenMessageIds = this.parseStringRecord(source['lastSeenMessageIds']);
      state.unreadCounts = this.parseNumberRecord(
        JSON.stringify(source['unreadCounts'] ?? {}));
      state.pinnedThreadIds = this.parseStringArray(source['pinnedThreadIds']);
      state.selectedModel = String(source['selectedModel'] ?? '');
      state.selectedEffort = String(source['selectedEffort'] ?? 'medium');
      state.permissionMode = String(source['permissionMode'] ?? 'default');
      state.selectedServiceTier = String(source['selectedServiceTier'] ?? '');
      const savedDeliveryMode = String(source['deliveryMode'] ?? 'background');
      state.deliveryMode = savedDeliveryMode === 'desktop' || savedDeliveryMode === 'cdp' ||
        savedDeliveryMode === 'native_queue' ?
        savedDeliveryMode : 'background';
      state.desktopSubmitMode = String(source['desktopSubmitMode'] ?? 'enter') === 'ctrl_enter' ?
        'ctrl_enter' : 'enter';
      state.cachedSnapshotJson = String(source['cachedSnapshotJson'] ?? '');
      state.cachedThreads = this.parseStringRecord(source['cachedThreads']);
      const selected = state.selectedThreadId;
      const standalone = source['cachedThreadJson'];
      state.cachedThreadJson = typeof standalone === 'string' ? standalone : '';
      if (selected && typeof state.cachedThreads[selected] === 'string') {
        // Older versions skipped replacing the per-task copy on large replies.
        if (!state.cachedThreadJson) state.cachedThreadJson = state.cachedThreads[selected];
        else if (state.cachedThreadJson !== state.cachedThreads[selected]) {
          let matches = false;
          try {
            const legacy = JSON.parse(state.cachedThreadJson) as Record<string, Object>;
            matches = legacy['id'] === selected && Array.isArray(legacy['messages']);
          } catch (_ignored) {}
          if (matches) state.cachedThreads[selected] = state.cachedThreadJson;
          else state.cachedThreadJson = state.cachedThreads[selected];
        }
      }
      state.cacheSavedAt = Number(source['cacheSavedAt'] ?? 0);
    } catch (_error) {
      // Keep the empty state when one computer entry is damaged.
    }
  }

  private parseStringRecord(value: Object | undefined): Record<string, string> {
    if (!value) return {};
    try {
      const source = (typeof value === 'string' ? JSON.parse(value) : value) as Record<string, Object>;
      if (!source || typeof source !== 'object' || Array.isArray(source)) return {};
      const result: Record<string, string> = {};
      Object.keys(source).forEach((key: string): void => {
        const entry = source[key];
        if (key !== '__proto__' && typeof entry === 'string') result[key] = entry;
      });
      return result;
    } catch (_error) {
      return {};
    }
  }

  private parseNumberRecord(value: string): Record<string, number> {
    try {
      const source = JSON.parse(value) as Record<string, number>;
      const result: Record<string, number> = {};
      Object.keys(source).forEach((key: string): void => {
        const count = Number(source[key]);
        if (Number.isFinite(count) && count > 0) {
          result[key] = Math.floor(count);
        }
      });
      return result;
    } catch (_error) {
      return {};
    }
  }

  private parseStringArray(value: Object | undefined): string[] {
    if (!Array.isArray(value)) {
      return [];
    }
    const result: string[] = [];
    value.forEach((item: Object): void => {
      const text = String(item).trim();
      if (text.length > 0 && !result.includes(text)) {
        result.push(text);
      }
    });
    return result;
  }
}

export default new CodexUiStateStore();
