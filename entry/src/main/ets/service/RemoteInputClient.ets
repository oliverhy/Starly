import { connection, webSocket } from '@kit.NetworkKit';
import { BusinessError } from '@kit.BasicServicesKit';
import { FileBlock, transferFile } from './CodexFileTransfer';
import { CodexComposerImage } from '../model/CodexComposerDrafts';
import { CodexMetrics, parseCodexMetrics } from '../model/CodexMetrics';
import { NativeSelection, NativeSettingsView, nativeChangeAllowed, nativeSettingsError,
  parseNativeSettings } from '../model/NativeQueueSettings';
import { CodexInputAnswer, CodexInputOption, CodexInputQuestion, CODEX_NATIVE_QUESTION_PREFIX, CODEX_QUESTION_METHOD } from '../model/CodexQuestionFlow';
import { PairingConfig } from '../model/PairingConfig';
import { DeepSeekRequest, DeepSeekSink } from '../model/DeepSeekModels';
import {
  CodexQueueItem,
  CodexMessage,
  CodexGoal,
  CodexResourcePayload,
  CodexSnapshot,
  CodexThreadDetail,
  canDecodeCodexThread,
  codexListSession,
  parseCodexQueueItem,
  parseCodexQueueItems,
  parseCodexSnapshot,
  parseCodexThread
} from '../model/CodexModels';
import gatewayCryptoService, { EncryptedGatewayPayload } from './GatewayCryptoService';
import { canMoveGateway, verifiedGatewayMove } from './GatewayMove';
import { ResourceChunkAssembler } from './ResourceChunkAssembler';
import { AttachmentReadSpec, attachmentReplyData } from '../model/CodexAttachmentRead';
import { CodexActivityDetail, parseCodexActivityDetail } from '../model/CodexActivityDetail';
import { NativeLiveTextReducer } from './NativeLiveTextReducer';
import { ImageChunkService, IMAGE_CHUNK_CHARS, PreparedImageChunks } from './ImageChunkService';
import { ImageStageTransport } from './CodexImageUploads';
import { cryptoFramework } from '@kit.CryptoArchitectureKit';
import webRtcService, { WebRtcEvent, WebRtcIceServer } from './WebRtcService';
import { WebRtcFragments } from './WebRtcFragments';
import pairingDiscoveryService, { DiscoveredComputer } from './PairingDiscoveryService';
import connectionLog, { ConnectionEvent } from './ConnectionLog';
import deviceDisplayName from './DeviceDisplayName';

class WebRtcDescription {
  type: string = '';
  sdp: string = '';
}

class WebRtcOfferMessage {
  type: string = 'codex_webrtc_offer';
  id: string = '';
  sessionId: string = '';
  offer: WebRtcDescription = new WebRtcDescription();
}

class CodexWireMessage {
  type: string = '';
  id: string = '';
  threadId: string = '';
  queueSettings: boolean = false;
  ticket?: string;
  confirmQueued?: boolean;
  confirmTemporary?: boolean;
  syncSession?: string;
  turnId: string = '';
  text: string = '';
  name: string = '';
  submitMode: string = 'enter';
  imageData: string = '';
  imageMimeType: string = '';
  beforeMessageId: string = '';
  limit: number = 15;
  cwd: string = '';
  approvalId: string = '';
  waitMinutes?: number;
  waitToken?: string;
  decision: string = '';
  answers: CodexInputAnswer[] = [];
  expiresAt: number = 0;
  permissions: Record<string, Object> = {};
  includeArchived: boolean = false;
  archived: boolean = false;
  model: string = '';
  effort: string = '';
  permissionMode: string = 'default';
  serviceTier: string = '';
  deliveryMode: string = 'background';
  desktopStreaming: boolean = false;
  queueId: string = '';
  restoreQueuedItem?: boolean;
  textRevision?: number;
  queueEpoch?: string;
  queueBefore?: string[];
  queueAfter?: string[];
  queuePositions?: number[];
  queueVersions?: number[];
  resourceId: string = '';
  acceptResourceChunks: boolean = false;
  acceptTextDeltas: boolean = false;
  acceptInlineFrames?: boolean;
  imageTransferId: string = '';
  imageBatchCount?: number;
  imageBatchIndex?: number;
  imageStageIds?: string[];
  transferId: string = '';
  originalRequestId: string = '';
  originalOperation: string = '';
  imageBytes: number = 0;
  chunkIndex: number = 0;
  chunkCount: number = 0;
  sha256: string = '';
  data: string = '';
  action: string = '';
  goalId: string = '';
  expectedObjective: string = '';
  objective: string = '';
  tokenBudget: number | null = null;
}

class QueueSnapshotRequest extends CodexWireMessage {
  phoneDisplayName: string = '';
}

class CodexResumeRequest extends CodexWireMessage {
  historyMode: string = '';
  acceptFirstPreview: boolean = false;
  contentSession: string = '';
  afterContentSequence: number = 0;
}

interface ReadCancelRequest {
  type: string;
  id: string;
  originalRequestId: string;
}

class AttachmentReadRequest extends CodexWireMessage {
  frameMessageId: string = '';
  previewMode: string = '';
  version: string = '';
  offset: number = 0;
  length: number = 0;
  page: number = 0;
}
class ActivityDetailRequest extends CodexWireMessage {
  activityId: string = '';
}
class PendingAttachmentRead {
  owner: string = '';
  accept: (value: Record<string, Object>) => void = (): void => {};
  fail: (message: string) => void = (): void => {};
}

class GatewayAuthMessage {
  type: string = 'gateway_auth';
  protocol: number = 1;
  role: string = 'phone';
  pairingId: string = '';
  deviceId: string = '';
  token: string = '';
  deviceCredential: string = '';
  sessionToken: string = '';
  devicePublicKey: string = '';
  lastReceivedSeq: number = 0;
}

interface PendingGatewayFrame {
  wire: string;
  readOnly: boolean;
  uploadEpoch?: number;
  deadline: number;
  attempted: boolean;
  preparing?: Promise<boolean>;
  cancelPreparation?: () => void;
}

class GatewayDeviceControlMessage {
  type: string = '';
  deviceId: string = '';
  displayName: string = '';
}

export class CodexApprovalRequest {
  id: string = '';
  method: string = '';
  threadId: string = '';
  cwd: string = '';
  command: string = '';
  reason: string = '';
  details: string = '';
  permissions: string = '';
  riskLevel: string = 'low';
  riskReason: string = '';
  highRisk: boolean = false;
  isBlocking: boolean = true;
  desktopAsync: boolean = false;
  canReply: boolean = true;
  replyRoute: string = '';
  waitToken: string = '';
  waitUntil: number = 0;
  questions: CodexInputQuestion[] = [];
}

export class GatewayPeerDevice {
  deviceId: string = '';
  displayName: string = '';
  online: boolean = false;
  lastSeenAt: number = 0;
}

export interface RemoteClientListener {
  onConnectionChanged(isConnected: boolean, message: string): void;
  onLanEndpointChanged(host: string, port: number): void;
  onGatewayMove(config: PairingConfig, nextUrl: string): boolean;
  onAcknowledged(messageId: string, operation: string, message: string): void;
  onError(message: string, messageId?: string, operation?: string): void;
  onCodexSnapshot(snapshot: CodexSnapshot): void;
  onCodexThread(detail: CodexThreadDetail, requestId: string): void;
  onCodexResource(resource: CodexResourcePayload): void;
  onCodexEvent(event: string, threadId: string, eventId: string, live: boolean): void;
  onCodexQueueSnapshot(items: CodexQueueItem[]): void;
  onCodexQueueEvent(item: CodexQueueItem): void;
  onCodexApproval(approval: CodexApprovalRequest): void;
  onCodexApprovalSnapshot(approvals: CodexApprovalRequest[], available: boolean, native?: boolean, nativeState?: string): void;
  onCodexApprovalResolved(approvalId: string): void;
  onCodexCreated(threadId: string, requestId: string): void;
  onGatewaySequence(lastReceivedSeq: number): void;
  onGatewayCryptoCounters(sendCounter: number, peerCounter: number,
    peerCountersJson: string): void;
  onGatewayDevices(devices: GatewayPeerDevice[], selectedDeviceId: string): void;
  onGatewayIdentity(privateKey: string, publicKey: string, peerKeysJson: string,
    sessionToken: string, deviceCredential: string): void;
}

class RemoteInputClient implements ImageStageTransport {
  private nativeQuestionEpoch: string = '';
  phoneWaitMinutes: number = 2;
  private nativeQuestionRevision: number = 0;
  private priorNativeQuestionEpochs: Set<string> = new Set<string>();
  private socket: webSocket.WebSocket | null = null;
  private gatewayMoveNonce: string = '';
  // Preserve WebSocket delivery order across asynchronous decryption and
  // channel switches; replay counters and stream sequences depend on it.
  private incomingChain: Promise<void> = Promise.resolve();
  private lanIncomingChain: Promise<void> = Promise.resolve();
  private listener: RemoteClientListener | null = null;
  private deepSeekSink: DeepSeekSink | null = null;
  private deepSeekProtocol: number = 0;
  private deepSeekEpoch: number = 0;
  private deepSeekHost: string = '';
  private connected: boolean = false;
  private connectionPhase: string = 'offline';
  private routeGeneration: number = 0;
  private failedSocket: webSocket.WebSocket | null = null;
  private lanHealthTimer: number = -1;
  private lanHealthId: string = '';
  private lanHealthGeneration: number = 0;
  private lanLastActivityAt: number = 0;
  private networkMask: number = -1;
  private lanRetryAfter: number = 0;
  private preparingConnection: number = 0;
  private lanAuthRecoveryTried: boolean = false;
  private networkChangeGeneration: number = 0;
  // The PC bridge deliberately rate-limits requests. Keep Codex reads in a
  // small serial queue so a snapshot and its selected-thread detail never
  // arrive as a burst and get rejected.
  private codexRequestChain: Promise<boolean> = Promise.resolve(true);
  private parallelReads: boolean = false;
  private codexReadChains: Map<string, Promise<boolean>> = new Map<string, Promise<boolean>>();
  private codexReadSentAt: Map<string, number> = new Map<string, number>();
  private readDispatch: Map<string, (sent: boolean) => void> = new Map<string, (sent: boolean) => void>();
  private watchRequestId: string = '';
  private lastCodexRequestAt: number = 0;
  private codexRequestGeneration: number = 0;
  private controlChains: Map<string, Promise<boolean>> = new Map<string, Promise<boolean>>();
  // Track only the interval before the first possible write. A timeout after
  // handoff can never be taken as proof that a command did not reach the PC.
  private unsentCommands: Set<string> = new Set<string>();

  trackUnsentCommand(id: string): void {
    this.unsentCommands.add(id);
  }

  takeUnsentCommand(id: string): boolean {
    return this.unsentCommands.delete(id);
  }
  private controlSentAt: Map<string, number> = new Map<string, number>();
  private codexSnapshotInFlight: boolean = false;
  private watchNeedsRetry: boolean = false;
  private codexMetricsEnabled: boolean = false;
  private nativeSettingsEnabled: boolean = false;
  private nativeSettingsId: string = '';
  private finishNativeSettings?: (packet?: Record<string, Object>) => void;
  private threadReadControl: boolean = false;
  private resourceReadControl: boolean = false;
  private predictionSupported: boolean | undefined = undefined;
  private predictionId: string = '';
  private finishPrediction?: (packet?: Record<string, Object>, failure?: string) => void;
  private codexMetricsRequestId: string = '';
  private codexMetricsFinish?: (value?: CodexMetrics) => void;
  private codexSnapshotRequestId: string = '';
  private codexSnapshotIncludesArchived: boolean = false;
  private codexSnapshotNeedsArchived: boolean = false;
  private codexSnapshotStaleRetry: boolean = false;
  private codexSnapshotTimeoutTimer: number = -1;
  private currentConfig: PairingConfig | null = null;
  private shouldReconnect: boolean = false;
  private reconnectAttempt: number = 0;
  private reconnectTimer: number = -1;
  private transportReadyTimer: number = -1;
  private lanProbeTimer: number = -1;
  private lanProbeTimeoutTimer: number = -1;
  private lanProbeSocket: webSocket.WebSocket | null = null;
  private lanProbeRunning: boolean = false;
  private lanProbeGeneration: number = 0;
  private lanProbeDelayMs: number = 1200;
  private activeTransport: string = '';
  private gatewayRetryTimer: number = -1;
  private gatewayHeartbeatTimer: number = -1;
  private gatewayCheckTimer: number = -1;
  private gatewayCheckStarted: number = 0;
  private gatewayResumeRefresh?: () => void;
  private gatewayLastActivityAt: number = 0;
  private gatewayRecoveryInProgress: boolean = false;
  private pendingGatewayMessages: Map<string, PendingGatewayFrame> = new Map<string, PendingGatewayFrame>();
  private gatewaySendChain: Promise<boolean> = Promise.resolve(true);
  private gatewaySendGeneration: number = 0;
  private gatewayInFlightId: string = '';
  private gatewayInFlightSentAt: number = 0;
  private gatewayRetryNotBefore: number = 0;
  private gatewayTimingLoggedAt: number = 0;
  private gatewayReceiveTimingLoggedAt: number = 0;
  private pendingRequestOperations: Map<string, string> = new Map<string, string>();
  private threadReadTargets: Map<string, string> = new Map<string, string>();
  private foregroundWindowReadId: string = '';
  private resourceRequestIds: Map<string, string> = new Map<string, string>();
  private resourceChunks: ResourceChunkAssembler = new ResourceChunkAssembler();
  private attachmentReads: Map<string, PendingAttachmentRead> = new Map();
  private activityDetailReads: Map<string, PendingAttachmentRead> = new Map();
  private liveTextReducer: NativeLiveTextReducer = new NativeLiveTextReducer();
  private imageChunkService: ImageChunkService = new ImageChunkService();
  private imageChunkUpload: boolean = false;
  private imageBatchLimit: number = 1;
  private imagePreupload: boolean = false;
  private fileStage: boolean = false;
  private fileAcks: Map<string, (reply?: Record<string, Object>) => void> = new Map();
  private nativeQueueImages: boolean = false;
  private stageEpoch: number = 1;
  private stageProgress: Map<string, (percent: number) => void> = new Map();
  private imageReadyResolvers: Map<string, (value: boolean, count: number) => void> = new Map();
  private imageReadyTimers: Map<string, number> = new Map<string, number>();
  private rtcEnabled: boolean = false;
  private rtcSessionId: string = '';
  private rtcReady: boolean = false;
  private rtcStarting: boolean = false;
  private rtcSetupEpoch: number = 0;
  private rtcHandshakeTimer: number = -1;
  private rtcTurnAvailable: boolean = false;
  private rtcTurnRequested: boolean = false;
  private rtcTurnTimer: number = -1;
  private rtcTurnRefreshTimer: number = -1;
  private rtcIceServers: WebRtcIceServer[] = [];
  private rtcFragments: WebRtcFragments = new WebRtcFragments();
  private rtcReadTimers: Map<string, number> = new Map<string, number>();
  private rtcReadRequests: Map<string, Object> = new Map<string, Object>();
  private rtcFallbackIds: Set<string> = new Set<string>();
  private approvalEpoch: string = '';
  private approvalRevision: number = 0;
  private priorApprovalEpochs: Set<string> = new Set<string>();
  private queueEpoch: string = '';
  private queueRevision: number = 0;
  private receiptLookup: boolean = false;
  private receiptFallbackAt: number = 0;
  private receiptReads: Map<string, (reply?: Record<string, Object>) => void> = new Map();
  private receiptFloors: Map<string, number> = new Map();
  private priorQueueEpochs: Set<string> = new Set<string>();
  private gatewayDevices: GatewayPeerDevice[] = [];
  private finishGatewayChange?: (devices?: GatewayPeerDevice[]) => void;
  private gatewayReadsPaused: boolean = false;
  private gatewayReadEpoch: number = 0;
  private resumeArchivedSnapshot: boolean = false;
  private messageSequence: number = 0;
  private watchedThreadId: string = '';
  private desktopStreaming: boolean = false;
  private terminalEvents: Set<string> = new Set<string>();
  // A read can close the turn before its notification arrives. Never use
  // the notification dedup set to remember a read: the alert is still due.
  private wireClosedTurns: Set<string> = new Set<string>();
  private wireLatestTurns: Map<string, string> = new Map<string, string>();
  private wireActiveTurns: Map<string, string> = new Map<string, string>();
  private incrementalSync: boolean = false;
  private requestSentAt: Map<string, number> = new Map<string, number>();
  // Native handoffs have a separate lifetime from the bounded timing samples.
  private sendAttempts: Map<string, number> = new Map<string, number>();
  private sendAttemptSequence: number = 0;
  private wireSession: string = '';
  private wireListSequence: number = 0;
  private wireCatalogSession: string = '';
  private wireQuotaSequence: number = 0;
  private wireModelSequence: number = 0;
  private retiredWireSessions: Set<string> = new Set();
  private contentCursors: Map<string, number> = new Map();
  private contentNeeded: Map<string, number> = new Map();
  private contentLegacyRevisions: Map<string, number> = new Map();
  private contentRecoveryId: string = '';
  private contentRecoveryTimer: number = -1;
  private contentRecoveryAttempt: number = 0;
  private contentRecoveryWaiting: boolean = false;
  private contentForceSnapshot: boolean = false;
  private wireRevisions: Map<string, number> = new Map<string, number>();
  private syncStreamId: string = '';
  private syncStreamSequence: number = 0;
  private retiredSyncStreams: string[] = [];
  private syncRecoveryTimer: number = -1;
  private syncRecoveryThread: string = '';
  private syncRecoveryNeedsList: boolean = false;
  private syncRecoveryAfterSnapshot: boolean = false;
  private networkWatcher: connection.NetConnection | null = null;
  private networkChangeTimer: number = -1;

  constructor() {
    webRtcService.setListener((event: WebRtcEvent): void => this.handleWebRtcEvent(event));
  }

  setWebRtcEnabled(enabled: boolean): void {
    this.rtcEnabled = enabled;
    if (enabled) this.maybeStartWebRtc().catch((): void => {});
    else {
      if (this.rtcTurnTimer >= 0) clearTimeout(this.rtcTurnTimer);
      if (this.rtcTurnRefreshTimer >= 0) clearTimeout(this.rtcTurnRefreshTimer);
      this.rtcTurnTimer = -1;
      this.rtcTurnRefreshTimer = -1;
      this.rtcTurnRequested = false;
      this.rtcIceServers = [];
      this.stopWebRtc(true);
    }
  }

  private async maybeStartWebRtc(): Promise<void> {
    const config = this.currentConfig;
    const socket = this.socket;
    if (!this.rtcEnabled || this.gatewayReadsPaused || this.rtcStarting || this.rtcSessionId.length > 0 ||
      !this.connected || this.activeTransport !== 'gateway' || config === null || socket === null) return;
    const deviceId = config.targetDeviceId;
    const known = config.gatewayPeerPublicKeys[deviceId] ?? '';
    const verified = config.gatewayVerifiedPeerKeys[deviceId] ?? '';
    if (deviceId.length === 0 || known.length === 0 || known !== verified ||
      config.gatewayPrivateKey.length === 0) return;
    if (this.rtcTurnAvailable && !this.rtcTurnRequested) {
      this.requestWebRtcTurn();
      return;
    }
    if (this.rtcTurnTimer >= 0) return;
    const epoch = ++this.rtcSetupEpoch;
    this.rtcStarting = true;
    // Include WebView handoff in the timeout. Its callback can be lost or
    // arrive after a replacement channel has already opened.
    this.rtcHandshakeTimer = setTimeout((): void => {
      if (epoch === this.rtcSetupEpoch && !this.rtcReady) this.stopWebRtc(true);
    }, 20000);
    try {
      const random = (await cryptoFramework.createRandom().generateRandom(16)).data;
      if (epoch !== this.rtcSetupEpoch || !this.rtcEnabled || this.gatewayReadsPaused ||
        this.socket !== socket || this.currentConfig !== config ||
        this.activeTransport !== 'gateway' || config.targetDeviceId !== deviceId) return;
      let sessionId = '';
      for (let i = 0; i < random.length; i++) sessionId += random[i].toString(16).padStart(2, '0');
      this.rtcSessionId = sessionId;
      this.rtcFragments.reset(sessionId);
      const started = await webRtcService.start(sessionId, this.rtcIceServers);
      if (!started && epoch === this.rtcSetupEpoch && !this.rtcReady) {
        this.stopWebRtc(true);
      }
    } catch (_error) {
      if (epoch === this.rtcSetupEpoch && !this.rtcReady) this.stopWebRtc(true);
    } finally {
      if (epoch === this.rtcSetupEpoch) this.rtcStarting = false;
    }
  }

  private requestWebRtcTurn(): void {
    const socket = this.socket;
    if (!this.rtcEnabled || this.gatewayReadsPaused || !this.rtcTurnAvailable || !this.connected ||
      this.activeTransport !== 'gateway' || socket === null) return;
    this.rtcTurnRequested = true;
    if (this.rtcTurnTimer >= 0) clearTimeout(this.rtcTurnTimer);
    this.rtcTurnTimer = setTimeout((): void => {
      this.rtcTurnTimer = -1;
      this.maybeStartWebRtc().catch((): void => {});
    }, 3000);
    socket.send(JSON.stringify({ type: 'gateway_turn_request' })).catch((): boolean => false);
  }

  private receiveWebRtcTurn(message: Record<string, Object>): void {
    if (!this.rtcEnabled || this.gatewayReadsPaused || this.activeTransport !== 'gateway') return;
    if (this.rtcTurnTimer >= 0) clearTimeout(this.rtcTurnTimer);
    this.rtcTurnTimer = -1;
    const expiry = Number(message['expiresAt'] ?? 0);
    const values = message['iceServers'];
    const now = Date.now() / 1000;
    if (!Array.isArray(values) || values.length < 1 || values.length > 4 ||
      !Number.isFinite(expiry) || expiry <= now + 30 || expiry > now + 3600) {
      this.rtcIceServers = [];
      this.maybeStartWebRtc().catch((): void => {});
      return;
    }
    const result: WebRtcIceServer[] = [];
    for (let i = 0; i < values.length; i++) {
      const item = values[i] as Record<string, Object>;
      if (item === null || typeof item !== 'object') {
        this.rtcIceServers = [];
        this.maybeStartWebRtc().catch((): void => {});
        return;
      }
      const urls = item['urls'];
      const username = String(item['username'] ?? '');
      const credential = String(item['credential'] ?? '');
      if (!Array.isArray(urls) || urls.length < 1 || urls.length > 4 || username.length === 0 ||
        username.length > 256 || credential.length === 0 || credential.length > 256) {
        this.rtcIceServers = [];
        this.maybeStartWebRtc().catch((): void => {});
        return;
      }
      const server = new WebRtcIceServer();
      for (let j = 0; j < urls.length; j++) {
        const url = String(urls[j]);
        if (url.length > 512 || (!url.startsWith('stun:') && !url.startsWith('turn:') && !url.startsWith('turns:'))) {
          this.rtcIceServers = [];
          this.maybeStartWebRtc().catch((): void => {});
          return;
        }
        server.urls.push(url);
      }
      server.username = username;
      server.credential = credential;
      result.push(server);
    }
    this.rtcIceServers = result;
    if (this.rtcTurnRefreshTimer >= 0) clearTimeout(this.rtcTurnRefreshTimer);
    this.rtcTurnRefreshTimer = setTimeout((): void => this.requestWebRtcTurn(),
      Math.max(1000, (expiry - now - 90) * 1000));
    if (this.rtcSessionId.length > 0) this.stopWebRtc(true);
    this.maybeStartWebRtc().catch((): void => {});
  }

  private stopWebRtc(fallbackReads: boolean): void {
    this.rtcSetupEpoch++;
    this.rtcStarting = false;
    const sessionId = this.rtcSessionId;
    this.rtcSessionId = '';
    this.rtcReady = false;
    this.rtcFragments?.reset();
    if (this.rtcHandshakeTimer >= 0) clearTimeout(this.rtcHandshakeTimer);
    this.rtcHandshakeTimer = -1;
    if (sessionId.length > 0) this.stopPendingGatewayRetry(`rtc-${sessionId}`);
    webRtcService.stop();
    if (fallbackReads) Array.from(this.rtcReadRequests.keys()).forEach((id: string): void => this.fallbackWebRtcRead(id));
    else {
      Array.from(this.rtcReadRequests.keys()).forEach((id: string): void => this.finishWebRtcRead(id));
      this.rtcFallbackIds.clear();
    }
  }

  private finishWebRtcRead(id: string): void {
    const timer = this.rtcReadTimers.get(id);
    if (timer !== undefined) clearTimeout(timer);
    this.rtcReadTimers.delete(id);
    this.rtcReadRequests.delete(id);
    this.rtcFallbackIds.delete(id);
  }

  private fallbackWebRtcRead(id: string): void {
    const request = this.rtcReadRequests.get(id);
    const timer = this.rtcReadTimers.get(id);
    if (timer !== undefined) clearTimeout(timer);
    this.rtcReadTimers.delete(id);
    this.rtcReadRequests.delete(id);
    if (request === undefined) return;
    this.rtcFallbackIds.add(id);
    const operation = this.pendingRequestOperations.get(id) ?? '';
    if (operation === 'codex_resource_request') this.resourceChunks.cancel(id);
    if (this.connected && this.activeTransport === 'gateway') {
      const socket = this.socket;
      const route = this.routeGeneration;
      const generation = this.codexRequestGeneration;
      this.sendObject(request, true).then((sent: boolean): void => {
        if (sent || !this.rtcFallbackIds.has(id) || !this.connected || this.socket !== socket ||
          this.routeGeneration !== route || this.codexRequestGeneration !== generation) return;
        this.finishWebRtcRead(id);
        this.listener?.onError('直连和公网中继读取均失败，请重试', id, operation);
      }).catch((): void => {});
    }
  }

  private handleWebRtcEvent(event: WebRtcEvent): void {
    if (event.type === 'hostReady') {
      this.maybeStartWebRtc().catch((): void => {});
      return;
    }
    if (event.type === 'hostGone') { this.stopWebRtc(true); return; }
    if (!this.rtcEnabled || event.sessionId !== this.rtcSessionId || this.activeTransport !== 'gateway') return;
    if (event.type === 'open') {
      this.rtcReady = true;
      if (this.rtcHandshakeTimer >= 0) clearTimeout(this.rtcHandshakeTimer);
      this.rtcHandshakeTimer = -1;
      return;
    }
    if (event.type === 'close') { this.stopWebRtc(true); return; }
    if (event.type === 'offer') {
      try {
        const description = JSON.parse(event.data) as Record<string, Object>;
        if (String(description['type'] ?? '') !== 'offer' || typeof description['sdp'] !== 'string' ||
          String(description['sdp']).length > 65536) return;
        const message = new WebRtcOfferMessage();
        message.id = `rtc-${event.sessionId}`;
        message.sessionId = event.sessionId;
        message.offer.type = 'offer';
        message.offer.sdp = String(description['sdp']);
        this.sendObject(message, true).catch((): boolean => false);
      } catch (_error) { this.stopWebRtc(true); }
      return;
    }
    if (event.type !== 'fragment') return;
    try {
      const assembled = this.rtcFragments.accept(JSON.parse(event.data) as Record<string, Object>);
      if (assembled === null) return;
      const message = JSON.parse(assembled) as Record<string, Object>;
      const type = String(message['type'] ?? '');
      const preview = type === 'codex_thread_preview';
      const id = String((preview ? message['previewFor'] : message['id']) ?? '');
      const operation = this.pendingRequestOperations.get(id) ?? '';
      if (this.rtcFallbackIds.has(id) || !this.rtcReadRequests.has(id) ||
        !((operation === 'codex_thread_request' && (type === 'codex_thread' || preview)) ||
          (operation === 'codex_resource_request' && (type === 'codex_resource' || type === 'codex_resource_chunk')) ||
          type === 'error')) return;
      if (!preview && (type !== 'codex_resource_chunk' ||
        Number(message['index'] ?? -1) === Number(message['count'] ?? 0) - 1)) {
        this.finishWebRtcRead(id);
      }
      this.handlePayload(message, 'webrtc');
    } catch (_error) { this.stopWebRtc(true); }
  }

  hasPendingConnection(): boolean {
    return this.preparingConnection > 0 || (!this.connected && this.shouldReconnect && this.currentConfig !== null);
  }

  resumeIfConnected(): boolean {
    // Only restore the saved pairing when there is no live connection owner.
    // A pending dial (including auth) must keep its socket and original deadline.
    if (this.preparingConnection > 0) return true;
    if (!this.connected) {
      if (!this.shouldReconnect || !this.currentConfig) return false;
      if (this.reconnectTimer >= 0 && this.connectionPhase !== 'auth-failed' &&
        this.connectionPhase !== 'gateway-unpaired' && this.connectionPhase !== 'switching') {
        this.clearReconnectTimer();
        this.scheduleReconnect(true);
      }
      this.notifyNetworkChanged();
      return true;
    }
    if (this.activeTransport === 'gateway' && this.socket !== null) {
      this.checkForegroundGateway(this.socket);
      this.notifyNetworkChanged();
      return true;
    }
    this.notifyNetworkChanged();
    this.recoverWatchedContent();
    return true;
  }

  deferGatewayRefresh(refresh: () => void): boolean {
    if (this.gatewayCheckTimer < 0) return false;
    // Only the latest visible page may refresh after the probe succeeds.
    this.gatewayResumeRefresh = refresh;
    return true;
  }

  checkingGateway(): boolean {
    return this.gatewayCheckTimer >= 0;
  }

  private traceConnection(event: ConnectionEvent, route: string = this.activeTransport,
    value: number = 0, detail: number = 0): void {
    connectionLog.record(event, route, value, detail);
  }

  private ensureNetworkWatcher(): void {
    if (this.networkWatcher !== null) return;
    try {
      const watcher = connection.createNetConnection();
      watcher.on('netAvailable', (): void => this.notifyNetworkChanged(1));
      watcher.on('netLost', (): void => this.notifyNetworkChanged(2));
      watcher.register((error): void => {
        this.traceConnection?.(ConnectionEvent.Watcher, this.activeTransport, error?.code ?? 0);
        if (error) this.networkWatcher = null;
      });
      this.networkWatcher = watcher;
    } catch (_error) {
      this.traceConnection?.(ConnectionEvent.Watcher, this.activeTransport, -1);
    }
  }

  private async readDefaultNetwork(): Promise<number> {
    const route = this.activeTransport;
    try {
      const net = await connection.getDefaultNet();
      if (net.netId <= 0) {
        this.traceConnection(ConnectionEvent.DefaultNetwork, route);
        return 0;
      }
      const capabilities = await connection.getNetCapabilities(net);
      const types = capabilities.bearerTypes;
      const mask = (types.includes(connection.NetBearType.BEARER_WIFI) ? 1 : 0) +
        (types.includes(connection.NetBearType.BEARER_CELLULAR) ? 2 : 0) +
        (types.includes(connection.NetBearType.BEARER_ETHERNET) ? 4 : 0) +
        (types.includes(connection.NetBearType.BEARER_VPN) ? 8 : 0);
      this.traceConnection(ConnectionEvent.DefaultNetwork, route, mask || 16,
        capabilities.networkCap?.includes(connection.NetCap.NET_CAPABILITY_VALIDATED) ? 1 : 0);
      return mask || 16;
    } catch (error) {
      this.traceConnection(ConnectionEvent.DefaultNetwork, route, -1, (error as BusinessError)?.code ?? 0);
      return -1;
    }
  }

  private async initialNetwork(): Promise<number> {
    // The bearer lookup must not become a new prerequisite for connecting.
    // A late result is ignored; the network watcher will check again.
    let timer = -1;
    const limit = new Promise<number>((resolve: (mask: number) => void): void => {
      timer = setTimeout((): void => resolve(-1), 250);
    });
    try {
      return await Promise.race([this.readDefaultNetwork(), limit]);
    } finally {
      clearTimeout(timer);
    }
  }

  captureConnectionState(): void {
    this.traceConnection(ConnectionEvent.CaptureState, this.activeTransport, this.connected ? 1 : 0);
    this.readDefaultNetwork().catch((): number => -1);
  }

  private notifyNetworkChanged(reason: number = 0): void {
    this.traceConnection?.(ConnectionEvent.Network, this.activeTransport, reason, this.connected ? 1 : 0);
    if (this.networkChangeTimer >= 0) clearTimeout(this.networkChangeTimer);
    const generation = ++this.networkChangeGeneration;
    this.networkChangeTimer = setTimeout((): void => {
      this.networkChangeTimer = -1;
      this.applyNetworkChange(generation, reason).catch((): void => {});
    }, 350);
  }

  private isCellularOnly(): boolean {
    // Some devices include the VPN bearer alongside the physical mobile link.
    return this.networkMask > 0 && (this.networkMask & 2) !== 0 && !this.hasDirectNetwork();
  }

  private hasDirectNetwork(): boolean {
    return this.networkMask > 0 && (this.networkMask & 5) !== 0; // Wi-Fi or Ethernet
  }

  private waitForLanIfUnpaired(): boolean {
    const config = this.currentConfig;
    if (this.activeTransport !== 'lan' || !this.isCellularOnly() || config === null ||
      !config.hasLan() || config.hasGateway()) return false;
    if (this.connectionPhase !== 'gateway-unpaired') {
      this.traceConnection(ConnectionEvent.NetworkDecision, 'lan', 6);
      this.routeGeneration += 1;
      this.clearReconnectTimer();
      this.clearTransportReadyTimer();
      this.clearLanProbe();
      this.closeSocket().catch((): void => {});
      this.connectionPhase = 'gateway-unpaired';
      this.listener?.onConnectionChanged(false, '公网未配对，请连回电脑所在 Wi-Fi，在「连接电脑」中补齐公网配对');
    }
    // Recheck the bearer if the OS misses a network callback, without dialing the LAN over mobile data.
    if (this.reconnectTimer < 0) {
      this.reconnectTimer = setTimeout((): void => {
        this.reconnectTimer = -1;
        this.notifyNetworkChanged();
      }, 30000);
    }
    return true;
  }

  private tryLanAfterGatewayAuthFailure(): boolean {
    const config = this.currentConfig;
    if (!this.shouldReconnect || this.connected || this.activeTransport !== 'gateway' ||
      this.connectionPhase !== 'auth-failed' || !this.hasDirectNetwork() || this.lanAuthRecoveryTried ||
      config?.mode !== 'auto' || !config.hasLan()) return false;
    // Try once per LAN availability period. If the saved LAN endpoint is
    // unreachable, preserve backoff instead of alternating across two failures.
    this.lanAuthRecoveryTried = true;
    this.traceConnection(ConnectionEvent.NetworkDecision, 'lan', 5);
    this.clearReconnectTimer();
    this.scheduleReconnect(true, 'lan');
    return true;
  }

  private async applyNetworkChange(generation: number, reason: number): Promise<void> {
    const mask = await this.readDefaultNetwork();
    if (generation !== this.networkChangeGeneration || !this.shouldReconnect) return;
    const previous = this.networkMask;
    this.networkMask = mask;
    if (mask !== previous && this.hasDirectNetwork()) this.lanRetryAfter = 0;
    if (mask >= 0 && !this.hasDirectNetwork()) this.lanAuthRecoveryTried = false;
    const config = this.currentConfig;
    if (config === null) return;
    const socket = this.socket;
    if (this.isCellularOnly() && this.activeTransport === 'lan' && !config.hasGateway()) {
      // A hotspot or local-only Wi-Fi can still reach a live Bridge. Check it before detaching.
      if (this.connected && socket !== null) {
        this.checkLanAfterNetworkLoss(socket);
        return;
      }
      if (this.waitForLanIfUnpaired()) return;
    }
    if (this.connectionPhase === 'gateway-unpaired') {
      this.clearReconnectTimer();
      this.connectionPhase = 'offline';
      this.reconnectAttempt = 0;
      this.scheduleReconnect(true, 'lan');
      return;
    }
    if (config.mode === 'auto' && config.hasGateway() && this.activeTransport === 'lan' &&
      (this.isCellularOnly() || (mask === 0 && reason === 2))) {
      this.traceConnection(ConnectionEvent.NetworkDecision, 'lan', 4);
      if (socket !== null && socket !== this.failedSocket) {
        this.handleTransportFailure(socket, 'lan', 'network-change');
      }
      return;
    }
    if (this.tryLanAfterGatewayAuthFailure()) return;
    if (!this.connected && this.reconnectTimer >= 0 && this.connectionPhase !== 'auth-failed' &&
      mask > 0 && mask !== previous) {
      this.traceConnection(ConnectionEvent.NetworkDecision, this.activeTransport, 1);
      this.clearReconnectTimer();
      this.scheduleReconnect(true);
    } else if (this.connected && this.activeTransport === 'gateway') {
      this.traceConnection(ConnectionEvent.NetworkDecision, 'gateway', this.isCellularOnly() ? 3 : 2);
      this.clearLanProbe();
      this.lanProbeDelayMs = 0;
      this.scheduleLanProbe();
    } else {
      this.traceConnection(ConnectionEvent.NetworkDecision, this.activeTransport, 3);
      if (reason === 2 && this.connected && socket !== null && this.activeTransport === 'lan' &&
        config.mode === 'auto' && config.hasGateway()) this.checkLanAfterNetworkLoss(socket);
    }
    if (this.connected && reason === 0 && this.activeTransport !== 'gateway') {
      this.requestCodexSnapshot().catch((): boolean => false);
    }
  }

  hasIncrementalSync(): boolean {
    return this.incrementalSync;
  }

  setDeepSeekSink(sink: DeepSeekSink | null): void { this.deepSeekSink = sink; }

  deepSeekComputer(): string {
    return this.bridgeComputerKey();
  }

  bridgeComputerKey(): string {
    const config = this.currentConfig;
    if (config === null) return '';
    if (this.activeTransport === 'gateway') return `dsh:${config.targetDeviceId}`;
    return this.deepSeekHost ? `dsh:${this.deepSeekHost}` : `lan:${config.host}:${config.port}`;
  }

  deepSeekRoute(): string {
    if (this.activeTransport === 'gateway' && !this.gatewayDevices.some((device: GatewayPeerDevice): boolean =>
      device.deviceId === this.currentConfig?.targetDeviceId && device.online)) return '';
    return this.connected && this.deepSeekProtocol === 1 ?
      `${this.deepSeekComputer()}:${this.routeGeneration}:${this.deepSeekEpoch}` : '';
  }

  async sendDeepSeek(request: DeepSeekRequest): Promise<boolean> {
    if (!this.deepSeekRoute()) return false;
    const deadline = request.type === 'dsh_send' ? request.expiresAt : Date.now() + 12000;
    return await this.sendObject(request, true, deadline);
  }

  recordCodexVisible(elapsed: number, preview: boolean): void {
    if (elapsed >= 0 && elapsed <= 30000) {
      this.traceConnection(ConnectionEvent.ContentVisible, this.activeTransport, elapsed, preview ? 1 : 2);
    }
  }

  private recordResponseTiming(requestId: string, operation: string, transport: string = this.activeTransport): void {
    const sentAt = this.requestSentAt.get(requestId);
    if (sentAt === undefined) return;
    this.requestSentAt.delete(requestId);
    const elapsed = Date.now() - sentAt;
    const operationCode = operation === 'snapshot' ? 1 : (operation === 'thread' ? 2 :
      (operation === 'resource' ? 3 : (operation === 'queue' ? 4 : (operation === 'goal' ? 5 : 0))));
    if (operationCode > 0) this.traceConnection?.(ConnectionEvent.ReadResponse, transport, elapsed, operationCode);
    console.info(`[StarlySync] ${operation}/${transport || 'unknown'} response ${elapsed} ms`);
  }

  private acceptWireRevision(source: Record<string, Object>, sessionOnly: boolean = false,
    inheritedSession: string = ''): boolean {
    const rawSession = source['syncSession'];
    const rawRevision = source['revision'];
    if (rawSession !== undefined && typeof rawSession !== 'string') return false;
    if ((source['activeTurnId'] !== undefined && typeof source['activeTurnId'] !== 'string') ||
      (source['completedTurnId'] !== undefined && typeof source['completedTurnId'] !== 'string')) return false;
    if (rawRevision !== undefined && (typeof rawRevision !== 'number' ||
      !Number.isSafeInteger(rawRevision) || rawRevision < 0)) return false;
    const session = String(rawSession ?? inheritedSession);
    if (session.length === 0) return true;
    if (session !== this.wireSession) {
      if (this.retiredWireSessions?.has(session)) return false;
      if (this.wireSession) {
        this.retiredWireSessions?.add(this.wireSession);
        // A relay connection can outlive the Bridge. A new instance may
        // speak the old protocol even if no offline presence was delivered.
        this.parallelReads = source['type'] === 'codex_snapshot' && source['readLanes'] === 1;
        // A restarted Bridge cannot resolve a previous instance's image IDs.
        this.clearImageReadyWaiters?.(false);
      }
      this.finishNativeSettings?.();
      this.wireSession = session;
      this.wireListSequence = 0;
      this.wireRevisions.clear();
      this.wireActiveTurns?.clear();
      this.wireClosedTurns?.clear();
      this.wireLatestTurns?.clear();
      this.liveTextReducer?.clear();
      this.contentCursors?.clear();
      this.contentNeeded?.clear();
      this.contentLegacyRevisions?.clear();
    }
    if (sessionOnly) return true;
    const id = String(source['threadId'] ?? source['id'] ?? '');
    const revision = Number(rawRevision ?? 0);
    if (revision < (this.wireRevisions.get(id) ?? -1)) return false;
    // Body cursors advance independently. A stale lifecycle hint must not
    // consume a newer status revision or clear a different running turn.
    const activeTurn = String(source['activeTurnId'] ?? '');
    const completedTurn = String(source['completedTurnId'] ?? '');
    const known = this.wireActiveTurns?.get(id);
    const last = this.wireLatestTurns?.get(id);
    if (activeTurn && (this.terminalEvents?.has(`turn:${id}:${activeTurn}`) ||
      this.wireClosedTurns?.has(`turn:${id}:${activeTurn}`))) return false;
    if (known && completedTurn && !activeTurn && completedTurn !== known) return false;
    if (!activeTurn && completedTurn && last && last !== completedTurn &&
      (this.wireClosedTurns?.has(`turn:${id}:${completedTurn}`) ||
        this.terminalEvents?.has(`turn:${id}:${completedTurn}`))) return false;
    this.wireRevisions.set(id, revision);
    if (id && source['updateMode'] !== 'older') {
      if (activeTurn || completedTurn) this.wireLatestTurns?.set(id, activeTurn || completedTurn);
      if (activeTurn) this.wireActiveTurns?.set(id, activeTurn);
      else if (completedTurn && source['status'] !== 'active') {
        this.wireActiveTurns?.delete(id);
        this.wireClosedTurns.add(`turn:${id}:${completedTurn}`);
        if (this.wireClosedTurns.size > 512) this.wireClosedTurns.delete(Array.from(this.wireClosedTurns)[0]);
      } else if (source['activeTurnId'] === '' && source['status'] && source['status'] !== 'active') {
        this.wireActiveTurns?.delete(id);
      }
    }
    return true;
  }

  private applyCatalogOrder(snapshot: CodexSnapshot, message: Record<string, Object>): void {
    const sequence = message['catalogSequence'];
    const session = message['syncSession'];
    // Never reject otherwise valid task rows for optional metadata. Catalog
    // pushes can arrive independently and even precede a first full snapshot.
    if (typeof sequence !== 'number' || !Number.isSafeInteger(sequence) || sequence < 1 ||
      typeof session !== 'string' || !session || (this.wireSession && session !== this.wireSession)) {
      snapshot.modelsUpdated = false;
      snapshot.quotaUpdated = false;
      return;
    }
    if (session !== this.wireCatalogSession) {
      this.wireCatalogSession = session;
      this.wireQuotaSequence = 0;
      this.wireModelSequence = 0;
    }
    if (snapshot.quotaUpdated) {
      if (sequence < this.wireQuotaSequence) snapshot.quotaUpdated = false;
      else this.wireQuotaSequence = sequence;
    }
    if (snapshot.modelsUpdated && snapshot.models.length > 0) {
      if (sequence < this.wireModelSequence) snapshot.modelsUpdated = false;
      else this.wireModelSequence = sequence;
    }
  }

  private acceptSyncStream(message: Record<string, Object>): boolean {
    const stream = String(message['syncStreamId'] ?? '');
    const sequence = Number(message['syncStreamSeq'] ?? 0);
    if (stream.length === 0 || !Number.isSafeInteger(sequence) || sequence <= 0) return true;
    const decision = this.liveTextReducer?.sequence?.(this.syncStreamId, this.syncStreamSequence,
      this.retiredSyncStreams, stream, sequence);
    if (decision) {
      if (!decision.accepted) return false;
      if (decision.retry) this.watchNeedsRetry = true;
      if (decision.recover) this.scheduleSyncRecovery();
      this.syncStreamId = decision.id;
      this.syncStreamSequence = decision.seq;
      this.retiredSyncStreams = decision.retired;
      return true;
    }
    if (stream !== this.syncStreamId) {
      // A delayed push from a replaced stream must not make both streams
      // look brand new or replay a turn notification on every packet.
      if (this.retiredSyncStreams.includes(stream)) return false;
      if (this.syncStreamId) {
        this.watchNeedsRetry = true;
        this.retiredSyncStreams.push(this.syncStreamId);
        if (this.retiredSyncStreams.length > 16) this.retiredSyncStreams.shift();
      }
      if (this.syncStreamId.length > 0 || sequence > 1) this.scheduleSyncRecovery();
      this.syncStreamId = stream;
      this.syncStreamSequence = 0;
    }
    if (sequence <= this.syncStreamSequence) return false;
    if (this.syncStreamSequence > 0 && sequence > this.syncStreamSequence + 1) {
      this.scheduleSyncRecovery();
    }
    this.syncStreamSequence = sequence;
    return true;
  }

  private scheduleSyncRecovery(includeList: boolean = true): void {
    // A missing text base is local to one conversation. Only a gap in the
    // connection-wide event stream can also mean missing task list changes.
    this.syncRecoveryThread = this.watchedThreadId;
    this.syncRecoveryNeedsList = includeList || (this.syncRecoveryTimer >= 0 && this.syncRecoveryNeedsList);
    if (this.syncRecoveryTimer >= 0) return;
    const timer = setTimeout((): void => {
      if (timer !== this.syncRecoveryTimer) return;
      this.syncRecoveryTimer = -1;
      const thread = this.syncRecoveryThread;
      const needsList = this.syncRecoveryNeedsList;
      this.syncRecoveryThread = '';
      this.syncRecoveryNeedsList = false;
      if (!this.connected || (!needsList && !thread)) return;
      console.info('[StarlySync] event gap detected; reconciling');
      if (needsList) {
        if (this.codexSnapshotInFlight) {
          this.syncRecoveryAfterSnapshot = true;
        } else {
          this.requestCodexSnapshot().catch((): boolean => false);
        }
      }
      if (thread && thread === this.watchedThreadId) {
        this.recoverWatchedContent();
      }
    }, 200);
    this.syncRecoveryTimer = timer;
  }

  setListener(listener: RemoteClientListener | null): void {
    this.gatewayResumeRefresh = undefined;
    this.listener = listener;
  }

  private recoverWatchedContent(attempt: number = 0): void {
    const thread = this.watchedThreadId;
    if (!this.connected || !thread || this.contentRecoveryId ||
      (this.activeTransport === 'gateway' && this.gatewayReadsPaused)) return;
    // The foreground read already has a watchdog. A parallel read of the
    // same window cannot provide a better starting cursor for a new watch.
    if (this.foregroundWindowReadId && this.threadReadTargets.get(this.foregroundWindowReadId) === thread) return;
    const id = 'recover-' + this.createRequestId();
    this.contentRecoveryId = id;
    this.contentRecoveryAttempt = attempt;
    this.contentRecoveryTimer = setTimeout((): void => this.retryContentRecovery(id), 12000);
    // Only retry this idempotent read. If replay itself was lost twice,
    // ask for the latest text window once, never resubmit a user command.
    this.requestCodexThread(thread, '', 15, id, !this.contentForceSnapshot && attempt < 2)
      .then((sent: boolean): void => {
        if (!sent) this.retryContentRecovery(id);
      }).catch((): void => this.retryContentRecovery(id));
  }

  private retryContentRecovery(id: string): void {
    if (!id || id !== this.contentRecoveryId || this.contentRecoveryWaiting) return;
    const thread = this.watchedThreadId;
    const attempt = this.contentRecoveryAttempt + 1;
    if (!this.connected || !thread || attempt > 2) {
      this.cancelCodexThreadRead(id);
      this.finishContentRecovery(id);
      return;
    }
    clearTimeout(this.contentRecoveryTimer);
    this.contentRecoveryWaiting = true;
    this.contentRecoveryTimer = setTimeout((): void => {
      if (this.contentRecoveryId !== id) return;
      this.cancelCodexThreadRead(id);
      this.finishContentRecovery(id);
      if (thread === this.watchedThreadId) this.recoverWatchedContent(attempt);
    }, attempt === 1 ? 600 : 1800);
  }

  private finishContentRecovery(id: string): void {
    if (!id || id !== this.contentRecoveryId) return;
    if (this.contentRecoveryTimer >= 0) clearTimeout(this.contentRecoveryTimer);
    this.contentRecoveryTimer = -1;
    this.contentRecoveryWaiting = false;
    this.contentRecoveryId = '';
    this.threadReadTargets?.delete(id);
    this.stopPendingGatewayRetry?.(id);
    this.pendingRequestOperations.delete(id);
    this.requestSentAt?.delete(id);
    this.finishWebRtcRead?.(id);
  }

  private resetCodexContentIdentity(): void {
    this.resumeArchivedSnapshot = false;
    this.syncStreamId = '';
    this.syncStreamSequence = 0;
    this.retiredSyncStreams = [];
    if (this.syncRecoveryTimer >= 0) clearTimeout(this.syncRecoveryTimer);
    this.syncRecoveryTimer = -1;
    this.syncRecoveryAfterSnapshot = false;
    // Also invalidate reads queued behind rate limiting, including implicit
    // changes made by a ready/devices packet rather than a manual selection.
    this.codexRequestGeneration += 1;
    this.clearPendingGatewayMessages?.();
    this.resetRequestDispatch?.();
    this.threadReadControl = false;
    this.resourceReadControl = false;
    this.cancelInactiveThreadReads();
    this.pendingRequestOperations?.clear();
    this.requestSentAt?.clear();
    this.incrementalSync = false;
    this.watchNeedsRetry = false;
    this.resetCodexMetrics?.();
    this.resetCodexSnapshotRequest?.();
    this.clearImageReadyWaiters?.();
    this.closeAttachmentReads?.();
    this.resourceChunks?.clear();
    this.resourceRequestIds?.clear();
    this.watchedThreadId = '';
    this.desktopStreaming = false;
    this.liveTextReducer?.clear();
    this.closeCodexActivityDetails?.('');
    this.queueEpoch = '';
    this.queueRevision = 0;
    this.receiptFloors?.clear();
    this.priorQueueEpochs?.clear();
    this.wireSession = '';
    this.wireListSequence = 0;
    this.wireCatalogSession = '';
    this.wireQuotaSequence = 0;
    this.wireModelSequence = 0;
    this.wireRevisions.clear();
    this.wireActiveTurns?.clear();
    this.wireClosedTurns?.clear();
    this.wireLatestTurns?.clear();
    this.retiredWireSessions.clear();
    this.contentCursors.clear();
    this.contentNeeded.clear();
    this.contentLegacyRevisions.clear();
    this.contentForceSnapshot = false;
    this.finishContentRecovery(this.contentRecoveryId);
  }

  private deliverCodexThread(source: Record<string, Object>, requestId: string, replay: boolean = false,
    nextReplay?: Record<string, Object>): boolean {
    const mode = String(source['updateMode'] ?? 'latest');
    const threadId = String(source['id'] ?? '');
    const session = String(source['syncSession'] ?? '');
    if (session && this.retiredWireSessions.has(session)) {
      // Reject old pushes silently, but release the matching page/history
      // spinner now. Its request has already been retired in handlePayload.
      if (requestId) this.listener?.onError('电脑同步会话已更新，请重新读取', requestId, 'codex_thread_request');
      return false;
    }
    const sequence = Number(source['contentSequence'] ?? 0);
    const base = Number(source['contentBase'] ?? 0);
    // Keep stale notifications separate: never mutate a page already delivered
    // to the reader. Decode the body only after verifying and joining patches.
    const stale = (): void => {
      const notice = new CodexThreadDetail();
      notice.id = threadId;
      notice.updateMode = 'stale';
      this.listener?.onCodexThread(notice, requestId);
    };
    // Replay batches were checked as a whole. A bad standalone frame must
    // not advance either watermark, or later valid updates could be ignored.
    const sequenced = session === this.wireSession && (this.contentCursors.get(threadId) ?? 0) > 0;
    if (!replay && !canDecodeCodexThread(source, sequenced)) {
      if (mode === 'older' || mode === 'summary' || threadId !== this.watchedThreadId) {
        if (requestId) this.listener?.onError('任务记录格式异常，请重新读取', requestId, 'codex_thread_request');
      } else {
        this.contentForceSnapshot = true;
        if (requestId) stale();
        else this.scheduleSyncRecovery(false);
      }
      return false;
    }
    if (mode === 'older') {
      this.listener?.onCodexThread(parseCodexThread(source), requestId);
      return true;
    }
    // A new Bridge changes the meaning of every cursor. Reset the old bases
    // before decoding, but commit a revision only when its status is delivered.
    if (session && session !== this.wireSession) this.acceptWireRevision(source, true);
    const cursor = this.contentCursors.get(threadId) ?? 0;
    if (mode === 'summary' || threadId !== this.watchedThreadId) {
      if (this.acceptWireRevision(source)) {
        this.listener?.onCodexThread(parseCodexThread(source, true), '');
      }
      return true;
    }

    const messages = source['messages'];
    const activities = source['activities'];
    const body = mode === 'latest' || (Array.isArray(messages) && messages.length > 0) ||
      (Array.isArray(activities) && activities.length > 0);
    // Concurrent reads may share a cursor. Compare only accepted body
    // revisions at that cursor, never a newer status-only notification.
    if (session && body && (sequence === 0 || (mode === 'latest' && sequence === cursor)) &&
      Number(source['revision'] ?? 0) < (this.contentLegacyRevisions.get(threadId) ?? -1)) {
      if (requestId) stale();
      return false;
    }
    if (sequence > 0) {
      if (mode === 'delta' && sequence <= cursor) return true;
      if (sequence < cursor || (mode === 'delta' && (cursor === 0 || base !== cursor))) {
        this.contentNeeded.set(threadId, Math.max(sequence, this.contentNeeded.get(threadId) ?? 0));
        if (this.acceptWireRevision(source)) {
          this.listener?.onCodexThread(parseCodexThread(source, true), '');
        }
        if (requestId) stale();
        else if (!replay) this.scheduleSyncRecovery(false);
        return false;
      }
    }
    if (!(this.liveTextReducer?.apply(source) ?? true)) {
      // The cursor is valid but the text it points to is missing. Asking
      // for the same append again would exhaust another round trip.
      this.contentForceSnapshot = true;
      if (sequence > 0) this.contentNeeded.set(threadId, Math.max(sequence, this.contentNeeded.get(threadId) ?? 0));
      if (requestId) stale();
      else if (!replay) this.scheduleSyncRecovery(false);
      return false;
    }
    const freshStatus = this.acceptWireRevision(source);
    if (sequence > 0) this.contentCursors.set(threadId, sequence);
    if (mode === 'latest') this.contentForceSnapshot = false;
    // Compatibility with old Bridge: never learn a body revision from status.
    if (session && body) this.contentLegacyRevisions.set(threadId, Number(source['revision'] ?? 0));
    // Preserve every link and text base but avoid rebuilding the task list
    // and transcript for prefixes already superseded in this same packet.
    if (replay && nextReplay && this.liveTextReducer?.canDeferReplayText(source, nextReplay)) return true;
    const display = parseCodexThread(source);
    if (!freshStatus) display.revision = -1;
    const needed = this.contentNeeded.get(threadId) ?? 0;
    if (sequence > 0 && sequence < needed) {
      if (mode === 'latest' && requestId) {
        // Confirm the opening read and let its bounded retry resume at this
        // cursor. Dropping the ID here keeps the UI asking for full windows.
        this.syncRecoveryThread = '';
        display.contentCatchUp = 'pending';
        this.listener?.onCodexThread(display, requestId);
      } else {
        this.listener?.onCodexThread(display, '');
        if (requestId) stale();
        else if (!replay) this.scheduleSyncRecovery(false);
      }
    } else {
      if (sequence > 0) this.contentNeeded.delete(threadId);
      // A live update can fill the gap before the scheduled read returns.
      // A partial replay, or a status-only event, is not such a confirmation.
      if (!replay && (mode === 'latest' ||
        (mode === 'delta' && needed > 0 && sequence >= needed && !this.contentForceSnapshot))) {
        if (mode === 'delta') display.contentCatchUp = 'complete';
        if (mode === 'latest' || !this.syncRecoveryNeedsList) this.syncRecoveryThread = '';
        if (this.contentRecoveryId) this.finishContentRecovery(this.contentRecoveryId);
      }
      this.listener?.onCodexThread(display, requestId);
    }
    return true;
  }

  private deliverCodexReplay(header: Record<string, Object>, values: Object, requestId: string): void {
    const id = String(header['id'] ?? '');
    const session = String(header['syncSession'] ?? '');
    if (!id || id !== this.watchedThreadId) return;
    // Validate the entire chain before changing the reader's cursor. Sequence
    // numbers span all tasks, so links (not consecutive numbers) define order.
    const updates = values as Record<string, Object>[];
    const head = Number(header['contentSequence'] ?? 0);
    const current = this.contentCursors.get(id) ?? 0;
    let valid = session === this.wireSession && !this.contentForceSnapshot &&
      Array.isArray(updates) && updates.length <= 64 && typeof header['contentSequence'] === 'number' &&
      (header['contentBase'] === undefined || typeof header['contentBase'] === 'number') &&
      Number.isSafeInteger(head) && head > 0;
    if (valid) {
      let link = Number(header['contentBase'] ?? updates[0]?.['contentBase'] ?? head);
      valid = Number.isSafeInteger(link) && link > 0 && link <= current;
      for (const item of updates) {
        const next = Number(item?.['contentSequence'] ?? 0);
        if (!item || item['id'] !== id || item['syncSession'] !== session || item['updateMode'] !== 'delta' ||
          item['contentBase'] !== link || typeof item['contentSequence'] !== 'number' || !Number.isSafeInteger(next) || next <= link ||
          (link < current && current < next) || (next > current && !canDecodeCodexThread(item))) {
          valid = false;
          break;
        }
        link = next;
      }
      valid = valid && link === head && (this.liveTextReducer?.validateReplay(updates, current) ?? true);
    }
    if (valid) {
      for (let i = 0; i < updates.length; i++) {
        if (!this.deliverCodexThread(updates[i], '', true, updates[i + 1])) { valid = false; break; }
      }
    }
    const cursor = this.contentCursors.get(id) ?? 0;
    const ready = valid && cursor >= Math.max(head, this.contentNeeded.get(id) ?? 0);
    if (ready) {
      this.syncRecoveryThread = '';
      this.finishContentRecovery(this.contentRecoveryId);
    } else {
      // A valid replay may have been overtaken while in transit. If it
      // advanced the cursor, keep using it. Never retry a broken/empty chain.
      this.contentForceSnapshot = !valid || cursor <= current;
      if (requestId) this.syncRecoveryThread = '';
      else this.scheduleSyncRecovery(false);
    }
    const detail = new CodexThreadDetail();
    detail.id = id;
    detail.updateMode = ready ? 'caught_up' : 'stale';
    this.listener?.onCodexThread(detail, requestId);
  }

  getActiveTransport(): string {
    return this.activeTransport;
  }

  getConnectionPhase(): string {
    return this.connectionPhase;
  }

  recoverGatewayConnection(message: string = '公网连接无响应，正在重新连接…'): boolean {
    if (!this.shouldReconnect || this.currentConfig === null ||
      this.activeTransport !== 'gateway' || !this.currentConfig.hasGateway()) {
      return false;
    }
    this.forceGatewayReconnect(message);
    return true;
  }

  createRequestId(): string {
    this.messageSequence = (this.messageSequence + 1) % 1000000;
    const deviceId = this.currentConfig?.deviceId.trim() ?? '';
    const source = deviceId.length > 0 ? deviceId : 'phone';
    return `${source}-${Date.now()}-${this.messageSequence}`;
  }

  changesLanPairing(config: PairingConfig): boolean {
    const previous = this.currentConfig;
    return previous !== null && previous.hasLan() && config.hasLan() && previous.token !== config.token;
  }

  async connect(config: PairingConfig): Promise<boolean> {
    const generation = ++this.routeGeneration;
    this.preparingConnection = generation;
    try {
      return await this.prepareConnection(config, generation);
    } finally {
      if (this.preparingConnection === generation) this.preparingConnection = 0;
    }
  }

  private async prepareConnection(config: PairingConfig, generation: number): Promise<boolean> {
    this.networkChangeGeneration += 1;
    this.networkMask = -1;
    this.lanRetryAfter = 0;
    this.lanAuthRecoveryTried = false;
    this.reconnectAttempt = 0;
    this.traceConnection?.(ConnectionEvent.Config, '', config.mode === 'auto' ? 1 : (config.mode === 'lan' ? 2 : 3),
      (config.hasLan() ? 1 : 0) + (config.hasGateway() ? 2 : 0));
    gatewayCryptoService.clearKeyCache();
    this.closeAttachmentReads?.();
    this.resourceChunks.clear();
    this.resourceRequestIds.clear();
    this.liveTextReducer.clear();
    this.imageChunkUpload = false;
    this.imageBatchLimit = 1;
    this.clearImageReadyWaiters();
    const previousConfig = this.currentConfig;
    if (previousConfig !== null && (previousConfig.pairingId !== config.pairingId ||
      previousConfig.deviceId !== config.deviceId)) {
      this.clearPendingGatewayMessages();
    }
    if (previousConfig === null || this.changesLanPairing(config) || previousConfig.targetDeviceId !== config.targetDeviceId ||
      previousConfig.pairingId !== config.pairingId) {
      this.resetCodexContentIdentity?.();
      this.approvalEpoch = '';
      this.approvalRevision = 0;
      this.priorApprovalEpochs.clear();
      this.resetNativeQuestionVersion();
      this.queueEpoch = '';
      this.queueRevision = 0;
      this.receiptFloors?.clear();
      this.priorQueueEpochs.clear();
    }
    this.shouldReconnect = false;
    this.clearReconnectTimer();
    this.clearTransportReadyTimer();
    this.clearLanProbe();
    await this.closeSocket();
    if (generation !== this.routeGeneration) return false;
    if (config.hasGateway()) {
      await gatewayCryptoService.ensureIdentity(config);
      if (generation !== this.routeGeneration) return false;
      this.listener?.onGatewayIdentity(config.gatewayPrivateKey, config.gatewayPublicKey,
        JSON.stringify(config.gatewayPeerPublicKeys), config.gatewaySessionToken,
        config.gatewayDeviceCredential);
    }
    if (!config.isComplete()) {
      this.traceConnection?.(ConnectionEvent.InvalidConfig);
      this.listener?.onError('配对信息不完整');
      return false;
    }
    if (config.mode === 'auto' && config.hasGateway() && config.hasLan()) {
      const mask = await this.initialNetwork();
      if (generation !== this.routeGeneration) return false;
      this.networkMask = mask;
    }
    this.currentConfig = config;
    this.shouldReconnect = true;
    this.preparingConnection = 0;
    this.ensureNetworkWatcher();
    this.lanProbeDelayMs = 1200;
    const mobileRelay = config.mode === 'auto' && config.hasGateway() && this.isCellularOnly();
    if (mobileRelay) this.traceConnection(ConnectionEvent.NetworkDecision, 'gateway', 7);
    const preferredTransport = config.mode === 'gateway' || mobileRelay || !config.hasLan() ? 'gateway' : 'lan';
    const result = this.switchTransport(preferredTransport, false);
    this.notifyNetworkChanged();
    return await result;
  }

  private async openSocket(config: PairingConfig, transport: string): Promise<boolean> {
    const started = Date.now();
    this.traceConnection?.(ConnectionEvent.Dial, transport);
    const socket = webSocket.createWebSocket();
    this.socket = socket;
    this.activeTransport = transport;
    let authKind = 0;
    socket.on('open', (error, _value) => {
      if (this.socket !== socket || this.failedSocket === socket) {
        return;
      }
      if (error) {
        this.traceConnection?.(ConnectionEvent.OpenError, transport, error.code, Date.now() - started);
        this.handleTransportFailure(socket, transport, 'socket');
        return;
      }
      this.traceConnection?.(ConnectionEvent.Open, transport, Date.now() - started);
      if (transport === 'gateway') {
        // Establishing WSS can consume most of a slow mobile network's budget.
        // Start a separate deadline for auth + gateway_ready, once per socket.
        if (authKind !== 0 || this.connected) return;
        this.scheduleTransportReadyTimeout(transport, true);
        const authMessage = new GatewayAuthMessage();
        authMessage.pairingId = config.pairingId;
        authMessage.deviceId = config.deviceId;
        authMessage.devicePublicKey = config.gatewayPublicKey;
        authMessage.lastReceivedSeq = config.lastReceivedSeq;
        const hasSession = config.gatewaySessionToken.length > 0;
        const hasDeviceCredential = config.gatewayDeviceCredential.length > 0;
        if (hasSession) {
          authMessage.sessionToken = config.gatewaySessionToken;
        }
        if (hasDeviceCredential) {
          // Also send the known credential with a session to remain
          // compatible with old Gateways that rotate on session-only login.
          authMessage.deviceCredential = config.gatewayDeviceCredential;
        } else if (!hasSession) {
          authMessage.token = config.gatewayToken;
        }
        authKind = hasSession ? (hasDeviceCredential ? 4 : 1) : (hasDeviceCredential ? 2 : 3);
        socket.send(JSON.stringify(authMessage)).then((sent: boolean): void => {
          this.traceConnection?.(sent ? ConnectionEvent.AuthSent : ConnectionEvent.AuthSendFailed,
            transport, authKind);
          if (!sent) this.handleTransportFailure(socket, transport, 'socket');
        }).catch((): void => {
          this.traceConnection?.(ConnectionEvent.AuthSendFailed, transport, authKind);
          this.handleTransportFailure(socket, transport, 'socket');
        });
      }
    });
    socket.on('message', (error, value) => {
      if (this.socket !== socket || this.failedSocket === socket || error || typeof value !== 'string') {
        return;
      }
      if (transport === 'gateway') {
        this.gatewayLastActivityAt = Date.now();
        // Only a small, top-level pong may bypass the ordered payload lane.
        // In particular a pong queued *before* resume must not satisfy a new
        // probe when a slow attachment finally finishes decrypting.
        if (this.gatewayCheckTimer >= 0 && this.connected && value.length <= 256 &&
          value.includes('"gateway_pong"')) {
          try {
            const control = JSON.parse(value) as Record<string, Object>;
            if (control['type'] === 'gateway_pong') {
              this.finishForegroundGatewayCheck();
              return;
            }
          } catch (_error) {
            // Leave malformed frames to the normal protocol error handler.
          }
        }
      } else {
        this.lanLastActivityAt = Date.now();
      }
      this.enqueueIncoming(socket, value, transport);
    });
    socket.on('close', (error, value) => {
      if (this.socket !== socket) {
        return;
      }
      this.traceConnection?.(ConnectionEvent.Close, transport, value?.code ?? 0, error?.code ?? 0);
      const code = value?.code ?? 0;
      if (transport === 'gateway' && code === 4001 && (authKind === 1 || authKind === 4) &&
        config.gatewaySessionToken.length > 0) {
        config.gatewaySessionToken = '';
        this.listener?.onGatewayIdentity(config.gatewayPrivateKey, config.gatewayPublicKey,
          JSON.stringify(config.gatewayPeerPublicKeys), '', config.gatewayDeviceCredential);
        if (authKind === 1 && config.gatewayToken.length > 0) {
          this.handleTransportFailure(socket, transport, 'session-expired');
          return;
        }
      }
      this.handleTransportFailure(socket, transport, code === 4001 || code === 4003 ? 'auth' : 'closed');
    });
    socket.on('error', (error) => {
      if (this.socket !== socket) {
        return;
      }
      this.traceConnection?.(ConnectionEvent.SocketError, transport, error?.code ?? 0, this.connected ? 1 : 0);
      this.handleTransportFailure(socket, transport, 'socket');
    });
    this.scheduleTransportReadyTimeout(transport);
    try {
      const url = config.getWebSocketUrl(transport);
      const opened = await (transport === 'lan' ?
        socket.connect(url, { pingInterval: 8, pongTimeout: 4 }) : socket.connect(url));
      if (this.socket !== socket || this.failedSocket === socket) return false;
      if (!opened) {
        this.traceConnection?.(ConnectionEvent.DialError, transport, 0, Date.now() - started);
        this.handleTransportFailure(socket, transport, 'socket');
      }
      return opened;
    } catch (error) {
      this.traceConnection?.(ConnectionEvent.DialError, transport, (error as BusinessError)?.code ?? 0,
        Date.now() - started);
      this.handleTransportFailure(socket, transport, 'socket');
      return false;
    }
  }

  private async switchTransport(transport: string, announce: boolean): Promise<boolean> {
    const config = this.currentConfig;
    if (config === null || !this.shouldReconnect) {
      return false;
    }
    const resolved = transport === 'gateway' ? 'gateway' : 'lan';
    if ((resolved === 'lan' && !config.hasLan()) ||
      (resolved === 'gateway' && !config.hasGateway())) {
      return false;
    }
    const generation = ++this.routeGeneration;
    const routeChanged = this.activeTransport !== resolved;
    this.traceConnection?.(ConnectionEvent.Switch, resolved, this.activeTransport === 'lan' ? 1 :
      (this.activeTransport === 'gateway' ? 2 : 0), announce ? 1 : 0);
    this.clearReconnectTimer();
    this.clearTransportReadyTimer();
    this.clearLanProbe();
    this.connected = false;
    this.resetRouteSnapshotRequest();
    const closing = this.closeSocket();
    this.activeTransport = resolved;
    // Don't leave a stale timeout label up during a fresh dial. Keep explicit
    // authentication errors visible until the peer really accepts the device.
    if (!announce || routeChanged || this.connectionPhase !== 'auth-failed') {
      this.connectionPhase = 'switching';
      this.listener?.onConnectionChanged(false,
        resolved === 'lan' ? '正在切换到局域网直连…' : '正在切换到公网中继…');
    }
    await closing;
    if (generation !== this.routeGeneration || !this.shouldReconnect || this.currentConfig !== config) return false;
    return await this.openSocket(config, resolved);
  }

  private scheduleTransportReadyTimeout(transport: string, authenticating: boolean = false): void {
    this.clearTransportReadyTimer();
    const socket = this.socket;
    const waitMs = transport === 'lan' ? (this.lanAuthRecoveryTried ? 4500 : 2800) :
      (authenticating ? 6000 : 8000);
    const timer = setTimeout((): void => {
      if (this.transportReadyTimer !== timer || this.socket !== socket) return;
      this.transportReadyTimer = -1;
      if (!this.connected && socket !== null) {
        this.traceConnection?.(ConnectionEvent.ReadyTimeout, transport, waitMs,
          transport === 'lan' ? 0 : (authenticating ? 2 : 1));
        this.handleTransportFailure(socket, transport, 'timeout');
      }
    }, waitMs);
    this.transportReadyTimer = timer;
  }

  private handleTransportFailure(socket: webSocket.WebSocket, transport: string, reason: string): void {
    if (this.socket !== socket || !this.shouldReconnect) return;
    const alreadyFailed = this.failedSocket === socket;
    if (alreadyFailed && reason === 'auth' && this.connectionPhase === 'auth-failed') return;
    if (alreadyFailed && reason !== 'auth' && reason !== 'session-expired') return;
    this.failedSocket = socket;
    this.connected = false;
    this.clearTransportReadyTimer();
    this.clearGatewayHeartbeat();
    this.clearLanHealthCheck();
    this.clearLanProbe();
    const config = this.currentConfig;
    const fallback = transport === 'lan' && config?.mode === 'auto' && config.hasGateway();
    // Don't bounce straight back to the same unreachable LAN on hotel Wi-Fi.
    // Reconsider it later even if changing Wi-Fi didn't change the bearer mask.
    if (fallback && !this.isCellularOnly()) this.lanRetryAfter = Date.now() + 15000;
    const auth = reason === 'auth';
    if (!auth && transport === 'lan' && this.waitForLanIfUnpaired()) return;
    const phase = fallback || reason === 'session-expired' ? 'switching' :
      (auth ? 'auth-failed' : (reason === 'timeout' ? 'timeout' : 'failed'));
    this.connectionPhase = phase;
    const reasonCode = reason === 'network-change' ? 1 : (reason === 'timeout' ? 2 :
      (auth ? 3 : (reason === 'session-expired' ? 4 : (reason === 'socket' ? 5 : 6))));
    this.traceConnection(ConnectionEvent.TransportFailure, transport, reasonCode, fallback ? 1 : 0);
    const message = fallback ? '局域网不可用，正在切换到公网中继…' :
      (reason === 'session-expired' ? '正在更新公网会话并重连…' :
        (auth ? '认证失败，请检查电脑端设备授权' :
          (reason === 'timeout' ? '连接超时，正在自动重试…' : '连接已断开，正在自动重连…')));
    this.listener?.onConnectionChanged(false, message);
    if (auth && this.tryLanAfterGatewayAuthFailure()) return;
    if (alreadyFailed) this.clearReconnectTimer();
    this.scheduleReconnect(fallback || reason === 'session-expired', reason === 'session-expired' ? 'gateway' : '');
  }

  private clearTransportReadyTimer(): void {
    if (this.transportReadyTimer >= 0) {
      clearTimeout(this.transportReadyTimer);
      this.transportReadyTimer = -1;
    }
  }

  private checkLanAfterNetworkLoss(socket: webSocket.WebSocket): void {
    this.clearLanHealthCheck();
    const started = Date.now();
    this.lanHealthGeneration += 1;
    const id = `starly-lan-health:${this.lanHealthGeneration}`;
    this.lanHealthId = id;
    this.lanHealthTimer = setTimeout((): void => {
      if (this.lanHealthId !== id) return;
      this.clearLanHealthCheck();
      if (this.socket !== socket || this.failedSocket === socket || this.lanLastActivityAt > started) return;
      this.traceConnection(ConnectionEvent.LanCheck, 'lan', 2, Date.now() - started);
      this.handleTransportFailure(socket, 'lan', 'timeout');
    }, 2500);
    this.traceConnection(ConnectionEvent.LanCheck, 'lan', 1);
    socket.send(JSON.stringify({ type: 'ping', id: id })).then((sent: boolean): void => {
      if (!sent && this.lanHealthId === id) this.handleTransportFailure(socket, 'lan', 'socket');
    }).catch((): void => {
      if (this.lanHealthId === id) this.handleTransportFailure(socket, 'lan', 'socket');
    });
  }

  private clearLanHealthCheck(): void {
    if (this.lanHealthTimer >= 0) clearTimeout(this.lanHealthTimer);
    this.lanHealthTimer = -1;
    this.lanHealthId = '';
  }

  async sendText(text: string, submitMode: string, requestId: string = ''): Promise<boolean> {
    if (!this.connected || this.socket === null) {
      this.listener?.onError('电脑未连接');
      return false;
    }
    const trimmed = text.trim();
    if (trimmed.length === 0) {
      this.listener?.onError('没有可发送的文字');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'input';
    message.id = requestId || this.createRequestId();
    message.text = trimmed;
    message.submitMode = submitMode;
    return await this.sendObject(message, false, Date.now() + 15000);
  }

  async sendEnter(): Promise<boolean> {
    if (!this.connected || this.socket === null) {
      this.listener?.onError('电脑未连接');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'enter';
    message.id = this.createRequestId();
    return await this.sendObject(message, false, Date.now() + 15000);
  }

  cancelCodexPrediction(): void {
    this.finishPrediction?.();
  }

  // undefined = transient, '' = terminal without a suggestion. Neither enters the send queue.
  async requestCodexPrediction(threadId: string, turnId: string, retry: boolean = false): Promise<string | undefined> {
    if (!this.connected || !threadId || !turnId || this.watchedThreadId !== threadId || this.predictionId) return '';
    if (!this.predictionSupported) {
      this.traceConnection?.(ConnectionEvent.Prediction, this.activeTransport, 16);
      return this.predictionSupported === undefined ? undefined : '';
    }
    const started = Date.now();
    this.traceConnection?.(ConnectionEvent.Prediction, this.activeTransport, retry ? 15 : 0);
    const request = new CodexWireMessage();
    request.type = 'codex_prediction_request';
    request.id = this.createRequestId();
    request.threadId = threadId;
    request.turnId = turnId;
    request.expiresAt = Date.now() + 25000;
    const route = this.routeGeneration;
    const session = this.wireSession;
    this.predictionId = request.id;
    return new Promise<string | undefined>((resolve: (text?: string) => void): void => {
      const finish = (packet?: Record<string, Object>, failure: string = ''): void => {
        if (this.predictionId !== request.id) return;
        clearTimeout(timer);
        this.predictionId = '';
        this.finishPrediction = undefined;
        this.stopPendingGatewayRetry?.(request.id);
        const text = packet?.['text'];
        let status = failure || String(packet?.['status'] ?? (text ? 'ready' : 'empty'));
        if (!this.connected || route !== this.routeGeneration || session !== this.wireSession ||
          this.watchedThreadId !== threadId || (!packet && !failure)) {
          status = 'disconnected';
        } else if (packet && (packet['id'] !== request.id || packet['threadId'] !== threadId ||
          packet['turnId'] !== turnId || typeof text !== 'string' || text.length > 160 ||
          /[\x00-\x1f\x7f]/.test(text))) {
          status = 'invalid';
        } else if (Date.now() >= request.expiresAt) {
          status = 'timeout';
        }
        const code = ['request', 'ready', 'isolated', 'empty', 'busy', 'queued', 'failed', 'timeout',
          'stale', 'active', 'goal', 'duplicate', 'unsafe', 'no_context', 'disconnected'].indexOf(status);
        this.traceConnection?.(ConnectionEvent.Prediction, this.activeTransport,
          code < 0 ? 17 : (status === 'ready' && packet?.['mode'] === 'isolated' ? 2 : code), Date.now() - started);
        if (status === 'ready' && typeof text === 'string') resolve(text.trim());
        else resolve(['failed', 'busy', 'timeout', 'queued'].includes(status) ? undefined : '');
      };
      const timer = setTimeout((): void => finish(undefined, 'timeout'), 25000);
      this.finishPrediction = finish;
      this.sendObject(request, false, Date.now() + 3000).then((sent: boolean): void => {
        if (!sent) finish(undefined, 'failed');
      }).catch((): void => finish(undefined, 'failed'));
    });
  }

  async nativeSettings(threadId: string, view?: NativeSettingsView, draft?: NativeSelection,
    confirmQueued: boolean = false, confirmTemporary: boolean = false, queueId: string = ''): Promise<NativeSettingsView> {
    if (!this.connected || !threadId || this.watchedThreadId !== threadId ||
      (this.activeTransport === 'gateway' && this.gatewayReadsPaused)) {
      return nativeSettingsError('任务尚未连接，请等待同步后刷新');
    }
    if (!this.nativeSettingsEnabled) return nativeSettingsError('需要支持原生设置的新版 PC Bridge');
    if (!this.canSharePhoneDisplayName()) return nativeSettingsError('请先核对电脑配对身份');
    if (!this.wireSession || this.nativeSettingsId) return nativeSettingsError('正在同步，请稍后刷新');
    const message = new CodexWireMessage();
    const edit = view !== undefined || draft !== undefined;
    message.type = edit ? 'codex_native_settings_apply' : 'codex_native_settings_get';
    if (queueId) {
      message.type = edit ? 'codex_queued_settings_apply' : 'codex_queued_settings_get';
      message.queueId = queueId;
    }
    message.id = this.createRequestId();
    message.threadId = threadId;
    message.syncSession = this.wireSession;
    message.expiresAt = Date.now() + 15000;
    const scope = this.routeGeneration + ':' + this.gatewayReadEpoch + ':' + this.wireSession;
    if (edit) {
      if (view?.connectionScope !== scope) return nativeSettingsError('连接已变化，请刷新核对后再修改');
      if (!view || !draft || view.threadId !== threadId || (view.queueId || '') !== queueId ||
        !nativeChangeAllowed(view, draft) ||
        (view.queued && !confirmQueued) || view.temporary !== confirmTemporary) {
        return nativeSettingsError('请重新核对模型、临时连接及排队消息');
      }
      message.ticket = view.ticket;
      message.confirmQueued = view.queued && confirmQueued;
      message.confirmTemporary = confirmTemporary;
      message.model = draft.model;
      message.effort = draft.effort;
      message.serviceTier = draft.serviceTier;
    }
    const route = this.routeGeneration;
    this.nativeSettingsId = message.id;
    return new Promise<NativeSettingsView>((resolve: (result: NativeSettingsView) => void): void => {
      const finish = (packet?: Record<string, Object>): void => {
        if (this.nativeSettingsId !== message.id) return;
        clearTimeout(timer);
        this.nativeSettingsId = '';
        this.finishNativeSettings = undefined;
        this.stopPendingGatewayRetry(message.id);
        if (!packet || !this.connected || this.routeGeneration !== route || this.wireSession !== message.syncSession ||
          this.watchedThreadId !== threadId || packet['threadId'] !== threadId ||
          packet['syncSession'] !== this.wireSession || packet['id'] !== message.id ||
          packet['operation'] !== message.type || Date.now() >= message.expiresAt) {
          resolve(nativeSettingsError(edit ? '修改结果待同步，请刷新核对，不会重复修改' : '连接已变化或读取超时，请刷新'));
          return;
        }
        const result = parseNativeSettings(packet, edit);
        if (!result.error && (result.queueId !== queueId || (queueId && (result.temporary || result.queued)))) {
          resolve(nativeSettingsError('队列已变化，请刷新核对'));
          return;
        }
        if (!edit && result.ticket) result.connectionScope = scope;
        if (edit && result.applied && (result.temporary !== message.confirmTemporary ||
          result.model !== message.model || result.effort !== message.effort ||
          (message.serviceTier && result.serviceTier !== message.serviceTier))) {
          resolve(nativeSettingsError('电脑设置已变化，请刷新核对'));
          return;
        }
        resolve(result);
      };
      const timer = setTimeout((): void => finish(), 15000);
      this.finishNativeSettings = finish;
      this.sendObject(message, false, Date.now() + 5000).then((sent: boolean): void => {
        if (!sent) finish();
      }).catch((): void => finish());
    });
  }

  async requestCodexMetrics(threadId: string, queueSettings: boolean): Promise<CodexMetrics | undefined> {
    if (!this.codexMetricsEnabled || !this.connected || this.codexMetricsRequestId) return undefined;
    const message = new CodexWireMessage();
    message.type = 'codex_metrics_request';
    message.id = this.createRequestId();
    message.threadId = threadId;
    message.queueSettings = queueSettings;
    this.codexMetricsRequestId = message.id;
    return new Promise<CodexMetrics | undefined>((resolve: (value?: CodexMetrics) => void): void => {
      const timeout = setTimeout((): void => {
        if (this.codexMetricsRequestId === message.id) this.codexMetricsFinish?.();
      }, 3500);
      this.codexMetricsFinish = (value?: CodexMetrics): void => {
        clearTimeout(timeout);
        this.readDispatch?.get(message.id)?.(value !== undefined);
        this.codexMetricsRequestId = '';
        this.codexMetricsFinish = undefined;
        this.stopPendingGatewayRetry?.(message.id);
        resolve(value);
      };
      this.enqueueCodexRequest(message).then((sent: boolean): void => {
        if (!sent && this.codexMetricsRequestId === message.id) this.codexMetricsFinish?.();
      }).catch((): void => {
        if (this.codexMetricsRequestId === message.id) this.codexMetricsFinish?.();
      });
    });
  }

  private resetCodexMetrics(): void {
    this.parallelReads = false;
    this.threadReadControl = false;
    this.resourceReadControl = false;
    this.predictionSupported = undefined;
    this.finishPrediction?.();
    this.codexMetricsEnabled = false;
    this.nativeSettingsEnabled = false;
    this.finishNativeSettings?.();
    this.deepSeekProtocol = 0;
    this.deepSeekHost = '';
    this.deepSeekEpoch++;
    this.codexMetricsFinish?.();
  }

  private scheduleSnapshotFollowup(archived: boolean, staleRetry: boolean): void {
    const generation = this.codexRequestGeneration;
    const route = this.routeGeneration;
    const session = this.wireSession;
    setTimeout((): void => {
      if (!this.connected || generation !== this.codexRequestGeneration ||
        route !== this.routeGeneration || session !== this.wireSession) return;
      this.requestCodexSnapshot(archived, staleRetry).catch((): boolean => false);
    }, 80);
  }

  async requestCodexSnapshot(includeArchived: boolean = false, staleRetry: boolean = false): Promise<boolean> {
    if (this.activeTransport === 'gateway' && this.gatewayReadsPaused) {
      if (includeArchived) this.resumeArchivedSnapshot = true;
      return false;
    }
    if (this.codexSnapshotInFlight) {
      if (includeArchived && !this.codexSnapshotIncludesArchived) {
        this.codexSnapshotNeedsArchived = true;
      }
      return true;
    }
    this.codexSnapshotInFlight = true;
    this.codexSnapshotIncludesArchived = includeArchived;
    this.codexSnapshotStaleRetry = staleRetry;
    const message = new CodexWireMessage();
    message.type = 'codex_snapshot_request';
    message.id = this.createRequestId();
    this.codexSnapshotRequestId = message.id;
    message.includeArchived = includeArchived;
    const requestedTransport = this.activeTransport;
    this.traceConnection?.(ConnectionEvent.SnapshotRequest, requestedTransport, includeArchived ? 1 : 0);
    // Cover time spent waiting for the transport as well as the response.
    this.codexSnapshotTimeoutTimer = setTimeout((): void => {
      if (this.codexSnapshotRequestId !== message.id) return;
      this.traceConnection?.(ConnectionEvent.SnapshotTimeout);
      const checking = requestedTransport === 'gateway' && this.gatewayCheckTimer >= 0;
      if (checking && (this.codexSnapshotIncludesArchived || this.codexSnapshotNeedsArchived)) {
        this.resumeArchivedSnapshot = true;
      }
      this.resetCodexSnapshotRequest();
      // A background timer may fire as soon as the OS resumes us. Let the
      // outstanding liveness check decide the route and refresh the list once.
      if (checking) return;
      this.listener?.onError('任务列表读取超时，请重试', message.id, message.type);
      if (requestedTransport === 'gateway' && Date.now() - this.gatewayLastActivityAt < 15000) return;
      this.recoverGatewayConnection('任务列表同步超时，正在重新连接公网中继…');
    // A cold PC App Server can spend up to two 15-second attempts rebuilding
    // its catalog.  Do not release the in-flight guard early and start a
    // second snapshot behind the first one.
    }, 35000);
    const sent = await this.enqueueCodexRequest(message).catch((): boolean => false);
    if (!sent && this.codexSnapshotRequestId === message.id) {
      this.traceConnection?.(ConnectionEvent.SnapshotSendFailed, requestedTransport);
      this.resetCodexSnapshotRequest();
      this.listener?.onError('任务列表请求未发送，请检查连接后重试', message.id, message.type);
    }
    return sent;
  }

  async requestCodexQueueSnapshot(): Promise<boolean> {
    if (this.activeTransport === 'gateway' && this.gatewayReadsPaused) return false;
    const message = new QueueSnapshotRequest();
    message.type = 'codex_queue_snapshot_request';
    message.id = this.createRequestId();
    return await this.enqueueCodexRequest(message);
  }

  // The query has a fresh transport ID, never the original write ID. A
  // negative answer (including an expired ledger entry) is NOT permission
  // to replay a command. Old Bridges only understand the queue snapshot.
  async requestCodexQueueReceipt(thread: string, key: string): Promise<boolean> {
    if (!this.connected || !key || !thread || (this.activeTransport === 'gateway' && this.gatewayReadsPaused)) return false;
    if (!this.receiptLookup || !this.queueEpoch) {
      const now = Date.now();
      if (this.receiptFallbackAt > 0 && now - this.receiptFallbackAt < 1000 && now >= this.receiptFallbackAt) return false;
      this.receiptFallbackAt = now;
      return await this.requestCodexQueueSnapshot();
    }
    if (this.receiptReads.size >= 32) return false;
    const message = new CodexWireMessage();
    message.type = 'codex_queue_receipt_request';
    message.threadId = thread;
    message.queueId = key;
    message.id = this.createRequestId();
    const id = message.id;
    const epoch = this.queueEpoch;
    const route = this.routeGeneration;
    return await new Promise<boolean>((resolve: (value: boolean) => void): void => {
      const finish = (reply?: Record<string, Object>): void => {
        if (this.receiptReads.get(id) !== finish) return;
        this.receiptReads.delete(id);
        clearTimeout(timer);
        this.readDispatch.get(id)?.(reply !== undefined);
        this.stopPendingGatewayRetry(id);
        if (!reply || epoch !== this.queueEpoch || route !== this.routeGeneration ||
          reply['id'] !== id || reply['queueEpoch'] !== epoch || reply['threadId'] !== thread ||
          reply['queueId'] !== key || reply['status'] !== 'found') {
          resolve(false);
          return;
        }
        const item = parseCodexQueueItem(reply['item']);
        const revision = Number(reply['queueRevision']);
        if (!item || item.threadId !== thread || item.queueId !== key ||
          typeof reply['queueRevision'] !== 'number' || !Number.isSafeInteger(revision) ||
          revision < Math.max(this.queueRevision, this.receiptFloors.get(key) ?? 0)) {
          resolve(false);
          return;
        }
        // A single row must not advance the global event cursor. Fence this
        // row until the stream catches up, including late full snapshots.
        if (revision > this.queueRevision) this.receiptFloors.set(key, revision);
        this.listener?.onCodexQueueEvent(item);
        resolve(true);
      };
      const timer = setTimeout((): void => finish(), 8000);
      this.receiptReads.set(id, finish);
      this.enqueueCodexRequest(message).then((sent: boolean): void => {
        if (!sent) finish();
      }).catch((): void => finish());
    });
  }

  private resetReceiptReads(): void {
    this.receiptLookup = false;
    this.receiptFallbackAt = 0;
    this.receiptReads?.forEach((finish: (reply?: Record<string, Object>) => void): void => finish());
  }

  private canSharePhoneDisplayName(): boolean {
    const config = this.currentConfig;
    if (!this.connected || config === null || config.deviceId.length === 0) return false;
    if (this.activeTransport === 'lan') return true;
    if (this.activeTransport !== 'gateway' || config.gatewayPrivateKey.length === 0) return false;
    const target = config.targetDeviceId;
    const verified = config.gatewayVerifiedPeerKeys[target] ?? '';
    return target.length > 0 && verified.length > 0 && config.gatewayPeerPublicKeys[target] === verified;
  }

  private attachPhoneDisplayName(message: Object): void {
    if (message instanceof QueueSnapshotRequest) {
      message.phoneDisplayName = this.canSharePhoneDisplayName() ? deviceDisplayName.current() : '';
    }
  }

  async reorderCodexQueue(threadId: string, rows: CodexQueueItem[], after: string[],
    requestId: string): Promise<boolean> {
    if (!this.connected || !this.queueEpoch || !this.wireSession || threadId !== this.watchedThreadId ||
      !this.canSharePhoneDisplayName() || !threadId || !requestId || rows.length < 2 ||
      rows.some((item: CodexQueueItem): boolean => !item.canReorder || item.threadId !== threadId)) return false;
    const message = new CodexWireMessage();
    message.type = 'codex_queue_reorder';
    message.id = requestId;
    message.threadId = threadId;
    message.queueEpoch = this.queueEpoch;
    message.queueBefore = rows.map((item: CodexQueueItem): string => item.queueId);
    message.queueAfter = after.slice();
    message.queuePositions = rows.map((item: CodexQueueItem): number => item.position);
    message.queueVersions = rows.map((item: CodexQueueItem): number => item.textRevision);
    message.syncSession = this.wireSession;
    message.expiresAt = Date.now() + 15000;
    return await this.enqueueCodexRequest(message);
  }

  async editCodexQueueItem(threadId: string, queueId: string, revision: number,
    text: string, requestId: string): Promise<boolean> {
    if (!this.connected || !this.wireSession || threadId !== this.watchedThreadId ||
      !this.canSharePhoneDisplayName() || !threadId || !queueId || !text.trim() || !requestId ||
      !Number.isSafeInteger(revision) || revision < 0 || text.length > 8000) return false;
    const message = new CodexWireMessage();
    message.type = 'codex_queue_edit';
    message.id = requestId;
    message.threadId = threadId;
    message.queueId = queueId;
    message.textRevision = revision;
    message.text = text.trim();
    message.syncSession = this.wireSession;
    message.expiresAt = Date.now() + 15000;
    return await this.enqueueCodexRequest(message);
  }

  async cancelCodexQueueItem(queueId: string, requestId: string = ''): Promise<boolean> {
    const normalizedQueueId = queueId.trim();
    if (normalizedQueueId.length === 0) {
      this.listener?.onError('缺少排队任务编号');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'codex_queue_cancel';
    message.id = requestId || this.createRequestId();
    message.expiresAt = Date.now() + 10000;
    message.queueId = normalizedQueueId;
    return await this.enqueueCodexRequest(message);
  }

  async continueCodexQueueItem(queueId: string, threadId: string, requestId: string,
    restore: boolean = false): Promise<boolean> {
    if (queueId.trim().length === 0 || threadId.trim().length === 0 || requestId.length === 0) return false;
    const message = new CodexWireMessage();
    message.type = 'codex_queue_continue';
    message.id = requestId;
    message.queueId = queueId;
    message.threadId = threadId;
    if (restore) message.restoreQueuedItem = true;
    // A remembered gateway envelope must not start a task after reconnecting much later.
    message.expiresAt = Date.now() + 45000;
    return await this.enqueueCodexRequest(message);
  }

  async steerCodexQueueItem(queueId: string, threadId: string, turnId: string, requestId: string): Promise<boolean> {
    if (!queueId.trim() || !threadId.trim() || !turnId.trim() || !requestId) return false;
    const message = new CodexWireMessage();
    message.type = 'codex_queue_steer';
    message.id = requestId;
    message.queueId = queueId;
    message.threadId = threadId;
    message.turnId = turnId;
    message.expiresAt = Date.now() + 45000;
    return await this.enqueueCodexRequest(message);
  }

  async setCodexArchived(threadId: string, archived: boolean): Promise<boolean> {
    const message = new CodexWireMessage();
    message.type = 'codex_archive';
    message.id = this.createRequestId();
    message.threadId = threadId;
    message.archived = archived;
    return await this.enqueueCodexRequest(message);
  }

  async renameCodexTask(threadId: string, name: string): Promise<boolean> {
    const trimmed = name.trim();
    if (trimmed.length === 0 || trimmed.length > 80) {
      this.listener?.onError('任务名称应为 1 到 80 个字符');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'codex_rename';
    message.id = this.createRequestId();
    message.threadId = threadId;
    message.name = trimmed;
    return await this.enqueueCodexRequest(message);
  }

  // Only retire a read here. Never cancel the underlying task or an outgoing command.
  canResumeCodexThread(threadId: string): boolean {
    return this.threadReadControl && this.incrementalSync && this.connected && !!this.wireSession &&
      !!threadId && threadId === this.watchedThreadId && !this.watchNeedsRetry &&
      !this.contentForceSnapshot && !this.contentRecoveryId && !this.contentNeeded.has(threadId) &&
      (this.contentCursors.get(threadId) ?? 0) > 0;
  }

  cancelCodexThreadRead(id: string, notifyPeer: boolean = true): void {
    if (!id || !this.threadReadTargets.delete(id)) return;
    const notify = notifyPeer && this.threadReadControl && this.connected &&
      this.pendingRequestOperations.get(id) === 'codex_thread_request' &&
      this.pendingGatewayMessages?.get(id)?.attempted !== false &&
      !(this.activeTransport === 'gateway' && this.gatewayReadsPaused);
    this.readDispatch?.get(id)?.(false);
    if (id === this.foregroundWindowReadId) this.foregroundWindowReadId = '';
    this.finishWebRtcRead?.(id);
    this.stopPendingGatewayRetry?.(id);
    this.pendingRequestOperations.delete(id);
    this.requestSentAt?.delete(id);
    if (notify) {
      const cancel: ReadCancelRequest = { type: 'codex_thread_read_cancel',
        id: this.createRequestId(), originalRequestId: id };
      this.sendObject(cancel, true, Date.now() + 3000).catch((): boolean => false);
    }
  }

  private cancelInactiveThreadReads(keepThread: string = ''): void {
    this.threadReadTargets.forEach((target: string, id: string): void => {
      if (target !== keepThread) this.cancelCodexThreadRead(id);
    });
  }

  async requestCodexThread(threadId: string, beforeMessageId: string = '', limit: number = 15,
    requestId: string = '', resumeContent: boolean = false, firstPreview: boolean = false): Promise<boolean> {
    if (!threadId || (beforeMessageId.length > 0 && this.watchedThreadId !== threadId)) return false;
    const message = new CodexResumeRequest();
    message.type = 'codex_thread_request';
    message.id = requestId || this.createRequestId();
    if (this.threadReadTargets.has(message.id)) return false;
    this.threadReadTargets.set(message.id, threadId);
    if (!beforeMessageId && requestId && requestId !== this.contentRecoveryId) this.foregroundWindowReadId = requestId;
    if (this.watchedThreadId !== threadId) {
      // watchCodexThread changes the target and starts sending synchronously.
      // Its socket callback is not a prerequisite for the first page.
      this.watchCodexThread(threadId).catch((): boolean => false);
      if (this.threadReadTargets.get(message.id) !== threadId || this.watchedThreadId !== threadId) {
        this.cancelCodexThreadRead(message.id);
        return false;
      }
    }
    message.threadId = threadId;
    message.beforeMessageId = beforeMessageId;
    message.limit = limit;
    message.historyMode = 'text';
    message.acceptFirstPreview = this.threadReadControl && firstPreview && !beforeMessageId && !resumeContent;
    message.acceptInlineFrames = true;
    if (resumeContent && !this.contentForceSnapshot && !beforeMessageId && this.wireSession) {
      message.contentSession = this.wireSession;
      message.afterContentSequence = this.contentCursors.get(threadId) ?? 0;
    }
    const sent = await this.enqueueCodexRequest(message).catch((): boolean => false);
    if (!sent) this.cancelCodexThreadRead(message.id);
    return sent;
  }

  async retryCodexQueueItem(queueId: string, requestId: string = ''): Promise<boolean> {
    const normalizedQueueId = queueId.trim();
    if (normalizedQueueId.length === 0) {
      this.listener?.onError('缺少排队任务编号');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'codex_queue_retry';
    message.id = requestId || this.createRequestId();
    message.expiresAt = Date.now() + 10000;
    message.queueId = normalizedQueueId;
    return await this.enqueueCodexRequest(message);
  }

  async watchCodexThread(threadId: string): Promise<boolean> {
    if (this.watchedThreadId !== threadId) {
      this.finishNativeSettings?.();
      this.syncRecoveryThread = '';
      this.cancelInactiveThreadReads(threadId);
      this.liveTextReducer?.clear();
      this.finishPrediction?.();
      this.contentCursors?.clear();
      this.contentNeeded?.clear();
      this.contentLegacyRevisions?.clear();
      this.contentForceSnapshot = false;
      this.finishContentRecovery?.(this.contentRecoveryId);
    }
    this.watchedThreadId = threadId;
    this.watchNeedsRetry = false;
    if (this.watchRequestId) {
      this.readDispatch?.get(this.watchRequestId)?.(false);
      this.stopPendingGatewayRetry?.(this.watchRequestId);
      this.watchRequestId = '';
    }
    if (!this.incrementalSync || (this.activeTransport === 'gateway' && this.gatewayReadsPaused)) return false;
    const message = new CodexWireMessage();
    message.type = 'codex_watch';
    message.id = this.createRequestId();
    this.watchRequestId = message.id;
    message.threadId = threadId;
    message.desktopStreaming = this.desktopStreaming;
    message.acceptTextDeltas = true;
    message.acceptInlineFrames = true;
    const sent = await this.dispatchCodexRead(message);
    if (!sent && message.id === this.watchRequestId && threadId === this.watchedThreadId) this.watchNeedsRetry = true;
    return sent;
  }

  setDesktopStreaming(enabled: boolean): void {
    if (this.desktopStreaming === enabled) return;
    this.desktopStreaming = enabled;
    this.watchCodexThread(this.watchedThreadId).catch((): boolean => false);
  }

  async requestCodexResource(resourceId: string, requestId: string = '', version: string = ''): Promise<boolean> {
    const normalized = resourceId.trim();
    if (normalized.length === 0) {
      this.listener?.onError('附件编号无效');
      return false;
    }
    const message = new AttachmentReadRequest();
    message.type = 'codex_resource_request';
    message.id = requestId || this.createRequestId();
    if (this.resourceRequestIds.has(message.id)) return false;
    message.resourceId = normalized;
    message.version = version;
    message.acceptResourceChunks = true;
    this.resourceRequestIds.set(message.id, normalized);
    const sent = await this.enqueueCodexRequest(message);
    if (!sent) this.resourceRequestIds.delete(message.id);
    return sent;
  }

  cancelCodexResource(requestId: string): void {
    if (!requestId) return;
    const operation = this.pendingRequestOperations.get(requestId);
    if (operation && operation !== 'codex_resource_request') return;
    // An ID reserved in the local FIFO may never have left this device.
    // Only notify a capable peer after dispatch, and never for a final reply.
    const notify = this.resourceReadControl && this.connected && this.resourceRequestIds.has(requestId) &&
      operation === 'codex_resource_request' && !(this.activeTransport === 'gateway' && this.gatewayReadsPaused) &&
      this.pendingGatewayMessages.get(requestId)?.attempted !== false;
    this.readDispatch?.get(requestId)?.(false);
    this.stopPendingGatewayRetry?.(requestId);
    this.finishWebRtcRead?.(requestId);
    this.resourceChunks.cancel(requestId);
    this.resourceRequestIds.delete(requestId);
    this.pendingRequestOperations.delete(requestId);
    this.requestSentAt.delete(requestId);
    if (notify) {
      const cancel: ReadCancelRequest = { type: 'codex_resource_read_cancel',
        id: this.createRequestId(), originalRequestId: requestId };
      this.sendObject(cancel, true, Date.now() + 3000).catch((): boolean => false);
    }
  }

  readCodexAttachment(spec: AttachmentReadSpec): Promise<string> {
    if (!spec.owner || !spec.thread || !spec.resource.version || this.attachmentReads.size >= 8) {
      return Promise.reject(new Error('附件读取繁忙或版本不匹配，请重试'));
    }
    const m = new AttachmentReadRequest();
    m.type = 'codex_resource_request'; m.id = this.createRequestId();
    m.threadId = spec.thread; m.resourceId = spec.resource.resourceId; m.version = spec.resource.version;
    if (spec.mode === 'inlineFrame') m.frameMessageId = spec.frameMessageId;
    m.previewMode = spec.mode; m.length = spec.length; m.offset = spec.offset; m.page = spec.page;
    return new Promise<string>((resolve, reject): void => {
      const read = new PendingAttachmentRead();
      const timer = setTimeout((): void => read.fail('附件读取超时，请重试'), 25000);
      const finish = (): void => {
        clearTimeout(timer); this.attachmentReads.delete(m.id); this.cancelCodexResource(m.id);
      };
      read.owner = spec.owner;
      read.fail = (why: string): void => { finish(); reject(new Error(why)); };
      read.accept = (wire: Record<string, Object>): void => {
        try { const data = attachmentReplyData(spec, wire); finish(); resolve(data); }
        catch (_error) { read.fail('原文件已变化或返回的片段无效，请刷新任务'); }
      };
      this.attachmentReads.set(m.id, read);
      this.resourceRequestIds.set(m.id, m.resourceId);
      this.enqueueCodexRequest(m).then((sent: boolean): void => {
        if (!sent && this.attachmentReads.has(m.id)) read.fail('附件连接不可用');
      }).catch((): void => { if (this.attachmentReads.has(m.id)) read.fail('附件连接已断开'); });
    });
  }

  closeAttachmentReads(owner: string = ''): void {
    this.attachmentReads?.forEach((read: PendingAttachmentRead): void => {
      if (!owner || read.owner === owner) read.fail('附件查看已结束或连接已断开');
    });
  }

  readCodexActivityDetail(owner: string, threadId: string, turnId: string, activityId: string): Promise<CodexActivityDetail> {
    if (!this.connected || !owner || !threadId || !turnId || !activityId ||
      this.activityDetailReads.size >= 6) return Promise.reject(new Error('电脑未连接或读取繁忙，请重试'));
    const request = new ActivityDetailRequest();
    request.type = 'codex_activity_detail_request';
    request.id = this.createRequestId();
    request.threadId = threadId;
    request.turnId = turnId;
    request.activityId = activityId;
    const route = this.routeGeneration;
    const config = this.currentConfig;
    return new Promise<CodexActivityDetail>((resolve, reject): void => {
      const read = new PendingAttachmentRead();
      const timer = setTimeout((): void => read.fail('执行详情读取超时，请重试'), 14000);
      const finish = (): void => {
        clearTimeout(timer);
        this.activityDetailReads.delete(request.id);
        this.readDispatch?.get(request.id)?.(false);
        this.stopPendingGatewayRetry(request.id);
        this.pendingRequestOperations.delete(request.id);
        this.requestSentAt.delete(request.id);
      };
      read.owner = owner;
      read.fail = (message: string): void => { finish(); reject(new Error(message)); };
      read.accept = (wire: Record<string, Object>): void => {
        if (route !== this.routeGeneration || config !== this.currentConfig) {
          read.fail('连接已切换，请重试');
          return;
        }
        try {
          const detail = parseCodexActivityDetail(wire, threadId, turnId, activityId);
          finish();
          resolve(detail);
        } catch (_error) {
          read.fail('执行详情无效或已更新，请刷新任务');
        }
      };
      this.activityDetailReads.set(request.id, read);
      this.enqueueCodexRequest(request).then((sent: boolean): void => {
        if (!sent && this.activityDetailReads.has(request.id)) read.fail('执行详情连接不可用');
      }).catch((): void => {
        if (this.activityDetailReads.has(request.id)) read.fail('执行详情连接已断开');
      });
    });
  }

  closeCodexActivityDetails(owner: string): void {
    this.activityDetailReads?.forEach((read: PendingAttachmentRead): void => {
      if (!owner || read.owner === owner) read.fail('执行详情读取已结束');
    });
  }

  async sendToCodex(threadId: string, text: string, submitMode: string,
    model: string = '', effort: string = '', permissionMode: string = 'default',
    serviceTier: string = '', deliveryMode: string = 'background',
    requestId: string = ''): Promise<boolean> {
    const trimmed = text.trim();
    if (trimmed.length === 0) {
      this.listener?.onError('请输入要发送给 Codex 的内容');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'codex_send';
    message.id = requestId || this.createRequestId();
    message.threadId = threadId;
    message.text = trimmed;
    message.submitMode = submitMode;
    message.model = model;
    message.effort = effort;
    message.permissionMode = permissionMode;
    message.serviceTier = serviceTier;
    message.deliveryMode = deliveryMode === 'desktop' || deliveryMode === 'cdp' ||
      deliveryMode === 'native_queue' ? deliveryMode : 'background';
    return await this.enqueueCodexRequest(message);
  }

  async createCodexTask(cwd: string, text: string, model: string = '', effort: string = '',
    permissionMode: string = 'default', serviceTier: string = '', imageData: string | string[] = '',
    imageMimeType: string = '', deliveryMode: string = 'background', requestId: string = '',
    staged: string[] = []): Promise<boolean> {
    if (cwd.trim().length === 0 || text.trim().length === 0) {
      this.listener?.onError('请选择工作区并输入新任务内容');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'codex_create';
    message.id = requestId || this.createRequestId();
    message.cwd = cwd.trim();
    message.text = text.trim();
    message.model = model;
    message.effort = effort;
    message.permissionMode = permissionMode;
    message.serviceTier = serviceTier;
    message.imageMimeType = imageMimeType;
    message.deliveryMode = deliveryMode === 'desktop' || deliveryMode === 'cdp' ||
      deliveryMode === 'native_queue' ? deliveryMode : 'background';
    return await this.enqueueWithImages(message, typeof imageData === 'string' ?
      (imageData ? [imageData] : []) : imageData, staged);
  }

  async sendImageToCodex(threadId: string, text: string, dataUrl: string | string[],
    mimeType: string, submitMode: string, model: string = '', effort: string = '',
    permissionMode: string = 'default', serviceTier: string = '',
    deliveryMode: string = 'background', requestId: string = '', staged: string[] = []): Promise<boolean> {
    const trimmed = text.trim();
    const images: string[] = typeof dataUrl === 'string' ? [dataUrl] : dataUrl;
    if (!images.length || images.some((url: string, i: number): boolean =>
      !url.trim() && !staged[i]?.startsWith('file-v1-'))) {
      this.listener?.onError('请先选择要发送的图片');
      return false;
    }
    const message = new CodexWireMessage();
    message.type = 'codex_image_send';
    message.id = requestId || this.createRequestId();
    message.threadId = threadId;
    message.text = trimmed;
    message.imageMimeType = mimeType;
    message.submitMode = submitMode;
    message.model = model;
    message.effort = effort;
    message.permissionMode = permissionMode;
    message.serviceTier = serviceTier;
    message.deliveryMode = deliveryMode === 'desktop' || deliveryMode === 'cdp' ||
      deliveryMode === 'native_queue' ? deliveryMode : 'background';
    return await this.enqueueWithImages(message, images, staged);
  }

  private async enqueueWithImages(message: CodexWireMessage, images: string[], staged: string[]): Promise<boolean> {
    if (images.some((data: string, i: number): boolean =>
      !data ? (!staged[i]?.startsWith('file-v1-') || !this.canStageFiles()) : !!staged[i]?.startsWith('file-v1-'))) {
      this.listener?.onError('预上传文件未就绪，草稿已保留', message.id, message.type);
      return false;
    }
    if (images.length > 0 && this.activeTransport === 'gateway' && this.gatewayReadsPaused) {
      this.listener?.onError('电脑离线，图片尚未提交，草稿已保留', message.id, message.type);
      return false;
    }
    const first = images[0] ?? '';
    const multi = images.length > 1;
    if (images.length && message.deliveryMode === 'native_queue' &&
      (message.type !== 'codex_image_send' || !this.canSendNativeImages())) {
      this.listener?.onError('电脑未确认支持原生队列发图，请更新 PC Bridge 后重试', message.id, message.type);
      return false;
    }
    if (multi && (!this.imageChunkUpload || !(this.imageBatchLimit >= images.length) || images.length > 9)) {
      this.listener?.onError('当前电脑不支持这组图片，请更新 PC Bridge 或改发单张', message.id, message.type);
      return false;
    }
    if (staged.length) {
      if (!this.canStageImages() || staged.length !== images.length || staged.some((id: string): boolean => !id)) {
        this.listener?.onError('图片上传状态已变化，请重新上传', message.id, message.type);
        return false;
      }
      message.imageStageIds = staged.slice();
      message.imageBatchCount = staged.length;
    } else if (multi || (this.imageChunkUpload && first.indexOf(',') >= 0 &&
      first.length - first.indexOf(',') - 1 > IMAGE_CHUNK_CHARS)) {
      const generation = this.codexRequestGeneration;
      const route = this.routeGeneration;
      const epoch = this.stageEpoch;
      if (!await this.uploadImageChunks(images, message.imageMimeType, message.id, message.type) ||
        generation !== this.codexRequestGeneration || route !== this.routeGeneration || epoch !== this.stageEpoch) return false;
      if (multi) message.imageBatchCount = images.length;
      message.imageTransferId = message.id;
    } else {
      message.imageData = first;
    }
    return await this.enqueueCodexRequest(message);
  }

  private waitForImageReady(requestId: string, timeout: number, expected: number): Promise<boolean> {
    return new Promise<boolean>((resolve: (value: boolean) => void): void => {
      this.imageReadyResolvers.set(requestId, (ok: boolean, count: number): void => resolve(ok && count === expected));
      const timer = setTimeout((): void => this.settleImageReady(requestId, false), timeout);
      this.imageReadyTimers.set(requestId, timer);
    });
  }

  private settleImageReady(requestId: string, value: boolean, count: number = 1): void {
    const timer = this.imageReadyTimers.get(requestId);
    if (timer !== undefined) clearTimeout(timer);
    this.imageReadyTimers.delete(requestId);
    const resolve = this.imageReadyResolvers.get(requestId);
    this.imageReadyResolvers.delete(requestId);
    if (resolve !== undefined) resolve(value, count);
  }

  private clearImageReadyWaiters(resetCapabilities: boolean = true): void {
    ++this.stageEpoch;
    this.fileAcks?.forEach((finish: (reply?: Record<string, Object>) => void): void => finish());
    if (resetCapabilities) {
      this.fileStage = false;
      this.imagePreupload = false;
      this.nativeQueueImages = false;
    }
    this.stageProgress?.clear();
    Array.from(this.imageReadyResolvers.keys()).forEach((id: string): void => this.settleImageReady(id, false));
  }

  canStageImages(): boolean {
    return this.connected && this.imagePreupload && this.imageChunkUpload &&
      !(this.activeTransport === 'gateway' && this.gatewayReadsPaused);
  }

  canSendNativeImages(): boolean {
    return this.connected && this.nativeQueueImages &&
      !(this.activeTransport === 'gateway' && this.gatewayReadsPaused);
  }

  imageStageEpoch(): number {
    return this.stageEpoch;
  }

  canStageFiles(): boolean {
    return this.fileStage && this.canStageImages();
  }

  fileUploadLimit(): number {
    return (this.activeTransport === 'gateway' ? 200 : 1024) * 1024 * 1024;
  }

  async stageFile(file: CodexComposerImage, progress: (percent: number) => void,
    active: () => boolean): Promise<boolean> {
    const epoch = this.stageEpoch;
    const current = (): boolean => active() && this.stageEpoch === epoch && this.canStageFiles();
    return transferFile(file, this.fileUploadLimit(), (block: FileBlock): Promise<number> =>
      this.sendFileBlock(block), current, progress);
  }

  private sendFileBlock(block: FileBlock): Promise<number> {
    const id = this.createRequestId();
    block.id = id;
    const timeout = block.action === 'finish' ? 90000 : 20000;
    return new Promise<number>((resolve: (n: number) => void, reject: (err: Error) => void): void => {
      const timer = setTimeout((): void => this.fileAcks.get(id)?.(), timeout);
      this.fileAcks.set(id, (reply?: Record<string, Object>): void => {
        if (reply && (reply['transferId'] !== block.transferId || reply['action'] !== block.action)) return;
        clearTimeout(timer);
        this.fileAcks.delete(id);
        this.stopPendingGatewayRetry(id);
        if (reply && reply['ok'] === true && typeof reply['offset'] === 'number') {
          resolve(Number(reply['offset']));
        } else {
          reject(new Error(String(reply?.['error'] ?? '连接中断或确认超时，可继续上传')));
        }
      });
      this.sendObject(block, false, Date.now() + timeout).then((sent: boolean): void => {
        if (!sent) this.fileAcks.get(id)?.();
      }).catch((): void => this.fileAcks.get(id)?.());
    });
  }

  async stageImage(id: string, data: string, progress: (value: number) => void): Promise<boolean> {
    if (!this.canStageImages() || !id || this.stageProgress.has(id) || this.imageReadyResolvers.has(id)) return false;
    this.stageProgress.set(id, progress);
    try {
      return await this.uploadImageChunks([data], 'image/jpeg', id, 'codex_image_stage');
    } finally {
      if (this.stageProgress.get(id) === progress) this.stageProgress.delete(id);
    }
  }

  releaseImage(id: string, epoch: number): void {
    if (epoch !== this.stageEpoch || !id) return;
    if (this.stageProgress.has(id)) this.settleImageReady(id, false);
    if (!this.canStageImages()) return;
    const release = new CodexWireMessage();
    release.type = 'codex_image_release';
    release.id = this.createRequestId();
    release.transferId = id;
    this.sendObject(release).catch((): boolean => false);
  }

  private async uploadImageChunks(images: string[], mimeType: string, requestId: string,
    operation: string): Promise<boolean> {
    const socket = this.socket;
    const config = this.currentConfig;
    const transport = this.activeTransport;
    if (!this.connected || socket === null || config === null) return false;
    // Gateway device changes can reuse both the socket and the mutable config.
    const generation = this.codexRequestGeneration;
    const route = this.routeGeneration;
    const epoch = this.stageEpoch;
    const sameTarget = (): boolean => epoch === this.stageEpoch && generation === this.codexRequestGeneration &&
      route === this.routeGeneration && !(transport === 'gateway' && this.gatewayReadsPaused) &&
      this.socket === socket && this.currentConfig === config && this.activeTransport === transport && this.connected;
    if (this.imageReadyResolvers.has(requestId)) return false;
    const staging = operation === 'codex_image_stage';
    const multi = images.length > 1;
    const timeout = multi ? 90000 : (staging ? 60000 : 30000);
    const ready = this.waitForImageReady(requestId, timeout, images.length);
    // The same cancellation/timeout must interrupt preparation and socket
    // writes too. Otherwise two stalled jobs permanently occupy both slots.
    const owner = this.imageReadyResolvers.get(requestId);
    const uploading = (): boolean => sameTarget() && this.imageReadyResolvers.get(requestId) === owner;
    const stopPreparing = ready.then((): PreparedImageChunks | undefined => undefined);
    // Relay deduplication must not swallow a fresh upload after an earlier
    // transfer expired. Only the final command keeps its original queue ID.
    const attemptId = staging ? requestId : this.createRequestId();
    const chunkIds: string[] = [];
    const deadline = Date.now() + timeout - 2000;
    let total = 0;
    try {
      for (let position = 0; position < images.length; position++) {
        if (!uploading()) throw new Error('图片传输已中断');
        const prepared = await Promise.race<PreparedImageChunks | undefined>([
          this.imageChunkService.prepare(images[position], mimeType, uploading), stopPreparing
        ]);
        if (!prepared || !uploading()) throw new Error('图片传输已中断');
        total += prepared.size;
        if (prepared.count < (multi || staging ? 1 : 2) || total > 12 * 1024 * 1024) {
          throw new Error('图片传输已中断');
        }
        for (let index = 0; index < prepared.count; index++) {
          while (transport === 'gateway' && this.pendingGatewayMessages.size >= 4 && Date.now() < deadline &&
            uploading()) {
            await new Promise<void>((resolve: () => void): void => { setTimeout(resolve, 50); });
          }
          if (Date.now() >= deadline || !uploading()) {
            throw new Error('图片传输已中断');
          }
          const chunk = new CodexWireMessage();
          chunk.type = staging ? operation : 'codex_image_chunk';
          chunk.id = attemptId + (multi ? '-image-' + position : '') + '-chunk-' + index;
          if (multi) {
            chunk.imageBatchCount = images.length;
            chunk.imageBatchIndex = position;
          }
          chunk.transferId = requestId;
          chunk.originalRequestId = requestId;
          chunk.originalOperation = operation;
          chunk.imageMimeType = prepared.mimeType;
          chunk.imageBytes = prepared.size;
          chunk.chunkIndex = index;
          chunk.chunkCount = prepared.count;
          chunk.sha256 = prepared.digest;
          chunk.data = prepared.encoded.substring(index * IMAGE_CHUNK_CHARS, (index + 1) * IMAGE_CHUNK_CHARS);
          chunkIds.push(chunk.id);
          const sent = await Promise.race<boolean>([this.sendObject(chunk, false, deadline), ready]);
          if (!sent) throw new Error('图片分块发送失败');
        }
      }
      if (!await ready) throw new Error('图片分块确认超时');
      if (!sameTarget()) {
        throw new Error('图片确认后连接已切换');
      }
      return true;
    } catch (_error) {
      if (this.imageReadyResolvers.get(requestId) === owner) this.settleImageReady(requestId, false);
      chunkIds.forEach((id: string): void => this.stopPendingGatewayRetry(id));
      if (!staging && sameTarget()) this.listener?.onError('图片分块传输失败，请检查连接后重试', requestId, operation);
      return false;
    }
  }

  async changeCodexGoal(threadId: string, action: string, goal: CodexGoal,
    objective: string, tokenBudget: number | null, requestId: string): Promise<boolean> {
    const message = new CodexWireMessage();
    message.type = 'codex_goal_update';
    message.id = requestId;
    message.threadId = threadId;
    message.action = action;
    message.goalId = goal.goalId;
    message.expectedObjective = goal.objective;
    message.objective = objective;
    message.tokenBudget = tokenBudget;
    // Goal controls must not wait behind a slow history read.
    return await this.enqueueCodexRequest(message);
  }

  async interruptCodex(threadId: string, turnId: string): Promise<boolean> {
    const message = new CodexWireMessage();
    message.type = 'codex_interrupt';
    message.id = this.createRequestId();
    message.threadId = threadId;
    message.turnId = turnId;
    return await this.enqueueCodexRequest(message);
  }

  async decideCodexApproval(approvalId: string, decision: string, requestId: string = ''): Promise<boolean> {
    const message = new CodexWireMessage();
    message.type = 'codex_approval_decision';
    message.id = requestId || this.createRequestId();
    message.approvalId = approvalId;
    message.decision = decision;
    message.expiresAt = Date.now() + 10000;
    return await this.sendObject(message);
  }

  async controlPhoneQuestion(approvalId: string, token: string, action: string): Promise<boolean> {
    if (!/^native-question-async-first-[0-9a-f]{32}$/.test(approvalId) || !/^[0-9a-f]{32}$/.test(token) ||
      (action !== 'extend' && action !== 'desktop')) return false;
    const message = new CodexWireMessage();
    message.type = 'codex_question_control';
    message.id = this.createRequestId();
    message.approvalId = approvalId;
    message.waitToken = token;
    message.decision = action;
    message.expiresAt = Date.now() + 12000;
    return await this.enqueueCodexRequest(message);
  }

  async answerCodexQuestion(approvalId: string, answers: CodexInputAnswer[], requestId: string): Promise<boolean> {
    const message = new CodexWireMessage();
    message.type = 'codex_user_input';
    message.id = requestId;
    message.approvalId = approvalId;
    message.answers = answers;
    message.expiresAt = Date.now() + 10000;
    return await this.sendObject(message);
  }

  // Only a frame still in this client's queue and never handed to the
  // socket can be withdrawn with certainty. Missing may mean accepted.
  withdrawUnsentGatewayFrame(requestId: string): boolean {
    const frame = this.pendingGatewayMessages.get(requestId);
    if (!frame || frame.attempted) return false;
    this.stopPendingGatewayRetry(requestId);
    return true;
  }

  retireCodexSubmission(requestId: string): void {
    // The PC's receipt may beat gateway_accepted. Stop the old transport
    // frame as well, even if the phone switched to LAN in the meantime.
    this.stopPendingGatewayRetry(requestId);
    this.pendingRequestOperations.delete(requestId);
    this.requestSentAt.delete(requestId);
    this.sendAttempts.delete(requestId);
  }

  stopPendingGatewayRetry(requestId: string): void {
    if (!requestId) return;
    const frame = this.pendingGatewayMessages.get(requestId);
    frame?.cancelPreparation?.();
    if (frame && !frame.attempted) {
      this.pendingRequestOperations.delete(requestId);
      this.requestSentAt.delete(requestId);
    }
    this.pendingGatewayMessages.delete(requestId);
    if (this.gatewayInFlightId === requestId) {
      // An expired approval decision must not be retried. The already sent
      // frame remains ordered on its socket, but it must not stall later work.
      this.gatewayInFlightId = '';
      this.clearGatewayRetryTimer();
      this.flushNextGatewayMessage();
    } else if (this.pendingGatewayMessages.size === 0) {
      this.clearGatewayRetryTimer();
    }
  }

  async disconnect(): Promise<void> {
    this.traceConnection?.(ConnectionEvent.Disconnect);
    this.preparingConnection = 0;
    this.routeGeneration += 1;
    this.networkChangeGeneration += 1;
    if (this.networkChangeTimer >= 0) clearTimeout(this.networkChangeTimer);
    this.networkChangeTimer = -1;
    this.connectionPhase = 'offline';
    gatewayCryptoService.clearKeyCache();
    this.closeAttachmentReads?.();
    this.closeCodexActivityDetails?.('');
    this.resourceChunks.clear();
    this.resourceRequestIds.clear();
    this.liveTextReducer.clear();
    this.clearImageReadyWaiters();
    this.imageChunkUpload = false;
    this.imageBatchLimit = 1;
    this.shouldReconnect = false;
    this.currentConfig = null;
    this.resetCodexContentIdentity?.();
    this.resetCodexMetrics?.();
    this.approvalEpoch = '';
    this.approvalRevision = 0;
    this.priorApprovalEpochs.clear();
    this.resetNativeQuestionVersion();
    this.activeTransport = '';
    this.clearPendingGatewayMessages();
    this.clearReconnectTimer();
    this.clearTransportReadyTimer();
    this.clearLanProbe();
    await this.closeSocket();
  }

  // A relay socket can stay healthy while the selected Bridge is offline.
  // Retire only reads, not the write FIFO, receipts, subscription target or
  // the last confirmed content cursor. A later presence restores the watch.
  private pauseGatewayReads(): void {
    this.gatewayReadsPaused = true;
    this.resetReceiptReads?.();
    this.parallelReads = false;
    this.codexReadChains?.clear();
    this.codexReadSentAt?.clear();
    this.codexRequestChain = Promise.resolve(true);
    this.lastCodexRequestAt = 0;
    this.finishNativeSettings?.();
    this.resourceReadControl = false;
    this.gatewayReadEpoch++;
    this.clearImageReadyWaiters();
    this.imageChunkUpload = false;
    this.imageBatchLimit = 1;
    this.resumeArchivedSnapshot = this.resumeArchivedSnapshot ||
      this.codexSnapshotIncludesArchived || this.codexSnapshotNeedsArchived;
    this.syncRecoveryAfterSnapshot = false;
    if (this.syncRecoveryTimer >= 0) clearTimeout(this.syncRecoveryTimer);
    this.syncRecoveryTimer = -1;
    this.syncRecoveryThread = '';
    this.syncRecoveryNeedsList = false;
    if (this.rtcTurnTimer >= 0) clearTimeout(this.rtcTurnTimer);
    if (this.rtcTurnRefreshTimer >= 0) clearTimeout(this.rtcTurnRefreshTimer);
    this.rtcTurnTimer = -1;
    this.rtcTurnRefreshTimer = -1;
    this.rtcTurnRequested = false;
    this.rtcIceServers = [];
    this.stopWebRtc(false);
    this.resetCodexSnapshotRequest();
    this.finishContentRecovery(this.contentRecoveryId);
    this.cancelInactiveThreadReads();
    this.codexMetricsFinish?.();
    this.finishPrediction?.();
    this.closeAttachmentReads();
    this.closeCodexActivityDetails('');
    this.resourceRequestIds.forEach((_resource: string, id: string): void => this.cancelCodexResource(id));
    this.readDispatch.forEach((finish: (sent: boolean) => void): void => finish(false));
    this.watchRequestId = '';
    this.pendingGatewayMessages.forEach((frame: PendingGatewayFrame, id: string): void => {
      if (frame.readOnly) this.stopPendingGatewayRetry(id);
    });
    this.pendingRequestOperations.forEach((op: string, id: string): void => {
      if (op === 'codex_queue_snapshot_request') {
        this.pendingRequestOperations.delete(id);
        this.requestSentAt.delete(id);
      }
    });
  }

  selectGatewayDevice(deviceId: string): void {
    const config = this.currentConfig;
    if (config === null || !config.hasGateway()) {
      return;
    }
    if (deviceId.length > 0 && !this.gatewayDevices.some((device: GatewayPeerDevice): boolean =>
      device.deviceId === deviceId)) {
      return;
    }
    if (config.targetDeviceId === deviceId) {
      return;
    }
    this.finishGatewayChange?.();
    this.deepSeekEpoch++;
    this.resetCodexContentIdentity?.();
    this.stopWebRtc?.(false);
    gatewayCryptoService.clearKeyCache();
    this.closeAttachmentReads?.();
    this.resourceChunks.clear();
    this.resourceRequestIds.clear();
    this.liveTextReducer.clear();
    this.clearImageReadyWaiters();
    this.imageChunkUpload = false;
    this.imageBatchLimit = 1;
    this.clearPendingGatewayMessages();
    this.approvalEpoch = '';
    this.approvalRevision = 0;
    this.priorApprovalEpochs.clear();
    this.resetNativeQuestionVersion();
    this.syncStreamId = '';
    this.syncStreamSequence = 0;
    this.syncRecoveryAfterSnapshot = false;
    if (this.syncRecoveryTimer >= 0) clearTimeout(this.syncRecoveryTimer);
    this.syncRecoveryTimer = -1;
    config.targetDeviceId = deviceId;
    this.gatewayReadsPaused = !this.gatewayDevices.some(
      (device: GatewayPeerDevice): boolean => device.deviceId === deviceId && device.online);
    this.maybeStartWebRtc?.().catch((): void => {});
    this.listener?.onGatewayDevices([...this.gatewayDevices], deviceId);
    const selected = this.gatewayDevices.find(
      (device: GatewayPeerDevice): boolean => device.deviceId === deviceId);
    if (selected?.online ?? false) {
      this.requestCodexSnapshot().catch((): boolean => false);
      this.requestCodexQueueSnapshot().catch((): boolean => false);
    }
  }

  async renameGatewayDevice(deviceId: string, displayName: string): Promise<boolean> {
    const message = new GatewayDeviceControlMessage();
    message.type = 'gateway_device_rename';
    message.deviceId = deviceId;
    message.displayName = displayName.trim();
    return await this.confirmGatewayChange(message);
  }

  async revokeGatewayDevice(deviceId: string): Promise<boolean> {
    const message = new GatewayDeviceControlMessage();
    message.type = 'gateway_device_revoke';
    message.deviceId = deviceId;
    return await this.confirmGatewayChange(message);
  }

  private async confirmGatewayChange(message: GatewayDeviceControlMessage): Promise<boolean> {
    if (!message.deviceId || this.finishGatewayChange || message.deviceId !== this.currentConfig?.targetDeviceId ||
      !this.connected || this.socket === null || this.activeTransport !== 'gateway') return false;
    const socket = this.socket;
    return new Promise<boolean>((resolve: (ok: boolean) => void): void => {
      let timeout = -1;
      const finish = (devices?: GatewayPeerDevice[]): void => {
        if (this.finishGatewayChange !== finish) return;
        this.finishGatewayChange = undefined;
        if (timeout >= 0) clearTimeout(timeout);
        const target = devices?.find((device: GatewayPeerDevice): boolean => device.deviceId === message.deviceId);
        resolve(devices !== undefined && socket === this.socket && (message.type === 'gateway_device_revoke' ?
          target === undefined : target?.displayName === message.displayName));
      };
      this.finishGatewayChange = finish;
      timeout = setTimeout((): void => finish(), 8000);
      this.sendGatewayControl(message).then((sent: boolean): void => {
        if (!sent) finish();
      }).catch((): void => finish());
    });
  }

  private async sendGatewayControl(message: Object): Promise<boolean> {
    if (!this.connected || this.socket === null || this.activeTransport !== 'gateway') {
      return false;
    }
    return await this.socket.send(JSON.stringify(message));
  }

  private parseGatewayDeviceList(message: Record<string, Object>, field: string = 'devices'): GatewayPeerDevice[] | undefined {
    if (field === 'knownPeerDevices' && message[field] === undefined) return [];
    if (!Array.isArray(message[field])) return undefined;
    const entries = message[field] as Object[];
    const result: GatewayPeerDevice[] = [];
    const seen = new Set<string>();
    const online = new Set<string>((this.gatewayDevices ?? []).filter((device: GatewayPeerDevice): boolean =>
      device.online).map((device: GatewayPeerDevice): string => device.deviceId));
    for (const item of entries) {
      if (!item || typeof item !== 'object' || Array.isArray(item)) return undefined;
      const source = item as Record<string, Object>;
      const id = source['deviceId'];
      if (typeof id !== 'string' || !id || id.trim() !== id || seen.has(id) ||
        (source['role'] !== undefined && source['role'] !== 'bridge') ||
        (source['publicKey'] !== undefined && typeof source['publicKey'] !== 'string') ||
        (source['displayName'] !== undefined && typeof source['displayName'] !== 'string')) return undefined;
      seen.add(id);
      const device = new GatewayPeerDevice();
      device.deviceId = id;
      device.displayName = String(source['displayName'] ?? '');
      device.lastSeenAt = Number(source['lastSeenAt'] ?? 0);
      if (!Number.isFinite(device.lastSeenAt) || device.lastSeenAt < 0) return undefined;
      device.online = online.has(id);
      result.push(device);
    }
    return result;
  }

  private enqueueIncoming(socket: webSocket.WebSocket, raw: string, transport: string): void {
    // Preserve relay counter order even over a reconnect, without making an
    // authenticated LAN handover wait for a retired relay's decryption.
    const lan = transport === 'lan';
    const previous = lan ? this.lanIncomingChain : this.incomingChain;
    const next = previous.then(async (): Promise<void> => {
      if (this.socket !== socket || this.failedSocket === socket) return;
      await this.handleMessage(raw, transport, socket);
    }).catch((): void => {
      if (this.socket !== socket || this.failedSocket === socket) return;
      this.listener?.onError('处理电脑消息失败，正在等待同步');
    });
    if (lan) this.lanIncomingChain = next;
    else this.incomingChain = next;
  }

  private async requestGatewayMove(bridgeId: string): Promise<void> {
    const socket = this.socket;
    const config = this.currentConfig;
    if (!socket || !config || this.activeTransport !== 'lan' || !canMoveGateway(config, bridgeId)) return;
    const bytes = (await cryptoFramework.createRandom().generateRandom(16)).data;
    let nonce = '';
    for (let i = 0; i < bytes.length; i++) nonce += bytes[i].toString(16).padStart(2, '0');
    if (this.socket !== socket || this.failedSocket === socket || config !== this.currentConfig ||
      this.activeTransport !== 'lan' || !this.connected || !canMoveGateway(config, bridgeId)) return;
    this.gatewayMoveNonce = nonce;
    await socket.send(JSON.stringify({ type: 'gateway_move_request', id: nonce }));
  }

  private async acceptGatewayMove(socket: webSocket.WebSocket, sealed: Record<string, Object>): Promise<void> {
    const nonce = this.gatewayMoveNonce;
    const config = this.currentConfig;
    if (!nonce || !config || !sealed || this.socket !== socket || this.activeTransport !== 'lan') return;
    this.gatewayMoveNonce = '';
    const nextUrl = await verifiedGatewayMove(config, nonce, sealed);
    if (!nextUrl || this.socket !== socket || this.failedSocket === socket || !this.connected ||
      this.activeTransport !== 'lan' || this.currentConfig !== config ||
      !this.listener?.onGatewayMove(config, nextUrl)) return;
    config.gatewayUrl = nextUrl;
    config.gatewaySessionToken = '';
    this.traceConnection?.(ConnectionEvent.GatewayMoved, 'lan');
  }

  private async handleMessage(raw: string, transport: string,
    originSocket: webSocket.WebSocket): Promise<void> {
    try {
      const config = this.currentConfig;
      const message = JSON.parse(raw) as Record<string, Object>;
      const type = String(message['type'] ?? '');
      if (type === 'gateway_move') {
        if (transport === 'lan') {
          await this.acceptGatewayMove(originSocket, message['sealed'] as Record<string, Object>)
            .catch((): void => { this.traceConnection?.(ConnectionEvent.IdentityRejected, 'lan'); });
        }
        return;
      }
      if (type === 'gateway_ready') {
        if (transport !== 'gateway') {
          return;
        }
        // Validate the complete handshake before publishing a new route or
        // cancelling the dial timeout. A broken ready frame must not leave
        // the old route half-cleared and the new socket waiting forever.
        const devices = this.parseGatewayDeviceList(message, 'knownPeerDevices');
        const hasPeerIds = Array.isArray(message['peerDevices']);
        const onlineIds = hasPeerIds ? message['peerDevices'] as string[] : [];
        if (devices === undefined || (!hasPeerIds && message['peerDevices'] !== undefined) ||
          onlineIds.some((id: string): boolean => typeof id !== 'string' || !id || id.trim() !== id) ||
          (message['peerOnline'] !== undefined && typeof message['peerOnline'] !== 'boolean') ||
          (message['sessionToken'] !== undefined && typeof message['sessionToken'] !== 'string') ||
          (message['deviceCredential'] !== undefined && typeof message['deviceCredential'] !== 'string')) {
          this.traceConnection?.(ConnectionEvent.ProtocolError, transport);
          this.listener?.onError('公网中继返回的设备信息不完整，等待重新连接');
          return;
        }
        const firstPairing = config !== null && config.targetDeviceId.length === 0 &&
          (!config.gatewayPeerPublicKeys || Object.keys(config.gatewayPeerPublicKeys).length === 0);
        const anyPeerOnline = message['peerOnline'] === true;
        const known = (message['knownPeerDevices'] ?? []) as Record<string, Object>[];
        devices.forEach((device: GatewayPeerDevice, index: number): void => {
          if (config !== null) {
            gatewayCryptoService.updatePeerPublicKey(config, device.deviceId, String(known[index]['publicKey'] ?? ''));
          }
          device.online = hasPeerIds ? onlineIds.includes(device.deviceId) : anyPeerOnline && devices.length === 1;
        });
        this.gatewayDevices = devices;
        this.gatewayRecoveryInProgress = false;
        this.rtcTurnAvailable = message['turnEnabled'] === true;
        this.rtcTurnRequested = false;
        this.rtcIceServers = [];
        this.gatewayLastActivityAt = Date.now();
        this.startGatewayHeartbeat();
        this.clearTransportReadyTimer();
        this.reconnectAttempt = 0;
        if (config !== null) {
          config.gatewaySessionToken = String(message['sessionToken'] ?? config.gatewaySessionToken);
          const renewedCredential = String(message['deviceCredential'] ?? '');
          if (renewedCredential.length > 0) {
            config.gatewayDeviceCredential = renewedCredential;
          }
        }
        this.connected = true;
        this.connectionPhase = 'ready';
        onlineIds.forEach((deviceId: string): void => {
          if (deviceId.length > 0 && !this.gatewayDevices.some(
            (device: GatewayPeerDevice): boolean => device.deviceId === deviceId)) {
            const device = new GatewayPeerDevice();
            device.deviceId = deviceId;
            device.online = true;
            this.gatewayDevices.push(device);
          }
        });
        if (config !== null && config.targetDeviceId.length > 0 &&
          !this.gatewayDevices.some((device: GatewayPeerDevice): boolean =>
            device.deviceId === config.targetDeviceId)) {
          const device = new GatewayPeerDevice();
          device.deviceId = config.targetDeviceId;
          device.online = !hasPeerIds && anyPeerOnline && known.length === 0;
          this.gatewayDevices.push(device);
        }
        // After removal, an empty selection must not silently adopt a
        // different computer on the next reconnect.
        if (config !== null && firstPairing && this.gatewayDevices.length === 1) {
          this.resetCodexContentIdentity?.();
          config.targetDeviceId = this.gatewayDevices[0].deviceId;
        }
        // peerOnline describes the whole pairing, not the selected computer.
        const peerOnline = this.gatewayDevices.some((device: GatewayPeerDevice): boolean =>
          device.deviceId === config?.targetDeviceId && device.online);
        if (!config?.targetDeviceId || (!peerOnline && (hasPeerIds || message['peerOnline'] === false))) this.pauseGatewayReads();
        else this.gatewayReadsPaused = false;
        this.traceConnection?.(ConnectionEvent.GatewayReady, 'gateway', peerOnline ? 1 : 0, this.gatewayDevices.length);
        this.listener?.onGatewayDevices([...this.gatewayDevices], config?.targetDeviceId ?? '');
        this.listener?.onGatewayIdentity(config?.gatewayPrivateKey ?? '',
          config?.gatewayPublicKey ?? '', JSON.stringify(config?.gatewayPeerPublicKeys ?? {}),
          config?.gatewaySessionToken ?? '', config?.gatewayDeviceCredential ?? '');
        this.listener?.onConnectionChanged(true,
          !config?.targetDeviceId ? '公网中继已连接，请先选择电脑' :
            peerOnline ? '公网电脑已连接' : '公网中继已连接，电脑当前离线');
        if (!this.gatewayReadsPaused) this.watchCodexThread(this.watchedThreadId).catch((): boolean => false);
        this.scheduleLanProbe();
        this.retryPendingGatewayMessages();
        this.maybeStartWebRtc().catch((): void => {});
        // Gateway does not push a Codex snapshot as part of its ready
        // handshake. Pull one now so cold starts also establish the relay path
        // and repair stale task states without waiting for the UI timer.
        if (peerOnline && config !== null && config.targetDeviceId.length > 0) {
          this.requestCodexSnapshot(this.resumeArchivedSnapshot).catch((): boolean => false);
          this.resumeArchivedSnapshot = false;
          this.requestCodexQueueSnapshot().catch((): boolean => false);
        }
        return;
      }
      if (type === 'gateway_pong') {
        // Activity was recorded by the current socket when the frame arrived.
        return;
      }
      if (type === 'gateway_accepted') {
        if (transport !== 'gateway') {
          return;
        }
        this.handleGatewayAccepted(message);
        return;
      }
      if (type === 'gateway_error' && transport === 'gateway') {
        this.handleGatewayError(message);
        return;
      }
      if (type === 'gateway_turn_credentials' && transport === 'gateway') {
        this.receiveWebRtcTurn(message);
        return;
      }
      if (type === 'gateway_turn_unavailable' && transport === 'gateway') {
        if (this.rtcTurnTimer >= 0) clearTimeout(this.rtcTurnTimer);
        this.rtcTurnTimer = -1;
        this.rtcIceServers = [];
        this.maybeStartWebRtc().catch((): void => {});
        return;
      }
      if (type === 'gateway_message') {
        if (transport !== 'gateway') {
          return;
        }
        await this.handleGatewayMessage(message, originSocket);
        return;
      }
      if (type === 'gateway_devices') {
        if (transport !== 'gateway') {
          return;
        }
        const devices = this.parseGatewayDeviceList(message);
        if (devices === undefined) return;
        this.gatewayDevices = devices;
        this.finishGatewayChange?.(devices);
        if (config !== null && config.targetDeviceId && !this.gatewayDevices.some(
          (device: GatewayPeerDevice): boolean => device.deviceId === config.targetDeviceId)) {
          this.selectGatewayDevice('');
          this.listener?.onConnectionChanged(true, '原电脑已不在公网配对列表，请选择电脑或重新配对');
          return;
        }
        this.listener?.onGatewayDevices([...this.gatewayDevices], config?.targetDeviceId ?? '');
        return;
      }
      if (type === 'gateway_presence') {
        if (transport !== 'gateway') {
          return;
        }
        const role = String(message['role'] ?? '');
        if (typeof message['online'] !== 'boolean' || typeof message['deviceId'] !== 'string' || !message['deviceId']) return;
        const online = message['online'] === true;
        if (role === 'bridge') {
          const deviceId = String(message['deviceId'] ?? '');
          this.traceConnection?.(ConnectionEvent.BridgePresence, 'gateway', online ? 1 : 0,
            deviceId === config?.targetDeviceId ? 1 : 0);
          if (config !== null) {
            gatewayCryptoService.updatePeerPublicKey(
              config, deviceId, String(message['devicePublicKey'] ?? ''));
          }
          let device = this.gatewayDevices.find(
            (item: GatewayPeerDevice): boolean => item.deviceId === deviceId);
          if (device === undefined && deviceId.length > 0) {
            device = new GatewayPeerDevice();
            device.deviceId = deviceId;
            this.gatewayDevices.push(device);
          }
          if (device !== undefined) {
            device.online = online;
            device.lastSeenAt = Math.floor(Date.now() / 1000);
          }
          this.listener?.onGatewayDevices([...this.gatewayDevices], config?.targetDeviceId ?? '');
          if (config === null || deviceId !== config.targetDeviceId) return;
          // A Bridge can go away and reconnect between two UI ticks while the
          // phone's relay socket stays open. Its old subscriptions are gone.
          this.deepSeekEpoch++;
          if (online) this.gatewayReadsPaused = false;
          else this.pauseGatewayReads();
          this.listener?.onConnectionChanged(true,
            online ? '电脑已上线' : '电脑当前离线，消息可排队等待上线');
          if (online) {
            // The Bridge may have restarted while the phone stayed connected.
            // Recreate its relay connection and reconcile task terminal states.
            const archived = this.resumeArchivedSnapshot || this.codexSnapshotIncludesArchived || this.codexSnapshotNeedsArchived;
            this.resumeArchivedSnapshot = false;
            this.resetCodexSnapshotRequest();
            this.requestCodexSnapshot(archived).catch((): boolean => false);
            this.requestCodexQueueSnapshot().catch((): boolean => false);
            this.watchCodexThread(this.watchedThreadId).then((): void => {
              this.recoverWatchedContent();
            }).catch((): void => {});
            this.maybeStartWebRtc?.().catch((): void => {});
          }
        }
        return;
      }
      this.handlePayload(message, transport);
    } catch (error) {
      if (this.socket !== originSocket || this.failedSocket === originSocket) return;
      const reason = String(error);
      if (reason.includes('公钥已改变') || reason.includes('设备身份不一致')) {
        this.traceConnection?.(ConnectionEvent.IdentityRejected, transport);
        this.listener?.onError('安全警告：公网设备身份不一致，消息已拒绝；请核对设备并重新配对');
      } else {
        this.traceConnection?.(ConnectionEvent.ProtocolError, transport);
        this.listener?.onError('收到无法识别的电脑响应');
      }
    }
  }

  private handlePayload(message: Record<string, Object>, transport: string = this.activeTransport): void {
    const type = String(message['type'] ?? '');
    const responseId = String(message['id'] ?? '');
    if (type === 'codex_file_ack') {
      if (transport === this.activeTransport && transport !== 'webrtc') this.fileAcks?.get(responseId)?.(message);
      return;
    }
    if (type === 'codex_queue_receipt' || (type === 'error' && message['operation'] === 'codex_queue_receipt_request')) {
      if (transport === this.activeTransport && transport !== 'webrtc') {
        this.receiptReads?.get(responseId)?.(type === 'codex_queue_receipt' ? message : undefined);
      }
      return;
    }
    if (type === 'codex_native_settings' || (type === 'error' &&
      (message['operation'] === 'codex_native_settings_get' || message['operation'] === 'codex_native_settings_apply' ||
        message['operation'] === 'codex_queued_settings_get' || message['operation'] === 'codex_queued_settings_apply'))) {
      if (transport === this.activeTransport && transport !== 'webrtc' && this.nativeSettingsId &&
        responseId === this.nativeSettingsId) this.finishNativeSettings?.(message);
      return;
    }
    // A provisional body is never a completion, cursor, task mutation or
    // receipt. Reject it after a task switch, timeout or the canonical page.
    if (type === 'codex_thread_preview') {
      const id = String(message['previewFor'] ?? '');
      const thread = String(message['threadId'] ?? '');
      if (!this.threadReadControl || !id || !thread || this.foregroundWindowReadId !== id ||
        this.watchedThreadId !== thread || this.threadReadTargets.get(id) !== thread) return;
      if (message['page']) {
        const page = message['page'] as Record<string, Object>;
        const session = String(page['syncSession'] ?? '');
        if (page['id'] !== thread || page['updateMode'] !== 'latest' ||
          (session && this.wireSession && session !== this.wireSession) ||
          Number(page['revision'] ?? 0) < (this.wireRevisions?.get(thread) ?? 0) ||
          !canDecodeCodexThread(page) || !Array.isArray(page['messages'])) return;
        const local = parseCodexThread(page);
        local.updateMode = 'local_preview';
        this.listener?.onCodexThread(local, id);
        return;
      }
      if (typeof message['text'] !== 'string' || !['user', 'assistant'].includes(String(message['role']))) return;
      const preview = new CodexThreadDetail();
      preview.id = thread;
      preview.updateMode = 'preview';
      preview.preview = String(message['text']).slice(0, 2048);
      this.listener?.onCodexThread(preview, id);
      return;
    }
    // Unsolicited pushes have no ID. A response must still belong to an
    // outstanding read, before it can advance the stream or text cursor.
    if (type === 'codex_thread' && responseId) {
      const expected = this.threadReadTargets.get(responseId);
      const body = (message['thread'] ?? {}) as Record<string, Object>;
      if (!expected || expected !== body['id']) return;
    }
    if (Number(message['syncStreamSeq'] ?? 0) > 0 && !this.acceptSyncStream(message)) return;
    if (type.startsWith('dsh_')) {
      if (transport !== 'webrtc' && this.deepSeekRoute()) this.deepSeekSink?.(message);
      return;
    }
    // A valid reply can arrive before the native send promise settles.
    if (responseId) this.readDispatch?.get(responseId)?.(true);
    if (responseId.startsWith('recover-') && (type === 'codex_thread' || type === 'error')) {
      if (responseId !== this.contentRecoveryId) return;
      const target = (message['thread'] ?? {}) as Record<string, Object>;
      if (type === 'error' || target['id'] !== this.watchedThreadId ||
        this.retiredWireSessions.has(String(target['syncSession'] ?? ''))) {
        this.retryContentRecovery(responseId);
        return;
      }
    }
    if (transport !== 'webrtc' && responseId.length > 0 &&
      (['codex_thread', 'codex_resource', 'error'].includes(type) ||
        (type === 'codex_resource_chunk' && Number(message['index'] ?? -1) === Number(message['count'] ?? 0) - 1))) {
      this.finishWebRtcRead?.(responseId);
    }
      if (type === 'codex_webrtc_answer') {
        if (this.rtcEnabled && this.activeTransport === 'gateway' &&
          String(message['sessionId'] ?? '') === this.rtcSessionId && this.rtcSessionId.length > 0) {
          webRtcService.answer(this.rtcSessionId, JSON.stringify(message['answer'] ?? {})).catch((): boolean => false);
        }
        return;
      } else if (type === 'codex_webrtc_unavailable') {
        if (String(message['sessionId'] ?? '') === this.rtcSessionId) this.stopWebRtc(true);
        return;
      }
      if (type === 'ack') {
        const messageId = String(message['id'] ?? '');
        if (transport === 'lan' && messageId.startsWith('starly-lan-health:')) {
          if (this.lanHealthId === messageId) {
            this.clearLanHealthCheck();
            this.traceConnection(ConnectionEvent.LanCheck, 'lan', 3);
          }
          return;
        }
        const pendingOperation = this.pendingRequestOperations.get(messageId);
        const operation = String(message['operation'] ?? pendingOperation ?? '');
        const sending = pendingOperation === 'codex_send' || pendingOperation === 'codex_image_send';
        const receipt = sending && message['queueItem'] !== undefined ?
          parseCodexQueueItem(message['queueItem']) : undefined;
        if (sending && (operation !== pendingOperation ||
          (message['queueItem'] !== undefined && (!receipt || receipt.queueId !== messageId ||
            message['queueId'] !== receipt.queueId || message['threadId'] !== receipt.threadId)))) return;
        if (messageId.length > 0) {
          this.pendingRequestOperations.delete(messageId);
          this.requestSentAt?.delete(messageId);
          this.sendAttempts?.delete(messageId);
        }
        this.listener?.onAcknowledged(
          messageId, operation, String(message['message'] ?? '电脑已执行'));
        // A duplicate can refer to a compacted receipt: it won't be in
        // the next snapshot and the Bridge won't broadcast another event.
        // Only terminal outcomes are immutable; never apply an unversioned
        // "queued" acknowledgement over a newer running/completed row.
        if (receipt && message['duplicate'] === true &&
          ['completed', 'failed', 'canceled', 'unconfirmed', 'delivered'].includes(receipt.state)) {
          this.listener?.onCodexQueueEvent(receipt);
        }
      } else if (type === 'error') {
        const messageId = String(message['id'] ?? '');
        this.finishContentRecovery?.(messageId);
        const read = this.attachmentReads?.get(messageId);
        if (read) {
          this.pendingRequestOperations.delete(messageId);
          read.fail(String(message['message'] ?? '附件读取失败'));
          return;
        }
        const activityRead = this.activityDetailReads?.get(messageId);
        if (activityRead) { activityRead.fail(String(message['message'] ?? '执行详情读取失败')); return; }
        const operation = String(message['operation'] ??
          this.pendingRequestOperations.get(messageId) ?? '');
        if (operation === 'codex_thread_request' && messageId) {
          if (!this.threadReadTargets.has(messageId)) return;
          this.cancelCodexThreadRead(messageId, false);
        }
        if (operation === 'codex_snapshot_request') {
          if (!messageId || messageId !== this.codexSnapshotRequestId) return;
          this.resetCodexSnapshotRequest();
        }
        if (this.imageReadyResolvers?.has(messageId)) this.settleImageReady(messageId, false);
        if (operation === 'codex_image_stage') return;
        if (operation === 'codex_resource_request') {
          this.resourceChunks.cancel(messageId);
          this.resourceRequestIds.delete(messageId);
        }
        if (messageId.length > 0) {
          this.pendingRequestOperations.delete(messageId);
          this.requestSentAt?.delete(messageId);
          this.sendAttempts?.delete(messageId);
        }
        // Queue support is additive. An older Bridge can reject this automatic
        // capability probe; ignore that response without disturbing the
        // existing task synchronization path.
        if ((messageId && messageId === this.predictionId) || operation === 'codex_prediction_request') {
          if (messageId === this.predictionId) this.finishPrediction?.(undefined, 'failed');
          return;
        }
        if ((messageId && messageId === this.codexMetricsRequestId) || operation === 'codex_metrics_request') {
          if (messageId && messageId === this.codexMetricsRequestId) this.codexMetricsFinish?.();
          return;
        }
        if (operation === 'codex_queue_snapshot_request' || operation === 'codex_activity_detail_request') {
          return;
        }
        this.listener?.onError(
          String(message['message'] ?? '电脑执行失败'), messageId, operation);
      } else if (type === 'hello') {
        this.traceConnection?.(ConnectionEvent.LanReady, transport);
        if (transport !== 'lan') {
          return;
        }
        this.connected = true;
        this.lanAuthRecoveryTried = false;
        this.lanRetryAfter = 0;
        this.connectionPhase = 'ready';
        this.incrementalSync = Number(message['syncProtocol'] ?? 0) >= 2;
        this.parallelReads = message['readLanes'] === 1;
        this.threadReadControl = message['threadReadControl'] === 1;
        this.resourceReadControl = message['resourceReadControl'] === 1;
        this.codexMetricsEnabled = message['codexMetrics'] === true;
        this.nativeSettingsEnabled = message['nativeSettings'] === 1;
        this.predictionSupported = message['codexPrediction'] === true;
        this.deepSeekProtocol = Number(message['dshProtocol'] ?? 0);
        this.deepSeekHost = String(message['dshHost'] ?? '');
        this.deepSeekEpoch++;
        this.clearTransportReadyTimer();
        this.clearLanProbe();
        this.reconnectAttempt = 0;
        this.requestCodexQueueSnapshot().catch((): boolean => false);
        this.listener?.onConnectionChanged(true,
          `局域网直连 · ${String(message['computer'] ?? '电脑已连接')}`);
        if (message['gatewayMove'] === true) {
          this.requestGatewayMove(String(message['dshHost'] ?? '')).catch((): void => {});
        }
        this.watchCodexThread(this.watchedThreadId).catch((): boolean => false);
      } else if (type === 'codex_prediction') {
        if (transport === this.activeTransport && this.predictionId && message['id'] === this.predictionId) {
          this.finishPrediction?.(message);
        }
      } else if (type === 'codex_metrics') {
        if (this.codexMetricsRequestId && String(message['id'] ?? '') === this.codexMetricsRequestId) {
          this.codexMetricsFinish?.(parseCodexMetrics(message));
        }
      } else if (type === 'codex_catalog') {
        if (this.retiredWireSessions?.has(String(message['syncSession'] ?? ''))) return;
        const catalog = parseCodexSnapshot(message);
        if (message['catalogSequence'] !== undefined) this.applyCatalogOrder(catalog, message);
        if (catalog.quotaUpdated || catalog.modelsUpdated) this.listener?.onCodexSnapshot(catalog);
      } else if (type === 'codex_snapshot') {
        // Unsolicited list broadcasts have no ID and may omit capabilities.
        // Expired replies must not replace either this list or the active route.
        if (responseId && (!this.codexSnapshotInFlight || responseId !== this.codexSnapshotRequestId)) return;
        const protocol = Number(message['syncProtocol'] ?? 0);
        const matchesRequest = this.codexSnapshotInFlight && (responseId.length > 0 ||
          (!this.incrementalSync && protocol < 2));
        const session = codexListSession(message);
        const sequence = Number(message['listSequence'] ?? 0);
        const retired = !!session && this.retiredWireSessions?.has(session);
        const older = session === this.wireSession && sequence > 0 && sequence < this.wireListSequence;
        if (session === undefined || retired || older) {
          if (matchesRequest) {
            const id = this.codexSnapshotRequestId;
            const needsArchive = this.codexSnapshotIncludesArchived || this.codexSnapshotNeedsArchived;
            const retried = this.codexSnapshotStaleRetry;
            this.resetCodexSnapshotRequest();
            // A push may beat the reply without its archived rows, image or
            // Harness capabilities. Retry the read once, never a command.
            if (older && !retried) {
              this.scheduleSnapshotFollowup(needsArchive, true);
              return;
            }
            // A newer broadcast already refreshed the active view. Don't turn
            // its delayed duplicate into an error on top of the new result.
            if (older && !needsArchive) return;
            this.traceConnection?.(ConnectionEvent.SnapshotFailed, transport);
            this.listener?.onError(session === undefined ? '任务列表数据不完整，请刷新重试' :
              '任务列表响应已过期，请刷新重试', id, 'codex_snapshot_request');
          }
          return;
        }
        const snapshot = parseCodexSnapshot(message);
        if (message['readLanes'] !== undefined || responseId) this.parallelReads = message['readLanes'] === 1;
        if (message['threadReadControl'] !== undefined) this.threadReadControl = message['threadReadControl'] === 1;
        if (message['resourceReadControl'] !== undefined || responseId) {
          this.resourceReadControl = message['resourceReadControl'] === 1;
        }
        if (message['codexMetrics'] !== undefined) this.codexMetricsEnabled = message['codexMetrics'] === true;
        if (message['nativeSettings'] !== undefined || responseId) {
          this.nativeSettingsEnabled = message['nativeSettings'] === 1;
        }
        if (message['codexPrediction'] !== undefined) this.predictionSupported = message['codexPrediction'] === true;
        if (message['dshProtocol'] !== undefined) this.deepSeekProtocol = Number(message['dshProtocol']);
        if (message['dshHost'] !== undefined) this.deepSeekHost = String(message['dshHost'] ?? '');
        this.recordResponseTiming(responseId, 'snapshot', transport);
        if (message['available'] === false) this.traceConnection?.(ConnectionEvent.SnapshotFailed, transport);
        if (responseId.length > 0) this.pendingRequestOperations.delete(responseId);
        if (message['imageChunkUpload'] !== undefined) {
          this.imageChunkUpload = Boolean(message['imageChunkUpload']);
          this.imageBatchLimit = Number(message['imageBatchLimit'] ?? 1);
          this.imagePreupload = message['imagePreupload'] === true;
          this.fileStage = message['fileStage'] === 1;
          this.nativeQueueImages = message['nativeQueueImages'] === true;
        }
        const wasIncremental = this.incrementalSync;
        if (message['syncProtocol'] !== undefined) this.incrementalSync = protocol >= 2;
        // Re-subscribing on every broadcast clears Bridge's live delta buffer.
        if (this.incrementalSync && (this.watchNeedsRetry || !wasIncremental)) {
          this.watchCodexThread(this.watchedThreadId).catch((): boolean => false);
        }
        const includesArchived = matchesRequest && this.codexSnapshotIncludesArchived;
        const requestArchivedAfterCurrent = matchesRequest && this.codexSnapshotNeedsArchived &&
          !this.codexSnapshotIncludesArchived;
        const recoverAfterCurrent = matchesRequest && this.syncRecoveryAfterSnapshot;
        if (matchesRequest) {
          this.syncRecoveryAfterSnapshot = false;
          this.resetCodexSnapshotRequest();
        }
        if (snapshot.available) {
          const tasks = message['threads'] as Record<string, Object>[];
          if (session) this.acceptWireRevision(message, true);
          if (message['catalogSequence'] !== undefined) this.applyCatalogOrder(snapshot, message);
          tasks.forEach((task: Record<string, Object>, index: number): void => {
            if (session) snapshot.threads[index].syncSession = session;
            if (!this.acceptWireRevision(task, false, session)) snapshot.threads[index].revision = -1;
          });
          if (sequence > 0) this.wireListSequence = sequence;
          this.traceConnection?.(ConnectionEvent.SnapshotReady, transport,
            message['listSource'] === 'app-server' ? 1 : (message['listSource'] === 'local-db' ? 2 : 0),
            tasks.length);
        }
        snapshot.includesArchived = includesArchived;
        this.listener?.onCodexSnapshot(snapshot);
        if (requestArchivedAfterCurrent || recoverAfterCurrent) {
          this.scheduleSnapshotFollowup(includesArchived || requestArchivedAfterCurrent, false);
        }
      } else if (type === 'codex_desktop_stream') {
        const threadId = String(message['threadId'] ?? '');
        if (!this.desktopStreaming || threadId.length === 0 || threadId !== this.watchedThreadId) return;
        const stream = new CodexThreadDetail();
        stream.id = threadId;
        stream.updateMode = 'desktop_stream';
        const item = new CodexMessage();
        item.role = 'assistant';
        item.text = String(message['text'] ?? '');
        stream.messages = [item];
        this.listener?.onCodexThread(stream, '');
      } else if (type === 'codex_thread' || type === 'codex_task_delta') {
        const messageId = String(message['id'] ?? '');
        this.recordResponseTiming(messageId, 'thread', transport);
        const detail = (message['thread'] ?? {}) as Record<string, Object>;
        if (messageId.length > 0) {
          if (type === 'codex_thread') this.cancelCodexThreadRead(messageId, false);
          this.pendingRequestOperations.delete(messageId);
          this.finishContentRecovery(messageId);
        }
        if (detail['updateMode'] === 'replay') {
          this.deliverCodexReplay(detail, message['contentReplay'] ?? [], messageId);
        } else this.deliverCodexThread(detail, messageId);
      } else if (type === 'codex_goal') {
        const messageId = String(message['id'] ?? '');
        this.pendingRequestOperations.delete(messageId);
        this.recordResponseTiming(messageId, 'goal');
        const goalDetail = parseCodexThread(message);
        goalDetail.id = String(message['threadId'] ?? '');
        goalDetail.updateMode = 'goal';
        this.listener?.onCodexThread(goalDetail, messageId);
      } else if (type === 'codex_activity_detail') {
        this.activityDetailReads?.get(responseId)?.accept(message);
      } else if (type === 'codex_resource') {
        const readId = String(message['id'] ?? '');
        const read = this.attachmentReads?.get(readId);
        if (read) {
          this.pendingRequestOperations.delete(readId);
          this.recordResponseTiming(readId, 'resource', transport);
          read.accept(message);
          return;
        }
        if (message['previewMode'] || !readId || !this.resourceRequestIds.has(readId) ||
          this.resourceRequestIds.get(readId) !== String(message['resourceId'] ?? '')) return;
        const resource = new CodexResourcePayload();
        resource.requestId = String(message['id'] ?? '');
        this.recordResponseTiming(resource.requestId, 'resource', transport);
        resource.resourceId = String(message['resourceId'] ?? '');
        resource.name = String(message['name'] ?? '附件');
        resource.mimeType = String(message['mimeType'] ?? 'application/octet-stream');
        resource.size = Number(message['size'] ?? 0);
        resource.data = String(message['data'] ?? '');
        if (resource.requestId.length > 0) {
          this.pendingRequestOperations.delete(resource.requestId);
          this.resourceChunks.cancel(resource.requestId);
          this.resourceRequestIds.delete(resource.requestId);
        }
        this.listener?.onCodexResource(resource);
      } else if (type === 'codex_resource_chunk') {
        this.receiveCodexResourceChunk(message, transport);
      } else if (type === 'codex_image_progress') {
        const report = this.stageProgress.get(String(message['id'] ?? ''));
        const index = Number(message['chunkIndex']);
        const count = Number(message['chunkCount']);
        if (report && index >= 0 && index < count) report(Math.min(99, Math.floor(100 * (index + 1) / count)));
      } else if (type === 'codex_image_ready') {
        this.settleImageReady(String(message['id'] ?? ''), true, Number(message['imageBatchCount'] ?? 1));
      } else if (type === 'codex_event') {
        const params = (message['params'] ?? {}) as Record<string, Object>;
        const event = String(message['event'] ?? '');
        const threadId = String(params['threadId'] ?? '');
        const turn = (params['turn'] ?? {}) as Record<string, Object>;
        if ((params['threadId'] !== undefined && typeof params['threadId'] !== 'string') ||
          (params['turnId'] !== undefined && typeof params['turnId'] !== 'string') ||
          (turn['id'] !== undefined && typeof turn['id'] !== 'string') ||
          (params['turnId'] && turn['id'] && params['turnId'] !== turn['id'])) return;
        const turnId = String(params['turnId'] || turn['id'] || '');
        const terminalId = turnId || String(params['updatedAt'] ?? '');
        const terminal = ['turn/completed', 'turn/interrupted', 'turn/failed'].includes(event);
        const active = this.wireActiveTurns?.get(threadId);
        // Ignore stale and replayed lifecycle events before committing their
        // revision. Otherwise a duplicate with a high revision hides B's end.
        const key = `${turnId ? 'turn' : event}:${threadId}:${terminalId}`;
        const latest = this.wireLatestTurns?.get(threadId);
        if (terminal && turnId && latest && latest !== turnId && this.wireClosedTurns?.has(key) &&
          (!params['syncSession'] || params['syncSession'] === this.wireSession)) return;
        if ((terminal || event === 'turn/started') && !threadId) return;
        if (turnId && (event === 'turn/started' || event === 'thread/status/changed') &&
          (this.terminalEvents.has(key) || ((!params['syncSession'] || params['syncSession'] === this.wireSession) &&
            this.wireClosedTurns?.has(key)))) return;
        if ((terminal || (event === 'thread/status/changed' && turnId)) && active && turnId !== active &&
          (!params['syncSession'] || params['syncSession'] === this.wireSession)) return;
        if (terminal && terminalId && this.terminalEvents.has(key)) return;
        if (!this.acceptWireRevision(params)) return;
        if (turnId && (terminal || event === 'turn/started')) this.wireLatestTurns?.set(threadId, turnId);
        if (event === 'turn/started' && turnId) {
          this.wireActiveTurns?.set(threadId, turnId);
        }
        if (terminal && terminalId.length > 0) {
          this.terminalEvents.add(key);
          if (this.terminalEvents.size > 256) {
            const oldest = Array.from(this.terminalEvents)[0];
            if (oldest !== undefined) this.terminalEvents.delete(oldest);
          }
        }
        if (terminal) this.wireActiveTurns?.delete(threadId);
        // Older Bridges replayed disk summaries as turn/completed. Never
        // promote those to notifications without evidence of a live turn.
        const live = params['liveTurn'] === true || (params['liveTurn'] === undefined &&
          !!turnId && (active === turnId || turn['id'] === turnId));
        this.listener?.onCodexEvent(event, threadId, terminal ? terminalId : turnId, live);
      } else if (type === 'codex_queue_snapshot') {
        const messageId = String(message['id'] ?? '');
        this.recordResponseTiming(messageId, 'queue');
        if (messageId.length > 0) {
          this.pendingRequestOperations.delete(messageId);
        }
        if (typeof message['approvalsAvailable'] === 'boolean') {
          const available = message['approvalsAvailable'] === true;
          const sources = message['approvals'] as Record<string, Object>[];
          // Validate this section before advancing its revision. A late offline
          // snapshot must not disable newer actions. Queue and desktop forms
          // below remain independent even if this section is incomplete.
          if (this.validApprovalRecords(sources, false) && (available || sources.length === 0) &&
            this.acceptApprovalVersion(message, true)) {
            const approvals = sources.map(
              (source: Record<string, Object>): CodexApprovalRequest => this.parseCodexApproval(source));
            this.listener?.onCodexApprovalSnapshot(approvals, available);
          }
        }
        if (message['nativeQuestions'] !== undefined) {
          this.acceptNativeQuestionSnapshot(message['nativeQuestions'] as Record<string, Object>);
        } else if (message['approvalsAvailable'] !== undefined && !this.nativeQuestionEpoch) {
          this.listener?.onCodexApprovalSnapshot([], false, true, 'legacy');
        }
        const queueError = String(message['error'] ?? '');
        if (queueError.length > 0) {
          this.listener?.onError(queueError, messageId, 'codex_queue_snapshot_request');
          return;
        }
        // Older approval-only frames do not include a queue. Validate before
        // consuming the revision so a corrected replay can still be applied.
        if (message['items'] === undefined) return;
        const items = parseCodexQueueItems(message['items']);
        if (items !== undefined && this.acceptQueueVersion(message, true)) {
          this.receiptLookup = message['receiptLookup'] === 1;
          this.listener?.onCodexQueueSnapshot(items);
        }
      } else if (type === 'codex_queue_event') {
        const item = parseCodexQueueItem(message['item']);
        if (item !== undefined && this.acceptQueueVersion(message, false) &&
          this.queueRevision >= (this.receiptFloors?.get(item.queueId) ?? 0)) {
          this.listener?.onCodexQueueEvent(item);
        }
      } else if (type === 'codex_approval') {
        const source = (message['approval'] ?? {}) as Record<string, Object>;
        if (this.validApprovalRecords([source], false) && this.acceptApprovalVersion(source, false)) {
          this.listener?.onCodexApproval(this.parseCodexApproval(source));
        }
      } else if (type === 'codex_approval_resolved') {
        if (typeof message['approvalId'] === 'string' && String(message['approvalId']).trim() &&
          !String(message['approvalId']).startsWith(CODEX_NATIVE_QUESTION_PREFIX) && this.acceptApprovalVersion(message, false)) {
          this.listener?.onCodexApprovalResolved(String(message['approvalId'] ?? ''));
        }
      } else if (type === 'codex_approval_unavailable') {
        if (this.acceptApprovalVersion(message, false)) {
          this.listener?.onCodexApprovalSnapshot([], false);
        }
      } else if (type === 'codex_native_questions') {
        this.acceptNativeQuestionSnapshot(message);
      } else if (type === 'codex_created') {
        const requestId = String(message['id'] ?? '');
        if (this.pendingRequestOperations.get(requestId) !== 'codex_create') return;
        this.pendingRequestOperations.delete(requestId);
        this.requestSentAt?.delete(requestId);
        this.sendAttempts?.delete(requestId);
        this.listener?.onCodexCreated(String(message['threadId'] ?? ''), requestId);
      }
  }

  private validApprovalRecords(records: Record<string, Object>[], native: boolean): boolean {
    if (!Array.isArray(records)) return false;
    const ids = new Set<string>();
    for (const record of records) {
      if (!record || typeof record['approvalId'] !== 'string' || typeof record['approvalMethod'] !== 'string') return false;
      const id = String(record['approvalId']);
      if (!id.trim() || !String(record['approvalMethod']).trim() || ids.has(id) ||
        id.startsWith(CODEX_NATIVE_QUESTION_PREFIX) !== native) return false;
      ids.add(id);
      const desktop = record['questionSource'] === 'desktop-async';
      const route = record['replyRoute'];
      const token = record['waitToken'];
      const remaining = record['waitRemainingMs'];
      if (token !== undefined || remaining !== undefined) {
        if (record['phoneFirst'] !== true || typeof token !== 'string' || typeof remaining !== 'number' ||
          !Number.isSafeInteger(remaining) || remaining < -1 || remaining > 31536000000 ||
          (token === '' ? remaining !== 0 : !/^[0-9a-f]{32}$/.test(token))) return false;
      }
      if ((record['phoneFirst'] !== undefined || id.startsWith('native-question-async-first-')) &&
        (record['phoneFirst'] !== true || !/^native-question-async-first-[0-9a-f]{32}$/.test(id) ||
          route !== 'bridge' || record['canReply'] !== true || !desktop)) return false;
      if (route !== undefined && (!desktop || (route !== '' && route !== 'shared' && route !== 'bridge') ||
        record['canReply'] !== (route !== ''))) return false;
      if (desktop && (!native || !id.startsWith('native-question-async-') || record['isBlocking'] !== false ||
        typeof record['canReply'] !== 'boolean' || typeof record['turnId'] !== 'string' ||
        !String(record['turnId']).trim())) return false;
      if (native && (record['approvalMethod'] !== CODEX_QUESTION_METHOD || (!desktop && record['isBlocking'] !== true) ||
        typeof record['threadId'] !== 'string' || !String(record['threadId']).trim())) return false;
      if (!native && record['questions'] === undefined && record['approvalMethod'] !== CODEX_QUESTION_METHOD) continue;
      const fields = record['questions'] as Record<string, Object>[];
      // An empty non-native form can mean "handle this on the computer".
      if (!Array.isArray(fields) || (native && !fields.length) || fields.length > 10) return false;
      const keys = new Set<string>();
      for (const field of fields) {
        if (!field || typeof field['id'] !== 'string' || !String(field['id']).trim() ||
          keys.has(String(field['id'])) || (field['isSecret'] !== undefined && field['isSecret'] !== false) ||
          (field['isOther'] !== undefined && typeof field['isOther'] !== 'boolean') ||
          (field['header'] !== undefined && typeof field['header'] !== 'string') ||
          (field['question'] !== undefined && typeof field['question'] !== 'string') ||
          !(String(field['question'] ?? '').trim() || String(field['header'] ?? '').trim())) return false;
        keys.add(String(field['id']));
        const options = (field['options'] ?? []) as Record<string, Object>[];
        if (!Array.isArray(options) || options.length > 16) return false;
        const labels = new Set<string>();
        for (const option of options) {
          if (!option || typeof option['label'] !== 'string' || !String(option['label']).trim() ||
            labels.has(String(option['label'])) ||
            (option['description'] !== undefined && typeof option['description'] !== 'string')) return false;
          labels.add(String(option['label']));
        }
      }
    }
    return true;
  }

  private parseCodexApproval(source: Record<string, Object>): CodexApprovalRequest {
    const approval = new CodexApprovalRequest();
    approval.id = String(source['approvalId'] ?? '');
    approval.method = String(source['approvalMethod'] ?? '');
    approval.isBlocking = source['isBlocking'] !== false;
    approval.desktopAsync = source['questionSource'] === 'desktop-async' &&
      approval.id.startsWith('native-question-async-') && !approval.isBlocking;
    approval.canReply = !approval.desktopAsync || source['canReply'] === true;
    approval.replyRoute = approval.desktopAsync ? String(source['replyRoute'] ?? '') : '';
    if (source['phoneFirst'] === true && source['waitToken']) {
      approval.waitToken = String(source['waitToken']);
      const remaining = Number(source['waitRemainingMs']);
      approval.waitUntil = remaining === -1 ? -1 : Date.now() + remaining;
    }
    approval.threadId = String(source['threadId'] ?? '');
    approval.cwd = String(source['cwd'] ?? source['workingDirectory'] ?? '');
    const commandValue = source['command'] ?? source['cmd'] ?? '';
    approval.command = Array.isArray(commandValue) ? commandValue.join(' ') : String(commandValue);
    approval.reason = String(source['reason'] ?? source['message'] ?? '');
    approval.details = JSON.stringify(source);
    approval.permissions = String(source['permissionsSummary'] ?? '');
    approval.riskLevel = String(source['riskLevel'] ?? '');
    const riskReasons = (source['riskReasons'] ?? []) as Object[];
    approval.riskReason = Array.isArray(riskReasons) ? riskReasons.map((value: Object): string => String(value)).join('；') : '';
    const questions = (source['questions'] ?? []) as Record<string, Object>[];
    if (Array.isArray(questions)) {
      approval.questions = questions.map((value: Record<string, Object>): CodexInputQuestion => {
        const question = new CodexInputQuestion();
        question.id = String(value['id'] ?? '');
        question.header = String(value['header'] ?? '');
        question.question = String(value['question'] ?? '');
        question.isOther = Boolean(value['isOther'] ?? false);
        question.isSecret = Boolean(value['isSecret'] ?? false);
        const options = (value['options'] ?? []) as Record<string, Object>[];
        if (Array.isArray(options)) {
          question.options = options.map((item: Record<string, Object>): CodexInputOption => {
            const option = new CodexInputOption();
            option.label = String(item['label'] ?? '');
            option.description = String(item['description'] ?? '');
            return option;
          });
        }
        return question;
      });
    }
    const riskText = `${approval.method} ${approval.command}`.toLowerCase();
    approval.highRisk = Boolean(source['highRisk'] ?? false) || approval.riskLevel === 'high' ||
      approval.method.includes('permissions') ||
      /\b(rm|del|erase|format|shutdown|reboot|sudo|runas)\b/.test(riskText);
    return approval;
  }

  private resetNativeQuestionVersion(): void {
    this.nativeQuestionEpoch = '';
    this.nativeQuestionRevision = 0;
    this.priorNativeQuestionEpochs.clear();
  }

  private acceptNativeQuestionSnapshot(message: Record<string, Object>): void {
    if (!message || typeof message['epoch'] !== 'string' || typeof message['revision'] !== 'number' ||
      typeof message['available'] !== 'boolean' || !Array.isArray(message['questions']) ||
      (message['sharedAvailable'] !== undefined && typeof message['sharedAvailable'] !== 'boolean') ||
      (message['desktopAvailable'] !== undefined && typeof message['desktopAvailable'] !== 'boolean') ||
      (message['enabled'] !== undefined && typeof message['enabled'] !== 'boolean')) return;
    const epoch = message['epoch'] as string;
    const revision = message['revision'] as number;
    if (!epoch.trim() || !Number.isSafeInteger(revision) || revision < 0 || this.priorNativeQuestionEpochs.has(epoch)) return;
    if (epoch === this.nativeQuestionEpoch && revision < this.nativeQuestionRevision) return;
    // Validate before committing the epoch: a truncated form is not an empty snapshot.
    const enabled = message['enabled'] !== false;
    const shared = message['sharedAvailable'];
    const desktop = message['desktopAvailable'];
    if (shared !== undefined && desktop !== undefined && message['available'] !== (shared || desktop)) return;
    const sources = message['questions'] as Record<string, Object>[];
    if ((!enabled && (message['available'] || sources.length > 0)) || !this.validApprovalRecords(sources, true)) return;
    const questions: CodexApprovalRequest[] = [];
    for (const source of sources) {
      questions.push(this.parseCodexApproval(source));
    }
    const fresh = epoch !== this.nativeQuestionEpoch || revision !== this.nativeQuestionRevision;
    if (epoch !== this.nativeQuestionEpoch) {
      if (this.nativeQuestionEpoch) this.priorNativeQuestionEpochs.add(this.nativeQuestionEpoch);
      this.nativeQuestionEpoch = epoch;
    }
    this.nativeQuestionRevision = revision;
    const state = !enabled ? 'disabled' : shared === false && desktop === true ? 'desktop-only' :
      desktop === false && shared === true ? 'shared-only' : 'enabled';
    this.listener?.onCodexApprovalSnapshot(questions, message['available'] === true, true, state);
    if (fresh && this.listener && enabled && desktop === true) {
      for (const item of questions) {
        if (!item.id.startsWith('native-question-async-first-') || item.waitToken) continue;
        const seen = new CodexWireMessage();
        seen.type = 'codex_question_seen';
        seen.id = this.createRequestId();
        seen.approvalId = item.id;
        seen.waitMinutes = this.phoneWaitMinutes ?? 2;
        this.enqueueCodexRequest(seen).catch((): boolean => false);
      }
    }
  }

  private acceptApprovalVersion(source: Record<string, Object>, snapshot: boolean): boolean {
    if (source['approvalEpoch'] === undefined && source['approvalRevision'] === undefined) {
      return this.approvalEpoch.length === 0; // Do not downgrade after a versioned snapshot.
    }
    const epoch = String(source['approvalEpoch'] ?? '');
    const revision = Number(source['approvalRevision']);
    if (typeof source['approvalEpoch'] !== 'string' || !epoch.trim() ||
      typeof source['approvalRevision'] !== 'number' || !Number.isSafeInteger(revision) || revision < 0 ||
      this.priorApprovalEpochs.has(epoch)) return false;
    if (epoch !== this.approvalEpoch) {
      if (!snapshot) {
        this.requestCodexQueueSnapshot().catch((): boolean => false);
        return false;
      }
      if (this.approvalEpoch.length > 0) this.priorApprovalEpochs.add(this.approvalEpoch);
      this.approvalEpoch = epoch;
      this.approvalRevision = 0;
    }
    if (revision < this.approvalRevision) return false;
    if (!snapshot && revision > this.approvalRevision + 1) {
      // Concurrent broadcasts may overtake each other. Recover the complete
      // pending set rather than treating the highest revision as sufficient.
      this.requestCodexQueueSnapshot().catch((): boolean => false);
    }
    this.approvalRevision = revision;
    return true;
  }

  private acceptQueueVersion(source: Record<string, Object>, snapshot: boolean): boolean {
    if (source['queueEpoch'] === undefined && source['queueRevision'] === undefined) {
      return this.queueEpoch.length === 0; // Only before this Bridge starts versioning.
    }
    const epoch = String(source['queueEpoch'] ?? '');
    const revision = Number(source['queueRevision']);
    if (typeof source['queueEpoch'] !== 'string' || !epoch.trim() ||
      typeof source['queueRevision'] !== 'number' || !Number.isSafeInteger(revision) || revision < 0 ||
      this.priorQueueEpochs.has(epoch)) return false;
    if (epoch !== this.queueEpoch) {
      if (!snapshot) {
        this.requestCodexQueueSnapshot().catch((): boolean => false);
        return false;
      }
      if (this.queueEpoch.length > 0) this.priorQueueEpochs.add(this.queueEpoch);
      this.receiptFloors?.clear();
      this.resetReceiptReads?.();
      this.queueEpoch = epoch;
      this.queueRevision = 0;
    }
    if (revision < this.queueRevision || (!snapshot && revision === this.queueRevision)) return false;
    if (snapshot && this.receiptFloors?.size &&
      Array.from(this.receiptFloors.values()).some((floor: number): boolean => floor > revision)) return false;
    this.receiptFloors?.forEach((floor: number, key: string): void => {
      if (floor <= revision) this.receiptFloors.delete(key);
    });
    if (!snapshot && revision > this.queueRevision + 1) {
      this.requestCodexQueueSnapshot().catch((): boolean => false);
    }
    this.queueRevision = revision;
    return true;
  }

  private receiveCodexResourceChunk(message: Record<string, Object>, transport: string = this.activeTransport): void {
    const requestId = String(message['id'] ?? '');
    const resourceId = String(message['resourceId'] ?? '');
    if (requestId.length === 0 || this.resourceRequestIds.get(requestId) !== resourceId ||
      this.pendingRequestOperations.get(requestId) !== 'codex_resource_request') return;
    const config = this.currentConfig;
    this.resourceChunks.accept(message).then((resource: CodexResourcePayload | null): void => {
      if (resource === null || this.currentConfig !== config ||
        this.resourceRequestIds.get(requestId) !== resourceId ||
        this.pendingRequestOperations.get(requestId) !== 'codex_resource_request') return;
      this.resourceRequestIds.delete(requestId);
      this.pendingRequestOperations.delete(requestId);
      this.recordResponseTiming(requestId, 'resource', transport);
      this.listener?.onCodexResource(resource);
    }).catch((_error: Error): void => {
      if (this.currentConfig !== config || this.resourceRequestIds.get(requestId) !== resourceId) return;
      this.cancelCodexResource(requestId);
      this.listener?.onError('图片分块校验失败或传输中断，请重试', requestId, 'codex_resource_request');
    });
  }

  private async handleGatewayMessage(message: Record<string, Object>,
    originSocket: webSocket.WebSocket): Promise<void> {
    const config = this.currentConfig;
    if (config === null) {
      return;
    }
    const seq = Number(message['seq'] ?? 0);
    if (!Number.isSafeInteger(seq) || seq <= 0) {
      return;
    }
    if (seq <= config.lastReceivedSeq) {
      this.sendGatewayAck(seq);
      return;
    }
    const encrypted = message['payload'] as Record<string, Object>;
    if (encrypted === undefined) {
      return;
    }
    const fromDeviceId = String(message['fromDeviceId'] ?? '');
    if (fromDeviceId.length === 0 || String(encrypted['senderDeviceId'] ?? '') !== fromDeviceId) {
      throw new Error('公网消息设备身份不一致，已拒绝');
    }
    gatewayCryptoService.updatePeerPublicKey(config,
      fromDeviceId, String(message['fromDevicePublicKey'] ?? ''));
    const decryptStarted = Date.now();
    const generation = this.codexRequestGeneration;
    const route = this.routeGeneration;
    const payload = await gatewayCryptoService.decrypt(encrypted, config);
    const decryptMs = Math.max(0, Date.now() - decryptStarted);
    // A different pairing may have been selected while decryption was pending.
    if (this.currentConfig !== config) return;
    // Always decrypt and acknowledge valid messages so the gateway can advance,
    // but never let a response from a previously selected PC replace this PC's UI.
    const dispatchStarted = Date.now();
    const sameRoute = this.socket === originSocket && this.failedSocket !== originSocket &&
      this.activeTransport === 'gateway' && route === this.routeGeneration;
    if (fromDeviceId === config.targetDeviceId && generation === this.codexRequestGeneration &&
      (sameRoute || this.isPendingWriteReceipt(payload))) {
      // Never interpret a late relay snapshot as the new LAN connection's state.
      this.handlePayload(payload, 'gateway');
    }
    const dispatchMs = Math.max(0, Date.now() - dispatchStarted);
    if (Date.now() - this.gatewayReceiveTimingLoggedAt >= 15000 || decryptMs >= 1000 || dispatchMs >= 1000) {
      console.info(`[StarlySync] gateway decrypt ${decryptMs} ms, dispatch ${dispatchMs} ms`);
      this.gatewayReceiveTimingLoggedAt = Date.now();
    }
    config.lastReceivedSeq = seq;
    this.listener?.onGatewaySequence(seq);
    this.listener?.onGatewayCryptoCounters(
      config.gatewaySendCounter, config.gatewayPeerCounter,
      JSON.stringify(config.gatewayPeerCounters));
    if (sameRoute && this.socket === originSocket) this.sendGatewayAck(seq);
  }

  private isPendingWriteReceipt(payload: Record<string, Object>): boolean {
    // A write may have reached the PC just before handover. Only the matching
    // request can be settled; connection-scoped pushes belong to the old stream.
    const id = String(payload['id'] ?? '');
    const operation = this.pendingRequestOperations.get(id);
    if (!id || !operation || Number(payload['syncStreamSeq'] ?? 0) > 0) return false;
    if (payload['type'] === 'codex_created') return operation === 'codex_create';
    if (payload['type'] !== 'ack' && payload['type'] !== 'error') return false;
    if (payload['operation'] !== undefined && payload['operation'] !== operation) return false;
    return !operation.endsWith('_request');
  }

  private sendGatewayAck(seq: number): void {
    const socket = this.socket;
    if (socket === null) {
      return;
    }
    socket.send(JSON.stringify({ type: 'gateway_ack', seq: seq })).catch((): boolean => false);
  }

  private async sendObject(message: Object, forceGateway: boolean = false, deadline: number = 0): Promise<boolean> {
    if (deadline > 0 && Date.now() >= deadline) return false;
    if (!this.connected || this.socket === null) {
      this.listener?.onError('电脑未连接');
      return false;
    }
    const request = message as Record<string, Object>;
    const requestId = String(request['id'] ?? '');
    const operation = String(request['type'] ?? '');
    if (operation === 'codex_send' || operation === 'codex_image_send') this.unsentCommands?.delete(requestId);
    const readCancel = operation === 'codex_thread_read_cancel' || operation === 'codex_resource_read_cancel';
    const readOnly = operation === 'codex_watch' || readCancel ||
      (operation.startsWith('codex_') && operation.endsWith('_request'));
    const uploadBound = operation === 'codex_file_stage' || operation === 'codex_image_stage' || operation === 'codex_image_chunk' ||
      operation === 'codex_image_release' || Array.isArray(request['imageStageIds']) ||
      String(request['imageTransferId'] ?? '').length > 0;
    if ((readOnly || uploadBound) && this.activeTransport === 'gateway' && this.gatewayReadsPaused) return false;
    const prior = requestId ? this.pendingGatewayMessages.get(requestId) : undefined;
    if (prior && prior.deadline > 0 && Date.now() >= prior.deadline) {
      // Explicit retry can reuse the original request ID. Do not silently
      // coalesce it with an expired frame still waiting for backoff.
      this.stopPendingGatewayRetry(requestId);
    } else if (prior && this.activeTransport === 'gateway') {
      // Joining a pending frame must not replace its handoff/error owner.
      return prior.preparing ?? true;
    }
    const trackedOperations = ['input', 'enter', 'codex_send', 'codex_image_send',
      'codex_create', 'codex_interrupt', 'codex_approval_decision', 'codex_user_input', 'codex_goal_update',
      'codex_archive', 'codex_rename', 'codex_snapshot_request', 'codex_queue_snapshot_request',
      'codex_queue_cancel', 'codex_queue_retry', 'codex_queue_continue', 'codex_queue_steer', 'codex_queue_edit',
      'codex_queue_reorder',
      'codex_thread_request', 'codex_resource_request', 'codex_activity_detail_request'];
    const tracked = requestId.length > 0 && trackedOperations.includes(operation);
    const connection = this.socket;
    const requestRoute = this.routeGeneration;
    const requestGeneration = this.codexRequestGeneration;
    // Explicit retries may reuse a command ID. A late native failure from the
    // first attempt must not delete the retry or override a receipt/cancel.
    const attempt = tracked ? ++this.sendAttemptSequence : 0;
    const ownsFailure = (): boolean => this.socket === connection && requestRoute === this.routeGeneration &&
      requestGeneration === this.codexRequestGeneration && (!tracked ||
        (this.pendingRequestOperations.get(requestId) === operation && this.sendAttempts.get(requestId) === attempt));
    if (tracked) {
      this.sendAttempts.set(requestId, attempt);
      this.pendingRequestOperations.set(requestId, operation);
      this.requestSentAt.set(requestId, Date.now());
      if (this.requestSentAt.size > 128) this.requestSentAt.delete(Array.from(this.requestSentAt.keys())[0]);
    }
    try {
      const config = this.currentConfig;
      if (!forceGateway && this.rtcReady && this.activeTransport === 'gateway' &&
        requestId.length > 0 && ['codex_thread_request', 'codex_resource_request'].includes(operation)) {
        const sessionId = this.rtcSessionId;
        this.rtcReadRequests.set(requestId, message);
        const generation = this.codexRequestGeneration;
        const route = this.routeGeneration;
        const socket = this.socket;
        // This is only the local WebView -> DataChannel handoff. A suspended
        // WebView can lose its callback, before the response watchdog exists.
        let handoffTimer = -1;
        const stalled = new Promise<boolean>((resolve): void => {
          handoffTimer = setTimeout((): void => resolve(false), 2000);
        });
        const sent = await Promise.race<boolean>([
          webRtcService.send(sessionId, JSON.stringify(message)).catch((): boolean => false), stalled
        ]);
        clearTimeout(handoffTimer);
        if (generation !== this.codexRequestGeneration || route !== this.routeGeneration ||
          this.socket !== socket || this.currentConfig !== config || !this.connected) return false;
        // Cancellation, an early response, or a hostGone fallback can win
        // the race with send(). Never revive that read or shut down a new channel.
        if (this.rtcReadRequests.get(requestId) !== message) return sent || this.rtcFallbackIds.has(requestId);
        if (sessionId !== this.rtcSessionId) return false;
        if (sent) {
          const timer = setTimeout((): void => {
            if (this.rtcReadRequests.get(requestId) === message) this.fallbackWebRtcRead(requestId);
          }, 8000);
          this.rtcReadTimers.set(requestId, timer);
          return true;
        }
        this.finishWebRtcRead(requestId);
        this.rtcFallbackIds.add(requestId);
        this.stopWebRtc(true);
      }
      if (config !== null && this.activeTransport === 'gateway') {
        if (config.targetDeviceId.length === 0) {
          if (tracked && ownsFailure()) {
            this.pendingRequestOperations.delete(requestId);
            this.requestSentAt.delete(requestId);
          }
          if (!readCancel) this.listener?.onError('请先选择一台电脑');
          return false;
        }
        const originSocket = this.socket;
        const targetDeviceId = config.targetDeviceId;
        const generation = this.gatewaySendGeneration;
        const clientMessageId = requestId || this.createRequestId();
        const existing = this.pendingGatewayMessages.get(clientMessageId);
        if (existing) return existing.preparing ?? true;
        if (this.pendingGatewayMessages.size >= 256) {
          this.pendingRequestOperations.delete(requestId);
          this.requestSentAt.delete(requestId);
          if (!readCancel) this.listener?.onError('公网发送队列已满，请等待同步恢复', requestId, operation);
          return false;
        }
        // Reserve the slot before any await so cancellation can also remove
        // a frame that is waiting for, or in the middle of, preparation.
        const expiresAt = Number(request['expiresAt'] ?? 0);
        const frame: PendingGatewayFrame = { wire: '', attempted: false, readOnly: readOnly,
          deadline: expiresAt > 0 && (!deadline || expiresAt < deadline) ? expiresAt : deadline };
        if (uploadBound) frame.uploadEpoch = this.stageEpoch;
        this.pendingGatewayMessages.set(clientMessageId, frame);
        const stillCurrent = (): boolean => this.pendingGatewayMessages.get(clientMessageId) === frame &&
          (frame.uploadEpoch === undefined || frame.uploadEpoch === this.stageEpoch) &&
          (!frame.deadline || Date.now() < frame.deadline) && generation === this.gatewaySendGeneration &&
          this.socket === originSocket && this.currentConfig === config && this.activeTransport === 'gateway' &&
          config.targetDeviceId === targetDeviceId;
        const task = this.gatewaySendChain.then(async (): Promise<boolean> => {
          if (!stillCurrent()) return false;
          // Evaluate only when actually sending; a queued request or peer
          // cannot carry a name from the previous route or selected computer.
          if (operation === 'codex_queue_snapshot_request') this.attachPhoneDisplayName?.(message);
          // Only the head of the FIFO owns a preparation timer. Retiring it
          // releases the next slot; a late payload cannot be published.
          const budget = frame.deadline > 0 ? Math.min(8000, frame.deadline - Date.now()) : 8000;
          if (budget <= 0) return false;
          const retired = new Promise<EncryptedGatewayPayload | undefined>((resolve): void => {
            frame.cancelPreparation = (): void => resolve(undefined);
          });
          const timer = setTimeout((): void => frame.cancelPreparation?.(), budget);
          let encrypted: EncryptedGatewayPayload | undefined;
          try {
            encrypted = await Promise.race<EncryptedGatewayPayload | undefined>(
              [gatewayCryptoService.encrypt(message, config, targetDeviceId), retired]);
          } finally {
            clearTimeout(timer);
            frame.cancelPreparation = undefined;
          }
          if (!encrypted || !stillCurrent()) return false;
          this.listener?.onGatewayCryptoCounters(
            config.gatewaySendCounter, config.gatewayPeerCounter,
            JSON.stringify(config.gatewayPeerCounters));
          const wire = JSON.stringify({ type: 'gateway_send', clientMessageId: clientMessageId,
            targetDeviceId: targetDeviceId, payload: encrypted });
          let queuedChars = 0;
          this.pendingGatewayMessages.forEach((value: PendingGatewayFrame): void => { queuedChars += value.wire.length; });
          // Ciphertext and transport identifiers are ASCII in this protocol.
          // Keep the queue bounded without discarding unconfirmed messages.
          if (queuedChars + wire.length > 32 * 1024 * 1024) {
            if (!readCancel) this.listener?.onError('公网发送队列已满，请等待同步恢复', requestId, operation);
            return false;
          }
          frame.wire = wire;
          this.flushNextGatewayMessage();
          return true;
        });
        frame.preparing = task;
        this.gatewaySendChain = task.then((): boolean => true, (): boolean => false);
        try {
          return await task;
        } catch (error) {
          if (!readCancel && stillCurrent() && ownsFailure()) this.listener?.onError(`发送失败：${JSON.stringify(error)}`);
          return false;
        } finally {
          frame.preparing = undefined;
          if (!frame.wire && this.pendingGatewayMessages.get(clientMessageId) === frame) {
            this.pendingGatewayMessages.delete(clientMessageId);
            this.pendingRequestOperations.delete(requestId);
            this.requestSentAt.delete(requestId);
            this.flushNextGatewayMessage();
          }
        }
      }
      if (operation === 'codex_queue_snapshot_request') this.attachPhoneDisplayName?.(message);
      const sent = await connection.send(JSON.stringify(message));
      if (!sent && tracked && ownsFailure()) {
        this.pendingRequestOperations.delete(requestId);
        this.requestSentAt.delete(requestId);
      }
      return sent;
    } catch (error) {
      if (!ownsFailure()) return false;
      if (tracked) {
        this.pendingRequestOperations.delete(requestId);
        this.requestSentAt.delete(requestId);
      }
      if (!readCancel) this.listener?.onError(`发送失败：${JSON.stringify(error)}`);
      return false;
    } finally {
      if (tracked && this.sendAttempts.get(requestId) === attempt) this.sendAttempts.delete(requestId);
    }
  }

  private scheduleReconnect(immediate: boolean = false, preferredTransport: string = ''): void {
    if (!this.shouldReconnect || this.currentConfig === null || this.reconnectTimer >= 0) {
      return;
    }
    const nextTransport = preferredTransport || this.nextReconnectTransport();
    // The immediate change of route isn't a failed relay dial. Try the first
    // transient WAN failure quickly, but keep exponential backoff for outages.
    const fast = nextTransport === 'gateway' && this.connectionPhase !== 'auth-failed' &&
      this.reconnectAttempt === 0;
    const delay = immediate ? 0 : (fast ? 600 : Math.min(30000, 1000 * Math.pow(2, this.reconnectAttempt)));
    this.traceConnection?.(ConnectionEvent.RetryScheduled, nextTransport, delay, this.reconnectAttempt + 1);
    if (!immediate) this.reconnectAttempt = Math.min(this.reconnectAttempt + 1, 5);
    const timer = setTimeout(() => {
      if (this.reconnectTimer !== timer) return;
      this.reconnectTimer = -1;
      if (this.shouldReconnect && this.currentConfig !== null) {
        const resolved = preferredTransport || this.nextReconnectTransport();
        this.traceConnection?.(ConnectionEvent.RetryStarted, resolved);
        this.switchTransport(resolved, true).catch((): boolean => false);
      }
    }, delay);
    this.reconnectTimer = timer;
  }

  private nextReconnectTransport(): string {
    const config = this.currentConfig;
    if (config?.mode === 'auto') {
      if (this.activeTransport === 'lan' && config.hasGateway()) return 'gateway';
      if (this.activeTransport === 'gateway' && config.hasLan() && this.hasDirectNetwork() &&
        this.lanRetryAfter <= Date.now() &&
        this.connectionPhase !== 'auth-failed') return 'lan';
    }
    return this.activeTransport;
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer >= 0) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = -1;
    }
  }

  private scheduleLanProbe(): void {
    const config = this.currentConfig;
    if (!this.shouldReconnect || !this.connected || config === null ||
      config.mode !== 'auto' || this.activeTransport !== 'gateway' || config.token.length < 16 || this.isCellularOnly() ||
      this.lanProbeTimer >= 0 || this.lanProbeSocket !== null || this.lanProbeRunning) {
      return;
    }
    const delay = this.lanProbeDelayMs;
    this.lanProbeDelayMs = 6000;
    this.lanProbeTimer = setTimeout((): void => {
      this.lanProbeTimer = -1;
      this.startLanProbe();
    }, delay);
  }

  private startLanProbe(): void {
    if (this.lanProbeRunning) {
      return;
    }
    const generation = this.lanProbeGeneration + 1;
    this.lanProbeGeneration = generation;
    this.lanProbeRunning = true;
    this.runLanProbe(generation).finally((): void => {
      if (this.lanProbeGeneration !== generation) {
        return;
      }
      this.lanProbeRunning = false;
      this.scheduleLanProbe();
    });
  }

  private async runLanProbe(generation: number): Promise<void> {
    const config = this.currentConfig;
    if (!this.shouldReconnect || !this.connected || config === null ||
      config.mode !== 'auto' || this.activeTransport !== 'gateway' || config.token.length < 16) {
      return;
    }
    const discovered = await pairingDiscoveryService.discover().catch(
      (): DiscoveredComputer[] => []);
    if (!this.isLanProbeCurrent(generation, config)) {
      return;
    }
    const current = new DiscoveredComputer();
    current.host = config.host.trim();
    current.port = config.port;
    const matchingComputer = config.targetDeviceId.length > 0 ? discovered.find(
      (computer: DiscoveredComputer): boolean => computer.deviceId.length > 0 &&
        computer.deviceId === config.targetDeviceId) : undefined;
    const candidates: DiscoveredComputer[] = [];
    if (matchingComputer !== undefined) {
      candidates.push(matchingComputer);
    }
    if (config.hasLan()) {
      candidates.push(current);
    }
    if (config.targetDeviceId.length === 0) {
      candidates.push(...discovered);
    }
    const attempted: Set<string> = new Set<string>();
    for (let index = 0; index < candidates.length; index += 1) {
      const candidate = candidates[index];
      const key = candidate.key();
      if (attempted.has(key) || !this.isLanProbeCurrent(generation, config)) {
        continue;
      }
      attempted.add(key);
      if (await this.probeLanEndpoint(config, candidate, generation)) {
        return;
      }
    }
  }

  private isLanProbeCurrent(generation: number, config: PairingConfig): boolean {
    return this.lanProbeGeneration === generation && this.currentConfig === config &&
      this.shouldReconnect && this.connected && config.mode === 'auto' &&
      this.activeTransport === 'gateway';
  }

  private probeLanEndpoint(config: PairingConfig, computer: DiscoveredComputer,
    generation: number): Promise<boolean> {
    if (!this.isLanProbeCurrent(generation, config)) {
      return Promise.resolve(false);
    }
    const probe = webSocket.createWebSocket();
    this.lanProbeSocket = probe;
    return new Promise<boolean>((resolve: (value: boolean) => void): void => {
      let settled = false;
      const finishFailedProbe = (): void => {
        if (settled) {
          return;
        }
        settled = true;
        if (this.lanProbeSocket === probe) {
          this.lanProbeSocket = null;
        }
        if (this.lanProbeTimeoutTimer >= 0) {
          clearTimeout(this.lanProbeTimeoutTimer);
          this.lanProbeTimeoutTimer = -1;
        }
        try {
          probe.off('open');
          probe.off('message');
          probe.off('close');
          probe.off('error');
          probe.close().catch((): boolean => false);
        } catch (_error) {
        }
        resolve(false);
      };
      probe.on('message', (error, value): void => {
        if (settled || error || typeof value !== 'string' || this.lanProbeSocket !== probe ||
          !this.isLanProbeCurrent(generation, config)) {
          return;
        }
        try {
          const message = JSON.parse(value) as Record<string, Object>;
          if (String(message['type'] ?? '') !== 'hello') {
            return;
          }
          // The saved LAN endpoint can still point to another paired PC.
          // Modern Bridges include their gateway device ID in the greeting.
          const computerId = String(message['dshHost'] ?? '');
          if (computerId && config.targetDeviceId && computerId !== config.targetDeviceId) {
            finishFailedProbe();
            return;
          }
          settled = true;
          this.promoteLanProbe(probe, config, message, computer.host, computer.port);
          resolve(true);
        } catch (_error) {
        }
      });
      probe.on('close', (): void => finishFailedProbe());
      probe.on('error', (): void => finishFailedProbe());
      probe.connect(this.lanEndpointUrl(config, computer.host, computer.port),
        { pingInterval: 8, pongTimeout: 4 }).then(
        (opened: boolean): void => {
          if (!opened) {
            finishFailedProbe();
          }
        }).catch((): void => finishFailedProbe());
      this.lanProbeTimeoutTimer = setTimeout((): void => finishFailedProbe(), 2600);
    });
  }

  private lanEndpointUrl(config: PairingConfig, host: string, port: number): string {
    const deviceQuery = config.deviceId.length > 0 ?
      `&deviceId=${encodeURIComponent(config.deviceId)}` : '';
    return `ws://${host.trim()}:${port}/?token=${encodeURIComponent(config.token)}` + deviceQuery;
  }

  private promoteLanProbe(probe: webSocket.WebSocket, config: PairingConfig,
    hello: Record<string, Object>, host: string, port: number): void {
    if (this.lanProbeSocket !== probe || this.activeTransport !== 'gateway') {
      return;
    }
    this.lanProbeSocket = null;
    if (this.lanProbeTimeoutTimer >= 0) {
      clearTimeout(this.lanProbeTimeoutTimer);
      this.lanProbeTimeoutTimer = -1;
    }
    // A successful probe bypasses switchTransport. Retire relay-only timers,
    // subscriptions and reads before attaching LAN, but keep prepared writes.
    const archived = this.codexSnapshotIncludesArchived || this.codexSnapshotNeedsArchived;
    this.routeGeneration += 1;
    this.detachSocket();
    try {
      probe.off('open');
      probe.off('message');
      probe.off('close');
      probe.off('error');
    } catch (_error) {
    }
    this.socket = probe;
    this.failedSocket = null;
    this.activeTransport = 'lan';
    this.lanRetryAfter = 0;
    this.lanLastActivityAt = Date.now();
    this.traceConnection?.(ConnectionEvent.LanRestored, 'lan');
    this.clearGatewayHeartbeat();
    this.connected = true;
    this.reconnectAttempt = 0;
    this.lanProbeDelayMs = 1200;
    if (config.host.trim() !== host.trim() || config.port !== port) {
      config.host = host.trim();
      config.port = port;
      this.listener?.onLanEndpointChanged(config.host, config.port);
    }
    this.clearGatewayRetryTimer();
    this.attachPromotedLanSocket(probe);
    this.handlePayload(hello, 'lan');
    // The Bridge sends its initial snapshot immediately after `hello`. During
    // probe promotion that second frame can already be queued while the probe
    // listener is being replaced. Pull a fresh snapshot explicitly so stale
    // gateway state cannot survive a successful LAN-first handover.
    setTimeout((): void => {
      if (this.socket === probe && this.activeTransport === 'lan' && this.connected) {
        this.requestCodexSnapshot(archived).catch((): boolean => false);
      }
    }, 80);
  }

  private attachPromotedLanSocket(socket: webSocket.WebSocket): void {
    socket.on('message', (error, value): void => {
      if (this.socket !== socket || this.failedSocket === socket || error || typeof value !== 'string') {
        return;
      }
      this.lanLastActivityAt = Date.now();
      this.enqueueIncoming(socket, value, 'lan');
    });
    socket.on('close', (error, value): void => {
      if (this.socket !== socket) {
        return;
      }
      this.traceConnection?.(ConnectionEvent.Close, 'lan', value?.code ?? 0, error?.code ?? 0);
      const code = value?.code ?? 0;
      this.handleTransportFailure(socket, 'lan', code === 4001 || code === 4003 ? 'auth' : 'closed');
    });
    socket.on('error', (error): void => {
      if (this.socket === socket) {
        this.traceConnection?.(ConnectionEvent.SocketError, 'lan', error?.code ?? 0, this.connected ? 1 : 0);
        this.handleTransportFailure(socket, 'lan', 'socket');
      }
    });
  }

  private clearLanProbe(): void {
    this.lanProbeGeneration += 1;
    this.lanProbeRunning = false;
    if (this.lanProbeTimer >= 0) {
      clearTimeout(this.lanProbeTimer);
      this.lanProbeTimer = -1;
    }
    if (this.lanProbeTimeoutTimer >= 0) {
      clearTimeout(this.lanProbeTimeoutTimer);
      this.lanProbeTimeoutTimer = -1;
    }
    const probe = this.lanProbeSocket;
    this.lanProbeSocket = null;
    if (probe !== null && probe !== this.socket) {
      try {
        probe.off('open');
        probe.off('message');
        probe.off('close');
        probe.off('error');
        probe.close().catch((): boolean => false);
      } catch (_error) {
      }
    }
  }

  private handleGatewayAccepted(message: Record<string, Object>): void {
    const clientMessageId = String(message['clientMessageId'] ?? '');
    if (clientMessageId.length === 0 || clientMessageId !== this.gatewayInFlightId) return;
    this.pendingGatewayMessages.delete(clientMessageId);
    const acceptedMs = Math.max(0, Date.now() - this.gatewayInFlightSentAt);
    const waitMs = Math.max(0, Math.min(60000, Number(message['gatewayWaitMs'] ?? 0) || 0));
    const storeMs = Math.max(0, Math.min(60000, Number(message['gatewayStoreMs'] ?? 0) || 0));
    if (Date.now() - this.gatewayTimingLoggedAt >= 15000 || acceptedMs >= 2000 || waitMs >= 500) {
      console.info(`[StarlySync] gateway accepted ${acceptedMs} ms, wait ${waitMs} ms, store ${storeMs} ms`);
      this.gatewayTimingLoggedAt = Date.now();
    }
    this.gatewayInFlightId = '';
    this.gatewayRetryNotBefore = 0;
    this.clearGatewayRetryTimer();
    this.flushNextGatewayMessage();
  }

  private handleGatewayError(message: Record<string, Object>): void {
    const errorId = String(message['clientMessageId'] ?? '');
    const limited = String(message['code'] ?? '') === 'rate_limited' ||
      String(message['message'] ?? '').toLowerCase().includes('rate limit');
    this.traceConnection?.(ConnectionEvent.GatewayError, 'gateway', limited ? 1 : 0);
    if (message['message'] === 'target device is not paired' && this.gatewayInFlightId &&
      (!errorId || errorId === this.gatewayInFlightId) && !this.finishGatewayChange) {
      // A rejection is not proof of removal. Only a valid device roster
      // can retire the old route and its pending messages.
      const query = new GatewayDeviceControlMessage();
      query.type = 'gateway_device_list';
      this.sendGatewayControl(query).catch((): boolean => false);
      return;
    }
    if (limited && (errorId.length === 0 || errorId === this.gatewayInFlightId)) {
      const rawDelay = Number(message['retryAfterMs'] ?? 3000);
      const delay = Number.isFinite(rawDelay) ? Math.max(100, Math.min(60000, rawDelay)) : 3000;
      this.gatewayRetryNotBefore = Date.now() + delay;
      this.clearGatewayRetryTimer();
      this.scheduleGatewayRetry(delay);
      console.info('[StarlySync] gateway rate limited; preserving message order');
    }
  }

  private scheduleGatewayRetry(delayMs: number = 3000): void {
    if (this.gatewayRetryTimer >= 0 || this.pendingGatewayMessages.size === 0) {
      return;
    }
    this.gatewayRetryTimer = setTimeout(() => {
      this.gatewayRetryTimer = -1;
      this.retryPendingGatewayMessages();
    }, Math.max(100, delayMs));
  }

  private flushNextGatewayMessage(): void {
    const socket = this.socket;
    if (!this.connected || socket === null || this.activeTransport !== 'gateway' ||
      this.gatewayInFlightId.length > 0 || this.pendingGatewayMessages.size === 0) return;
    const delay = this.gatewayRetryNotBefore - Date.now();
    if (delay > 0) {
      this.scheduleGatewayRetry(delay);
      return;
    }
    while (this.pendingGatewayMessages.size > 0) {
      const next = this.pendingGatewayMessages.keys().next().value as string | undefined;
      if (next === undefined) return;
      const frame = this.pendingGatewayMessages.get(next);
      // The gateway can reconnect to a new Bridge while retaining its FIFO.
      // Drop invalid transfer IDs, not ordinary text or pending receipts.
      if (frame?.uploadEpoch !== undefined && (this.gatewayReadsPaused || frame.uploadEpoch !== this.stageEpoch)) {
        frame.cancelPreparation?.();
        this.pendingGatewayMessages.delete(next);
        if (!frame.attempted) {
          const operation = this.pendingRequestOperations.get(next);
          this.pendingRequestOperations.delete(next);
          this.requestSentAt.delete(next);
          if (operation) this.listener?.onError('图片连接已变化，指令未发出，请重新上传', next, operation);
        }
        continue;
      }
      if (this.gatewayReadsPaused && frame?.readOnly) {
        frame.cancelPreparation?.();
        this.pendingGatewayMessages.delete(next);
        this.pendingRequestOperations.delete(next);
        this.requestSentAt.delete(next);
        continue;
      }
      if (!frame || !frame.wire) return;
      if (frame.deadline > 0 && Date.now() >= frame.deadline) {
        this.pendingGatewayMessages.delete(next);
        // Only an unsent frame is known not to have reached the peer. If
        // attempted, leave receipt handling to the original request owner.
        if (!frame.attempted) {
          const op = this.pendingRequestOperations.get(next);
          this.pendingRequestOperations.delete(next);
          this.requestSentAt.delete(next);
          if (op) this.listener?.onError('公网排队超时，本次请求未发出', next, op);
        }
        continue;
      }
      frame.attempted = true;
      this.gatewayInFlightId = next;
      this.gatewayInFlightSentAt = Date.now();
      socket.send(frame.wire).catch((): boolean => false);
      this.scheduleGatewayRetry();
      return;
    }
  }

  private retryPendingGatewayMessages(): void {
    const socket = this.socket;
    const config = this.currentConfig;
    if (this.pendingGatewayMessages.size === 0) {
      this.clearGatewayRetryTimer();
      return;
    }
    if (!this.connected || socket === null || config === null || this.activeTransport !== 'gateway') {
      return;
    }
    const remaining = this.gatewayRetryNotBefore - Date.now();
    if (remaining > 0) {
      this.scheduleGatewayRetry(remaining);
      return;
    }
    // The in-flight frame remains at the head until accepted. Retrying
    // through the same gate preserves order and checks its deadline again.
    this.gatewayInFlightId = '';
    this.flushNextGatewayMessage();
  }

  private clearGatewayRetryTimer(): void {
    if (this.gatewayRetryTimer >= 0) {
      clearTimeout(this.gatewayRetryTimer);
      this.gatewayRetryTimer = -1;
    }
  }

  private checkForegroundGateway(socket: webSocket.WebSocket): void {
    if (this.gatewayCheckTimer >= 0 || this.failedSocket === socket) return;
    this.gatewayCheckStarted = Date.now();
    this.traceConnection(ConnectionEvent.GatewayCheck, 'gateway', 1);
    const fail = (cause: number): void => {
      if (this.gatewayCheckTimer !== timer || this.socket !== socket || !this.connected) return;
      this.traceConnection(ConnectionEvent.GatewayCheck, 'gateway', cause, Date.now() - this.gatewayCheckStarted);
      this.forceGatewayReconnect('公网连接已失去响应，正在自动恢复…');
    };
    // A successful send only means the OS accepted the bytes. Require a pong
    // even when the heartbeat interval was suspended in the background.
    const timer = setTimeout((): void => fail(2), 3000);
    this.gatewayCheckTimer = timer;
    try {
      socket.send(JSON.stringify({ type: 'gateway_ping', timestamp: this.gatewayCheckStarted }))
        .then((sent: boolean): void => { if (!sent) fail(3); })
        .catch((): void => fail(3));
    } catch (_error) {
      fail(3);
    }
  }

  private finishForegroundGatewayCheck(): void {
    clearTimeout(this.gatewayCheckTimer);
    this.gatewayCheckTimer = -1;
    this.traceConnection(ConnectionEvent.GatewayCheck, 'gateway', 4, Date.now() - this.gatewayCheckStarted);
    const refresh = this.gatewayResumeRefresh;
    this.gatewayResumeRefresh = undefined;
    // The page synchronously reserves its visible window. The fallback only
    // reads if that window isn't already in flight; neither path replays input.
    refresh?.();
    this.recoverWatchedContent();
    if (!this.gatewayReadsPaused) {
      this.requestCodexSnapshot(this.resumeArchivedSnapshot).catch((): boolean => false);
      this.resumeArchivedSnapshot = false;
    }
  }

  private startGatewayHeartbeat(): void {
    this.clearGatewayHeartbeat();
    this.gatewayLastActivityAt = Date.now();
    this.gatewayHeartbeatTimer = setInterval((): void => {
      const socket = this.socket;
      if (!this.connected || socket === null || this.activeTransport !== 'gateway' ||
        this.gatewayCheckTimer >= 0) {
        return;
      }
      if (Date.now() - this.gatewayLastActivityAt > 30000) {
        this.traceConnection?.(ConnectionEvent.HeartbeatFailed, 'gateway', 1, Date.now() - this.gatewayLastActivityAt);
        this.forceGatewayReconnect('公网连接已失去响应，正在自动恢复…');
        return;
      }
      socket.send(JSON.stringify({ type: 'gateway_ping', timestamp: Date.now() })).then(
        (sent: boolean): void => {
          if (!sent && this.socket === socket) {
            this.traceConnection?.(ConnectionEvent.HeartbeatFailed, 'gateway', 2);
            this.forceGatewayReconnect('公网心跳发送失败，正在自动恢复…');
          }
        }).catch((): void => {
          if (this.socket === socket) {
            this.traceConnection?.(ConnectionEvent.HeartbeatFailed, 'gateway', 2);
            this.forceGatewayReconnect('公网心跳发送失败，正在自动恢复…');
          }
        });
    }, 10000);
  }

  private clearGatewayHeartbeat(): void {
    if (this.gatewayCheckTimer >= 0) clearTimeout(this.gatewayCheckTimer);
    this.gatewayCheckTimer = -1;
    this.gatewayResumeRefresh = undefined;
    if (this.gatewayHeartbeatTimer >= 0) {
      clearInterval(this.gatewayHeartbeatTimer);
      this.gatewayHeartbeatTimer = -1;
    }
    this.gatewayLastActivityAt = 0;
  }

  private forceGatewayReconnect(message: string): void {
    if (this.gatewayRecoveryInProgress || !this.connected || !this.shouldReconnect ||
      this.currentConfig === null || this.activeTransport !== 'gateway') {
      return;
    }
    this.gatewayRecoveryInProgress = true;
    this.connected = false;
    this.connectionPhase = 'switching';
    this.clearGatewayHeartbeat();
    this.listener?.onConnectionChanged(false, message);
    this.switchTransport('gateway', false).finally((): void => {
      this.gatewayRecoveryInProgress = false;
    });
  }

  private clearPendingGatewayMessages(): void {
    this.gatewaySendGeneration += 1;
    // Old preparations can no longer publish (generation + frame identity).
    // A replaced peer should never wait for that peer's transport.
    this.gatewaySendChain = Promise.resolve(true);
    this.pendingGatewayMessages.forEach((frame: PendingGatewayFrame): void => frame.cancelPreparation?.());
    this.pendingGatewayMessages.clear();
    this.gatewayInFlightId = '';
    this.gatewayRetryNotBefore = 0;
    this.clearGatewayRetryTimer();
  }

  private async closeSocket(): Promise<void> {
    this.detachSocket();
  }

  private detachSocket(): void {
    this.gatewayMoveNonce = '';
    this.finishGatewayChange?.();
    this.connected = false;
    this.resetRequestDispatch?.();
    this.cancelInactiveThreadReads();
    this.resetCodexMetrics?.();
    this.resetCodexSnapshotRequest?.();
    this.incrementalSync = false;
    this.stopWebRtc?.(false);
    if (this.rtcTurnTimer >= 0) clearTimeout(this.rtcTurnTimer);
    if (this.rtcTurnRefreshTimer >= 0) clearTimeout(this.rtcTurnRefreshTimer);
    this.rtcTurnTimer = -1;
    this.rtcTurnRefreshTimer = -1;
    this.rtcTurnAvailable = false;
    this.rtcTurnRequested = false;
    this.rtcIceServers = [];
    this.clearImageReadyWaiters?.();
    this.clearGatewayRetryTimer();
    this.gatewayInFlightId = '';
    this.clearGatewayHeartbeat();
    this.clearLanHealthCheck();
    const socket = this.socket;
    this.socket = null;
    this.failedSocket = null;
    this.syncStreamId = '';
    this.syncStreamSequence = 0;
    this.retiredSyncStreams = [];
    this.syncRecoveryAfterSnapshot = false;
    this.finishContentRecovery?.(this.contentRecoveryId);
    if (this.syncRecoveryTimer >= 0) clearTimeout(this.syncRecoveryTimer);
    this.syncRecoveryTimer = -1;
    if (socket !== null) {
      try {
        socket.off('open');
        socket.off('message');
        socket.off('close');
        socket.off('error');
        // Native close may wait on the lost route. Detach first so dialing the
        // replacement doesn't depend on the old socket's close handshake.
        socket.close().catch((): boolean => false);
      } catch (_error) {
      }
    }
  }

  private resetRequestDispatch(): void {
    this.resetReceiptReads?.();
    this.sendAttempts?.clear();
    // Ranges, read cancels and watch requests belong to the retired socket.
    // A fresh route reissues visible reads. Keep all prepared writes and
    // their receipt owners, even if the relay has not acknowledged them.
    this.resourceReadControl = false;
    this.closeAttachmentReads?.();
    this.closeCodexActivityDetails?.('');
    this.resourceRequestIds?.forEach((_resource: string, id: string): void => this.cancelCodexResource(id));
    this.pendingGatewayMessages?.forEach((frame: PendingGatewayFrame, id: string): void => {
      frame.cancelPreparation?.();
      if (frame.readOnly) this.stopPendingGatewayRetry(id);
    });
    this.pendingRequestOperations?.forEach((operation: string, id: string): void => {
      if (operation.endsWith('_request')) {
        this.pendingRequestOperations.delete(id);
        this.requestSentAt?.delete(id);
      }
    });
    if (this.watchRequestId) this.stopPendingGatewayRetry(this.watchRequestId);
    this.watchRequestId = '';
    this.readDispatch.forEach((finish: (sent: boolean) => void): void => finish(false));
    this.parallelReads = false;
    this.codexReadChains?.clear();
    this.codexReadSentAt?.clear();
    this.codexRequestChain = Promise.resolve(true);
    this.lastCodexRequestAt = 0;
    this.controlChains.clear();
    this.controlSentAt.clear();
  }

  // Bound just the handoff, not the PC's processing or response time. Cancellation
  // and early replies settle the owner immediately even if the native send hangs.
  private dispatchCodexRead(message: CodexWireMessage): Promise<boolean> {
    const id = message.id;
    const generation = this.codexRequestGeneration;
    const route = this.routeGeneration;
    const socket = this.socket;
    if (!id || this.readDispatch.has(id)) return Promise.resolve(false);
    // The watch is superseded explicitly; catalog, thread and attachment reads
    // already have their own retirement timers. Don't shorten their retry
    // windows just because the native handoff has a separate deadline.
    const deadline = (message.type === 'codex_queue_snapshot_request' ||
      message.type === 'codex_queue_receipt_request') ? Date.now() + 8000 : 0;
    return new Promise<boolean>((resolve: (sent: boolean) => void): void => {
      let attempt: number | undefined = undefined;
      const finish = (sent: boolean): void => {
        if (this.readDispatch.get(id) !== finish) return;
        this.readDispatch.delete(id);
        // A reply or timeout may win while the socket callback never arrives.
        // Release only this handoff, not a newer fallback with the same ID.
        if (attempt !== undefined && this.sendAttempts?.get(id) === attempt) this.sendAttempts.delete(id);
        clearTimeout(timer);
        resolve(sent && generation === this.codexRequestGeneration && route === this.routeGeneration &&
          socket === this.socket);
      };
      const timer = setTimeout((): void => {
        if (this.readDispatch.get(id) !== finish) return;
        this.finishWebRtcRead?.(id);
        this.stopPendingGatewayRetry?.(id);
        this.pendingRequestOperations.delete(id);
        this.requestSentAt?.delete(id);
        finish(false);
      }, 8000);
      this.readDispatch.set(id, finish);
      const handoff = this.sendObject(message, false, deadline);
      attempt = this.sendAttempts?.get(id);
      handoff.then(finish, (): void => finish(false));
    });
  }

  private enqueueCodexRequest(message: CodexWireMessage): Promise<boolean> {
    if (!['codex_snapshot_request', 'codex_thread_request', 'codex_resource_request', 'codex_activity_detail_request',
      'codex_metrics_request',
      'codex_queue_snapshot_request', 'codex_queue_receipt_request'].includes(message.type)) {
      const generation = this.codexRequestGeneration;
      const route = this.routeGeneration;
      const socket = this.socket;
      const deadline = Date.now() + 8000;
      const previous = this.controlChains.get(message.type) ?? Promise.resolve(true);
      let expired = false;
      const imageEpoch = this.stageEpoch;
      const hasImages = message.type === 'codex_image_send' || (message.type === 'codex_create' &&
        (!!message.imageData || !!message.imageTransferId || !!message.imageStageIds?.length));
      const urgent = previous.then(async (): Promise<boolean> => {
        const waitMs = 130 - Math.max(0, Date.now() - (this.controlSentAt.get(message.type) ?? 0));
        if (waitMs > 0) await new Promise<void>((resolve: () => void) => { setTimeout(resolve, waitMs); });
        if (expired || generation !== this.codexRequestGeneration || (hasImages && (imageEpoch !== this.stageEpoch ||
          (this.activeTransport === 'gateway' && this.gatewayReadsPaused))) ||
          Date.now() >= deadline || route !== this.routeGeneration || socket !== this.socket) return false;
        this.controlSentAt.set(message.type, Date.now());
        return await this.sendObject(message, false, deadline);
      });
      // Never let a lost native callback hold up later interrupts, queue cancels
      // or other controls. A timeout only releases the slot, it never resends.
      const result = new Promise<boolean>((resolve: (value: boolean) => void): void => {
        const timer = setTimeout((): void => {
          expired = true;
          resolve(false);
        }, Math.max(0, deadline - Date.now()));
        urgent.then((sent: boolean): void => {
          clearTimeout(timer);
          resolve(sent);
        }, (): void => {
          clearTimeout(timer);
          resolve(false);
        });
      });
      this.controlChains.set(message.type, result.then((): boolean => true, (): boolean => false));
      return result;
    }
    const generation = this.codexRequestGeneration;
    const route = this.routeGeneration;
    const socket = this.socket;
    const readEpoch = this.gatewayReadEpoch;
    const current = (): boolean => generation === this.codexRequestGeneration &&
      route === this.routeGeneration && socket === this.socket && readEpoch === this.gatewayReadEpoch &&
      !(this.activeTransport === 'gateway' && this.gatewayReadsPaused);
    const needed = (): boolean => {
      if (!current()) return false;
      if (message.type === 'codex_snapshot_request' && message.id !== this.codexSnapshotRequestId) return false;
      if (message.type === 'codex_metrics_request' && message.id !== this.codexMetricsRequestId) return false;
      if (message.type === 'codex_queue_receipt_request' && !this.receiptReads.has(message.id)) return false;
      if (message.type === 'codex_thread_request' && (message.threadId !== this.watchedThreadId ||
        this.threadReadTargets.get(message.id) !== message.threadId)) return false;
      if (message.type === 'codex_thread_request' && message.id.startsWith('recover-') &&
        message.id !== this.contentRecoveryId) return false;
      if (message.type === 'codex_resource_request' && !this.resourceRequestIds.has(message.id)) return false;
      if (message.type === 'codex_activity_detail_request' && !this.activityDetailReads.has(message.id)) return false;
      return true;
    };
    // Pace starts, never callbacks. A capable Bridge limits each operation
    // independently. Track the last legacy slot too, in case negotiation
    // finishes while the first requests on this route are still queued.
    const parallel = this.parallelReads;
    const lane = message.type;
    const previous = parallel ? (this.codexReadChains.get(lane) ?? Promise.resolve(true)) : this.codexRequestChain;
    let dispatched: Promise<boolean> = Promise.resolve(false);
    const slot = previous.then(async (): Promise<boolean> => {
      if (!needed()) return false;
      const last = parallel ? (this.codexReadSentAt.get(lane) ?? 0) : this.lastCodexRequestAt;
      const waitMs = 180 - Math.max(0, Date.now() - last);
      if (waitMs > 0) {
        await new Promise<void>((resolve: () => void) => { setTimeout(resolve, waitMs); });
        if (!needed()) return false;
      }
      this.lastCodexRequestAt = Date.now();
      this.codexReadSentAt?.set(lane, this.lastCodexRequestAt);
      dispatched = this.dispatchCodexRead(message);
      return true;
    }, (): boolean => false);
    const next = slot.then((): boolean => true, (): boolean => false);
    this.codexReadChains?.set(lane, next);
    // Only a legacy reader waits on this barrier. An in-flight downgrade
    // must drain already scheduled starts, never their native callbacks.
    this.codexRequestChain = parallel ?
      Promise.all([this.codexRequestChain, next]).then((): boolean => true, (): boolean => false) : next;
    return slot.then((): Promise<boolean> => dispatched);
  }

  private resetCodexSnapshotRequest(): void {
    if (this.codexSnapshotRequestId) {
      this.readDispatch?.get(this.codexSnapshotRequestId)?.(false);
      this.stopPendingGatewayRetry?.(this.codexSnapshotRequestId);
      this.pendingRequestOperations.delete(this.codexSnapshotRequestId);
      this.requestSentAt?.delete(this.codexSnapshotRequestId);
    }
    if (this.codexSnapshotTimeoutTimer >= 0) {
      clearTimeout(this.codexSnapshotTimeoutTimer);
      this.codexSnapshotTimeoutTimer = -1;
    }
    this.codexSnapshotInFlight = false;
    this.codexSnapshotRequestId = '';
    this.codexSnapshotIncludesArchived = false;
    this.codexSnapshotNeedsArchived = false;
    this.codexSnapshotStaleRetry = false;
    this.syncRecoveryAfterSnapshot = false;
  }

  private resetRouteSnapshotRequest(): void {
    this.resetCodexMetrics?.();
    this.resetCodexSnapshotRequest();
  }
}

export default new RemoteInputClient();
