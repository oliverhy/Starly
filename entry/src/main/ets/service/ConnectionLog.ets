import { common } from '@kit.AbilityKit';
import { fileIo } from '@kit.CoreFileKit';
import { util } from '@kit.ArkTS';
import { preferences } from '@kit.ArkData';

export enum ConnectionEvent {
  AppStart = 'app.start',
  Foreground = 'app.foreground',
  Background = 'app.background',
  CaptureState = 'capture.state',
  Config = 'route.config',
  InvalidConfig = 'route.invalid',
  Watcher = 'net.watcher',
  Network = 'net.change',
  DefaultNetwork = 'net.default',
  NetworkDecision = 'net.decision',
  Switch = 'route.switch',
  Dial = 'ws.dial',
  Open = 'ws.open',
  OpenError = 'ws.open_error',
  DialError = 'ws.dial_error',
  SocketError = 'ws.error',
  Close = 'ws.close',
  TransportFailure = 'route.failure',
  ReadyTimeout = 'ws.ready_timeout',
  LanReady = 'lan.ready',
  LanRestored = 'lan.restored',
  GatewayMoved = 'gateway.endpoint_moved',
  LanCheck = 'lan.check',
  GatewayCheck = 'gateway.foreground_check',
  AuthSent = 'gateway.auth_sent',
  AuthSendFailed = 'gateway.auth_send_failed',
  GatewayReady = 'gateway.ready',
  BridgePresence = 'gateway.bridge_presence',
  GatewayError = 'gateway.error',
  IdentityRejected = 'gateway.identity_rejected',
  ProtocolError = 'wire.unrecognized',
  HeartbeatFailed = 'gateway.heartbeat_failed',
  RetryScheduled = 'retry.scheduled',
  RetryStarted = 'retry.started',
  Disconnect = 'route.disconnect',
  ReadResponse = 'read.response',
  ContentVisible = 'read.visible',
  Prediction = 'composer.prediction',
  SnapshotRequest = 'list.request',
  SnapshotSendFailed = 'list.send_failed',
  SnapshotReady = 'list.ready',
  SnapshotFailed = 'list.failed',
  SnapshotTimeout = 'list.timeout'
}

export const CONNECTION_LOG_LIMIT: number = 400;
const MAX_FILE_BYTES: number = 64 * 1024;
const LOG_LIFETIME_MS: number = 7 * 24 * 60 * 60 * 1000;
const SETTINGS_NAME: string = 'starly_connection_diagnostics';
const ENABLED_KEY: string = 'enabled';
const LOG_EVENTS: string[] = Object.values(ConnectionEvent);

class ConnectionLogEntry {
  time: number = 0;
  event: string = '';
  route: string = '-';
  value: number = 0;
  detail: number = 0;
}

function safeRoute(route: string): string {
  return route === 'lan' || route === 'gateway' || route === 'webrtc' ? route : '-';
}

function safeNumber(value: number): number {
  return typeof value === 'number' && Number.isFinite(value) ?
    Math.max(-2147483648, Math.min(2147483647, Math.trunc(value))) : 0;
}

export function decodeConnectionLog(text: string, now: number): ConnectionLogEntry[] {
  if (text.length > MAX_FILE_BYTES) return [];
  try {
    const values = JSON.parse(text) as ConnectionLogEntry[];
    if (!Array.isArray(values)) return [];
    const rows: ConnectionLogEntry[] = [];
    values.slice(-CONNECTION_LOG_LIMIT).forEach((value: ConnectionLogEntry): void => {
      if (!value || !LOG_EVENTS.includes(value.event) || !Number.isFinite(value.time) ||
        value.time < now - LOG_LIFETIME_MS || value.time > now + 60000) return;
      const row = new ConnectionLogEntry();
      row.time = Math.trunc(value.time);
      row.event = value.event;
      row.route = safeRoute(value.route);
      row.value = safeNumber(value.value);
      row.detail = safeNumber(value.detail);
      rows.push(row);
    });
    return rows;
  } catch (_error) {
    return [];
  }
}

function formatTime(time: number): string {
  const stamp = new Date(time);
  return `${stamp.getFullYear()}-${String(stamp.getMonth() + 1).padStart(2, '0')}-` +
    `${String(stamp.getDate()).padStart(2, '0')} ${String(stamp.getHours()).padStart(2, '0')}:` +
    `${String(stamp.getMinutes()).padStart(2, '0')}:${String(stamp.getSeconds()).padStart(2, '0')}.` +
    String(stamp.getMilliseconds()).padStart(3, '0');
}

function fields(row: ConnectionLogEntry): string {
  const value = row.value;
  const detail = row.detail;
  switch (row.event) {
    case ConnectionEvent.Config:
      return ` mode=${value === 1 ? 'auto' : (value === 2 ? 'lan' : 'gateway')}` +
        ` hasLan=${(detail & 1) !== 0} hasGateway=${(detail & 2) !== 0}`;
    case ConnectionEvent.Network:
      return ` signal=${value === 1 ? 'available' : (value === 2 ? 'lost' : 'resume')}` +
        ` wasOnline=${detail === 1}`;
    case ConnectionEvent.NetworkDecision:
      return ` action=${['-', 'reconnect', 'probe-lan', 'keep-current', 'fallback-to-gateway',
        'retry-lan-after-gateway-auth', 'gateway-unpaired', 'mobile-direct-gateway'][value] ?? '-'}`;
    case ConnectionEvent.CaptureState:
      return ` online=${value === 1}`;
    case ConnectionEvent.TransportFailure:
      return ` cause=${['-', 'network-change', 'timeout', 'auth-failed', 'session-expired', 'socket-error',
        'closed'][value] ?? '-'} fallbackToGateway=${detail === 1}`;
    case ConnectionEvent.LanCheck:
      return ` result=${value === 1 ? 'sent' : (value === 2 ? 'timeout' : 'pong')}` +
        (value === 2 ? ` elapsedMs=${detail}` : '');
    case ConnectionEvent.DefaultNetwork: {
      if (value < 0) return ` lookupError=${detail}`;
      if (value === 0) return ' bearer=none';
      const bearers: string[] = [];
      if ((value & 1) !== 0) bearers.push('wifi');
      if ((value & 2) !== 0) bearers.push('cellular');
      if ((value & 4) !== 0) bearers.push('ethernet');
      if ((value & 8) !== 0) bearers.push('vpn');
      if (bearers.length === 0) bearers.push('other');
      return ` bearer=${bearers.join('+')} systemValidated=${detail === 1}`;
    }
    case ConnectionEvent.Switch:
      return ` from=${value === 1 ? 'lan' : (value === 2 ? 'gateway' : '-')}` +
        ` reconnect=${detail === 1}`;
    case ConnectionEvent.Open:
      return ` elapsedMs=${value}`;
    case ConnectionEvent.ReadyTimeout:
      return ` elapsedMs=${value}` + (detail === 1 ? ' stage=dial' : (detail === 2 ? ' stage=auth' : ''));
    case ConnectionEvent.GatewayCheck:
      return ` result=${['-', 'sent', 'timeout', 'send-failed', 'pong'][value] ?? '-'} elapsedMs=${detail}`;
    case ConnectionEvent.Watcher:
      return ` code=${value}`;
    case ConnectionEvent.OpenError:
    case ConnectionEvent.DialError:
      return ` code=${value} elapsedMs=${detail}`;
    case ConnectionEvent.SocketError:
      return ` code=${value} wasOnline=${detail === 1}`;
    case ConnectionEvent.Close:
      return ` closeCode=${value} errorCode=${detail}` +
        (value === 4001 || value === 4003 ? ' cause=auth-rejected' : '');
    case ConnectionEvent.AuthSent:
    case ConnectionEvent.AuthSendFailed:
      return ` method=${['-', 'session', 'device', 'legacy', 'session+device'][value] ?? '-'}`;
    case ConnectionEvent.GatewayReady:
      return ` bridgeOnline=${value === 1} knownBridges=${detail}`;
    case ConnectionEvent.BridgePresence:
      return ` online=${value === 1} selected=${detail === 1}`;
    case ConnectionEvent.GatewayError:
      return ` category=${value === 1 ? 'rate-limit' : 'other'}`;
    case ConnectionEvent.HeartbeatFailed:
      return value === 1 ? ` cause=no-response idleMs=${detail}` : ' cause=send-failed';
    case ConnectionEvent.RetryScheduled:
      return ` delayMs=${value} attempt=${detail}`;
    case ConnectionEvent.ReadResponse:
      return ` kind=${['-', 'list', 'thread', 'attachment', 'queue', 'goal'][detail] ?? '-'} elapsedMs=${value}`;
    case ConnectionEvent.ContentVisible:
      return ` kind=${['-', 'preview', 'first-body'][detail] ?? '-'} elapsedMs=${value}`;
    case ConnectionEvent.Prediction:
      return ` status=${['request', 'ready-native', 'ready-isolated', 'empty', 'busy', 'queued', 'failed', 'timeout',
        'stale', 'active', 'goal', 'duplicate', 'unsafe', 'no-context', 'disconnected', 'retry', 'unsupported',
        'invalid'][value] ?? '-'} elapsedMs=${detail}`;
    case ConnectionEvent.SnapshotRequest:
      return ` includingArchived=${value === 1}`;
    case ConnectionEvent.SnapshotReady:
      return ` source=${value === 1 ? 'app-server' : (value === 2 ? 'local-db' : 'legacy')} tasks=${detail}`;
    default:
      return '';
  }
}

class ConnectionLog {
  private rows: ConnectionLogEntry[] = [];
  private path: string = '';
  private startup: Promise<void> = Promise.resolve();
  private dirty: boolean = false;
  private timer: number = -1;
  private writes: Promise<void> = Promise.resolve();
  private settings: preferences.Preferences | null = null;
  private enabled: boolean = false;

  initialize(context: common.UIAbilityContext): Promise<void> {
    if (this.path.length === 0) {
      // Do not import legacy, always-on logs into the opt-in diagnostic buffer.
      this.path = `${context.filesDir}/starly-connection-diagnostics.json`;
      this.startup = this.restore(context);
    }
    return this.startup;
  }

  private async restore(context: common.UIAbilityContext): Promise<void> {
    try {
      this.settings = await preferences.getPreferences(context, SETTINGS_NAME);
      this.enabled = (await this.settings.get(ENABLED_KEY, false)) === true;
    } catch (_error) {
      this.enabled = false;
    }
    try {
      const info = await fileIo.stat(this.path);
      if (info.size > MAX_FILE_BYTES) return;
      const saved = decodeConnectionLog(await fileIo.readText(this.path), Date.now());
      this.rows = [...saved, ...this.rows].slice(-CONNECTION_LOG_LIMIT);
    } catch (_error) {
    }
  }

  async isEnabled(): Promise<boolean> {
    await this.startup;
    return this.enabled;
  }

  async setEnabled(enabled: boolean): Promise<void> {
    await this.startup;
    if (this.settings === null) throw new Error('connection diagnostics preferences unavailable');
    if (enabled === this.enabled) return;
    const previous = this.enabled;
    // Stop collection immediately on opt-out. Opt-in only after saving consent.
    if (!enabled) this.enabled = false;
    try {
      await this.settings.put(ENABLED_KEY, enabled);
      await this.settings.flush();
    } catch (error) {
      // Stay off on failure; never start or resume capture unexpectedly.
      this.enabled = false;
      await this.settings.put(ENABLED_KEY, false).catch((): void => {});
      throw new Error('unable to save connection diagnostics setting');
    }
    this.enabled = enabled;
    if (previous && !enabled) this.flush();
  }

  record(event: ConnectionEvent, route: string = '', value: number = 0, detail: number = 0): void {
    if (!this.enabled || !LOG_EVENTS.includes(event)) return;
    const row = new ConnectionLogEntry();
    row.time = Date.now();
    row.event = event;
    row.route = safeRoute(route);
    row.value = safeNumber(value);
    row.detail = safeNumber(detail);
    this.rows.push(row);
    if (this.rows.length > CONNECTION_LOG_LIMIT) this.rows.shift();
    this.dirty = true;
    if (this.timer < 0 && this.path.length > 0) {
      this.timer = setTimeout((): void => this.flush(), 500);
    }
  }

  flush(): void {
    if (this.timer >= 0) clearTimeout(this.timer);
    this.timer = -1;
    if (this.path.length === 0) return;
    this.writes = this.writes.then(async (): Promise<void> => {
      await this.startup;
      if (!this.dirty) return;
      this.dirty = false;
      const oldest = Date.now() - LOG_LIFETIME_MS;
      const serialized = JSON.stringify(this.rows.filter((row: ConnectionLogEntry): boolean => row.time >= oldest));
      try {
        await this.save(serialized);
      } catch (_error) {
        this.dirty = true;
      }
    });
  }

  private async save(serialized: string): Promise<void> {
    const bytes = new util.TextEncoder().encodeInto(serialized);
    const temporary = `${this.path}.tmp`;
    const file = await fileIo.open(temporary,
      fileIo.OpenMode.CREATE | fileIo.OpenMode.WRITE_ONLY | fileIo.OpenMode.TRUNC);
    try {
      let written = 0;
      while (written < bytes.length) {
        const size = await fileIo.write(file.fd, bytes.buffer.slice(written));
        if (size <= 0) throw new Error('connection log write incomplete');
        written += size;
      }
    } finally {
      await fileIo.close(file);
    }
    await fileIo.rename(temporary, this.path);
  }

  async lines(): Promise<string[]> {
    await this.startup;
    const oldest = Date.now() - LOG_LIFETIME_MS;
    return this.rows.filter((row: ConnectionLogEntry): boolean => row.time >= oldest)
      .map((row: ConnectionLogEntry): string =>
        `${formatTime(row.time)} [${row.route}] ${row.event}${fields(row)}`);
  }
}

export default new ConnectionLog();
