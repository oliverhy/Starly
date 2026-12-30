import { bundleManager, common } from '@kit.AbilityKit';
import { NativeHistory } from '../service/NativeHistory';
import { pasteboard } from '@kit.BasicServicesKit';
import { AnimatorResult, curves, LengthMetrics, window } from '@kit.ArkUI';
import { inputMethod } from '@kit.IMEKit';
import { scanBarcode } from '@kit.ScanKit';
import { hdsEffect } from '@kit.UIDesignKit';
import { vibrator } from '@kit.SensorServiceKit';
import { PairingConfig, PublicPairingRequest, parsePairingUri,
  parsePublicPairingUri } from '../model/PairingConfig';
import {
  CodexGoal, CodexInlineRange, CodexMessage, CodexModelOption, CodexQueueItem, CodexQuota,
  CodexResource, CodexResourcePayload,
  CodexReasoningOption,
  CodexSnapshot, CodexTask, CodexThreadDetail,
  canTransferCodexResource, canReadCodexTextResource, codexResourceAction, codexResourceUnavailableText,
  codexPreviewKind, hasCodexPreviewProtocol,
  codexMessageImageCount, codexQueueMatchesContent, codexVisibleTranscript,
  isClosedCodexQueueReceipt, isCodexHistoryTextMessage, isCodexTranscriptMessage, isCodexTerminalStatus,
  normalizeCodexDetailStatus, parseCodexSnapshot, parseCodexThread,
  recentCodexConversationMessages, resolveCodexDisplayStatus
} from '../model/CodexModels';
import { CodexMetrics } from '../model/CodexMetrics';
import { CodexReadingBars } from '../service/CodexReadingBars';
import pairingStore from '../service/PairingStore';
import pairingDiscoveryService, { DiscoveredComputer } from '../service/PairingDiscoveryService';
import remoteInputClient, {
  CodexApprovalRequest,
  GatewayPeerDevice, RemoteClientListener
} from '../service/RemoteInputClient';
import speechService, { SpeechListener } from '../service/SpeechService';
import imageTransferService from '../service/ImageTransferService';
import { CodexLocalVideo } from '../component/CodexLocalVideo';
import taskNotificationService from '../service/TaskNotificationService';
import notificationNavigationService from '../service/NotificationNavigationService';
import codexUiStateStore, { CodexReceiptRef, CodexUiState } from '../service/CodexUiStateStore';
import publicPairingService from '../service/PublicPairingService';
import { ChatImageViewer, CodexImagePresentation } from '../component/ChatImageViewer';
import { CodexMarkdownView, CodexStreamingMarkdown } from '../component/CodexMarkdownView';
import { ChatCopySelection } from '../component/ChatCopySelection';
import { CodexQueueEditor } from '../component/CodexQueueEditor';
import { codexIconTint } from '../component/CodexIconTint';
import { CodexDisclosureChevron, CodexExecutionRow, CODEX_EXECUTION_DETAIL_LINE,
  CODEX_EXECUTION_DETAIL_SURFACE } from '../component/CodexExecutionRow';
import { CodexMotionOrigin, codexMotionOriginAt, codexFoldTiming, codexFoldTransition,
  codexPressTiming, codexPopupTransition, codexViewerTransition, codexViewerMaskTransition,
  codexConfirmationTransition, codexComposerAttachmentTransition, codexReadingTiming, codexReadingBarTransition,
  codexMessageArrivalTiming, CODEX_MESSAGE_ARRIVAL_PAINT_MS, CODEX_MESSAGE_ARRIVAL_MAX_WAIT_MS
} from '../component/CodexChatMotion';
import { CodexQuestionCard } from '../component/CodexQuestionCard';
import { CODEX_NATIVE_QUESTION_PREFIX, CODEX_QUESTION_METHOD,
  CodexInputAnswer, CodexInputOption, CodexInputQuestion, CodexQuestionCardState } from '../model/CodexQuestionFlow';
import { formatCodexMessageForDisplay } from '../model/CodexMarkdown';
import { CODEX_DESKTOP_PREVIEW_KEY, CodexTimelineRow, CodexTimelineText, CodexTurnArtifact,
  applyCodexDesktopPreview, buildCodexTimeline, codexBetweenSteps,
  codexTimelineGroupMembership, codexTimelineLiveReplyVisible, decorateCodexReadingRows, updateCodexTimelineLiveText,
  codexTimelineIndexOf, codexTimelineItemIndex, reconcileCodexSnapshotOrder, isQueuedCodexPrompt, CodexHistoryWindow,
  CodexMessageIndex, CodexArchiveWindow, isCodexArchivableCommand, isSettledCodexTurn, removeShadowedCodexCommands,
  resolveCodexTimelineProcess } from '../model/CodexTimeline';
import { CodexTimelineDataSource } from '../model/CodexTimelineDataSource';
import { CodexEdgeProjection, CodexTimelineEdges } from '../model/CodexTimelineEdges';
import { CodexCommandArchive, CodexCommandFoldPose, CODEX_COMMAND_ROW_GAP, CODEX_COMMAND_FOLD_MS,
  CODEX_COMMAND_FOLD_FRAME_MS,
  canPreviewCodexCommand, planCodexCommandFold, CodexCommandLookup } from '../model/CodexCommandArchive';
import { CodexSourceViewer } from '../component/CodexSourceViewer';
import { CodexAttachmentViewer } from '../component/CodexAttachmentViewer';
import { CodexAttachmentChip } from '../component/CodexAttachmentChip';
import { CodexComputerLoad, CodexTaskMetricsFooter } from '../component/CodexMetricsView';
import { NativeQueueControl } from '../component/NativeQueueControl';
import { NativeSelection, NativeSettingsView, NativeTurnDraft, nativeSpeedKey, readNativeDrafts } from '../model/NativeQueueSettings';
import { CodexActivityDetailPanel } from '../component/CodexActivityDetailPanel';
import { CodexVisualizationViewer } from '../component/CodexVisualizationViewer';
import { ConnectionLogViewer } from '../component/ConnectionLogViewer';
import { CodexSourcePreview, makeCodexSourcePreview } from '../model/CodexSourcePreview';
import codexResourceService from '../service/CodexResourceService';
import { WebRtcHost } from '../component/WebRtcHost';
import { StudioAttachment, StudioOutline, studioOutline, studioQuoteDraft } from '../model/CodexStudioOutline';
import { WorkspaceEvent, workspaceFeed, workspacePending } from '../model/CodexWorkspace';
import { CodexHistoryShelf, CodexNewMessagePill } from '../component/CodexHistoryShelf';
import { CodexProcessingIndicator } from '../component/CodexProcessingIndicator';
import { CodexSubmitIsland } from '../component/CodexSubmitIsland';
import { CodexSubmitFlow, CodexSubmitSignal, IslandEntry, submitNeedsPanel } from '../model/CodexSubmitMotion';
import { IslandQueueContext, nativeIslandAction, projectIsland, islandEntryFor } from '../model/CodexIslandQueue';
import { CodexQueueDragList } from '../component/CodexQueueDragList';
import { movableQueue, movedIds } from '../model/CodexQueueOrder';
import { CodexTurnProgress } from '../component/CodexTurnProgress';
import { CodexInlinePreview, CodexTranscriptCard, CodexTranscriptFrame } from '../component/CodexTranscriptCard';
import { codexThumbnails } from '../service/CodexThumbnailStore';
import { CodexContextRepair } from '../service/CodexContextRepair';
import { CODEX_IMAGE_LIMIT, CODEX_IMAGE_BYTES, CodexComposerDraft, CodexComposerDrafts,
  CodexComposerImage } from '../model/CodexComposerDrafts';
import { CodexImageUploads } from '../service/CodexImageUploads';
import sharedImageInbox from '../service/SharedImageInbox';
import { transcriptActivityTitle, transcriptActivityState, transcriptThumbnail, transcriptWebResources,
  transcriptTurnItems, transcriptTurnStart } from '../model/CodexTranscript';
import { CodexConnectionPill } from '../component/CodexConnectionPill';
import { DeepSeekWorkspace } from '../component/DeepSeekWorkspace';
import { CODEX_CONNECTION_PILL_HEIGHT, CODEX_CONNECTION_PILL_WIDTH, codexConnectionMotion } from '../model/CodexConnectionMotion';
import { codexHistoryAnchorCorrection, codexHistorySeam } from '../model/CodexHistoryMotion';

const CODEX_USER_BUBBLE_HORIZONTAL_PADDING: number = 14;

class WorkspaceProject {
  latest: number = 0;
  tasks: CodexTask[] = [];
  path: string = '';
  constructor(path: string) { this.path = path; }
}

enum VoiceGestureAction {
  Keep,
  Send,
  Edit
}

class PopupVisibilityEvent {
  isVisible: boolean = false;
}

interface PendingQueueControl {
  requestId: string;
  queueId: string;
  threadId: string;
  action: string;
  timer: number;
}

class PendingCodexSend {
  requestId: string = '';
  threadId: string = '';
  text: string = '';
  images: CodexComposerImage[] = [];
  submitMode: string = '';
  model: string = '';
  effort: string = '';
  permissionMode: string = '';
  serviceTier: string = '';
  deliveryMode: string = '';
  startedAt: number = 0;
  attempt: number = 0;
  retryable: boolean = false;
  failureReason: string = '';
  timer: number = -1;
  verificationRequested: boolean = false;
  restored: boolean = false;
  awaitingAck: boolean = false;
  onlineMs: number = 0;
  sampleAt: number = -1;
  clockGeneration: number = 0;
  feedbackSuperseded: boolean = false;
}

class PageRemoteListener implements RemoteClientListener {
  private connectionCallback: (isConnected: boolean, message: string) => void;
  private acknowledgeCallback: (messageId: string, operation: string, message: string) => void;
  private errorCallback: (message: string, messageId?: string, operation?: string) => void;
  private snapshotCallback: (snapshot: CodexSnapshot) => void;
  private threadCallback: (detail: CodexThreadDetail, requestId: string) => void;
  private resourceCallback: (resource: CodexResourcePayload) => void;
  private eventCallback: (event: string, threadId: string, eventId: string, live: boolean) => void;
  private queueSnapshotCallback: (items: CodexQueueItem[]) => void;
  private queueEventCallback: (item: CodexQueueItem) => void;
  private approvalCallback: (approval: CodexApprovalRequest) => void;
  private approvalSnapshotCallback: (approvals: CodexApprovalRequest[], available: boolean, native: boolean, nativeState: string) => void;
  private approvalResolvedCallback: (approvalId: string) => void;
  private createdCallback: (threadId: string, requestId: string) => void;
  private gatewaySequenceCallback: (lastReceivedSeq: number) => void;
  private gatewayCryptoCallback: (sendCounter: number, peerCounter: number,
    peerCountersJson: string) => void;
  private gatewayDevicesCallback: (devices: GatewayPeerDevice[], selectedDeviceId: string) => void;
  private gatewayIdentityCallback: (privateKey: string, publicKey: string,
    peerKeysJson: string, sessionToken: string, deviceCredential: string) => void;
  private lanEndpointCallback: (host: string, port: number) => void;
  private gatewayMoveCallback: (config: PairingConfig, nextUrl: string) => boolean;

  constructor(connectionCallback: (isConnected: boolean, message: string) => void,
    acknowledgeCallback: (messageId: string, operation: string, message: string) => void,
    errorCallback: (message: string, messageId?: string, operation?: string) => void,
    snapshotCallback: (snapshot: CodexSnapshot) => void,
    threadCallback: (detail: CodexThreadDetail, requestId: string) => void,
    resourceCallback: (resource: CodexResourcePayload) => void,
    eventCallback: (event: string, threadId: string, eventId: string, live: boolean) => void,
    queueSnapshotCallback: (items: CodexQueueItem[]) => void,
    queueEventCallback: (item: CodexQueueItem) => void,
    approvalCallback: (approval: CodexApprovalRequest) => void,
    approvalSnapshotCallback: (approvals: CodexApprovalRequest[], available: boolean, native: boolean, nativeState: string) => void,
    approvalResolvedCallback: (approvalId: string) => void,
    createdCallback: (threadId: string, requestId: string) => void,
    gatewaySequenceCallback: (lastReceivedSeq: number) => void,
    gatewayCryptoCallback: (sendCounter: number, peerCounter: number,
      peerCountersJson: string) => void,
    gatewayDevicesCallback: (devices: GatewayPeerDevice[], selectedDeviceId: string) => void,
    gatewayIdentityCallback: (privateKey: string, publicKey: string,
      peerKeysJson: string, sessionToken: string, deviceCredential: string) => void,
    lanEndpointCallback: (host: string, port: number) => void,
    gatewayMoveCallback: (config: PairingConfig, nextUrl: string) => boolean) {
    this.connectionCallback = connectionCallback;
    this.acknowledgeCallback = acknowledgeCallback;
    this.errorCallback = errorCallback;
    this.snapshotCallback = snapshotCallback;
    this.threadCallback = threadCallback;
    this.resourceCallback = resourceCallback;
    this.eventCallback = eventCallback;
    this.queueSnapshotCallback = queueSnapshotCallback;
    this.queueEventCallback = queueEventCallback;
    this.approvalCallback = approvalCallback;
    this.approvalSnapshotCallback = approvalSnapshotCallback;
    this.approvalResolvedCallback = approvalResolvedCallback;
    this.createdCallback = createdCallback;
    this.gatewaySequenceCallback = gatewaySequenceCallback;
    this.gatewayCryptoCallback = gatewayCryptoCallback;
    this.gatewayDevicesCallback = gatewayDevicesCallback;
    this.gatewayIdentityCallback = gatewayIdentityCallback;
    this.lanEndpointCallback = lanEndpointCallback;
    this.gatewayMoveCallback = gatewayMoveCallback;
  }

  onConnectionChanged(isConnected: boolean, message: string): void {
    this.connectionCallback(isConnected, message);
  }

  onLanEndpointChanged(host: string, port: number): void {
    this.lanEndpointCallback(host, port);
  }

  onGatewayMove(config: PairingConfig, nextUrl: string): boolean {
    return this.gatewayMoveCallback(config, nextUrl);
  }

  onAcknowledged(messageId: string, operation: string, message: string): void {
    this.acknowledgeCallback(messageId, operation, message);
  }

  onError(message: string, messageId?: string, operation?: string): void {
    this.errorCallback(message, messageId, operation);
  }

  onCodexSnapshot(snapshot: CodexSnapshot): void {
    this.snapshotCallback(snapshot);
  }

  onCodexThread(detail: CodexThreadDetail, requestId: string): void {
    this.threadCallback(detail, requestId);
  }

  onCodexResource(resource: CodexResourcePayload): void {
    this.resourceCallback(resource);
  }

  onCodexEvent(event: string, threadId: string, eventId: string, live: boolean): void {
    this.eventCallback(event, threadId, eventId, live);
  }

  onCodexQueueSnapshot(items: CodexQueueItem[]): void {
    this.queueSnapshotCallback(items);
  }

  onCodexQueueEvent(item: CodexQueueItem): void {
    this.queueEventCallback(item);
  }

  onCodexApproval(approval: CodexApprovalRequest): void {
    this.approvalCallback(approval);
  }

  onCodexApprovalSnapshot(approvals: CodexApprovalRequest[], available: boolean, native: boolean = false,
    nativeState: string = 'enabled'): void {
    this.approvalSnapshotCallback(approvals, available, native, nativeState);
  }

  onCodexApprovalResolved(approvalId: string): void {
    this.approvalResolvedCallback(approvalId);
  }

  onCodexCreated(threadId: string, requestId: string): void {
    this.createdCallback(threadId, requestId);
  }

  onGatewaySequence(lastReceivedSeq: number): void {
    this.gatewaySequenceCallback(lastReceivedSeq);
  }

  onGatewayCryptoCounters(sendCounter: number, peerCounter: number,
    peerCountersJson: string): void {
    this.gatewayCryptoCallback(sendCounter, peerCounter, peerCountersJson);
  }

  onGatewayDevices(devices: GatewayPeerDevice[], selectedDeviceId: string): void {
    this.gatewayDevicesCallback(devices, selectedDeviceId);
  }

  onGatewayIdentity(privateKey: string, publicKey: string, peerKeysJson: string,
    sessionToken: string, deviceCredential: string): void {
    this.gatewayIdentityCallback(privateKey, publicKey, peerKeysJson, sessionToken,
      deviceCredential);
  }
}

class PageSpeechListener implements SpeechListener {
  private stateCallback: (isListening: boolean, message: string) => void;
  private resultCallback: (text: string, isFinal: boolean) => void;
  private errorCallback: (message: string) => void;

  constructor(stateCallback: (isListening: boolean, message: string) => void,
    resultCallback: (text: string, isFinal: boolean) => void, errorCallback: (message: string) => void) {
    this.stateCallback = stateCallback;
    this.resultCallback = resultCallback;
    this.errorCallback = errorCallback;
  }

  onStateChanged(isListening: boolean, message: string): void {
    this.stateCallback(isListening, message);
  }

  onResult(text: string, isFinal: boolean): void {
    this.resultCallback(text, isFinal);
  }

  onError(message: string): void {
    this.errorCallback(message);
  }
}

@Entry
@Component
struct Index {
  @State host: string = '';
  @State portText: string = '8765';
  @State token: string = '';
  @State connectionMode: string = 'lan';
  @State activeConnectionTransport: string = '';
  @State private connectionPhase: string = 'offline';
  private gatewayUrl: string = '';
  private gatewayToken: string = '';
  private gatewayPairingId: string = '';
  private phoneDeviceId: string = '';
  private gatewayLastReceivedSeq: number = 0;
  private gatewaySendCounter: number = 0;
  private gatewayPeerCounter: number = 0;
  private gatewayPeerCountersJson: string = '{}';
  private gatewayPrivateKey: string = '';
  private gatewayPublicKey: string = '';
  private gatewayPeerPublicKeysJson: string = '{}';
  @State gatewayVerifiedPeerKeysJson: string = '{}';
  private gatewaySessionToken: string = '';
  private gatewayDeviceCredential: string = '';
  @State gatewayBridgeDevices: GatewayPeerDevice[] = [];
  @State selectedGatewayBridgeId: string = '';
  @State gatewayDeviceName: string = '';
  @State gatewayRevokeConfirm: boolean = false;
  @State gatewayChangeBusy: boolean = false;
  @State gatewaySwitchConfirmId: string = '';
  @State draft: string = '';
  @State isConnected: boolean = false;
  @State isPairingExpanded: boolean = false;
  @State isPairingOverlayMounted: boolean = false;
  @State pairingPanelOffsetX: number = 0;
  @State pairingPanelOffsetY: number = 0;
  @State pairingPanelHeight: number = 320;
  @State discoveredComputers: DiscoveredComputer[] = [];
  @State selectedComputerKey: string = '';
  @State pairingCode: string = '';
  @State isDiscoveringComputers: boolean = false;
  @State isPairingWithCode: boolean = false;
  @State pairingNetworkMode: string = 'lan';
  @State publicPairingCode: string = '';
  @State publicPairingStatus: string = '在电脑端生成公网配对码后，手机扫码或手动输入';
  @State publicPairingConfirmed: boolean = false;
  @State publicPairingVerification: string = '';
  @State isPublicPairing: boolean = false;
  @State pairingDiscoveryMessage: string = '正在查找同一局域网内的电脑…';
  @State showManualPairing: boolean = false;
  @State submitMode: string = 'ctrl_enter';
  @State statusText: string = '请先与电脑配对';
  @State statusIsError: boolean = false;
  @State appVersionName: string = '2.1.45';
  @State appVersionCode: number = 2104500;
  @State isReleaseNotesExpanded: boolean = false;
  @State lastAction: string = '';
  @State isVoicePressing: boolean = false;
  @State mainSection: string = 'codex';
  @State private workspaceSection: string = 'recent';
  @State private workspaceFilter: string = 'all';
  @State private workspaceSearchOpen: boolean = false;
  @State private workspaceProjects: string[] = [];
  @State private reviewTab: string = 'chat';
  @State private reviewExpanded: string = '';
  @State @Watch('resetCodexImmersion') private taskEngine: string = 'codex';
  @StorageProp('starlyDeepSeekLabActive') @Watch('activateDeepSeekLab') deepSeekLabActive: boolean = false;
  @State mainSectionDragOffset: number = 0;
  @State mainSectionViewportWidth: number = 360;
  @State mainSectionTabsViewportWidth: number = 360;
  @State layoutViewportWidth: number = 360;
  @State layoutViewportHeight: number = 720;
  @State codexAvailable: boolean = false;
  @State codexError: string = '';
  @State codexQuota: CodexQuota = new CodexQuota();
  @State codexTasks: CodexTask[] = [];
  @State codexModels: CodexModelOption[] = [];
  @State codexRelativeTimeNow: number = Date.now();
  @State codexMetrics: CodexMetrics = new CodexMetrics();
  @State codexMetricsReceivedAt: number = 0;
  @State codexMetricsScope: string = '';
  @State codexInitialSyncPending: boolean = true;
  private pendingNotificationThreadId: string = '';
  private pendingNotificationQuestionId: string = '';
  private requestedQuestionId: string = '';
  private requestedQuestionThread: string = '';
  @State codexSearchText: string = '';
  @State selectedCodexProject: string = '';
  @State codexHomeProjectsCollapsed: boolean = false;
  @State @Watch('syncCodexListRows') codexNewTaskMode: boolean = false;
  @State codexSettingsMenu: string = '';
  @State selectedCodexModel: string = '';
  @State selectedCodexEffort: string = 'medium';
  @State codexPermissionMode: string = 'default';
  @State selectedCodexServiceTier: string = '';
  @State codexDeliveryMode: string = 'background';
  @State experimentalWebRtcRead: boolean = false;
  @State @Watch('syncCodexListRows') codexDesktopStreamText: string = '';
  private codexDesktopPreviewExpiry: number = -1;
  @State desktopSubmitMode: string = 'enter';
  @State codexFullAccessConfirm: boolean = false;
  @State codexVoiceListening: boolean = false;
  @State keyboardInset: number = 0;
  @State showArchivedCodexTasks: boolean = false;
  @State codexArchivedTasksLoaded: boolean = false;
  @State pinnedCodexThreadIds: string[] = [];
  @State expandedCodexProjects: string[] = [];
  @State codexTaskMenuId: string = '';
  @State codexTaskRenameMode: boolean = false;
  @State codexTaskRenameText: string = '';
  @State codexTaskMenuX: number = 12;
  @State codexTaskMenuY: number = 120;
  @State codexTaskMenuExpanded: boolean = false;
  @State codexQueueItems: CodexQueueItem[] = [];
  private codexQueueSnapshotKnown: boolean = false;
  @State codexQueuePanelExpanded: boolean = false;
  @State private reorderLane: string = '';
  @State codexQueueMenuId: string = '';
  @State private queueEditing?: CodexQueueItem = undefined;
  @State private queueEditError: string = '';
  private queueEditComputer: string = '';
  @State chatMenuText: string = '';
  @State chatSelectionOpen: boolean = false;
  @State codexQueueRetryConfirmId: string = '';
  private codexQueueRetryConfirmTimer: number = -1;
  private codexQueueRetryReason: string = '';
  @State private pendingQueueControls: PendingQueueControl[] = [];
  @State codexQueueContinueItemId: string = '';
  @State codexQueueActionKind: string = '';
  private codexQueueContinueRequestId: string = '';
  private codexQueueContinueThreadId: string = '';
  private codexQueueContinueTimer: number = -1;
  @State codexQueueMenuX: number = 12;
  @State codexQueueMenuY: number = 120;
  @State codexQueueMenuExpanded: boolean = false;
  @State areCodexTasksExpanded: boolean = true;
  @State codexTaskDisplayLimit: number = 10;
  @State @Watch('resetCodexImmersion') selectedCodexTaskId: string = '';
  @State selectedCodexTitle: string = '';
  @State selectedCodexCwd: string = '';
  @State selectedCodexArchived: boolean = false;
  @State selectedCodexStatus: string = 'notLoaded';
  @State @Watch('syncCodexListRows') selectedCodexActiveTurnId: string = '';
  @State codexStatusDetailsVisible: boolean = false;
  @State codexStudioDrawer: boolean = false;
  @State codexStudioBrowseTasks: boolean = true;
  private studioOutlineSource: CodexMessage[] | null = null;
  private studioOutlineVersion: number = -1;
  private studioOutlineCache: StudioOutline = new StudioOutline();
  @State @Watch('syncCodexListRows') selectedCodexMessages: CodexMessage[] = [];
  @State codexDisplayedRows: CodexTimelineRow[] = [];
  private codexLiveRowPatched: boolean = false;
  @State private codexProgressOpen: boolean = false;
  @State private codexReplayRows: CodexMessage[] = [];
  private codexReplaySnapshot: CodexMessage[] = [];
  private codexReplayTurn: string = '';
  private codexReplayTimer: number = -1;
  private codexReplayScroller: Scroller = new Scroller();
  private codexReplayFollow: boolean = true;
  private codexTimelineDataSource: CodexTimelineDataSource = new CodexTimelineDataSource();
  // Keep incremental state local to this reader. An unproven edit always
  // falls back to the complete merge and timeline projection below.
  private codexTimelineEdges?: CodexTimelineEdges = new CodexTimelineEdges();
  private codexArchiveWindow?: CodexArchiveWindow;
  private codexCommandArchive: CodexCommandArchive = new CodexCommandArchive();
  private codexCommandArchiveTimer: number = -1;
  private codexCommandFoldTimer: number = -1;
  private codexCommandFoldAnimator: AnimatorResult | undefined = undefined;
  private codexCommandFoldProgress: number = 0;
  private codexCommandFoldSequence: number = 0;
  private codexCommandFoldNeedsFollow: boolean = false;
  private codexLiveFollowSmooth: boolean = false;
  private codexCommandViewportHeight: number = 0;
  private codexCommandViewportWidth: number = 0;
  @State codexCommandFold: CodexCommandFoldPose | undefined = undefined;
  @State codexCommandFoldHeight: number = 0;
  @State codexCommandFoldOpacity: number = 1;
  @State selectedCodexGoal: CodexGoal = new CodexGoal();
  @State codexGoalExpanded: boolean = false;
  @State codexGoalEditing: boolean = false;
  @State codexGoalObjectiveDraft: string = '';
  @State codexGoalBudgetDraft: string = '';
  @State codexGoalBusy: boolean = false;
  @State codexGoalFeedback: string = '';
  private codexGoalEditSource: CodexGoal = new CodexGoal();
  private codexGoalEditThreadId: string = '';
  private codexGoalPendingRequestId: string = '';
  private codexGoalPendingThreadId: string = '';
  private codexGoalPendingAction: string = '';
  private codexGoalActionTimer: number = -1;
  @State codexExpandedTurnItemIds: string[] = [];
  @State @Watch('syncCodexListRows') codexFocusReading: boolean = false;
  @State private codexFocusExpandedTurnItemIds: string[] = [];
  private codexFocusPreferenceEpoch: number = 0;
  @State @Watch('syncCodexReadingBars') private codexImmersive: boolean = false;
  @StorageProp('starlyAppForeground') @Watch('onCodexForegroundChange') private readingForeground: boolean = true;
  private readonly codexReadingBars: CodexReadingBars = new CodexReadingBars();
  private codexReadingDownAt: number = 0;
  private codexReadingWasFollowing: boolean = false;
  private codexReadingHadKeyboard: boolean = false;
  private codexReadingResizePending: boolean = false;
  private codexReadingAnchor: string = '';
  private codexReadingAnchorY: number | undefined = undefined;
  @State codexExpandedActivityIds: string[] = [];
  private codexRevealActivityId: string = '';
  private studioJumpGeneration: number = 0;
  private studioReadAnchor: string = '';
  private studioReadSlot: number = -1;
  @State private studioHighlight: string = '';
  @State private studioContextId: string = '';
  @State private studioContextLatest: boolean = false;
  private codexRevealActivityUntil: number = 0;
  @State private codexExpandedArtifactKeys: string[] = [];
  private codexFrozenTurnGroups: Map<string, string> = new Map<string, string>();
  @State pendingCodexThreadId: string = '';
  @State isCodexConversationOpen: boolean = false;
  @State codexConversationLimit: number = 5;
  @State codexDetailVersion: number = 0;
  @State codexDetailLoading: boolean = false;
  @State codexFirstPreview: string = '';
  private codexOpenStartedAt: number = 0;
  private codexPreviewMeasured: boolean = false;
  @State codexDetailSyncNotice: string = '';
  @State codexHistoryHasMore: boolean = false;
  @State codexHistoryLoadingOlder: boolean = false;
  @State private codexHistoryTopVisible: boolean = false;
  @State private codexHistoryPullArmed: boolean = false;
  @State private codexHistoryReadError: string = '';
  private codexHistoryRestoring: boolean = false;
  @State codexArrivingMessageIds: string[] = [];
  private codexMessageArrivalThreadId: string = '';
  private codexMessageArrivalTimer: number = -1;
  private codexMessageArrivalExpiry: number = -1;
  private codexMessageArrivalVisible: Set<string> = new Set<string>();
  private codexMessageArrivalEpoch: number = 0;
  @State codexHistoryFeedbackCount: number = 0;
  @State codexHistoryFeedbackDay: string = '';
  private codexHistoryFeedbackTimer: number = -1;
  private codexHistoryFeedbackTarget: string = '';
  private codexHistoryRequestId: string = '';
  private codexHistoryReadTarget: string = '';
  private codexFirstVisibleSlot: number = 0;
  private codexLastVisibleSlot: number = 0;
  private codexHistoryGestureAt: number = 0;
  private codexHistoryTouchId: number = -1;
  private codexHistoryTouchStartX: number = 0;
  private codexHistoryTouchStartY: number = 0;
  private codexHistoryPullEligible: boolean = false;
  private codexHistoryRequestedCursors: string[] = [];
  private codexHistoryBufferedMessages: CodexMessage[] = [];
  private codexContextRepair: CodexContextRepair = new CodexContextRepair(
    (): boolean => this.isConnected && this.codexHistoryReady && !this.codexHistoryLoadingOlder &&
      !this.codexHistoryRestoring && !this.codexChatJumping && this.codexHistoryTouchId < 0 &&
      !this.codexChatViewerKind && !this.codexFilePanelOpen && this.codexCommandFold === undefined,
    (rows: CodexMessage[], before: string): boolean => this.restoreCodexContext(rows, before));
  private codexHistoryDeadline: number = 0;
  private codexHistoryRequestTimer: number = -1;
  @State codexHistoryReady: boolean = false;
  private codexOpeningRecentWindow: boolean = false;
  private selectedCodexTimelineVersion: number = 0;
  private codexTimelineCacheLegacy: boolean = false;
  private codexHistoryExhausted: boolean = false;
  private codexHistoryCursor: string = '';
  @State codexChatPinnedToBottom: boolean = true;
  @State codexChatAwayFromEnd: boolean = false;
  private codexFollowVerifyTimer: number = -1;
  @State codexUnreadMessages: number = 0;
  @State codexCommand: string = '';
  private codexDraftKey: string = '';
  @State uploadProgress: Record<string, number> = {};
  @State nativeQueueImages: boolean = false;
  @State private nativeTurnDrafts: NativeTurnDraft[] = [];
  @State private nativeDraftsLoading: boolean = true;
  @State private nativeReviewRequest: number = 0;
  @State sharedUris: string[] = [];
  private imageUploads: CodexImageUploads = new CodexImageUploads(remoteInputClient, (): void => {
    this.refreshImageProgress();
  });
  private codexDrafts: CodexComposerDrafts = new CodexComposerDrafts(
    (images: CodexComposerImage[]): void => this.imageUploads.remove(images));
  @State private codexPredictionEnabled: boolean = false;
  @State private codexPredictionText: string = '';
  private predictionPreferenceEpoch: number = 0;
  private predictionGeneration: number = 0;
  private predictionKey: string = '';
  private predictionPending: string = '';
  private predictionRecoverThread: string = '';
  private predictionAttempts: Map<string, number> = new Map<string, number>();
  private predictionTurn: string = '';
  private predictionTimer: number = -1;
  @State codexComposerFeedback: string = '';
  @State codexComposerFeedbackThreadId: string = '';
  @State codexComposerFeedbackError: boolean = false;
  @State private submitNotice: CodexSubmitSignal = new CodexSubmitSignal();
  @State private submitLanded: number = 0;
  @State private islandCheck: string = '';
  @State private islandDetails: string = '';
  private islandCancelTarget: string = '';
  private islandExitTimer: number = -1;
  @State private islandExitRow: string = '';
  @State private islandExitHeight: number = 0;
  @State private islandExitOpacity: number = 1;
  private islandReadGeneration: number = 0;
  private submitLandedRequest: string = '';
  private submitFlow: CodexSubmitFlow | undefined = undefined;
  private codexReceiptLimitReached: boolean = false;
  private codexComposerReceiptId: string = '';
  @State codexAttachmentPressed: boolean = false;
  @State codexSendPressed: boolean = false;
  @State codexComposerConfirmed: boolean = false;
  private codexComposerConfirmationTimer: number = -1;
  @State codexImages: CodexComposerImage[] = [];
  @State composerVideoVisible: boolean = false;
  @State composerVideoUri: string = '';
  @State codexImagePresentation: CodexImagePresentation = new CodexImagePresentation();
  private codexChatViewerId: number = -1;
  private codexChatViewerEpoch: number = 0;
  private codexChatViewerKind: string = '';
  private codexViewerFollowThread: string = '';
  @State codexFilePanelOpen: boolean = false;
  private codexFilePanelThread: string = '';
  @State codexReaderResource: CodexResource | undefined = undefined;
  @State codexReaderInstance: number = 0;
  @State codexReaderExpanded: boolean = false;
  private codexResourceExplicitSave: boolean = false;
  @State codexFilePanelName: string = '';
  @State codexFilePanelPreview: CodexSourcePreview = new CodexSourcePreview();
  private codexFilePanelPayload?: CodexResourcePayload;
  private codexFilePanelText: string = '';
  private codexFilePanelOrigin?: CodexMotionOrigin;
  private connectionLogViewer: CustomDialogController | undefined = undefined;
  @State codexImagePicking: boolean = false;
  private codexImageGeneration: number = 0;
  @State codexResourceDownloadingId: string = '';
  @State codexVisualizationId: string = '';
  @State codexVisualizationFragment: string = '';
  private codexResourceRequestId: string = '';
  private codexResourceRequestThreadId: string = '';
  private codexResourceRequestVersion: string = '';
  private codexResourceRequestLine: number = 0;
  private codexResourceMotionOrigin: CodexMotionOrigin | undefined = undefined;
  private codexResourcePreviewImage: boolean = false;
  private codexResourcePreviewVisualization: boolean = false;
  private codexResourceVisualizationFullscreen: boolean = false;
  private codexImageGalleryResources: CodexResource[] = [];
  private codexImageGalleryIndex: number = 0;
  private codexImageGalleryPendingIndex: number = 0;
  private codexResourceRequestTimer: number = -1;
  @State codexLoading: boolean = false;
  @State approvalId: string = '';
  @State approvalKind: string = '';
  @State approvalCommand: string = '';
  @State approvalCwd: string = '';
  @State approvalReason: string = '';
  @State approvalPermissions: string = '';
  @State approvalRiskReason: string = '';
  @State approvalHighRisk: boolean = false;
  @State approvalSecondConfirm: boolean = false;
  @State approvalQueue: CodexApprovalRequest[] = [];
  @State approvalSubmitting: boolean = false;
  @State approvalUncertain: boolean = false;
  @State approvalAvailable: boolean = false;
  @State approvalOverlayVisible: boolean = false;
  @State approvalAnswers: CodexInputAnswer[] = [];
  @State codexQuestionCards: CodexQuestionCardState[] = [];
  @State nativeQuestionAvailable: boolean = false;
  @State nativeQuestionSource: string = '';
  @State phoneWaitMinutes: number = 2;
  private phoneWaitEdited: boolean = false;
  private codexQuestionTimers: Map<string, number> = new Map<string, number>();
  @State voiceGestureAction: VoiceGestureAction = VoiceGestureAction.Keep;
  private voiceStartX: number = 0;
  private voiceStartY: number = 0;
  private voicePressSequence: number = 0;
  private pendingVoiceSend: boolean = false;
  private codexVoiceTarget: boolean = false;
  private lastCodexTaskTapId: string = '';
  private lastCodexTaskTapAt: number = 0;
  private codexAutoRefreshTimer: number = -1;
  private codexAutoRefreshInFlight: boolean = false;
  private codexReconcileTick: number = 0;
  private codexLastLiveUpdate: number = 0;
  @State private pendingDraftSendId: string = '';
  private pendingDraftText: string = '';
  private pendingDraftTimer: number = -1;
  private pendingCodexSends: Map<string, PendingCodexSend> = new Map<string, PendingCodexSend>();
  private transcriptKernel: NativeHistory = new NativeHistory((): string[] => {
    const ids: string[] = [];
    this.pendingCodexSends.forEach((_send: PendingCodexSend, id: string): void => { ids.push('local-' + id); });
    for (const queue of this.codexQueueItems) {
      if (queue.threadId === this.selectedCodexTaskId) ids.push('local-' + queue.queueId);
    }
    return ids;
  });
  private receiptReadFailed: boolean = false;
  @State pendingCodexCreateId: string = '';
  private pendingCodexCreateText: string = '';
  private pendingCodexCreateKey: string = '';
  private pendingCodexCreateImages: CodexComposerImage[] = [];
  private pendingCodexCreateTimer: number = -1;
  private codexDetailRetryTimer: number = -1;
  private codexDetailWatchdogTimer: number = -1;
  private codexLocalPreviewId: string = '';
  private codexDetailRetryCount: number = 0;
  private codexDetailRequestToken: number = 0;
  private codexDetailRequestPending: boolean = false;
  private codexDetailPendingRequestId: string = '';
  private selectedCodexUpdatedAt: number = 0;
  private codexResolvedStatuses: Map<string, string> = new Map<string, string>();
  private workspaceScroller: Scroller = new Scroller();
  private codexChatScroller: Scroller = new Scroller();
  private codexChatScrollTimer: number = -1;
  @State @Watch('syncCodexListRows') codexChatUserBrowsing: boolean = false;
  @State codexChatJumping: boolean = false;
  private codexChatJumpTimer: number = -1;
  private mainSectionAnimating: boolean = false;
  private isCodexDetailTouching: boolean = false;
  private isMainSectionSwipeBlocked: boolean = false;
  private pairingOverlayShowTimer: number = -1;
  private pairingPanelDragStartX: number = 0;
  private pairingPanelDragStartY: number = 0;
  private closePairingAfterConnect: boolean = false;
  private approvalSecondConfirmTimer: number = -1;
  private approvalDecisionTimer: number = -1;
  private approvalPendingRequestId: string = '';
  private approvalPendingApprovalId: string = '';
  private approvalUncertainIds: Set<string> = new Set<string>();
  private dismissedApprovalIds: Set<string> = new Set<string>();
  private codexUiStateSaveTimer: number = -1;
  private codexProjectPreferenceEpoch: number = 0;
  private gatewaySwitchConfirmTimer: number = -1;
  private keyboardChatScrollTimer: number = -1;
  private codexTaskMenuAnimationTimer: number = -1;
  private codexQueueMenuAnimationTimer: number = -1;
  private keyboardHeightListener: ((height: number) => void) | null = null;
  private lastKeyboardHiddenAt: number = 0;
  private keyboardDismissRequested: boolean = false;
  private codexUiComputerKey: string = 'unpaired';
  private codexComputerSwitchGeneration: number = 0;
  private codexComputerSwitching: boolean = false;
  private restoredCodexTaskId: string = '';
  private codexCacheRestored: boolean = false;
  private codexThreadCaches: Record<string, string> = {};
  private codexSyncSession: string = '';
  private codexSyncRevisions: Map<string, number> = new Map<string, number>();
  private codexLastSeenMessageIds: Record<string, string> = {};
  @State codexUnreadCounts: Record<string, number> = {};
  private submitTabsController: TabsController = new TabsController();
  private voiceRestEffect = new hdsEffect.HdsEffectBuilder()
    .pressShadow(hdsEffect.PressShadowType.BLEND_GRADIENT)
    .pointLight({
      sourceType: hdsEffect.PointLightSourceType.SOFT,
      illuminatedType: hdsEffect.PointLightIlluminatedType.DEFAULT_FEATHERING_BORDER,
      options: { color: '#FFFFFFFF', intensity: 0.52, height: 42, bloom: 0.28 }
    })
    .buildEffect();
  private voiceActiveEffect = new hdsEffect.HdsEffectBuilder()
    .pressShadow(hdsEffect.PressShadowType.BLEND_GRADIENT)
    .pointLight({
      sourceType: hdsEffect.PointLightSourceType.BRIGHT,
      illuminatedType: hdsEffect.PointLightIlluminatedType.BORDER_CONTENT,
      options: { color: '#FFFFFFFF', intensity: 0.92, height: 64, bloom: 0.68 }
    })
    .buildEffect();
  private targetLightEffect = new hdsEffect.HdsEffectBuilder()
    .pointLight({
      sourceType: hdsEffect.PointLightSourceType.BRIGHT,
      illuminatedType: hdsEffect.PointLightIlluminatedType.BORDER_CONTENT,
      options: { color: '#FFFFFFFF', intensity: 0.88, height: 48, bloom: 0.72 }
    })
    .buildEffect();

  aboutToAppear(): void {
    this.submitFlow = new CodexSubmitFlow((signal: CodexSubmitSignal): void => {
      this.submitNotice = signal;
    });
    this.loadAppVersionInfo();
    this.activateDeepSeekLab();
    this.restoreCodexFocusReading();
    this.restoreCodexPredictionPreference();
    this.restoreCodexHomeProjects();
    codexUiStateStore.loadPhoneWait(this.getContext()).then((minutes: number): void => {
      if (this.phoneWaitEdited) return;
      this.phoneWaitMinutes = minutes;
      remoteInputClient.phoneWaitMinutes = minutes;
    }).catch((): void => {});
    codexUiStateStore.loadNativeDrafts(this.getContext()).then((value: string): void => {
      this.nativeTurnDrafts = readNativeDrafts(value);
      this.nativeDraftsLoading = false;
    }).catch((): void => { this.nativeDraftsLoading = false; });
    this.registerKeyboardHeightListener();
    notificationNavigationService.setListener((threadId: string, questionId: string): void => {
      this.handleNotificationTaskOpen(threadId, questionId);
    });
    remoteInputClient.setListener(new PageRemoteListener(
      (isConnected: boolean, message: string): void => {
        const wasConnected = this.isConnected;
        const oldTransport = this.activeConnectionTransport;
        this.isConnected = isConnected;
        this.activeConnectionTransport = remoteInputClient.getActiveTransport();
        const peerOffline = isConnected && this.activeConnectionTransport === 'gateway' &&
          !this.selectedGatewayDeviceOnline();
        this.syncCodexReceiptClocks(isConnected && !peerOffline && this.readingForeground,
          oldTransport !== this.activeConnectionTransport);
        if (!isConnected || peerOffline || oldTransport !== this.activeConnectionTransport) {
          this.submitFlow?.reset();
          this.codexMetricsReceivedAt = 0;
          this.codexQueueSnapshotKnown = false;
          this.clearQueueRetryConfirmation();
          this.nativeQueueImages = remoteInputClient.canSendNativeImages();
          if (this.codexImages.length) this.refreshImageProgress();
          if (this.codexPredictionEnabled) this.clearCodexPrediction(true);
          this.nativeQuestionAvailable = false;
          this.nativeQuestionSource = '';
          this.suspendApprovalInteraction();
          this.codexQuestionCards.forEach((card: CodexQuestionCardState): void => {
            if (card.phase === 'submitting') this.settleCodexQuestion(card.requestId, 'uncertain');
          });
        }
        this.connectionPhase = remoteInputClient.getConnectionPhase();
        this.statusText = message;
        this.statusIsError = false;
        if (isConnected && !peerOffline) {
          if (wasConnected && oldTransport === 'gateway' && this.activeConnectionTransport === 'lan') {
            this.resumeCodexLanReads();
          }
          this.openPendingNotificationTask();
          if (this.mainSection === 'codex') {
            this.codexInitialSyncPending = true;
            this.startCodexAutoRefresh();
            if ((!wasConnected || oldTransport !== this.activeConnectionTransport) &&
              this.shouldPollSelectedCodexDetail()) {
              const reconnectThreadId = this.selectedCodexTaskId;
              const reconnectToken = this.codexDetailRequestToken;
              setTimeout((): void => {
                if (this.isConnected && this.mainSection === 'codex' &&
                  this.codexDetailRequestToken === reconnectToken &&
                  this.shouldPollSelectedCodexDetail() &&
                  this.selectedCodexTaskId === reconnectThreadId) {
                  this.requestSelectedCodexThread(true, true);
                }
              }, 350);
            }
          }
          this.codexContextRepair.setConnected(true);
          if (this.closePairingAfterConnect) {
            this.closePairingAfterConnect = false;
            this.closePairingPanel();
          }
        } else {
          this.codexContextRepair.setConnected(false);
          this.codexInitialSyncPending = false;
          this.codexLoading = false;
          this.codexDetailLoading = false;
          this.codexDetailRetryCount = 0;
          this.codexDesktopStreamText = '';
          this.stopCodexAutoRefresh();
          this.clearCodexDetailTimers();
          if (!this.commitPartialCodexHistory()) this.clearCodexHistoryRequest();
          this.clearCodexResourceRequest();
        }
      },
      (messageId: string, operation: string, message: string): void => {
        if (operation === 'codex_queue_cancel' || operation === 'codex_queue_retry' ||
          operation === 'codex_queue_edit' || operation === 'codex_queue_reorder') {
          this.finishQueueControl(messageId, message, false);
          return;
        }
        if (this.isCodexSendOperation(operation)) {
          // An earlier queue event may already have settled this ID. A late
          // transport ACK must not replace a failure, cancellation or prompt.
          const pending = this.pendingCodexSends.get(messageId);
          if (!pending) return;
          const selected = !this.codexNewTaskMode && pending.threadId === this.selectedCodexTaskId;
          if (selected) this.updatePendingCodexMessage(messageId, 'sent');
          this.clearAcknowledgedCodexComposer(messageId);
          if (!selected) return;
          this.lastAction = message;
          this.statusText = '电脑已收到指令';
          this.statusIsError = false;
          return;
        }
        this.lastAction = message;
        if (operation === 'codex_queue_continue' || operation === 'codex_queue_steer') {
          this.finishCodexQueueContinueRequest(messageId, message, false);
          return;
        }
        if (operation === 'codex_user_input' && this.settleCodexQuestion(messageId, 'answered')) return;
        if ((operation === 'codex_approval_decision' || operation === 'codex_user_input') &&
          messageId === this.approvalPendingRequestId) {
          this.finishApproval(this.approvalPendingApprovalId, true);
          this.statusText = operation === 'codex_user_input' ?
            '回答已提交到 Codex，请查看任务结果' : '审批决定已提交到 Codex，请查看任务结果';
          this.statusIsError = false;
          return;
        }
        if (operation === 'input') {
          if (!messageId || messageId !== this.pendingDraftSendId) return;
          if (this.draft === this.pendingDraftText) this.draft = '';
          this.finishDraftSend();
          this.statusText = '电脑已收到文字';
        }
        this.statusIsError = false;
      },
      (message: string, messageId?: string, operation?: string): void => {
        if (operation === 'codex_queue_cancel' || operation === 'codex_queue_retry' ||
          (messageId && this.pendingQueueControls.some((action: PendingQueueControl): boolean => action.requestId === messageId))) {
          this.finishQueueControl(messageId ?? '', message, true);
          return;
        }
        if (operation === 'codex_queue_continue' || operation === 'codex_queue_steer') {
          this.finishCodexQueueContinueRequest(messageId ?? '', message, true);
          return;
        }
        if (messageId && messageId === this.pendingCodexCreateId) {
          this.finishCodexCreate();
          this.codexCreateFeedback(message, true);
          return;
        }
        if (operation === 'codex_user_input' && messageId !== undefined &&
          this.settleCodexQuestion(messageId, 'uncertain')) return;
        if ((operation === 'codex_approval_decision' || operation === 'codex_user_input') &&
          messageId === this.approvalPendingRequestId) {
          this.markApprovalDecisionUncertain();
          this.statusText = message;
          this.statusIsError = true;
          return;
        }
        if (operation === 'codex_goal_update') {
          if (messageId === this.codexGoalPendingRequestId) {
            this.finishCodexGoalRequest();
            this.codexGoalFeedback = message;
          }
          this.statusText = message;
          this.statusIsError = true;
          return;
        }
        if (operation === 'codex_thread_request' && messageId?.startsWith('context-')) {
          this.codexContextRepair.fail(messageId);
          return;
        }
        const isCodexDetailError = operation === 'codex_thread_request' &&
          messageId !== undefined && messageId.length > 0 &&
          messageId === this.codexDetailPendingRequestId;
        const shouldRetryCodexDetail = isCodexDetailError &&
          this.selectedCodexTaskId.length > 0 && this.mainSection === 'codex';
        if (operation === 'codex_thread_request' && !isCodexDetailError &&
          (!messageId || messageId !== this.codexHistoryRequestId)) return;
        if (operation === 'codex_resource_request' && messageId !== this.codexResourceRequestId) return;
        if (messageId && this.isCodexSendOperation(operation ?? '')) {
          const pending = this.pendingCodexSends.get(messageId);
          if (!pending) return;
          if (!pending.feedbackSuperseded && !this.codexNewTaskMode && this.selectedCodexTaskId === pending.threadId) {
            this.statusText = message;
            this.statusIsError = true;
          }
          if (message.includes('预上传图片') || message.includes('预上传文件')) this.imageUploads.invalidate(pending.images);
          if (pending.deliveryMode === 'native_queue') {
            pending.failureReason = message;
            if (!pending.feedbackSuperseded) this.setCodexComposerFeedback(pending.threadId,
              '正在核对原指令，不会重发。' + message);
          } else {
            this.markCodexSendRetryable(messageId, message);
          }
          return;
        }
        this.statusText = message;
        this.statusIsError = true;
        if (operation === 'codex_resource_request') {
          if (messageId === this.codexResourceRequestId) {
            this.clearCodexResourceRequest();
            try { this.getUIContext().getPromptAction().showToast({ message: message }); } catch (_toastError) {}
          }
          return;
        }
        if (operation === 'codex_thread_request' && messageId === this.codexHistoryRequestId &&
          this.codexHistoryRequestId.length > 0) {
          this.reportCodexHistoryReadFailure('历史记录读取失败，请重试');
          return;
        }
        if (operation === 'codex_thread_request' && !isCodexDetailError) return;
        if (messageId && messageId === this.pendingDraftSendId) {
          this.finishDraftSend();
        }
        // A list/rename/connection error says nothing about a different
        // command's delivery or an outstanding conversation request.
        if (!isCodexDetailError) {
          if (operation === 'codex_snapshot_request') {
            this.codexInitialSyncPending = false;
            this.codexError = message;
            if (!this.codexDetailRequestPending) this.codexLoading = false;
          }
          return;
        }
        this.clearCodexDetailTimers();
        this.codexDetailLoading = false;
        this.codexLoading = false;
        if (shouldRetryCodexDetail) {
          this.scheduleCodexDetailRetry(this.selectedCodexTaskId, 450);
        }
      },
      (snapshot: CodexSnapshot): void => {
        this.nativeQueueImages = remoteInputClient.canSendNativeImages();
        if (this.codexComputerSwitching) return;
        if (this.codexImages.length) {
          if (this.codexImages.some((image: CodexComposerImage): boolean => !!image.fileName)) {
            this.imageUploads.resumeBatch(this.codexImages);
          }
          this.refreshImageProgress();
        }
        if (snapshot.section === 'catalog') {
          if (snapshot.modelsUpdated && snapshot.models.length > 0) this.codexModels = snapshot.models;
          if (snapshot.quotaUpdated) this.codexQuota = snapshot.quota;
          this.scheduleCodexUiStateSave();
          return;
        }
        this.codexAvailable = snapshot.available;
        this.codexError = snapshot.error || snapshot.warning;
        if (!snapshot.available) {
          // A failed fetch is not an authoritative empty task list. Preserve
          // the cache, selected conversation and models for recovery/retry.
          this.codexError = snapshot.error || '任务同步失败，请检查电脑端 Codex 后重试';
          this.codexLoading = false;
          this.codexInitialSyncPending = false;
          return;
        }
        const wasCacheRestored = this.codexCacheRestored;
        this.codexCacheRestored = false;
        this.codexInitialSyncPending = false;
        if (snapshot.modelsUpdated && snapshot.models.length > 0) {
          this.codexModels = snapshot.models;
          if (this.selectedCodexModel.length === 0 || !snapshot.models.some(
            (model: CodexModelOption): boolean => model.model === this.selectedCodexModel)) {
            const preferred = snapshot.models.find(
              (model: CodexModelOption): boolean => model.isDefault) ?? snapshot.models[0];
            this.selectedCodexModel = preferred.model;
            this.selectedCodexEffort = preferred.defaultReasoningEffort || 'medium';
            this.scheduleCodexUiStateSave();
          }
        }
        if (snapshot.quotaUpdated && !this.sameCodexQuota(this.codexQuota, snapshot.quota)) {
          this.codexQuota = snapshot.quota;
        }
        const mergedTasks = this.mergeCodexTaskStatuses(snapshot.threads);
        // Ordinary pushes only contain active threads. An explicit full
        // response (including an empty archive) is authoritative.
        if (this.showArchivedCodexTasks && !snapshot.includesArchived && this.codexArchivedTasksLoaded) {
          const incoming = new Set<string>(mergedTasks.map((task: CodexTask): string => task.id));
          this.codexTasks.forEach((task: CodexTask): void => {
            if (task.archived && !incoming.has(task.id)) mergedTasks.push(task);
          });
        }
        this.codexArchivedTasksLoaded = snapshot.includesArchived || mergedTasks.some(
          (task: CodexTask): boolean => task.archived);
        if (!this.sameCodexTasks(this.codexTasks, mergedTasks)) {
          this.codexTasks = mergedTasks;
        }
        if (this.selectedCodexProject.length > 0 &&
          this.selectedCodexProject !== '__starly_chats__' &&
          !this.codexProjects().includes(this.selectedCodexProject)) {
          this.selectedCodexProject = '';
          this.scheduleCodexUiStateSave();
        }
        for (let index = 0; index < mergedTasks.length; index += 1) {
          const task = mergedTasks[index];
          this.clearFinishedCodexActivity(task.id, task.status);
          if (task.id === this.selectedCodexTaskId) {
            const contentChanged = this.selectedCodexUpdatedAt > 0 &&
              task.updatedAt > this.selectedCodexUpdatedAt;
            this.selectedCodexUpdatedAt = task.updatedAt;
            this.selectedCodexStatus = this.resolvedCodexStatus(task.id, task.status);
            if (contentChanged && (this.isCodexConversationOpen || this.showInlineStudio())) {
              this.requestSelectedCodexThread();
            }
          }
        }
        this.codexLoading = false;
        // An in-flight snapshot may predate a just-created thread, or contain
        // only the first page. Never replace an explicitly opened conversation
        // just because it is absent from that list response.
        if (!this.codexNewTaskMode && !this.isCodexConversationOpen && !this.useTwoPaneCodexLayout() &&
          this.selectedCodexTaskId.length > 0 && !snapshot.threads.some(
          (task: CodexTask): boolean => task.id === this.selectedCodexTaskId)) {
          this.selectedCodexTaskId = '';
          this.selectedCodexMessages = [];
          this.selectedCodexActiveTurnId = '';
        }
        if (!this.codexNewTaskMode && this.selectedCodexTaskId.length === 0 && snapshot.threads.length > 0) {
          const restoredExists = snapshot.threads.some(
            (task: CodexTask): boolean => task.id === this.restoredCodexTaskId);
          const nextThreadId = restoredExists ? this.restoredCodexTaskId : snapshot.threads[0].id;
          this.restoredCodexTaskId = '';
          this.selectCodexTask(nextThreadId);
        } else if (!this.codexNewTaskMode && wasCacheRestored && this.selectedCodexTaskId.length > 0) {
          this.requestSelectedCodexThread(true);
        }
        this.scheduleCodexUiStateSave();
      },
      (detail: CodexThreadDetail, requestId: string): void => {
        if (this.codexComputerSwitching) return;
        if (requestId.startsWith('context-')) {
          if (detail.id === this.selectedCodexTaskId) this.codexContextRepair.accept(detail, requestId);
          return;
        }
        const latest = detail.updateMode === 'latest' && detail.id === this.selectedCodexTaskId &&
          !this.codexNewTaskMode && this.mainSection === 'codex' &&
          (this.isCodexConversationOpen || this.useTwoPaneCodexLayout());
        const previousTail = latest ? this.codexContextBoundary(detail) : [];
        this.applyCodexThreadDetail(detail, requestId);
        if (latest) this.codexContextRepair.observe(detail, this.codexHistoryReady ? previousTail : []);
        if (detail.id === this.selectedCodexTaskId && (detail.updateMode === 'latest' ||
          detail.updateMode === 'caught_up')) codexThumbnails.retryVisible(detail.id);
        if (this.codexPredictionEnabled && detail.id === this.selectedCodexTaskId &&
          ['latest', 'delta', 'summary', 'caught_up'].includes(detail.updateMode)) {
          this.observeCodexPredictionDetail(detail);
        }
      },
      (resource: CodexResourcePayload): void => {
        this.receiveCodexResource(resource);
      },
      (event: string, threadId: string, eventId: string, live: boolean): void => {
        let shouldRefreshSnapshot = false;
        let shouldRefreshThread = false;
        if (threadId && threadId === this.selectedCodexTaskId) {
          if (event === 'turn/started') this.selectedCodexActiveTurnId = eventId;
          if (event === 'turn/completed' || event === 'turn/interrupted' || event === 'turn/failed') {
            this.selectedCodexActiveTurnId = '';
          }
        }
        if (event === 'desktop/opened' && threadId === this.selectedCodexTaskId) {
          this.statusText = '任务已完成，电脑端已打开';
          this.statusIsError = false;
        } else if (event === 'desktop/openFailed' && threadId === this.selectedCodexTaskId) {
          this.statusText = '任务已完成，但电脑端未能自动打开';
          this.statusIsError = true;
        } else if (event === 'turn/started' && threadId.length > 0) {
          if (threadId === this.selectedCodexTaskId) this.codexDesktopStreamText = '';
          if (this.codexPredictionEnabled && threadId === this.selectedCodexTaskId) this.clearCodexPrediction();
          this.pendingCodexThreadId = threadId;
          this.rememberCodexTaskStatus(threadId, 'active');
          if (threadId === this.selectedCodexTaskId) {
            this.selectedCodexStatus = 'active';
          }
          shouldRefreshSnapshot = true;
          shouldRefreshThread = true;
        } else if (event === 'turn/completed' && threadId.length > 0) {
          if (threadId === this.selectedCodexTaskId) this.holdCodexDesktopPreview(true);
          if (live) this.notifyCodexTurn(threadId, eventId, false);
          if (threadId === this.pendingCodexThreadId) {
            this.pendingCodexThreadId = '';
          }
          this.rememberCodexTaskStatus(threadId, 'idle');
          if (threadId === this.selectedCodexTaskId) {
            this.selectedCodexStatus = 'idle';
            if (this.codexPredictionEnabled) this.observeCodexPredictionTurn(eventId);
          }
          // Refresh the list immediately. The auto-refresh timer below also
          // reads the selected thread again after the desktop has persisted
          // the final assistant message.
          shouldRefreshSnapshot = true;
          shouldRefreshThread = threadId === this.selectedCodexTaskId;
        } else if (event === 'turn/interrupted' && threadId.length > 0) {
          if (threadId === this.selectedCodexTaskId) this.codexDesktopStreamText = '';
          if (threadId === this.pendingCodexThreadId) this.pendingCodexThreadId = '';
          this.rememberCodexTaskStatus(threadId, 'interrupted');
          if (threadId === this.selectedCodexTaskId) this.selectedCodexStatus = 'interrupted';
          shouldRefreshSnapshot = true;
          shouldRefreshThread = threadId === this.selectedCodexTaskId;
        } else if (event === 'turn/failed' && threadId.length > 0) {
          if (threadId === this.selectedCodexTaskId) this.codexDesktopStreamText = '';
          if (live) this.notifyCodexTurn(threadId, eventId, true);
          this.rememberCodexTaskStatus(threadId, 'systemError');
          if (threadId === this.selectedCodexTaskId) {
            this.selectedCodexStatus = 'systemError';
          }
          shouldRefreshSnapshot = true;
        } else if (event === 'codex/refreshReady') {
          shouldRefreshThread = true;
        } else if (event === 'thread/archived' || event === 'thread/unarchived' ||
          event === 'thread/renamed') {
          shouldRefreshSnapshot = true;
        } else if (event === 'thread/status/changed' ||
          event === 'account/rateLimits/updated') {
          shouldRefreshSnapshot = true;
        }
        if (shouldRefreshSnapshot && !remoteInputClient.hasIncrementalSync()) {
          remoteInputClient.requestCodexSnapshot();
        }
        if (shouldRefreshThread && !remoteInputClient.hasIncrementalSync() && this.selectedCodexTaskId.length > 0) {
          this.requestSelectedCodexThread();
        }
      },
      (items: CodexQueueItem[]): void => {
        this.applyCodexQueueSnapshot(items);
        if (this.codexPredictionEnabled && this.predictionTurn) this.observeCodexPredictionTurn('');
      },
      (item: CodexQueueItem): void => {
        this.applyCodexQueueEvent(item);
        if (this.codexPredictionEnabled && this.predictionTurn && item.threadId === this.selectedCodexTaskId) {
          this.observeCodexPredictionTurn('');
        }
      },
      (approval: CodexApprovalRequest): void => {
        this.addCodexApproval(approval, true);
      },
      (approvals: CodexApprovalRequest[], available: boolean, native: boolean, nativeState: string): void => {
        this.applyCodexQuestionSnapshot(approvals, available, native, nativeState);
        if (!native) this.applyCodexApprovalSnapshot(approvals.filter((item: CodexApprovalRequest): boolean =>
          !this.isInlineCodexQuestion(item)), available);
      },
      (approvalId: string): void => {
        if (!this.closeCodexQuestionFromComputer(approvalId)) this.finishApproval(approvalId, true);
      },
      (threadId: string, requestId: string): void => {
        this.handleCreatedCodexTask(threadId, requestId);
      },
      (lastReceivedSeq: number): void => {
        this.gatewayLastReceivedSeq = Math.max(this.gatewayLastReceivedSeq, lastReceivedSeq);
        const config = this.readConfigFromForm();
        pairingStore.save(this.getContext(), config).catch((): void => {});
      },
      (sendCounter: number, peerCounter: number, peerCountersJson: string): void => {
        this.gatewaySendCounter = Math.max(this.gatewaySendCounter, sendCounter);
        this.gatewayPeerCounter = Math.max(this.gatewayPeerCounter, peerCounter);
        this.gatewayPeerCountersJson = peerCountersJson;
        const config = this.readConfigFromForm();
        pairingStore.save(this.getContext(), config).catch((): void => {});
      },
      (devices: GatewayPeerDevice[], selectedDeviceId: string): void => {
        this.gatewayBridgeDevices = devices;
        this.selectedGatewayBridgeId = selectedDeviceId;
        const selected = devices.find(
          (device: GatewayPeerDevice): boolean => device.deviceId === selectedDeviceId);
        this.gatewayDeviceName = selected?.displayName ?? '';
        if (this.activeConnectionTransport === 'gateway' && !selected?.online) {
          this.clearQueueRetryConfirmation();
          this.nativeQuestionAvailable = false;
          this.nativeQuestionSource = '';
          this.suspendApprovalInteraction();
        }
        this.gatewayRevokeConfirm = false;
        this.gatewaySwitchConfirmId = '';
        const nextComputerKey = this.gatewayCodexUiComputerKey(selectedDeviceId);
        if (nextComputerKey !== this.codexUiComputerKey) {
          this.activateCodexComputer(nextComputerKey);
        }
        const config = this.readConfigFromForm();
        pairingStore.save(this.getContext(), config).catch((): void => {});
      },
      (privateKey: string, publicKey: string, peerKeysJson: string,
        sessionToken: string, deviceCredential: string): void => {
        this.gatewayPrivateKey = privateKey;
        this.gatewayPublicKey = publicKey;
        this.gatewayPeerPublicKeysJson = peerKeysJson;
        this.gatewaySessionToken = sessionToken;
        this.gatewayDeviceCredential = deviceCredential;
        const config = this.readConfigFromForm();
        pairingStore.save(this.getContext(), config).catch((): void => {});
      },
      (host: string, port: number): void => {
        this.host = host;
        this.portText = port.toString();
        const config = this.readConfigFromForm();
        pairingStore.save(this.getContext(), config).catch((): void => {});
      },
      (source: PairingConfig, nextUrl: string): boolean => {
        const current = this.readConfigFromForm();
        if (current.gatewayUrl !== source.gatewayUrl || current.pairingId !== source.pairingId ||
          current.deviceId !== source.deviceId || current.targetDeviceId !== source.targetDeviceId ||
          current.gatewayDeviceCredential !== source.gatewayDeviceCredential ||
          current.gatewayPublicKey !== source.gatewayPublicKey ||
          current.gatewayVerifiedPeerKeys[current.targetDeviceId] !== source.gatewayVerifiedPeerKeys[source.targetDeviceId]) {
          return false;
        }
        this.gatewayUrl = nextUrl;
        this.gatewaySessionToken = '';
        pairingStore.save(this.getContext(), this.readConfigFromForm()).catch((): void => {
          this.statusText = '公网地址已更新，但未能保存，请重新连接局域网';
          this.statusIsError = true;
        });
        return true;
      }
    ));
    speechService.setListener(new PageSpeechListener(
      (isListening: boolean, message: string): void => {
        if (this.codexVoiceTarget) {
          this.codexVoiceListening = isListening;
          if (isListening && this.codexPredictionEnabled) this.clearCodexPrediction();
          if (!isListening && message === '识别完成') {
            this.codexVoiceTarget = false;
          }
        }
        this.statusText = message;
        this.statusIsError = false;
        if (!isListening && message === '识别完成' && this.pendingVoiceSend) {
          this.pendingVoiceSend = false;
          this.sendDraft();
        }
      },
      (text: string, isFinal: boolean): void => {
        if (this.codexVoiceTarget) {
          this.codexCommand = text;
          return;
        }
        this.editVoiceDraft(text);
        if (isFinal && this.pendingVoiceSend) {
          this.pendingVoiceSend = false;
          this.sendDraft();
        }
      },
      (message: string): void => {
        this.codexVoiceTarget = false;
        this.codexVoiceListening = false;
        this.pendingVoiceSend = false;
        this.isVoicePressing = false;
        this.statusText = message;
        this.statusIsError = true;
      }
    ));
    sharedImageInbox.setListener((uris: string[], error: string): void => {
      this.sharedUris = uris;
      if (error) {
        try { this.getUIContext().getPromptAction().showToast({ message: error }); } catch (_toastError) {}
      }
      if (uris.length) {
        this.resetCodexImmersion();
        this.taskEngine = 'codex';
        this.mainSection = 'codex';
        this.mainSectionDragOffset = 0;
        if (this.isConnected) this.onMainSectionChanged('codex');
      }
    });
    this.initializePage();
  }

  aboutToDisappear(): void {
    this.submitFlow?.reset();
    this.submitFlow = undefined;
    if (this.islandExitTimer >= 0) clearTimeout(this.islandExitTimer);
    this.islandExitTimer = -1;
    this.islandExitRow = '';
    if (this.codexDesktopPreviewExpiry >= 0) clearTimeout(this.codexDesktopPreviewExpiry);
    this.codexDesktopPreviewExpiry = -1;
    sharedImageInbox.setListener();
    this.imageUploads.clear();
    this.finishDraftSend();
    this.finishCodexCreate();
    this.codexImageGeneration++;
    this.codexImagePicking = false;
    if (this.codexFollowVerifyTimer >= 0) clearTimeout(this.codexFollowVerifyTimer);
    this.codexFollowVerifyTimer = -1;
    this.codexViewerFollowThread = '';
    if (this.codexPredictionEnabled) this.clearCodexPrediction();
    this.stopCodexReplay();
    this.codexReadingBars.showContentOnly();
    this.resetCodexMessageArrival();
    this.resetCodexCommandArchive?.();
    this.resetCodexQuestionCards();
    this.closeCodexFilePanel();
    this.closeCodexChatViewer();
    this.resetCodexComposerMotion();
    this.finishCodexGoalRequest();
    this.clearCodexQueueContinueRequest();
    this.resetQueueControls();
    this.clearCodexDetailTimers();
    this.codexDetailLoading = false;
    this.clearCodexHistoryRequest();
    this.unregisterKeyboardHeightListener();
    this.codexContextRepair.reset();
    this.stopCodexAutoRefresh();
    if (this.pairingOverlayShowTimer >= 0) {
      clearTimeout(this.pairingOverlayShowTimer);
      this.pairingOverlayShowTimer = -1;
    }
    if (this.codexChatScrollTimer >= 0) {
      clearTimeout(this.codexChatScrollTimer);
      this.codexChatScrollTimer = -1;
    }
    if (this.keyboardChatScrollTimer >= 0) {
      clearTimeout(this.keyboardChatScrollTimer);
      this.keyboardChatScrollTimer = -1;
    }
    if (this.codexTaskMenuAnimationTimer >= 0) {
      clearTimeout(this.codexTaskMenuAnimationTimer);
      this.codexTaskMenuAnimationTimer = -1;
    }
    this.clearAllPendingCodexAcknowledgements();
    this.resetChatMessageMenu();
    this.clearApprovalSecondConfirmTimer();
    this.clearGatewaySwitchConfirmTimer();
    this.flushCodexUiState();
    notificationNavigationService.setListener(null);
    remoteInputClient.setListener(null);
    speechService.setListener(null);
    this.voicePressSequence++;
    this.pendingVoiceSend = false;
    this.codexVoiceTarget = false;
    this.codexVoiceListening = false;
    speechService.release().catch((): void => {});
  }

  onBackPress(): boolean {
    // Close the deepest visible layer first. Returning false is reserved for
    // the real home level, where HarmonyOS may minimize/close the ability.
    if (this.queueEditing) {
      if (!this.dismissKeyboardForBack() && !this.queueEditSaving()) this.queueEditing = undefined;
      return true;
    }
    if (this.chatSelectionOpen) {
      this.resetChatMessageMenu();
      return true;
    }
    if (this.chatMenuText || this.codexQueueMenuId) {
      this.closeCodexQueueMenu();
      return true;
    }
    if (this.dismissKeyboardForBack()) return true;
    if (this.codexChatViewerKind.length > 0) {
      this.closeCodexChatViewer();
      return true;
    }
    // A cover only mounts this task's approval. Back must never dismiss an unseen request for another task.
    const visibleApproval = this.approvalId.length > 0 && this.approvalOverlayVisible &&
      (!this.isCodexConversationOpen || this.studioPendingApprovals().some(
        (item: CodexApprovalRequest): boolean => item.id === this.approvalId));
    if (visibleApproval) {
      if (this.approvalSecondConfirm) {
        this.clearApprovalSecondConfirmTimer();
        this.approvalSecondConfirm = false;
      } else {
        this.approvalOverlayVisible = false;
      }
      return true;
    }
    if (this.codexFilePanelOpen) {
      this.closeCodexFilePanel();
      return true;
    }
    if (this.codexProgressOpen || this.codexReplayRows?.length > 0) {
      this.stopCodexReplay();
      return true;
    }
    if (this.codexGoalEditing) {
      this.animateCodexFold(() => { this.codexGoalEditing = false; });
      return true;
    }
    if (this.codexStudioDrawer) {
      this.codexStudioDrawer = false;
      return true;
    }
    if (this.codexTaskRenameMode && this.codexTaskMenuId.length > 0) {
      this.codexTaskRenameMode = false;
      this.codexTaskRenameText = '';
      this.codexTaskMenuExpanded = true;
      return true;
    }
    if (this.codexTaskMenuId.length > 0) {
      this.closeCodexTaskMenu();
      return true;
    }
    if (this.isPairingOverlayMounted) {
      if (this.showManualPairing) {
        this.showManualPairing = false;
      } else {
        this.closePairingPanel();
      }
      return true;
    }
    if (this.codexSettingsMenu.length > 0 || this.codexFullAccessConfirm) {
      this.codexSettingsMenu = '';
      this.codexFullAccessConfirm = false;
      return true;
    }
    if (this.codexImmersive) {
      this.setCodexImmersion(false);
      return true;
    }
    if (this.reviewTab && this.reviewTab !== 'chat') {
      this.selectReviewTab('chat');
      return true;
    }
    if (this.isCodexConversationOpen) {
      this.closeRemoteCodexConversation();
      return true;
    }
    if (this.codexStudioBrowseTasks === false && this.mainSection === 'codex' && this.useTwoPaneCodexLayout()) {
      this.codexStudioBrowseTasks = true;
      return true;
    }
    if (this.workspaceSearchOpen) {
      this.toggleWorkspaceSearch();
      return true;
    }
    if (this.workspaceSection && this.workspaceSection !== 'recent') {
      this.selectWorkspaceSection('recent');
      return true;
    }
    if (this.selectedCodexProject.length > 0) {
      this.selectedCodexProject = '';
      return true;
    }
    return false;
  }

  private dismissKeyboardForBack(): boolean {
    // Depending on system version, keyboardHeightChange(0) may arrive before
    // onBackPress for the same key. Consume that event only once.
    const recentlyHidden = this.lastKeyboardHiddenAt > 0 &&
      Date.now() - this.lastKeyboardHiddenAt < 600;
    if (this.keyboardInset <= 0 && !recentlyHidden) return false;
    this.lastKeyboardHiddenAt = 0;
    if (this.keyboardInset > 0) {
      this.keyboardDismissRequested = true;
      try {
        inputMethod.getController().hideTextInput().catch((): void => {
          this.keyboardDismissRequested = false;
        });
      } catch (_error) {
        this.keyboardDismissRequested = false;
      }
    }
    return true;
  }

  private handleCodexConversationDismiss(action: DismissContentCoverAction): void {
    // Interactive back dismisses a content cover before the page's own
    // onBackPress callback. Let the deepest layer consume it first.
    if (action.reason === DismissReason.PRESS_BACK) {
      this.onBackPress();
      if (this.isCodexConversationOpen) return;
    } else {
      this.closeRemoteCodexConversation();
    }
    action.dismiss();
  }

  private registerKeyboardHeightListener(): void {
    if (this.keyboardHeightListener !== null) {
      return;
    }
    this.keyboardHeightListener = (height: number): void => {
      const wasVisible = this.keyboardInset > 0;
      this.keyboardInset = Math.max(0, px2vp(height));
      if (height <= 0 && wasVisible) {
        if (this.keyboardChatScrollTimer >= 0) clearTimeout(this.keyboardChatScrollTimer);
        this.keyboardChatScrollTimer = -1;
        this.lastKeyboardHiddenAt = this.keyboardDismissRequested ? 0 : Date.now();
        this.keyboardDismissRequested = false;
      } else if (height > 0) {
        this.lastKeyboardHiddenAt = 0;
      }
      // Keyboard notifications can arrive after a navigation tap or opening a
      // preview. Insets change regardless; only an already-following chat may snap.
      if (height <= 0 || wasVisible || !this.mayFollowCodexKeyboard()) {
        return;
      }
      if (this.keyboardChatScrollTimer >= 0) {
        clearTimeout(this.keyboardChatScrollTimer);
      }
      // Wait until the keyboard/inset animation has finished, then anchor the
      // latest message directly above the composer.
      const thread = this.selectedCodexTaskId;
      const follow: number = setTimeout((): void => {
        if (this.keyboardChatScrollTimer !== follow) return;
        this.keyboardChatScrollTimer = -1;
        if (thread === this.selectedCodexTaskId && this.keyboardInset > 0 && this.mayFollowCodexKeyboard()) {
          this.scrollCodexChatToBottom(false);
        }
      }, 180);
      this.keyboardChatScrollTimer = follow;
    };
    const listener = this.keyboardHeightListener;
    window.getLastWindow(this.getContext()).then((mainWindow: window.Window): void => {
      mainWindow.on('keyboardHeightChange', listener);
    }).catch((): void => {});
  }

  private unregisterKeyboardHeightListener(): void {
    const listener = this.keyboardHeightListener;
    if (listener === null) {
      return;
    }
    this.keyboardHeightListener = null;
    this.keyboardInset = 0;
    this.lastKeyboardHiddenAt = 0;
    this.keyboardDismissRequested = false;
    if (this.keyboardChatScrollTimer >= 0) {
      clearTimeout(this.keyboardChatScrollTimer);
      this.keyboardChatScrollTimer = -1;
    }
    window.getLastWindow(this.getContext()).then((mainWindow: window.Window): void => {
      mainWindow.off('keyboardHeightChange', listener);
    }).catch((): void => {});
  }

  private mayFollowCodexKeyboard(): boolean {
    return this.isCodexConversationOpen && this.codexChatPinnedToBottom &&
      !this.codexChatJumping && !this.codexHistoryRestoring &&
      !this.codexChatUserBrowsing && !this.codexStudioDrawer && !this.codexFilePanelOpen &&
      !this.codexChatViewerKind && !this.codexGoalEditing;
  }

  build() {
    Stack({ alignContent: Alignment.TopStart }) {
      this.buildAmbientBackground();
      Row() {
        Column() {
          Stack({ alignContent: Alignment.TopStart }) {
            this.buildTaskWorkspace()
          }
          .width('100%')
          .height('100%')
          .clip(true)
          .onAreaChange((_oldArea: Area, newArea: Area) => {
            const width = Number(newArea.width);
            if (width > 0 && Math.abs(width - this.mainSectionViewportWidth) > 0.5) {
              this.mainSectionViewportWidth = width;
            }
          })
          .parallelGesture(
            PanGesture({ direction: PanDirection.Horizontal, distance: 10 })
              .onActionStart(() => {
                this.beginMainSectionSwipe();
              })
              .onActionUpdate((event: GestureEvent) => {
                this.updateMainSectionSwipe(event.offsetX);
              })
              .onActionEnd((event: GestureEvent) => {
                this.finishMainSectionSwipe(event.offsetX);
              })
              .onActionCancel(() => {
                this.cancelMainSectionSwipe();
              })
          )
        }
        .width(this.mainShellWidth())
        .height('100%')
      }
      .width('100%')
      .height('100%')
      .justifyContent(FlexAlign.Center)
      if (this.isPairingOverlayMounted) {
        this.buildPairingOverlay();
      }
      if (!this.isCodexConversationOpen && this.approvalId.length > 0 && this.approvalOverlayVisible) {
        this.buildApprovalOverlay();
      }
      if (this.codexTaskMenuId.length > 0) {
        this.buildCodexTaskMenuOverlay();
      }
      if (!this.isCodexConversationOpen) {
        this.buildChatMessageOverlay()
      }
      if (this.experimentalWebRtcRead) {
        WebRtcHost()
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(this.useTwoPaneCodexLayout() ?
      $r('app.color.wide_page_background') : $r('app.color.page_background'))
    .onAreaChange((_oldArea: Area, newArea: Area) => {
      const width = Number(newArea.width);
      const height = Number(newArea.height);
      if (width > 0 && Math.abs(width - this.layoutViewportWidth) > 0.5) {
        // A narrowed desktop window must not replace the task being read with the Remote home.
        const keepConversation = width < 900 && this.layoutViewportWidth >= 900 && this.showInlineStudio();
        this.layoutViewportWidth = width;
        if (keepConversation) this.isCodexConversationOpen = true;
        if (this.studioRailVisible()) this.codexStudioDrawer = false;
      }
      if (height > 0 && Math.abs(height - this.layoutViewportHeight) > 0.5) {
        this.layoutViewportHeight = height;
      }
    })
    .bindContentCover($$this.isCodexConversationOpen, this.buildCodexConversationCover(), {
      modalTransition: ModalTransition.DEFAULT,
      onWillDismiss: (action: DismissContentCoverAction): void => {
        this.handleCodexConversationDismiss(action);
      }
    })
  }

  @Builder
  buildTaskWorkspace() {
    Column({ space: 8 }) {
      if (!this.showInlineStudio()) {
        this.buildFixedHeader()
      }
      if (!this.codexImmersive || !this.showInlineStudio()) {
        this.buildTaskEngineTabs()
      }
      Column() {
        if (this.taskEngine === 'deepseek' && this.mainSection === 'codex') {
          DeepSeekWorkspace({ wide: this.useTwoPaneCodexLayout(), computerOnline: this.isConnected &&
            (this.activeConnectionTransport !== 'gateway' || this.selectedGatewayDeviceOnline()),
            labMode: this.deepSeekLabActive,
            composerMaxHeight: this.composerMaxHeight(false),
            onMessageHold: (text: string, event: GestureEvent): void => this.openChatMessageMenu(text, event) })
        } else if (this.useTwoPaneCodexLayout()) {
          this.buildDesktopCodexWorkspace();
        } else {
          this.buildCodexRemoteHome(false);
        }
      }
      .layoutWeight(1).width('100%').alignItems(HorizontalAlign.Center)
      .translate({ x: this.mainSectionDragOffset })
      .clip(true)
    }
    .width('100%').height('100%')
    .padding(this.codexImmersive && this.showInlineStudio() ? 0 :
      { top: this.showInlineStudio() ? 12 : 8, bottom: 10 })
    .clip(true)
  }

  private activateDeepSeekLab(): void {
    if (this.deepSeekLabActive) {
      this.mainSection = 'codex';
      this.taskEngine = 'deepseek';
    }
  }

  @Builder
  buildTaskEngineTabs() {
    Stack({ alignContent: Alignment.Start }) {
      Column()
        .width('50%').height(34)
        .backgroundColor('#FFFFFFFF').borderRadius(11)
        .shadow({ radius: 6, color: '#142B3865', offsetY: 2 })
        .translate({ x: this.taskEngine === 'deepseek' ? (this.mainSectionTabsViewportWidth - 8) / 2 : 0 })
        .animation({ duration: 320, curve: Curve.FastOutSlowIn })
      Row() {
        this.buildTaskEngineButton('codex', 'Codex')
        this.buildTaskEngineButton('deepseek', 'DeepSeek Harness')
      }.width('100%').height(34)
    }
    .width(this.mainTabsWidth()).height(42).padding(4)
    .backgroundColor('#A9F7F8FE').borderRadius(15)
    .onAreaChange((_old: Area, area: Area) => {
      const width = Number(area.width);
      if (width > 0 && Math.abs(this.mainSectionTabsViewportWidth - width) > 0.5) {
        this.mainSectionTabsViewportWidth = width;
      }
    })
  }

  @Builder
  buildTaskEngineButton(engine: string, title: string) {
    Button(title, { type: ButtonType.Normal }).layoutWeight(1).height(34).fontSize(13)
      .fontWeight(this.taskEngine === engine ? FontWeight.Bold : FontWeight.Regular)
      .fontColor(this.taskEngine === engine ? '#202637' : '#67748A')
      .backgroundColor(Color.Transparent).borderRadius(11)
      .animation({ duration: 260, curve: Curve.EaseOut })
      .onClick((): void => this.animateMainSectionTo(engine))
  }

  @Builder
  buildAmbientBackground() {
    Stack() {
      if (this.useTwoPaneCodexLayout()) {
        Column()
          .width(520)
          .height(520)
          .borderRadius(260)
          .backgroundColor('#705B8CFF')
          .blur(138)
          .position({ x: -150, y: -170 })
        Column()
          .width(500)
          .height(500)
          .borderRadius(250)
          .backgroundColor('#64BB84FF')
          .blur(150)
          .position({ x: '66%', y: 90 })
        Column()
          .width(600)
          .height(600)
          .borderRadius(300)
          .backgroundColor('#58A36BFF')
          .blur(160)
          .position({ x: -190, y: 560 })
        Column()
          .width(520)
          .height(520)
          .borderRadius(260)
          .backgroundColor('#4CD4B5FF')
          .blur(155)
          .position({ x: '70%', y: 610 })
      } else {
        Column()
          .width(260)
          .height(260)
          .borderRadius(130)
          .backgroundColor('#475B8CFF')
          .blur(72)
          .position({ x: -72, y: -48 })
        Column()
          .width(230)
          .height(230)
          .borderRadius(115)
          .backgroundColor('#3DBB84FF')
          .blur(82)
          .position({ x: '68%', y: 250 })
        Column()
          .width(280)
          .height(280)
          .borderRadius(140)
          .backgroundColor('#35A36BFF')
          .blur(92)
          .position({ x: -92, y: 760 })
      }
    }
    .width('100%')
    .height('100%')
    .hitTestBehavior(HitTestMode.None)
  }

  @Builder
  buildFixedHeader() {
    Row({ space: 6 }) {
      Text(this.taskEngine !== 'codex' || this.workspaceSection === 'recent' ? 'Starly' :
        (this.workspaceSection === 'projects' ? '工作区' : '动态'))
        .layoutWeight(1).fontSize(23).fontWeight(FontWeight.Bold).maxLines(1)
        .fontColor('#202637')
      this.buildTitleConnectionStatus()
      if (this.taskEngine === 'codex') {
        Button() {
          Image($r('app.media.studio_search')).width(20).height(20)
            .supportSvg2(true).colorFilter(codexIconTint(this.workspaceSearchOpen ? '#6252B9' : '#384459'))
        }.height(38).width(38).padding(0).backgroundColor(this.workspaceSearchOpen ? '#E8E6FA' : Color.Transparent)
          .accessibilityText(this.workspaceSearchOpen ? '退出搜索' : '搜索任务')
          .onClick(() => this.toggleWorkspaceSearch())
      }
    }.width('100%').height(45)
  }

  @Builder
  buildTitleConnectionStatus() {
    CodexConnectionPill({
      label: this.titleConnectionLabel(),
      motionAllowed: !this.isCodexConversationOpen && !this.showInlineStudio(),
      actionLabel: '电脑连接与配对',
      onOpen: (): void => { this.togglePairingPanel(); }
    })
  }

  private hasPairingConfiguration(): boolean {
    return this.readConfigFromForm().isComplete();
  }

  private connectionModeHint(): string {
    if (this.isPublicPairing) {
      if (!this.publicPairingVerification) return '正在发起公网配对，请保持此页面打开。';
      return this.publicPairingConfirmed ? '手机已确认，请在电脑上核对并允许。' :
        '公网配对待确认，请在下方核对电脑和手机的指纹。';
    }
    const config = this.readConfigFromForm();
    if (config.hasLan() && !config.hasGateway()) {
      return '公网未配对，目前只能局域网直连。在下方「局域网配对」输入电脑的 6 位码，即可发起公网配对并核对指纹。';
    }
    if (!config.hasLan() && config.hasGateway()) return '仅公网可用。请先完成局域网配对，再启用自动切换。';
    if (!config.hasLan()) return '请先选择下方的配对方式。两种通道都配对后可自动切换。';
    if (this.connectionMode === 'lan') return '仅使用局域网。选择「自动」可在离开局域网后切换到公网。';
    if (this.connectionMode === 'gateway') return '仅使用公网。选择「自动」可优先使用局域网。';
    return '局域网优先；不可用时切换公网，恢复后自动切回。';
  }

  private titleConnectionLabel(): string {
    if (!this.hasPairingConfiguration()) {
      return '未配对';
    }
    if (!this.isConnected) {
      if (this.connectionPhase === 'gateway-unpaired') return '公网未配对';
      if (this.connectionPhase === 'switching') return '正在切换';
      if (this.connectionPhase === 'timeout') return '连接超时';
      if (this.connectionPhase === 'auth-failed') return '认证失败';
      if (this.connectionPhase === 'failed') return '连接中断';
    }
    if (this.activeConnectionTransport === 'gateway') {
      if (!this.isConnected) {
        return '中继未连接';
      }
      return this.selectedGatewayDeviceOnline() ? '公网在线' : '电脑离线';
    }
    if (this.isConnected) {
      return '局域网在线';
    }
    return this.connectionMode === 'lan' ? '电脑离线' : '中继未连接';
  }

  @Builder
  buildPairingOverlay() {
    Stack({ alignContent: Alignment.Center }) {
      Column()
        .width('100%')
        .height('100%')
        .backgroundColor('#1A0B1830')
        .onClick(() => {
          this.closePairingPanel();
        })
      Column() {
        this.buildPairingCard();
      }
      .width(this.pairingPanelWidth())
      .onAreaChange((_oldArea: Area, newArea: Area) => {
        const height = Number(newArea.height);
        if (height > 0 && Math.abs(height - this.pairingPanelHeight) > 0.5) {
          this.pairingPanelHeight = height;
          this.clampPairingPanelOffset();
        }
      })
      .scale({ x: this.isPairingExpanded ? 1 : 0.94, y: this.isPairingExpanded ? 1 : 0.94 })
      .translate({
        x: this.pairingPanelOffsetX,
        y: this.pairingPanelOffsetY + (this.isPairingExpanded ? 0 : -14)
      })
    }
    .width('100%')
    .height('100%')
    .opacity(this.isPairingExpanded ? 1 : 0)
    .animation({ duration: 280, curve: Curve.FastOutSlowIn })
    .zIndex(25)
  }

  @Builder
  buildPairingCard() {
    Column({ space: 12 }) {
      Row() {
        Column({ space: 2 }) {
          Text('连接电脑')
            .fontSize(18)
            .fontWeight(FontWeight.Bold)
            .fontColor($r('app.color.text_primary'))
          Text('按住标题栏可拖动')
            .fontSize(10)
            .fontColor($r('app.color.text_secondary'))
        }
        .alignItems(HorizontalAlign.Start)
        Blank()
        Row({ space: 8 }) {
          Button('关闭')
            .height(36)
            .fontSize(13)
            .fontColor($r('app.color.text_secondary'))
            .backgroundColor($r('app.color.input_background'))
            .borderRadius(18)
            .onClick(() => this.closePairingPanel())
        }
      }
      .width('100%')
      .parallelGesture(
        PanGesture({ direction: PanDirection.All, distance: 5 })
          .onActionStart(() => {
            this.beginPairingPanelDrag();
          })
          .onActionUpdate((event: GestureEvent) => {
            this.updatePairingPanelDrag(event.offsetX, event.offsetY);
          })
          .onActionEnd((event: GestureEvent) => {
            this.updatePairingPanelDrag(event.offsetX, event.offsetY);
          })
      )
      Scroll() {
        Column({ space: 10 }) {
          Column({ space: 8 }) {
            Row() {
              Column({ space: 2 }) {
                Text('Codex 发送方式')
                  .fontSize(14)
                  .fontWeight(FontWeight.Medium)
                  .fontColor($r('app.color.text_primary'))
                Text('选择手机指令如何进入电脑端 Codex')
                  .fontSize(10)
                  .fontColor($r('app.color.text_secondary'))
              }
              .alignItems(HorizontalAlign.Start)
              Blank()
            }
            .width('100%')
            Row({ space: 8 }) {
              Button('默认模式')
                .layoutWeight(1)
                .height(38)
                .fontSize(12)
                .fontColor(this.codexDeliveryMode === 'background' ? Color.White : '#FF344054')
                .backgroundColor(this.codexDeliveryMode === 'background' ? '#FF175CD3' :
                  $r('app.color.input_background'))
                .borderRadius(12)
                .onClick(() => this.selectCodexDeliveryMode('background'))
              Button('Codex 原生队列')
                .layoutWeight(1)
                .height(38)
                .fontSize(12)
                .fontColor(this.codexDeliveryMode === 'native_queue' ? Color.White : '#FF344054')
                .backgroundColor(this.codexDeliveryMode === 'native_queue' ? '#FF175CD3' :
                  $r('app.color.input_background'))
                .borderRadius(12)
                .onClick(() => this.selectCodexDeliveryMode('native_queue'))
            }
            .width('100%')
            Row({ space: 8 }) {
              Button('桌面输入框')
                .layoutWeight(1)
                .height(38)
                .fontSize(12)
                .fontColor(this.codexDeliveryMode === 'desktop' ? Color.White : '#FF344054')
                .backgroundColor(this.codexDeliveryMode === 'desktop' ? '#FF175CD3' :
                  $r('app.color.input_background'))
                .borderRadius(12)
                .onClick(() => this.selectCodexDeliveryMode('desktop'))
              Button('CDP 桌面')
                .layoutWeight(1)
                .height(38)
                .fontSize(12)
                .fontColor(this.codexDeliveryMode === 'cdp' ? Color.White : '#FF344054')
                .backgroundColor(this.codexDeliveryMode === 'cdp' ? '#FF175CD3' :
                  $r('app.color.input_background'))
                .borderRadius(12)
                .onClick(() => this.selectCodexDeliveryMode('cdp'))
            }
            .width('100%')
            Text(this.codexDeliveryMode === 'native_queue' ?
              '通过 Codex 本机原生队列发送文字和图片。点任务输入框的模型行可查看或修改后续轮次设置，权限跟随电脑。多图按选择顺序一起提交，新建任务使用默认模式。' :
              (this.codexDeliveryMode === 'cdp' ?
              '实验模式：需先启用电脑本机 CDP，并在电脑手动打开同一任务。保护桌面草稿；模型和权限须与电脑当前设置一致。' :
              (this.codexDeliveryMode === 'desktop' ?
              '打开对应的桌面输入框，可一次发送最多 9 张图片。粘贴时请勿切换窗口或复制内容，已有文字草稿会暂停发送。新建任务仍使用默认模式。' :
              '通过 Starly 的后台可靠通道发送，电脑端可能需要刷新后才能显示。')))
              .width('100%')
              .fontSize(10)
              .fontColor(this.codexDeliveryMode !== 'background' ? '#FF175CD3' :
                $r('app.color.text_secondary'))
              .lineHeight(15)
            if (this.codexDeliveryMode === 'native_queue') {
              Row({ space: 10 }) {
                Column({ space: 3 }) {
                  Text('智能预测下一条消息').fontSize(12).fontWeight(FontWeight.Medium)
                    .fontColor($r('app.color.text_primary'))
                  Text('回复完成后，在空输入框显示灰字建议。打开任务或重连时补查最近 30 分钟内的最终回复。不自动发送，可能消耗模型额度。')
                    .fontSize(10).lineHeight(15).fontColor($r('app.color.text_secondary'))
                }.alignItems(HorizontalAlign.Start).layoutWeight(1)
                Toggle({ type: ToggleType.Switch, isOn: this.codexPredictionEnabled })
                  .selectedColor('#FF6456B5').accessibilityText('智能预测下一条消息')
                  .onChange((enabled: boolean) => this.setCodexPredictionPreference(enabled))
              }.width('100%').padding({ top: 6, bottom: 4 })
            }
            if (this.codexDeliveryMode === 'desktop') {
              Column({ space: 6 }) {
                Text('发送按钮快捷键')
                  .width('100%')
                  .fontSize(11)
                  .fontWeight(FontWeight.Medium)
                  .fontColor($r('app.color.text_primary'))
                Row({ space: 8 }) {
                  Button('回车发送')
                    .layoutWeight(1)
                    .height(34)
                    .fontSize(11)
                    .fontColor(this.desktopSubmitMode === 'enter' ? Color.White : '#FF344054')
                    .backgroundColor(this.desktopSubmitMode === 'enter' ? '#FF175CD3' :
                      $r('app.color.input_background'))
                    .borderRadius(11)
                    .onClick(() => this.selectDesktopSubmitMode('enter'))
                  Button('Ctrl + 回车发送')
                    .layoutWeight(1)
                    .height(34)
                    .fontSize(11)
                    .fontColor(this.desktopSubmitMode === 'ctrl_enter' ? Color.White : '#FF344054')
                    .backgroundColor(this.desktopSubmitMode === 'ctrl_enter' ? '#FF175CD3' :
                      $r('app.color.input_background'))
                    .borderRadius(11)
                    .onClick(() => this.selectDesktopSubmitMode('ctrl_enter'))
                }
                .width('100%')
              }
              .width('100%')
              .padding({ top: 2 })
            }
          }
          .width('100%')
          .padding(12)
          .backgroundColor('#12FFFFFF')
          .border({ width: 1, color: $r('app.color.glass_border') })
          .borderRadius(14)

          Column({ space: 7 }) {
            Row() {
              Text('连接通道')
                .fontSize(14)
                .fontWeight(FontWeight.Medium)
                .fontColor($r('app.color.text_primary'))
              Blank()
              Text(!this.isConnected ? this.titleConnectionLabel() : (this.activeConnectionTransport === 'lan' ?
                '当前：局域网直连' :
                (this.activeConnectionTransport === 'gateway' ? '当前：公网中继' : '当前：未连接')))
                .fontSize(10)
                .fontColor(this.isConnected ? '#FF067647' : $r('app.color.text_secondary'))
              Button('连接日志')
                .height(30)
                .fontSize(10)
                .fontColor('#FF175CD3')
                .backgroundColor(Color.Transparent)
                .onClick(() => this.showConnectionLog())
            }
            .width('100%')
            Row({ space: 6 }) {
              Button('自动')
                .layoutWeight(1)
                .height(34)
                .fontSize(11)
                .fontColor(this.connectionMode === 'auto' ? Color.White : '#FF344054')
                .backgroundColor(this.connectionMode === 'auto' ? '#FF175CD3' :
                  $r('app.color.input_background'))
                .borderRadius(11)
                .onClick(() => this.selectConnectionMode('auto'))
              Button('仅局域网')
                .layoutWeight(1)
                .height(34)
                .fontSize(11)
                .fontColor(this.connectionMode === 'lan' ? Color.White : '#FF344054')
                .backgroundColor(this.connectionMode === 'lan' ? '#FF175CD3' :
                  $r('app.color.input_background'))
                .borderRadius(11)
                .onClick(() => this.selectConnectionMode('lan'))
              Button('仅公网')
                .layoutWeight(1)
                .height(34)
                .fontSize(11)
                .fontColor(this.connectionMode === 'gateway' ? Color.White : '#FF344054')
                .backgroundColor(this.connectionMode === 'gateway' ? '#FF175CD3' :
                  $r('app.color.input_background'))
                .borderRadius(11)
                .onClick(() => this.selectConnectionMode('gateway'))
            }
            .width('100%')
            Text(this.connectionModeHint())
              .width('100%')
              .fontSize(12)
              .lineHeight(18)
              .fontColor(this.isPublicPairing ? '#175CD3' :
                (this.readConfigFromForm().hasGateway() ? $r('app.color.text_secondary') : '#FFB54708'))
            Button(this.experimentalWebRtcRead ? '关闭实验性 WebRTC 读取' : '启用实验性 WebRTC 读取')
              .width('100%')
              .height(34)
              .fontSize(11)
              .backgroundColor(this.experimentalWebRtcRead ? '#FF175CD3' : $r('app.color.input_background'))
              .fontColor(this.experimentalWebRtcRead ? Color.White : '#FF344054')
              .borderRadius(11)
              .onClick(() => {
                this.experimentalWebRtcRead = !this.experimentalWebRtcRead;
                remoteInputClient.setWebRtcEnabled(this.experimentalWebRtcRead);
              })
            Text('仅测试已核验设备的读取直连；失败回退公网中继。发送和审批仍走原通道。电脑端须启用实验功能。')
              .width('100%')
              .fontSize(10)
              .lineHeight(15)
              .fontColor($r('app.color.text_secondary'))
            if (this.gatewayPairingId.length > 0 && this.selectedGatewayBridgeId.length > 0) {
              Text(this.currentGatewayIdentityVerified() ? '公网设备身份：已独立核验' :
                '公网设备身份：旧配对尚未独立核验，建议重新配对')
                .width('100%')
                .fontSize(10)
                .lineHeight(15)
                .fontColor(this.currentGatewayIdentityVerified() ? '#FF067647' : '#FFB54708')
            }
          }
          .width('100%')
          .padding(12)
          .backgroundColor('#12FFFFFF')
          .border({ width: 1, color: $r('app.color.glass_border') })
          .borderRadius(14)

          Row({ space: 8 }) {
            Button('局域网配对')
              .layoutWeight(1)
              .height(38)
              .fontSize(12)
              .fontColor(this.pairingNetworkMode === 'lan' ? Color.White : '#FF344054')
              .backgroundColor(this.pairingNetworkMode === 'lan' ? '#FF175CD3' :
                $r('app.color.input_background'))
              .borderRadius(12)
              .onClick(() => this.selectPairingNetworkMode('lan'))
            Button('公网配对')
              .layoutWeight(1)
              .height(38)
              .fontSize(12)
              .fontColor(this.pairingNetworkMode === 'public' ? Color.White : '#FF344054')
              .backgroundColor(this.pairingNetworkMode === 'public' ? '#FF175CD3' :
                $r('app.color.input_background'))
              .borderRadius(12)
              .onClick(() => this.selectPairingNetworkMode('public'))
          }
          .width('100%')

          if (this.pairingNetworkMode === 'lan') {
            Row({ space: 8 }) {
            Text(this.pairingDiscoveryMessage)
              .layoutWeight(1)
              .fontSize(12)
              .fontColor(this.isDiscoveringComputers ? '#175CD3' : $r('app.color.text_secondary'))
              .maxLines(2)
            Button(this.isDiscoveringComputers ? '搜索中…' : '重新搜索')
              .height(34)
              .fontSize(12)
              .fontColor('#175CD3')
              .backgroundColor('#EAF2FF')
              .borderRadius(17)
              .enabled(!this.isDiscoveringComputers && !this.isPairingWithCode)
              .onClick(() => this.discoverPairingComputers())
          }
          .width('100%')

          if (this.discoveredComputers.length === 0 && !this.isDiscoveringComputers) {
            Text('暂未发现电脑。请确认桥接程序已启动，并且双方连接同一个局域网。')
              .width('100%')
              .padding(12)
              .fontSize(12)
              .fontColor($r('app.color.text_secondary'))
              .backgroundColor($r('app.color.input_background'))
              .borderRadius(12)
          }
          ForEach(this.discoveredComputers, (computer: DiscoveredComputer) => {
            Row({ space: 10 }) {
              Stack({ alignContent: Alignment.Center }) {
                Text('')
                  .width(18)
                  .height(18)
                  .borderRadius(9)
                  .border({ width: 1, color: '#75175CD3' })
                if (this.selectedComputerKey === computer.key()) {
                  Text('')
                    .width(9)
                    .height(9)
                    .borderRadius(5)
                    .backgroundColor('#175CD3')
                }
              }
              Column({ space: 2 }) {
                Text(computer.name)
                  .fontSize(14)
                  .fontWeight(FontWeight.Medium)
                  .fontColor($r('app.color.text_primary'))
                Text(`${computer.host}:${computer.port}`)
                  .fontSize(11)
                  .fontColor($r('app.color.text_secondary'))
              }
              .alignItems(HorizontalAlign.Start)
              Blank()
              Text(this.selectedComputerKey === computer.key() ? '已选择' : '选择')
                .fontSize(11)
                .fontColor('#175CD3')
            }
            .width('100%')
            .padding(12)
            .backgroundColor(this.selectedComputerKey === computer.key() ? '#DDEBFF' :
              $r('app.color.input_background'))
            .border({ width: 1, color: this.selectedComputerKey === computer.key() ? '#73175CD3' :
              $r('app.color.glass_border') })
            .borderRadius(14)
            .onClick(() => {
              this.selectedComputerKey = computer.key();
            })
          }, (computer: DiscoveredComputer): string => computer.key())

          TextInput({ text: this.pairingCode, placeholder: '输入电脑端显示的 6 位配对码' })
            .height(48)
            .type(InputType.Number)
            .maxLength(6)
            .fontSize(18)
            .letterSpacing(4)
            .backgroundColor($r('app.color.input_background'))
            .border({ width: 1, color: $r('app.color.glass_border') })
            .borderRadius(12)
            .onChange((value: string) => {
              this.pairingCode = value;
            })
            Button(this.isPairingWithCode ? '正在配对…' : '配对并连接')
            .width('100%')
            .height(46)
            .fontColor(Color.White)
            .backgroundColor('#175CD3')
            .borderRadius(12)
            .enabled(this.selectedComputerKey.length > 0 && this.pairingCode.length === 6 &&
              !this.isPairingWithCode && !this.isDiscoveringComputers && !this.isPublicPairing)
            .onClick(() => this.pairSelectedComputer())

          Row() {
            Text('扫码或手动输入')
              .fontSize(12)
              .fontColor('#175CD3')
            Blank()
            Text(this.showManualPairing ? '收起⌃' : '展开⌄')
              .fontSize(12)
              .fontColor($r('app.color.text_secondary'))
          }
          .width('100%')
          .padding({ top: 6, bottom: 6 })
          .onClick(() => {
            this.showManualPairing = !this.showManualPairing;
          })

            if (this.showManualPairing) {
            if (canIUse('SystemCapability.Multimedia.Scan.ScanBarcode')) {
              Button('扫描原有配对二维码')
                .width('100%')
                .height(40)
                .fontSize(13)
                .fontColor('#175CD3')
                .backgroundColor('#EAF2FF')
                .borderRadius(12)
                .onClick(() => this.scanPairingCode())
            }
            TextInput({ text: this.host, placeholder: '电脑 IP，例如 192.168.1.20' })
              .height(44)
              .backgroundColor($r('app.color.input_background'))
              .border({ width: 1, color: $r('app.color.glass_border') })
              .borderRadius(12)
              .onChange((value: string) => {
                this.host = value;
              })
            TextInput({ text: this.portText, placeholder: '端口' })
              .height(44)
              .type(InputType.Number)
              .backgroundColor($r('app.color.input_background'))
              .border({ width: 1, color: $r('app.color.glass_border') })
              .borderRadius(12)
              .onChange((value: string) => {
                this.portText = value;
              })
            TextInput({ text: this.token, placeholder: '长期配对密钥' })
              .height(44)
              .type(InputType.Password)
              .backgroundColor($r('app.color.input_background'))
              .border({ width: 1, color: $r('app.color.glass_border') })
              .borderRadius(12)
              .onChange((value: string) => {
                this.token = value;
              })
            Row({ space: 10 }) {
              Button('保存并连接')
                .layoutWeight(1)
                .height(44)
                .fontColor(Color.White)
                .backgroundColor('#175CD3')
                .borderRadius(12)
                .onClick(() => this.saveAndConnect())
              Button('清除')
                .width(82)
                .height(44)
                .fontColor('#B42318')
                .backgroundColor('#FEF3F2')
                .borderRadius(12)
                .onClick(() => this.clearPairing())
            }
            }
          } else {
            Text(this.publicPairingStatus)
              .width('100%')
              .fontSize(12)
              .fontColor(this.isPublicPairing ? '#175CD3' : $r('app.color.text_secondary'))
              .padding(12)
              .backgroundColor($r('app.color.input_background'))
              .borderRadius(12)
            if (this.publicPairingVerification.length > 0) {
              Text(this.publicPairingVerification)
                .width('100%')
                .fontSize(14)
                .lineHeight(22)
                .fontWeight(FontWeight.Bold)
                .fontColor('#175CD3')
                .textAlign(TextAlign.Center)
                .padding(10)
              Button(this.publicPairingConfirmed ? '手机端已确认' : '两个指纹一致，确认配对')
                .width('100%')
                .height(44)
                .enabled(this.isPublicPairing && !this.publicPairingConfirmed)
                .onClick((): void => {
                  this.publicPairingConfirmed = true;
                  publicPairingService.confirmFingerprints();
                })
            }
            if (canIUse('SystemCapability.Multimedia.Scan.ScanBarcode')) {
              Button('扫描电脑端公网配对二维码')
                .width('100%')
                .height(46)
                .fontColor(Color.White)
                .backgroundColor('#175CD3')
                .borderRadius(12)
                .enabled(!this.isPublicPairing)
                .onClick(() => this.scanPublicPairingCode())
            }
            TextInput({ text: this.publicPairingCode,
              placeholder: '输入电脑端显示的 8 位公网配对码' })
              .height(48)
              .maxLength(9)
              .fontSize(18)
              .letterSpacing(2)
              .backgroundColor($r('app.color.input_background'))
              .border({ width: 1, color: $r('app.color.glass_border') })
              .borderRadius(12)
              .onChange((value: string) => this.publicPairingCode = value.toUpperCase())
            Button(this.isPublicPairing ? '正在等待电脑允许…' : '使用短码配对')
              .width('100%')
              .height(46)
              .fontColor(Color.White)
              .backgroundColor('#175CD3')
              .borderRadius(12)
              .enabled(!this.isPublicPairing &&
                this.publicPairingCode.replace('-', '').length === 8)
              .onClick(() => this.pairPublicGateway(null))
            Text('公网短码只能使用一次，2 分钟过期；配对必须在电脑端明确允许。')
              .width('100%')
              .fontSize(10)
              .lineHeight(15)
              .fontColor($r('app.color.text_secondary'))
          }
          this.buildAppInfoCard()
        }
        .width('100%')
      }
      .width('100%')
      .constraintSize({ maxHeight: Math.max(280, this.layoutViewportHeight - 190) })
      .scrollBar(BarState.Auto)
    }
    .width('100%')
    .padding(16)
    .backgroundColor($r('app.color.glass_surface'))
    .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THIN, {
      colorMode: ThemeColorMode.SYSTEM,
      adaptiveColor: AdaptiveColor.DEFAULT,
      scale: 0.88
    })
    .border({ width: 1, color: $r('app.color.glass_border') })
    .borderRadius(26)
    .shadow({ radius: 28, color: $r('app.color.glass_shadow'), offsetY: 12 })
  }

  @Builder
  buildAppInfoCard() {
    Column({ space: 9 }) {
      Row({ space: 10 }) {
        Column({ space: 2 }) {
          Text('关于 Starly')
            .fontSize(14)
            .fontWeight(FontWeight.Medium)
            .fontColor($r('app.color.text_primary'))
          Text(`版本 ${this.appVersionName} · 内部版本 ${this.appVersionCode}`)
            .fontSize(10)
            .fontColor($r('app.color.text_secondary'))
        }
        .layoutWeight(1)
        .alignItems(HorizontalAlign.Start)
        Text(this.isReleaseNotesExpanded ? '收起 ⌃' : '更新日志 ›')
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor('#FF175CD3')
      }
      .width('100%')
      .onClick(() => this.isReleaseNotesExpanded = !this.isReleaseNotesExpanded)

      if (this.isReleaseNotesExpanded) {
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.45', '2026-12-23',
          '• 新版 PC Bridge 配置「手机优先」后，桌面独占任务的新普通提问可在手机回答，原轮次继续\n' +
          '• 送达后等待 2 分钟，未提交转回电脑；敏感问题和权限审批不走手机优先通道')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.44', '2026-12-23',
          '• 已回答、电脑已处理或过期的提问自动移出聊天区。待回答卡可隐藏，从首页「需要处理」找回\n' +
          '• 回传暂不可用时也能先选答案，连接恢复后手动提交。配合新版 Bridge，支持回到它正在执行的原轮次，不另开任务')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.43', '2026-12-23',
          '• 修复断线后已结束的操作重新显示「运行中」的问题。历史翻页时可补齐漏收的执行结果、详情和图片\n' +
          '• 长对话优先只处理需要补齐的记录，流式输出减少旧消息刷新；切换任务后不再解析无用的正文和附件\n' +
          '• 同步数据不完整时保留现有对话并重新读取。修复复制内容带隐藏字符时的 Markdown 排版和消息去重问题')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.42', '2026-12-23',
          '• 配合新版 PC Bridge，Codex 可混选图片、视频，也能添加文档、表格、压缩包和代码。视频点封面就能预览\n' +
          '• 视频和文件分块预上传，支持断点续传和单项重试。单文件局域网 1 GB、公网 200 MB\n' +
          '• 全部校验完成后可一次提交，原生队列按原编号去重。电脑提供附件路径，支持的视频自动抽帧')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.41', '2026-12-23',
          '• 原生队列区分电脑已接收、已入队、正在核对和正在执行。正常回执立即显示\n' +
          '• 丢失回执时按原编号单条核对，累计在线 20 秒后仍无结果再提示；断线暂停计时，重连自动查证\n' +
          '• 手机重启后按电脑恢复待核对编号，配合新版 Bridge 查找精简回执。结果不确定时不重发')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.40', '2026-12-23',
          '• 配合新版 Bridge，原生队列发送前检查连接；区分尚未提交、已入队、正在执行和结果未知，回执丢失不重发\n' +
          '• 桌面占用时可预选下一轮，待生效时先核对再发送。模型可搜索，思考强度、速度和权限分开显示，修复关闭按钮重叠\n' +
          '• 历史同步不再补发完成通知；实时通知带任务名，已查看的轮次和重连后的重复事件不再提醒')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.39', '2026-12-22',
          '• 输入框工具栏自适应窄屏；原生队列可搜索模型，区分本轮执行与下轮设置，思考等级和速度按模型提供\n' +
          '• 配合新版 Bridge，可单独修改尚未开始的后台排队消息的模型，不改变原生队列或权限\n' +
          '• 修复手机指令重复气泡、执行后仍提示核对、运行卡片重复显示正文的问题')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.38', '2026-12-22',
          '• 配合新版 Bridge，同步桌面异步提问，点击通知查看原任务和选项\n' +
          '• 区分可回传和仅电脑端回答，切换网络后核对原题状态，避免重复提交')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.37', '2026-12-22',
          '• 自动模式下，启动时识别到移动数据就直接连接公网，回到家中 Wi-Fi 仍优先局域网\n' +
          '• 回到前台立即检查公网连接，复用正在建立的连接；建连和认证分别计时，弱网下减少重复等待\n' +
          '• 保留已加载的对话，恢复后按进度补读，不重复提交指令；连接日志新增前台探测和超时阶段')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.36', '2026-12-22',
          '• 回到前台优先同步当前对话，配合新版 Bridge，正文不再排在图片、任务列表和统计请求后面\n' +
          '• 加快长任务首次建索引和首屏预览，正在查看的任务更快收到新内容，连续更新仍合并处理\n' +
          '• 多台设备打开同一页时共享读取；切换网络时丢弃过期请求，兼容旧版 Bridge')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.35', '2026-12-22',
          '• 配合新版 Bridge，点原生队列旁的模型行，修改此任务后续轮次的模型、思考等级和速度，不打断当前轮次\n' +
          '• 有排队消息时需要确认；电脑独占时只读。未加载的空闲任务可手动临时连接，修改后断开\n' +
          '• 只提供电脑支持的档位，速度不明显示待同步；设置或队列有变化时提示刷新核对')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.34', '2026-12-21',
          '• 修复任务已结束却再次显示运行中、下一轮更新被旧消息挡住的问题，保留完成提醒\n' +
          '• 配合新版 Bridge，修复最终回复残留流式草稿、任务结束后命令仍显示运行中的问题\n' +
          '• 修复长对话历史翻页可能漏掉本地记录的问题，加快重复短消息的合并\n' +
          '• 修复长任务完成后可能漏掉队列回执的问题，按发送编号核对结果，不重复发送')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.33', '2026-12-21',
          '• 修复旧状态通知遮住当前轮次完成提醒的问题，异常序号不再阻断后续同步\n' +
          '• 配合新版 Bridge，修复任务误显示空闲、失败后状态回退和流式回复被旧记录覆盖的问题\n' +
          '• 上一轮迟到的命令结果在原位置更新，不再插到新对话底部\n' +
          '• 优化长对话历史翻页，修复本地预览以命令开头时可能漏掉更早消息的问题')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.32', '2026-12-21',
          '• 按发送编号核对回执，同文消息不再误确认；待确认指令达到上限时保留草稿，可手动核对\n' +
          '• 修复上一轮迟到的完成通知打断新一轮流式回复，以及历史翻页漏掉更早消息的问题\n' +
          '• 配合新版 Bridge，读取较慢时先显示本地预览；可视化文件已更新时提示刷新\n' +
          '• 减少重复检查附件的开销，限制已完成任务的缓存占用')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.31', '2026-12-21',
          '• 切换局域网和公网时清理旧的读取请求，保留待确认指令；修复连续发送时偶尔漏报发送失败\n' +
          '• 配合新版 Bridge，关闭附件预览后停止传输剩余分块；旧缩略图对应的原图已更新时提示刷新\n' +
          '• 修复命令密集时的消息错序、同一条流式回复分成两条，以及历史记录覆盖最新正文的问题\n' +
          '• 优化长对话首屏和历史索引，减少电脑内存占用；历史文件改写时重新核对，避免漏掉消息')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.30', '2026-12-20',
          '• 电脑离线时保留图片草稿，暂停预上传；重连后不再使用失效的上传编号\n' +
          '• 连续发指令时，旧回执不再覆盖新指令的提示；重复点击会明确提示未重复发送\n' +
          '• 加快大量项目排序和置顶任务显示，隐藏归档后不再出现只有归档任务的空项目\n' +
          '• 配合新版 Bridge 修复局域网显示在线却收不到更新的问题，公网认证就绪后再恢复投递\n' +
          '• 降低公网积压消息的处理开销，已解除配对的设备不再阻塞其他手机\n' +
          '• 公网撤销设备和重命名以网关确认为准，原电脑移除后不自动切换到其他电脑')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.29', '2026-12-20',
          '• 修复任务列表被旧回复覆盖或异常清空的问题，数据不完整时保留已有任务，减少大列表刷新卡顿\n' +
          '• 公网电脑离线时暂停自动读取，保留待确认指令；重新上线后恢复所选对话和归档同步\n' +
          '• 修复切换电脑后自动刷新停止或一直加载的问题；归档读取遇到旧回复时自动补读一次\n' +
          '• 配合新版 Bridge 避免旧回复覆盖新标题、模型和订阅额度，订阅额度异常不再影响任务读取\n' +
          '• 配合新版网关分批补发积压消息，缩短首条等待时间并降低内存占用')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.28', '2026-12-20',
          '• 公网状态以选中的电脑为准，重新上线后恢复任务同步；切回局域网时不再等待旧公网列表请求超时\n' +
          '• 取消排队和重试时防止重复点击，回执超时只核对队列，不自动重发；配合新版 Bridge 拒绝过期操作\n' +
          '• 桌面提问内容变化时清除失效选择，重复刷新时保留有效回答和审批确认，电脑离线时禁止提交\n' +
          '• DeepSeek 历史记录遇到只有工具操作的片段时保留已读消息，补齐中间缺失的对话\n' +
          '• 优化 DeepSeek 长对话的流式更新，减少每次输出重复整理整段记录的开销')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.27', '2026-12-20',
          '• 打开任务时首屏不再等待实时订阅回调，旧请求卡住也能继续读新对话、任务列表和附件\n' +
          '• 修复停止和取消排队偶尔无响应的问题，切换连接后忽略旧请求的失败提示，不自动重发指令\n' +
          '• 取消图片上传、断线或超时后及时释放上传位置，重试大图时避免旧分块干扰\n' +
          '• 公网读取取消或超时后不再阻塞后续发送，直连没有响应时自动改用中继读取对话和附件\n' +
          '• 忽略迟到的审批状态和不完整的提问，避免待处理卡片消失或按钮误变灰\n' +
          '• DeepSeek 自动跳过只有工具记录的空页，翻看历史时保持阅读位置，回到最新后不被旧翻页拉回')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.26', '2026-12-20',
          '• 切回长对话时优先显示最近的完整消息，旧缓存不再覆盖任务状态、模型和权限\n' +
          '• 修复重复发送相同文字时，历史消息误确认或隐藏新指令的问题\n' +
          '• 排队指令和聊天记录无法一一对应时，单独显示排队项，避免从旧消息误取消或引导\n' +
          '• 清理重连后过期的排队和失败提示，保留回执未知的指令；迟到回执不再覆盖当前任务状态\n' +
          '• 减少重复缓存和写入开销，保存中断时保留上次完整记录')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.25', '2026-12-20',
          '• 打开任务时保留已收到的首屏，优先补读缺失片段，避免重复加载整页\n' +
          '• 修复流式续写和重复刷新时图片、链接消失的问题，图片数量变化时不再沿用旧缩略图\n' +
          '• 已完成的回复不再被迟到的半句覆盖，补读期间可继续翻看历史消息')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.24', '2026-12-20',
          '• 历史翻页中途超时或断网时保留已收到的正文，下次加载可从断点继续\n' +
          '• 修复流式回复与历史记录重叠时的重复、漏字和图片丢失，补回旧消息不再错排到最新回复之后或误报未读\n' +
          '• 优化长对话补读，只更新任务状态时不再对整段聊天重复去重')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.23', '2026-12-20',
          '• 流式回复时减少任务列表和目标栏的重复刷新，保留目标展开状态和编辑草稿\n' +
          '• 浏览器操作标题完整后再显示，不再把半截标记算作未读消息，保留代码示例\n' +
          '• 修复断线补读时异常数据阻挡后续任务状态更新的问题，避免已完成仍显示「正在执行」')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.22', '2026-12-20',
          '• 修复流式回复收尾时，最终正文改写开头或只返回图片，手机仍停在旧内容的问题\n' +
          '• 文字和附件分批到达时保留对应图片和链接，避免旧进度覆盖已完成的回复\n' +
          '• 修复命令已有结果却仍显示「进行中」的问题，保留失败状态和详情入口\n' +
          '• 同一位置换图、文件更新或多次引用时刷新对应卡片，减少长回复的重复排版')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.21', '2026-12-20',
          '• 修复刚打开任务就弹出键盘时，历史翻页和断线补读可能一直等待的问题\n' +
          '• 切换任务或返回最新消息时，旧键盘事件不再抢走阅读位置；连续翻页时保留最新的载入提示\n' +
          '• 修复重连后已显示最终回复，任务却仍显示「正在执行」的一种情况\n' +
          '• 重连补发时合并同一回复的连续纯文字更新，保留命令、附件和状态变化；在线时仍逐段显示')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.20', '2026-12-20',
          '• 修复流式回复在同步后停在半句、重复显示或被旧片段覆盖的问题，保留最终回复中的图片和附件\n' +
          '• 断线重连后继续补齐跨页缺失的对话，电脑确认的记录排在仍待发送的指令前面\n' +
          '• 翻看历史时保持阅读位置，减少命令合并或快速切换任务后意外跳到底部的情况\n' +
          '• 长对话中，连续追加的文字可直接更新当前气泡，减少重复检查整段历史')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.19', '2026-12-19',
          '• 点击等待回答通知可从 DeepSeek 返回对应的 Codex 任务，优先展开通知中的问题，单题也能查看完整题干\n' +
          '• 在「连接与任务」查看桌面提问状态，区分电脑未开启监听、等待共享服务和监听就绪\n' +
          '• 电脑离线时暂停提交答案；旧消息不会重新打开已解决的问题，断线后不自动重发答案\n' +
          '• 配合新版 Bridge 分页检查已加载任务，减少任务较多时漏掉桌面提问的情况。监听仍需在电脑上开启')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.18', '2026-12-19',
          '• 只缺对话内容时不再刷新整个任务列表；实时消息已补齐时，跳过多余的补读\n' +
          '• 核对电脑补发的消息顺序，遇到缺段时保留当前画面，重新读取最近内容\n' +
          '• 从缓存打开任务时核对最近正文，恢复同步后取消旧重试；重试用尽时提示手动刷新\n' +
          '• 电脑同步会话更新后，旧会话的回包不再让对话和历史翻页一直等待超时')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.17', '2026-12-19',
          '• 快速切换任务、关闭对话或回到最新时，停止过时的读取，避免迟到的内容干扰当前对话\n' +
          '• 历史补读超时或断线后停止旧请求，恢复时按当前进度继续读取\n' +
          '• 直连读取已取消或已切换通道时，不再重复转发到公网，也不会关闭新连接\n' +
          '• 有目标的任务共用当前刷新请求，减少慢网络下的重复加载')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.16', '2026-12-19',
          '• 公网排队、限流重试和重连时跳过已过期的指令；已尝试发送的指令保留回执核对\n' +
          '• 关闭附件后停止排队读取，忽略迟到、重复或文件不匹配的回包\n' +
          '• 停止已过期的任务列表、对话补读和统计请求，减少公网排队等待\n' +
          '• 修复 DeepSeek 切换会话后旧分页混入、错误回执导致输入框无法继续编辑的问题\n' +
          '• DeepSeek 发送超时时，确认尚未发出则保留草稿供编辑，结果未知时只核对不重发')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.15', '2026-12-19',
          '• 任务列表超时后可重新刷新，迟到的结果不再覆盖新列表；后台更新保留已归档任务\n' +
          '• 双栏对话也能跟进任务进度，切换任务后核对旧指令不会打断当前对话同步\n' +
          '• 修复 DeepSeek 入口偶尔消失的问题，切换电脑时阻止把原会话的消息发给另一台电脑\n' +
          '• DeepSeek 重连时保留连续的历史记录，重复收到相同记录不再提示新消息\n' +
          '• 语音输入页等待确认时防止重复发送，上一条回执不再清空新草稿')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.14', '2026-12-19',
          '• 切换 Codex 任务或新建任务的项目时，分别暂存文字和图片草稿，切回来可继续编辑\n' +
          '• 离开任务后，迟到的语音识别结果不再写入其他输入框\n' +
          '• 修复移除图片后仍可能带图发送的问题，切换电脑时停止原连接上的图片传输\n' +
          '• 创建任务时避免重复提交；回执迟到不再打断其他草稿，超时保留原稿并提示核对任务列表\n' +
          '• 对话同步缺失时自动重试补读，不重发指令；读取失败不再把已发送的消息标成失败')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.13', '2026-12-19',
          '• 长对话补读期间收到新进度，也能继续补齐中间的执行记录\n' +
          '• 配合新版 PC Bridge，区分页内缺口和更早的历史，减少重复读取和无效的加载提示\n' +
          '• 切换任务或断线后，旧的补读请求不会把记录插入新会话\n' +
          '• 查看文件、网页和图片时保留未读状态，关闭预览后按实际阅读位置恢复跟随')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.12', '2026-12-19',
          '• 执行记录按顺序穿插在正文中，连续的命令、修改和看图操作合并显示，遇到新正文就分组\n' +
          '• 配合新版 PC Bridge，长对话先显示正文，缩略图按需加载，点图可放大查看\n' +
          '• 翻看历史时，点右下角箭头可回到最新消息，即使没有未读也能使用\n' +
          '• 修复历史记录被误算为未读、滑到底后新消息提示不消失，以及翻页时跳回旧位置的问题\n' +
          '• 改善流式回复衔接，恢复连接后自动重试当前可见的缩略图')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.11', '2026-12-01',
          '• Codex 项目列表支持一键收起，显示项目总数，并记住上次的展开状态\n' +
          '• 收起项目后仍可看最近任务、进入聊天和搜索\n' +
          '• DeepSeek 会话显示电脑记录的模型；切换尚未生效时区分「下次使用」和「上次使用」\n' +
          '• 模型显示需配套 PC Bridge，模型切换仍在电脑端')
        Divider().color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.10', '2026-12-01',
          '• 电脑任务新增与 Codex 并列的 DeepSeek Harness 入口\n' +
          '• 同步现有会话、分页与流式回复，发送去重，断线核对原回执而不重发')
        Divider()
          .color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.9', '2026-11-30',
          '• 发送后的首条气泡和首段回复进入屏幕后轻微上移、淡入，回执和流式更新不重播\n' +
          '• 执行命令完成后停留 2.8 秒，再逐帧向上收合至「本轮过程」，只有汇总下沿轻扣一下\n' +
          '• 新命令和执行摘要只刷新变动行，合并跟底滚动，减少聊天内容闪跳\n' +
          '• 原生队列保留模型和思考强度，移除无法确认的模型速度档')
        Divider()
          .color($r('app.color.glass_border'))
        this.buildAppReleaseNotesEntry('2.1.8', '2026-11-28',
          '• 配合新版 PC Bridge 加速长任务首次建立历史索引，失败时自动回退\n' +
            '• 首页显示电脑 CPU 和内存，任务输入框下方显示实测输出速度和累计 Token\n' +
            '• 原生队列旁显示电脑端的模型、思考强度和速度档\n' +
            '• 实时完成的命令短暂停留后回弹归档，翻看历史时暂停动效\n' +
            '• 任务右上角改为圆形连接状态，在线、切换、离线和异常各有持续动效\n' +
            '• Codex 处理中增加星点微弹和文字扫光，扫过末尾三个点\n' +
            '• 修复长指令在聊天气泡右侧截字的问题\n' +
            '• 历史入口和新消息提示采用 Q 弹动效，正文保持稳定\n' +
            '• 修复历史翻页跳动，确认滚到最新后才收起新消息提示\n' +
            '• 修复 Codex 界面标记出现在回复正文的问题\n' +
            '• 新推送的消息以「微弹入」显示，已显示的回复更新时不重播\n' +
            '• 翻阅历史时保留当前位置，新消息只提示，不拉回底部\n' +
            '• 任务详情支持打开网页、下载文件和保存图片\n' +
            '• 图片支持点击放大、缩放和拖动查看\n' +
            '• 优化任务状态、排队信息和消息去重\n' +
            '• 优化局域网优先、公网中继兜底的双通道连接')
      }
    }
    .width('100%')
    .padding(12)
    .backgroundColor('#12FFFFFF')
    .border({ width: 1, color: $r('app.color.glass_border') })
    .borderRadius(14)
  }

  @Builder
  buildAppReleaseNotesEntry(version: string, date: string, notes: string) {
    Column({ space: 6 }) {
      Row() {
        Text(`Starly ${version}`)
          .fontSize(12)
          .fontWeight(FontWeight.Bold)
          .fontColor($r('app.color.text_primary'))
        Blank()
        Text(date)
          .fontSize(9)
          .fontColor($r('app.color.text_secondary'))
      }
      .width('100%')
      Text(notes)
        .width('100%')
        .fontSize(10)
        .lineHeight(17)
        .fontColor($r('app.color.text_secondary'))
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  buildCodexRemoteHome(compact: boolean) {
    Column() {
      if (this.workspaceSearchOpen) {
        Row({ space: 6 }) {
          Image($r('app.media.studio_search')).width(17).height(17)
          TextInput({ text: this.codexSearchText, placeholder: '搜索任务、项目或消息' })
            .layoutWeight(1).height(39).fontSize(13).backgroundColor(Color.Transparent)
            .onChange((value: string) => { this.codexSearchText = value; })
          Button('取消').fontColor('#6252B9').fontSize(13).height(36).backgroundColor(Color.Transparent)
            .onClick(() => this.toggleWorkspaceSearch())
        }.width('100%').padding({ left: 12 }).backgroundColor(Color.White).borderRadius(13)
          .margin({ bottom: 6 }).transition(codexFoldTransition())
      }
      if (this.sharedUris.length && !this.showInlineStudio() && !this.isCodexConversationOpen) {
        this.buildShareOffer(false)
      }
      if (this.codexError.length > 0) {
        Text(this.codexSyncWarningText()).width('100%').fontSize(11).fontColor('#B54708').padding(6)
          .onClick(() => this.refreshCodex())
      }
      Scroll(this.workspaceScroller) {
        Column({ space: 6 }) {
          if (this.workspaceSection === 'events') {
            this.buildWorkspaceFeed()
          } else if (this.workspaceSection === 'projects') {
            this.buildWorkspaceTree()
          } else {
            this.buildWorkspaceRecent()
          }
        }.width('100%').padding({ bottom: 16, left: 2, right: 2 })
      }
      .width('100%').layoutWeight(1).align(Alignment.TopStart)
      .scrollBar(BarState.Off).edgeEffect(EdgeEffect.Spring)
      this.buildCodexRemoteFooter()
    }
    .width(compact ? this.codexSidebarWidth() : this.codexRemoteHomeWidth()).height('100%')
    .padding(compact ? 10 : 0).borderRadius(compact ? 22 : 0)
    .backgroundColor(compact ? '#C9F6F8FE' : Color.Transparent).clip(true)
  }

  @Builder
  buildWorkspaceRecent() {
    Column({ space: 6 }) {
      if (this.selectedCodexProject.length === 0) {
        if (!this.codexSearchText.trim()) {
          this.buildWorkspacePriority()
        }
        this.buildWorkspaceComputer()
        Row({ space: 6 }) {
          Button('聊天').height(42).fontSize(13).fontColor('#544E8F').backgroundColor('#9FFFFFFF')
            .borderRadius(12).accessibilityText('查看非项目聊天')
            .onClick(() => this.selectedCodexProject = '__starly_chats__')
          this.buildCodexProjectSectionHeader()
        }.width('100%')
        if (!this.codexHomeProjectsCollapsed) {
          ForEach(this.codexHomeProjects(), (project: string) => {
            Row({ space: 10 }) {
              Image($r('app.media.studio_folder')).width(16).height(16)
                .supportSvg2(true).colorFilter(codexIconTint('#677694'))
              Text(this.codexProjectName(project)).layoutWeight(1).fontSize(14).fontColor('#26324A')
                .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
              Image($r('app.media.codex_execution_chevron')).width(13).height(13).rotate({ angle: -90 })
            }
            .width('100%').height(39).padding({ left: 13, right: 12 }).borderRadius(12)
            .backgroundColor('#8FFFFFFF').transition(codexFoldTransition())
            .onClick(() => { this.selectedCodexProject = project; this.workspaceTop(); })
          }, (project: string): string => project)
        }
      }

      Text(this.selectedCodexProject ? '‹  ' + this.codexProjectName(this.selectedCodexProject) : '最近会话')
        .fontSize(14).fontColor('#273149').fontWeight(FontWeight.Bold)
        .width('100%').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        .padding({ left: 5, bottom: 6, top: 10 })
        .onClick(() => { this.selectedCodexProject = ''; this.workspaceTop(); })
      Column() {
        if (!this.codexRemoteHomeTasks().length) {
          this.buildWorkspaceEmpty()
        }
        ForEach(this.codexRemoteHomeTasks(), (task: CodexTask) => {
          this.buildWorkspaceTask(task, false)
        }, (task: CodexTask): string => this.codexTaskRenderKey(task, 'remote'))
      }.width('100%').padding(7).backgroundColor('#FAFFFFFF').borderRadius(19)
    }.width('100%').transition(codexFoldTransition())
  }

  @Builder
  buildWorkspaceComputer() {
    Row({ space: 7 }) {
      Image($r('app.media.studio_lan_online')).width(17).height(17)
      Text(this.selectedGatewayDevice()?.displayName || '当前电脑').layoutWeight(1).fontSize(11)
        .fontColor('#45526A').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
      CodexComputerLoad({ metrics: this.visibleCodexMetrics(false) })
      if (this.codexAvailable && this.codexQuota.remainingPercent >= 0) {
          Column({ space: 1 }) {
            Text('额度 ' + Math.round(this.codexQuota.remainingPercent) + '%').fontSize(10).fontColor('#235CAB')
            if (this.codexQuota.resetCredits >= 0) {
              Text('重置 ' + this.codexQuota.resetCredits + ' 次').fontSize(9).fontColor('#64748B')
            }
          }.alignItems(HorizontalAlign.Start)
      }
      Image($r('app.media.studio_more')).width(18).height(18)
    }
    .width('100%').height(38).padding({ left: 6, right: 5 })
    .accessibilityText(this.selectedGatewayDeviceStatusText() + '，连接和配对设置')
    .onClick(() => this.togglePairingPanel())
  }

  @Builder
  buildWorkspaceEmpty() {
    Text(this.codexLoading ? '正在同步任务…' : this.codexError && !this.codexAvailable ?
      '任务加载失败，点击上方提示重试' : this.codexSearchText ? '没有匹配的任务' : '这里还没有任务')
      .width('100%').textAlign(TextAlign.Center).fontSize(13).fontColor('#69768C').padding(25)
  }

  @Builder
  buildWorkspaceTask(task: CodexTask, tree: boolean) {
    Row({ space: 10 }) {
      if (!tree) {
        Image(this.isCodexTaskPinned(task.id) ? $r('app.media.studio_spark') :
          (this.canShowCodexTaskStatus() && this.effectiveCodexStatus(task) === 'active' ?
            $r('app.media.studio_pulse') : $r('app.media.studio_chat')))
          .width(35).height(35).padding(8).borderRadius(12)
          .supportSvg2(true).colorFilter(codexIconTint(
            this.canShowCodexTaskStatus() && this.effectiveCodexStatus(task) === 'active' ? '#17765E' : '#5850A4'))
          .backgroundColor(this.canShowCodexTaskStatus() && this.effectiveCodexStatus(task) === 'active' ? '#DBF5EC' : '#EEEBFD')
      }
      Column({ space: 3 }) {
        Text(task.title || 'Codex 任务').width('100%').fontSize(tree ? 13 : 14)
          .fontWeight(FontWeight.Medium).fontColor(tree && task.id === this.selectedCodexTaskId ? '#265DB9' : '#202637')
          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        if (!tree) {
          Text(this.selectedCodexProject && task.preview ? task.preview :
            (this.isCodexGeneratedChatWorkspace(task.cwd) ? '聊天' : this.codexProjectName(task.cwd)) + '  ·  Codex')
            .fontSize(11).fontColor('#69768C').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        }
      }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      if (this.isCodexTaskPinned(task.id)) {
        Text('置顶')
          .fontSize(9)
          .fontColor('#175CD3')
      }
      if (!this.canShowCodexTaskStatus()) {
        Text(this.isConnected && this.codexInitialSyncPending ? '同步中' : '状态待同步')
          .fontSize(10)
          .fontColor('#69768C')
      } else if (this.effectiveCodexStatus(task) === 'active') {
        Text('正在执行')
          .fontSize(10)
          .fontWeight(FontWeight.Medium)
          .fontColor('#067647').padding(5).borderRadius(8).backgroundColor('#E3F7EE')
      } else if (this.codexTaskUnreadCount(task.id) > 0) {
        Text(`${this.codexTaskUnreadCount(task.id)} 未读`)
          .fontSize(9)
          .fontColor('#175CD3')
      } else {
        Text(this.effectiveCodexStatus(task) === 'interrupted' ? '已中断' :
          this.formatCodexRelativeTime(task.updatedAt))
          .fontSize(10)
          .fontColor('#69768C')
      }
    }
    .width('100%').padding({ left: 9, right: 8, top: 11, bottom: 11 }).borderRadius(12)
    .backgroundColor(task.id === this.selectedCodexTaskId ? (tree ? '#E5EFFF' : '#F2F0FF') : Color.Transparent)
    .onClick(() => this.openRemoteCodexTask(task.id))
    .gesture(LongPressGesture({ repeat: false }).onAction((event: GestureEvent) => this.openCodexTaskMenu(task.id, event)))
  }

  private workspacePendingItems(): WorkspaceEvent[] {
    return workspacePending(this.codexAttentionQuestions(), this.approvalQueue, this.codexQueueItems);
  }

  private workspaceEvents(): WorkspaceEvent[] {
    const live = this.canShowCodexTaskStatus();
    return workspaceFeed(this.workspacePendingItems(),
      this.codexTasks.filter((task: CodexTask): boolean => !task.archived || this.showArchivedCodexTasks),
      this.workspaceFilter, this.codexSearchText,
      (task: CodexTask): string => live ? this.effectiveCodexStatus(task) : 'unknown');
  }

  private workspaceTop(): void {
    try { this.workspaceScroller.scrollEdge(Edge.Top); } catch (_error) {}
  }

  private toggleWorkspaceSearch(): void {
    this.getUIContext().animateTo(codexFoldTiming(), () => {
      this.workspaceSearchOpen = !this.workspaceSearchOpen;
      if (!this.workspaceSearchOpen) this.codexSearchText = '';
    });
    this.workspaceTop();
  }

  private selectWorkspaceSection(section: string): void {
    if (this.workspaceSection !== section || this.selectedCodexProject.length) {
      this.getUIContext().animateTo(codexFoldTiming(), () => {
        this.selectedCodexProject = '';
        this.workspaceSection = section;
        this.workspaceFilter = 'all';
      });
    }
    this.workspaceTop();
  }

  private openWorkspaceEvent(item: WorkspaceEvent): void {
    if (item.kind === 'approval') {
      this.openApprovalFromAttention(item.id);
    } else if (item.kind === 'question') {
      this.handleNotificationTaskOpen(item.threadId, item.id);
    } else if (item.threadId) {
      this.openRemoteCodexTask(item.threadId);
      if (item.kind === 'queue') this.codexQueuePanelExpanded = true;
    }
  }

  @Builder
  buildWorkspacePriority() {
    // Builder arguments are snapshots in ArkUI V1. Observe the pending data
    // here and keep the displayed question and its click target together.
    Repeat<WorkspaceEvent>(this.workspacePendingItems().slice(0, 1))
      .each((entry: RepeatItem<WorkspaceEvent>) => {
        this.buildPriorityCard(entry.item)
      }).key((item: WorkspaceEvent): string => JSON.stringify([item.kind, item.id, item.threadId,
        item.label, item.caption, this.workspacePendingItems().length]))
  }

  @Builder
  buildPriorityCard(item: WorkspaceEvent) {
      Stack({ alignContent: Alignment.End }) {
        ForEach([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11], (index: number) => {
          Ellipse({ width: 115, height: 62 }).fill(Color.Transparent).stroke('#3AFFFFFF').strokeWidth(1)
            .rotate({ angle: -76 + index * 7 }).translate({ x: 16 })
        }, (index: number): string => 'star-orbit-' + index)
        Column({ space: 9 }) {
          Row({ space: 7 }) {
            Image($r('app.media.studio_spark')).width(17).height(17)
              .supportSvg2(true).colorFilter(codexIconTint('#FFFFFF'))
            Text(this.codexAttentionTaskTitle(item.threadId)).fontSize(12).layoutWeight(1)
              .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).fontColor(Color.White)
            Text(this.isConnected ? item.label : '离线 · 待同步').fontSize(11).fontColor(Color.White)
          }.width('100%').onClick(() => this.openWorkspaceEvent(item))
          Text(item.caption).fontSize(16).lineHeight(23).maxLines(2).fontWeight(FontWeight.Medium)
            .fontColor(Color.White).textOverflow({ overflow: TextOverflow.Ellipsis }).padding({ right: 40 })
            .onClick(() => this.openWorkspaceEvent(item))
          Row() {
            Text(this.isConnected && item.label === '等待回答' ? '去回答  →' : '查看详情  →')
              .fontSize(12).fontWeight(FontWeight.Medium).fontColor('#514899')
              .backgroundColor(Color.White).padding({ left: 12, right: 12, top: 7, bottom: 7 }).borderRadius(12)
              .onClick(() => this.openWorkspaceEvent(item))
            Blank()
            if (this.workspacePendingItems().length > 1) {
              Button('全部待处理 · ' + this.workspacePendingItems().length).height(34).fontSize(12).fontColor(Color.White)
                .backgroundColor('#2654519A')
                .onClick(() => {
                  this.selectWorkspaceSection('events');
                  this.workspaceFilter = 'action';
                })
            }
          }.width('100%')
        }.width('100%').alignItems(HorizontalAlign.Start).padding(16)
      }.width('100%').borderRadius(20).clip(true)
        .linearGradient({ angle: 120, colors: [['#564FA9', 0], ['#8073DD', 1]] })
        .shadow({ radius: 11, color: '#25564FA9', offsetY: 5 })
        .transition(codexFoldTransition())
  }

  @Builder
  buildWorkspaceFilter(value: string, label: string) {
    Button(value === 'action' ? label + ' ' + this.workspacePendingItems().length : label,
      { type: ButtonType.Normal }).height(35).fontSize(12).borderRadius(18)
      .padding({ left: 12, right: 12 })
      .fontColor(this.workspaceFilter === value ? Color.White : '#725D50')
      .backgroundColor(this.workspaceFilter === value ? '#372C24' : '#FFFFFAF6')
      .animation({ duration: 210, curve: Curve.EaseOut })
      .onClick(() => {
        this.workspaceFilter = value;
        this.workspaceTop();
      })
  }

  @Builder
  buildWorkspaceFeed() {
    Column({ space: 6 }) {
      Row({ space: 6 }) {
        this.buildWorkspaceFilter('all', '全部动态')
        this.buildWorkspaceFilter('action', '待处理')
        this.buildWorkspaceFilter('done', '已完成')
      }.width('100%').margin({ bottom: 9 })
      if (!this.canShowCodexTaskStatus()) {
        Text('等待电脑同步，以下记录可能已过期').fontColor('#915324').fontSize(12)
      }
      if (this.workspaceEvents().length === 0) {
        Text(this.codexSearchText ? '没有匹配的动态' : this.workspaceFilter === 'action' ?
          '暂无待处理事项' : '暂无记录').fontSize(13).fontColor('#806F62')
          .padding(26).width('100%').textAlign(TextAlign.Center)
      }
      Repeat<WorkspaceEvent>(this.workspaceEvents())
        .each((entry: RepeatItem<WorkspaceEvent>) => {
          Row({ space: 10 }) {
            Column() {
              Image(entry.item.action ? (entry.item.kind === 'queue' ? $r('app.media.codex_studio_queue') :
                $r('app.media.studio_chat')) : entry.item.done ? $r('app.media.codex_composer_check') :
                $r('app.media.studio_pulse')).width(30).height(30).padding(7).borderRadius(15)
                .supportSvg2(true).colorFilter(codexIconTint(entry.item.action ? '#BB522A' : '#806F62'))
                .backgroundColor(entry.item.action ? '#FFEADC' : '#F3ECE6')
              Divider().vertical(true).height(52).color('#D7C9BD')
            }.width(32)
            Column({ space: 5 }) {
              Row() {
                Text(entry.item.title).fontSize(14).fontWeight(FontWeight.Medium).fontColor('#382F29')
                  .layoutWeight(1).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                Text(this.formatCodexRelativeTime(entry.item.stamp)).fontSize(11).fontColor('#867469')
              }.width('100%')
              Text(entry.item.caption).fontSize(12).fontColor('#645449')
                .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text(entry.item.label + (entry.item.action ? '  ›' : '')).fontSize(11)
                .fontColor(entry.item.action ? '#A6411F' : '#776456')
                .padding(entry.item.action ? 6 : 0).borderRadius(9)
                .backgroundColor(entry.item.action ? '#FFEADC' : Color.Transparent)
            }.layoutWeight(1).alignItems(HorizontalAlign.Start).padding(12).borderRadius(16)
              .backgroundColor(entry.item.action ? Color.White : Color.Transparent)
              .border({ width: entry.item.action ? 1 : 0, color: '#F6D2BC' })
          }.alignItems(VerticalAlign.Top).width('100%')
            .onClick(() => this.openWorkspaceEvent(entry.item))
        }).key((item: WorkspaceEvent): string => item.kind + ':' + item.id)
    }.width('100%').alignItems(HorizontalAlign.Start).backgroundColor('#FFFAF6').borderRadius(19)
      .padding(10).transition(codexFoldTransition())
  }

  private workspaceGroups(): WorkspaceProject[] {
    const groups = new Map<string, WorkspaceProject>();
    this.displayedCodexTasks().forEach((task: CodexTask): void => {
      const project = !task.cwd.trim() || this.isCodexGeneratedChatWorkspace(task.cwd) ?
        '__starly_chats__' : task.cwd.trim();
      const group = groups.get(project) ?? new WorkspaceProject(project);
      group.tasks.push(task);
      group.latest = Math.max(group.latest, task.updatedAt);
      groups.set(project, group);
    });
    return Array.from(groups.values()).sort((a: WorkspaceProject, b: WorkspaceProject): number => b.latest - a.latest);
  }

  @Builder
  buildWorkspaceTree() {
    Column({ space: 6 }) {
      this.buildWorkspaceComputer()
      Row() {
        Text('我的项目').fontSize(14).fontColor('#25354C').fontWeight(FontWeight.Medium)
        Blank()
        Button(this.workspaceProjects.length ? '全部收起' : '全部展开').fontSize(12).fontColor('#41679A')
          .backgroundColor(Color.Transparent).height(36)
          .onClick(() => this.getUIContext().animateTo(codexFoldTiming(), () => {
            this.workspaceProjects = this.workspaceProjects.length ? [] :
              this.workspaceGroups().map((g: WorkspaceProject): string => g.path);
          }))
      }.width('100%')
      if (!this.displayedCodexTasks().length) {
        this.buildWorkspaceEmpty()
      }
      Repeat<WorkspaceProject>(this.workspaceGroups())
        .each((entry: RepeatItem<WorkspaceProject>) => {
          Column() {
            Row({ space: 8 }) {
              Image($r('app.media.codex_execution_chevron')).width(14).height(14)
                .rotate({ angle: this.workspaceProjects.includes(entry.item.path) ? 0 : -90 })
                .animation({ duration: 180, curve: Curve.EaseOut })
              Image($r('app.media.studio_folder')).width(29).height(29).padding(6)
                .supportSvg2(true).colorFilter(codexIconTint('#2264C9'))
                .backgroundColor('#E0EDFF').borderRadius(9)
              Text(this.codexProjectName(entry.item.path)).fontSize(14).fontWeight(FontWeight.Medium)
                .layoutWeight(1).fontColor('#25354C').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text(entry.item.tasks.length + ' 个任务').fontSize(11).fontColor('#667894')
            }.height(46).width('100%').onClick(() => {
              const path = entry.item.path;
              this.getUIContext().animateTo(codexFoldTiming(), () => {
                this.workspaceProjects = this.workspaceProjects.includes(path) ?
                  this.workspaceProjects.filter((p: string): boolean => p !== path) : [...this.workspaceProjects, path];
              });
            })
            if (this.workspaceProjects.includes(entry.item.path)) {
              Column() {
                ForEach(entry.item.tasks, (task: CodexTask) => {
                  this.buildWorkspaceTask(task, true)
                }, (task: CodexTask): string => this.codexTaskRenderKey(task, 'tree'))
              }.width('96%').padding({ left: 10 }).border({ width: { left: 1 }, color: '#DCE5F6' })
                .transition(codexFoldTransition())
            }
          }.width('100%').alignItems(HorizontalAlign.End)
        }).key((group: WorkspaceProject): string => group.path)
    }.width('100%').padding(10).borderRadius(18).backgroundColor('#F7F9FD')
      .transition(codexFoldTransition())
  }

  @Builder
  buildWorkspaceTab(section: string, label: string, icon: Resource) {
    Button({ type: ButtonType.Normal }) {
      Column({ space: 3 }) {
        Stack({ alignContent: Alignment.TopEnd }) {
          Image(icon).width(23).height(21).padding(1)
            .supportSvg2(true).colorFilter(codexIconTint(this.workspaceSection === section ? this.workspaceAccent() : '#72829A'))
          if (section === 'events' && this.workspacePendingItems().length > 0) {
            Circle().width(7).height(7).fill('#EC7859').translate({ x: 4 })
          }
        }
        Text(label).fontSize(11).fontWeight(FontWeight.Medium)
          .fontColor(this.workspaceSection === section ? this.workspaceAccent() : '#72829A')
      }.scale({ x: this.workspaceSection === section ? 1.05 : 1, y: this.workspaceSection === section ? 1.05 : 1 })
        .animation({ duration: 280, curve: curves.cubicBezierCurve(0.2, 1.3, 0.45, 1) })
    }.height(52).layoutWeight(1).padding(0).backgroundColor(Color.Transparent).accessibilityText(label)
      .onClick(() => this.selectWorkspaceSection(section))
  }

  private workspaceAccent(): string {
    return this.workspaceSection === 'projects' ? '#2264C9' : this.workspaceSection === 'events' ? '#BB522A' : '#6252B9';
  }


  @Builder
  buildCodexProjectSectionHeader() {
    Button({ type: ButtonType.Normal }) {
      Row({ space: 7 }) {
        Text('项目')
          .fontSize(14)
          .fontWeight(FontWeight.Bold)
          .fontColor($r('app.color.text_primary'))
        Text(`${this.codexProjects().length} 个`)
          .fontSize(11)
          .fontColor($r('app.color.text_secondary'))
        Blank()
        Text(this.codexHomeProjectsCollapsed ? '展开' : '收起')
          .fontSize(11)
          .fontColor($r('app.color.text_secondary'))
        Image($r('app.media.codex_execution_chevron'))
          .width(16)
          .height(16)
          .rotate({ angle: this.codexHomeProjectsCollapsed ? -90 : 0 })
          .animation({ duration: 180, curve: Curve.EaseOut })
      }
      .width('100%')
      .padding({ left: 9, right: 9 })
    }
    .layoutWeight(1)
    .height(44)
    .padding(0)
    .borderRadius(10)
    .backgroundColor($r('app.color.glass_surface'))
    .accessibilityText(`${this.codexHomeProjectsCollapsed ? '展开' : '收起'}项目，${this.codexProjects().length} 个`)
    .onClick((): void => this.toggleCodexHomeProjects())
  }

  @Builder
  buildCodexRemoteHeader(showProjectNavigation: boolean) {
    Row({ space: 10 }) {
      if (showProjectNavigation && this.selectedCodexProject.length > 0) {
        Button('‹')
          .width(40)
          .height(40)
          .padding(0)
          .fontSize(28)
          .fontColor($r('app.color.text_primary'))
          .backgroundColor(Color.Transparent)
          .onClick(() => this.selectedCodexProject = '')
      }
      Column({ space: 2 }) {
        Text(showProjectNavigation && this.selectedCodexProject.length > 0 ?
          this.codexProjectName(this.selectedCodexProject) : 'Remote')
          .fontSize(18)
          .fontWeight(FontWeight.Bold)
          .fontColor($r('app.color.text_primary'))
          .maxLines(1)
        Text(this.selectedGatewayDeviceStatusText())
          .fontSize(10)
          .fontColor(this.isConnected ? '#067647' : $r('app.color.text_secondary'))
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .layoutWeight(1)
      .alignItems(HorizontalAlign.Start)
      Column({ space: 1 }) {
        Text(this.codexAvailable && this.codexQuota.remainingPercent >= 0 ?
          `订阅剩余 ${Math.round(this.codexQuota.remainingPercent)}%` : '订阅额度 --')
          .fontSize(9)
          .fontWeight(FontWeight.Medium)
          .fontColor(this.codexAvailable ? '#175CD3' : $r('app.color.text_secondary'))
        Text(this.codexAvailable && this.codexQuota.resetCredits >= 0 ? `重置 ${this.codexQuota.resetCredits} 次` : '重置 --')
          .fontSize(8)
          .fontColor($r('app.color.text_secondary'))
      }
      .padding({ left: 9, right: 9, top: 5, bottom: 5 })
      .alignItems(HorizontalAlign.Start)
      .backgroundColor('#7AFFFFFF')
      .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THIN, {
        colorMode: ThemeColorMode.SYSTEM,
        adaptiveColor: AdaptiveColor.DEFAULT,
        scale: 0.88
      })
      .border({ width: 1, color: '#8AFFFFFF' })
      .borderRadius(12)
      Button('⋮')
        .width(40)
        .height(40)
        .padding(0)
        .fontSize(24)
        .fontColor($r('app.color.text_primary'))
        .backgroundColor('#88FFFFFF')
        .borderRadius(20)
        .onClick(() => this.togglePairingPanel())
    }
    .width('100%')
    .padding({ left: 14, right: 14, top: 4, bottom: 8 })
  }

  @Builder
  buildCodexRemoteFooter() {
    Row({ space: 2 }) {
      this.buildWorkspaceTab('recent', '会话', $r('app.media.studio_chat'))
      this.buildWorkspaceTab('projects', '项目', $r('app.media.studio_folder'))
      this.buildWorkspaceTab('events', '动态', $r('app.media.studio_pulse'))
      Button({ type: ButtonType.Normal }) {
        Image($r('app.media.codex_composer_plus')).width(22).height(22)
          .supportSvg2(true).colorFilter(codexIconTint('#FFFFFF'))
      }.width(44).height(44).borderRadius(15).padding(0)
        .backgroundColor(this.workspaceAccent()).margin({ left: 15, right: 12 })
        .accessibilityText('新建 Codex 任务').animation({ duration: 250, curve: Curve.EaseOut })
        .enabled(this.codexProjects().length > 0 && this.isConnected)
        .onClick(() => this.openNewCodexTask())
    }.width('100%').height(60).backgroundColor('#FCFFFFFF').borderRadius(20)
      .shadow({ radius: 16, color: '#101D2B58', offsetY: -3 })
  }

  @Builder
  buildDesktopCodexWorkspace() {
    Row({ space: this.codexStudioBrowseTasks ? 18 : 0 }) {
      if (this.codexStudioBrowseTasks || !this.selectedCodexTaskId) {
        this.buildCodexRemoteHome(true);
      }
      Column() {
        if (this.selectedCodexTaskId.length > 0 && !this.isCodexConversationOpen) {
          this.buildCodexDetailCard();
        } else {
          this.buildDesktopCodexEmptyDetail();
        }
      }
      .layoutWeight(1)
      .height('100%')
    }
    .width('100%')
    .height('100%')
    .alignItems(VerticalAlign.Top)
  }

  @Builder
  buildDesktopCodexSidebar() {
    Column() {
      this.buildCodexRemoteHeader(false)
      Scroll() {
        Column({ space: 4 }) {
          Row({ space: 7 }) {
            Text(this.isConnected ? '●' : '○')
              .fontSize(10)
              .fontColor(this.isConnected ? '#12B76A' : '#98A2B3')
            Text(this.selectedGatewayDevice()?.displayName || '当前电脑')
              .fontSize(12).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
              .fontColor($r('app.color.text_primary'))
            CodexComputerLoad({ metrics: this.visibleCodexMetrics(false) })
          }
          .width('100%')
          .padding({ left: 4, top: 4, bottom: 12 })

          Row() {
            Text('项目')
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor($r('app.color.text_secondary'))
            Blank()
            Text(`${this.codexTasks.length} 个任务`)
              .fontSize(10)
              .fontColor($r('app.color.text_secondary'))
          }
          .width('100%')
          .padding({ left: 4, right: 4, top: 4, bottom: 5 })

          ForEach(this.codexDesktopProjects(), (project: string) => {
            Column({ space: 2 }) {
              Row({ space: 10 }) {
                Text('▱')
                  .fontSize(16)
                  .fontColor('#344054')
                Text(this.codexProjectName(project))
                  .layoutWeight(1)
                  .fontSize(14)
                  .fontColor($r('app.color.text_primary'))
                  .maxLines(1)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                Text(`${this.codexTasksForDesktopProject(project).length}`)
                  .fontSize(10)
                  .fontColor($r('app.color.text_secondary'))
                Text(this.isCodexProjectExpanded(project) ? '⌄' : '›')
                  .fontSize(16)
                  .fontColor($r('app.color.text_secondary'))
              }
              .width('100%')
              .padding({ left: 4, right: 4, top: 10, bottom: 10 })
              .backgroundColor(this.isCodexProjectExpanded(project) ?
                '#18FFFFFF' : Color.Transparent)
              .borderRadius(12)
              .onClick(() => this.toggleCodexProject(project))
              if (this.isCodexProjectExpanded(project)) {
                ForEach(this.codexTasksForDesktopProject(project), (task: CodexTask) => {
                  Row({ space: 10 }) {
                    Column({ space: 3 }) {
                      Text(task.title || 'Codex 任务')
                        .width('100%')
                        .fontSize(14)
                        .fontColor($r('app.color.text_primary'))
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                      if (task.preview.length > 0) {
                        Text(task.preview)
                          .width('100%')
                          .fontSize(10)
                          .fontColor($r('app.color.text_secondary'))
                          .maxLines(1)
                          .textOverflow({ overflow: TextOverflow.Ellipsis })
                      }
                    }
                    .layoutWeight(1)
                    .alignItems(HorizontalAlign.Start)
                    if (this.isCodexTaskPinned(task.id)) {
                      Text('置顶')
                        .fontSize(9)
                        .fontColor('#175CD3')
                    }
                    if (!this.canShowCodexTaskStatus()) {
                      Text(this.isConnected && this.codexInitialSyncPending ? '同步中' : '状态待同步')
                        .fontSize(10)
                        .fontColor($r('app.color.text_secondary'))
                    } else if (this.effectiveCodexStatus(task) === 'active') {
                      Text('正在执行')
                        .fontSize(10)
                        .fontWeight(FontWeight.Medium)
                        .fontColor('#067647')
                    } else if (this.codexTaskUnreadCount(task.id) > 0) {
                      Text(`${this.codexTaskUnreadCount(task.id)} 未读`)
                        .fontSize(9)
                        .fontColor('#175CD3')
                    } else {
                      Text(this.effectiveCodexStatus(task) === 'interrupted' ? '已中断' :
                        this.formatCodexRelativeTime(task.updatedAt))
                        .fontSize(10)
                        .fontColor($r('app.color.text_secondary'))
                    }
                  }
                  .width('100%')
                  .padding({ left: 28, right: 4, top: 11, bottom: 11 })
                  .backgroundColor(this.selectedCodexTaskId === task.id ?
                    '#32FFFFFF' : Color.Transparent)
                  .border({ width: { bottom: 1 }, color: '#10000000' })
                  .borderRadius(12)
                  .onClick(() => this.openDesktopCodexTask(task.id, project))
                  .gesture(
                    LongPressGesture({ repeat: false })
                      .onAction((event: GestureEvent) => this.openCodexTaskMenu(task.id, event))
                  )
                }, (task: CodexTask): string => this.codexTaskRenderKey(task, 'desktop'))
              }
            }
            .width('100%')
          }, (project: string): string => `desktop-project-${project}`)
          if (this.codexDesktopProjects().length === 0) {
            Text(this.codexLoading ? '正在同步任务…' : '暂无项目任务')
              .width('100%')
              .textAlign(TextAlign.Center)
              .fontSize(12)
              .fontColor($r('app.color.text_secondary'))
              .padding({ top: 30, bottom: 30 })
          }
        }
        .width('100%')
        .justifyContent(FlexAlign.Start)
        .padding({ left: 16, right: 16, bottom: 20 })
      }
      .layoutWeight(1)
      .width('100%')
      .align(Alignment.TopStart)
      .scrollBar(BarState.Off)
      .edgeEffect(EdgeEffect.Spring)

      this.buildCodexRemoteFooter()
    }
    .width(this.codexSidebarWidth())
    .height('100%')
    .justifyContent(FlexAlign.Start)
    .linearGradient({
      angle: 145,
      colors: [['#78FDFEFF', 0.0], ['#58EAF5FF', 0.42], ['#68F4E9FF', 1.0]]
    })
    .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THIN, {
      colorMode: ThemeColorMode.SYSTEM,
      adaptiveColor: AdaptiveColor.DEFAULT,
      scale: 0.9
    })
    .border({ width: 1, color: '#B8FFFFFF' })
    .borderRadius(26)
    .shadow({ radius: 32, color: '#303B82F6', offsetY: 10 })
    .clip(true)
  }

  @Builder
  buildDesktopCodexEmptyDetail() {
    Column({ space: 12 }) {
      Text('选择一个任务')
        .fontSize(24)
        .fontWeight(FontWeight.Bold)
        .fontColor($r('app.color.text_primary'))
      Text('从左侧项目中展开并选择任务，右侧将显示完整聊天记录和任务操作。')
        .fontSize(13)
        .fontColor($r('app.color.text_secondary'))
        .textAlign(TextAlign.Center)
    }
    .width('100%')
    .height(this.codexDetailCardHeight())
    .justifyContent(FlexAlign.Center)
    .padding(24)
    .backgroundColor(this.codexGlassSurfaceColor())
    .border({ width: 1, color: this.codexGlassBorderColor() })
    .borderRadius(28)
    .shadow({ radius: 28, color: this.codexGlassShadowColor(), offsetY: 10 })
  }

  @Builder
  buildCodexDashboard() {
    if (this.useTwoPaneCodexLayout() && this.selectedCodexTaskId.length > 0) {
      Row({ space: 18 }) {
        Column({ space: 16 }) {
          this.buildCodexQuotaCard();
          this.buildCodexTaskCard();
        }
        .width(this.codexSidebarWidth())
        Column() {
          this.buildCodexDetailCard();
        }
        .layoutWeight(1)
      }
      .width('100%')
      .alignItems(VerticalAlign.Top)
    } else {
      Column({ space: 16 }) {
        this.buildCodexQuotaCard();
        this.buildCodexTaskCard();
        if (this.selectedCodexTaskId.length > 0) {
          this.buildCodexDetailCard();
        }
      }
      .width('100%')
    }
  }

  @Builder
  buildApprovalOverlay() {
    Stack({ alignContent: Alignment.Center }) {
      Column()
        .width('100%')
        .height('100%')
        .backgroundColor('#66000000')
      Column({ space: 14 }) {
        Text(this.approvalIsQuestion() ? 'Codex 需要回答' :
          (this.approvalHighRisk ? '高风险操作审批' : 'Codex 请求审批'))
          .fontSize(22)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.approvalHighRisk ? '#FFD7D2' : '#FFFFFFFF')
        Text(this.approvalDisplayKind())
          .fontSize(14)
          .fontColor('#B8FFFFFF')
        if (this.approvalQueue.length > 1) {
          Text(`还有 ${this.approvalQueue.length - 1} 项等待处理`).fontSize(12).fontColor('#C8FFFFFF')
        }
        if (this.approvalIsQuestion()) {
          this.buildCodexInputQuestions()
        }
        if (this.approvalCommand.length > 0) {
          Text(this.approvalCommand)
            .fontSize(14)
            .fontFamily('monospace')
            .fontColor('#FFFFFFFF')
            .width('100%')
            .maxLines(6)
        }
        if (this.approvalCwd.length > 0) {
          Text(`目录：${this.approvalCwd}`)
            .fontSize(13)
            .fontColor('#C8FFFFFF')
            .width('100%')
        }
        if (this.approvalReason.length > 0) {
          Text(this.approvalReason)
            .fontSize(13)
            .fontColor('#C8FFFFFF')
            .width('100%')
        }
        if (this.approvalPermissions.length > 0) {
          Text(`权限：${this.approvalPermissions}`)
            .fontSize(13)
            .fontColor('#FFFFD7A8')
            .width('100%')
            .maxLines(4)
        }
        if (this.approvalRiskReason.length > 0) {
          Text(`风险提示：${this.approvalRiskReason}`)
            .fontSize(13)
            .fontColor(this.approvalHighRisk ? '#FFFFC2BC' : '#C8FFFFFF')
            .width('100%')
            .maxLines(4)
        }
        if (this.approvalIsQuestion()) {
          Button('提交回答')
            .width('100%')
            .enabled(this.canRespondToApproval() && this.canSubmitCodexAnswers())
            .onClick((): void => { this.submitCodexAnswers(); })
        } else {
          Row({ space: 12 }) {
            Button('拒绝')
              .layoutWeight(1)
              .enabled(this.canRespondToApproval())
              .onClick(() => this.submitApprovalDecision('decline'))
            Button(this.approvalHighRisk && !this.approvalSecondConfirm ? '继续确认' : '允许一次')
              .layoutWeight(1)
              .enabled(this.canRespondToApproval())
              .backgroundColor(this.approvalHighRisk ? '#FFC93D3D' : '#FF3578E5')
              .onClick(() => {
                if (this.approvalHighRisk && !this.approvalSecondConfirm) {
                  this.armApprovalSecondConfirm();
                  return;
                }
                this.submitApprovalDecision('accept');
              })
          }
          .width('100%')
        }
        if (this.approvalSubmitting) {
          Text('正在等待电脑确认…').fontSize(12).fontColor('#C8FFFFFF')
        } else if (this.approvalUncertain) {
          Text('提交结果暂时无法确认，请核对任务状态，避免重复操作。').fontSize(12).fontColor('#FFFFC2BC')
          Button('关闭并在电脑核对').onClick((): void => {
            this.dismissedApprovalIds.add(this.approvalId);
            this.finishApproval(this.approvalId, false);
          })
        } else if (!this.canRespondToApproval()) {
          Text('电脑审批状态暂不可用，恢复连接后才能处理。').fontSize(12).fontColor('#FFFFC2BC')
        }
        if (this.approvalHighRisk && this.approvalSecondConfirm) {
          Text('请再次点击“允许一次”确认高风险操作')
            .fontSize(12)
            .fontColor('#FFFFC2BC')
        }
        if (!this.approvalSubmitting) {
          Button('稍后处理').fontSize(12).backgroundColor('#22FFFFFF')
            .onClick((): void => {
              this.clearApprovalSecondConfirmTimer();
              this.approvalSecondConfirm = false;
              this.approvalOverlayVisible = false;
            })
        }
      }
      .width(Math.min(520, this.layoutViewportWidth - 32))
      .padding(22)
      .borderRadius(24)
      .backgroundColor('#F01E2430')
    }
    .width('100%')
    .height('100%')
    .zIndex(100)
  }

  @Builder
  buildCodexInputQuestions() {
    Scroll() {
      Column({ space: 14 }) {
        ForEach(this.activeCodexQuestions(), (question: CodexInputQuestion) => {
          Column({ space: 8 }) {
            if (question.header.length > 0) {
              Text(question.header).fontSize(12).fontColor('#B8FFFFFF').width('100%')
            }
            Text(question.question).fontSize(14).fontColor('#FFFFFFFF').width('100%')
            if (question.isSecret) {
              Text('此问题包含敏感输入，暂不支持通过手机提交。').fontSize(12).fontColor('#FFFFC2BC')
            } else {
              ForEach(question.options, (option: CodexInputOption) => {
                Column({ space: 3 }) {
                  Text(`${this.codexAnswerValue(question.id) === option.label ? '●' : '○'} ${option.label}`)
                    .fontSize(13).fontColor('#FFFFFFFF').width('100%')
                  if (option.description.length > 0) {
                    Text(option.description).fontSize(11).fontColor('#B8FFFFFF').width('100%')
                  }
                }
                .width('100%').padding(9).backgroundColor('#18FFFFFF').borderRadius(8)
                .enabled(!this.approvalSubmitting && !this.approvalUncertain)
                .onClick((): void => { this.setCodexAnswer(question.id, option.label); })
              }, (option: CodexInputOption): string => option.label)
              if (question.isOther || question.options.length === 0) {
                TextInput({ text: this.codexAnswerValue(question.id), placeholder: '输入回答，请勿填写密码或验证码' })
                  .enabled(!this.approvalSubmitting && !this.approvalUncertain)
                  .onChange((value: string): void => { this.setCodexAnswer(question.id, value); })
              }
            }
          }
          .width('100%').alignItems(HorizontalAlign.Start)
        }, (question: CodexInputQuestion): string => JSON.stringify(question))
      }
      .width('100%')
    }
    .width('100%').height(Math.min(300, this.layoutViewportHeight * 0.38))
    .scrollBar(BarState.Auto)
  }

  @Builder
  buildCodexTaskMenuOverlay() {
    Stack({ alignContent: Alignment.TopStart }) {
      Column()
        .width('100%')
        .height('100%')
        .backgroundColor(this.codexTaskRenameMode ? '#32000000' : '#08000000')
        .onClick(() => this.closeCodexTaskMenu())
      if (this.codexTaskRenameMode) {
        Column({ space: 16 }) {
          Text('重命名任务')
            .width('100%')
            .fontSize(19)
            .fontWeight(FontWeight.Bold)
            .fontColor($r('app.color.text_primary'))
          TextInput({ text: this.codexTaskRenameText, placeholder: '输入新的任务名称' })
            .width('100%')
            .height(48)
            .fontSize(15)
            .maxLength(80)
            .backgroundColor($r('app.color.input_background'))
            .borderRadius(14)
            .onChange((value: string) => this.codexTaskRenameText = value)
          Row({ space: 10 }) {
            Button('取消')
              .layoutWeight(1)
              .height(44)
              .fontColor($r('app.color.text_secondary'))
              .backgroundColor($r('app.color.input_background'))
              .onClick(() => this.closeCodexTaskMenu())
            Button('保存')
              .layoutWeight(1)
              .height(44)
              .fontColor('#FFFFFFFF')
              .backgroundColor('#175CD3')
              .enabled(this.codexTaskRenameText.trim().length > 0)
              .onClick(() => this.renameCodexTaskFromMenu())
          }
          .width('100%')
        }
        .width(Math.min(440, this.layoutViewportWidth - 32))
        .padding(20)
        .backgroundColor($r('app.color.page_background'))
        .borderRadius(24)
        .position({
          x: Math.max(16, (this.layoutViewportWidth - Math.min(440,
            this.layoutViewportWidth - 32)) / 2),
          y: Math.max(80, this.layoutViewportHeight / 2 - 110)
        })
      } else {
        Column({ space: 2 }) {
          Row() {
            Text(this.isCodexTaskPinned(this.codexTaskMenuId) ? '取消置顶' : '置顶')
              .fontSize(14)
              .fontColor($r('app.color.text_primary'))
          }
            .width('100%')
            .height(40)
            .padding({ left: 12, right: 12 })
            .backgroundColor(Color.Transparent)
            .onClick(() => this.toggleCodexTaskPinned(this.codexTaskMenuId))
          Row() {
            Text('标记为未读')
              .fontSize(14)
              .fontColor($r('app.color.text_primary'))
          }
            .width('100%')
            .height(40)
            .padding({ left: 12, right: 12 })
            .backgroundColor(Color.Transparent)
            .onClick(() => this.markCodexTaskUnread(this.codexTaskMenuId))
          Row() {
            Text('重命名')
              .fontSize(14)
              .fontColor($r('app.color.text_primary'))
          }
            .width('100%')
            .height(40)
            .padding({ left: 12, right: 12 })
            .backgroundColor(Color.Transparent)
            .onClick(() => this.openCodexTaskRename())
          Row() {
            Text('归档')
              .fontSize(14)
              .fontColor(this.isCodexTaskMenuRunning() ? '#98A2B3' : '#C4320A')
          }
            .width('100%')
            .height(40)
            .padding({ left: 12, right: 12 })
            .backgroundColor(Color.Transparent)
            .onClick(() => {
              if (!this.isCodexTaskMenuRunning()) {
                this.archiveCodexTaskFromMenu();
              }
            })
        }
        .width(176)
        .padding(8)
        .position({ x: this.codexTaskMenuX, y: this.codexTaskMenuY })
        .backgroundColor('#C8FFFFFF')
        .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THIN, {
          colorMode: ThemeColorMode.SYSTEM,
          adaptiveColor: AdaptiveColor.DEFAULT,
          scale: 0.92
        })
        .border({ width: 1, color: '#A8FFFFFF' })
        .borderRadius(16)
        .shadow({ radius: 24, color: '#38000000', offsetY: 8 })
        .scale({
          x: this.codexTaskMenuExpanded ? 1 : 0.84,
          y: this.codexTaskMenuExpanded ? 1 : 0.84,
          centerX: 0,
          centerY: 0
        })
        .opacity(this.codexTaskMenuExpanded ? 1 : 0)
        .translate({ y: this.codexTaskMenuExpanded ? 0 : -6 })
        .animation({ duration: 170, curve: Curve.FastOutSlowIn })
      }
    }
    .width('100%')
    .height('100%')
    .zIndex(120)
  }

  @Builder
  buildChatMessageOverlay() {
    if (this.queueEditing && this.queueEditing.threadId === this.selectedCodexTaskId) {
      CodexQueueEditor({
        initialText: this.queueEditing.text, images: this.queueEditing.imageCount,
        inset: this.keyboardInset, viewport: this.layoutViewportHeight,
        saving: this.queueEditSaving(), blocked: this.queueEditBlock(), errorText: this.queueEditError,
        onClose: (): void => { this.queueEditing = undefined; },
        onSave: (text: string): void => { this.saveQueueEdit(text); }
      })
    } else if (this.chatSelectionOpen) {
      ChatCopySelection({
        text: this.chatMenuText,
        onDismiss: (): void => this.resetChatMessageMenu(),
        onConfirm: (value: string): Promise<boolean> => this.copyCodexMessage(value)
      })
    } else if (this.chatMenuText.length > 0 || this.codexQueueMenuId.length > 0) {
      this.buildCodexQueueMenuOverlay()
    }
  }

  @Builder
  buildChatMenuAction(label: string, color: string, activate: () => void) {
    Button({ type: ButtonType.Normal }) {
      Text(label).fontSize(14).fontWeight(FontWeight.Medium).fontColor(color).width('100%')
    }
    .width('100%').height(44).borderRadius(10).padding({ left: 14, right: 14 })
    .backgroundColor(Color.Transparent).accessibilityText(label)
    .onClick((): void => { if (this.codexQueueMenuExpanded) activate(); })
  }

  @Builder
  buildCodexQueueMenuOverlay() {
    Stack({ alignContent: Alignment.TopStart }) {
      Column()
        .width('100%')
        .height('100%')
        .backgroundColor('#08000000')
        .onClick(() => this.closeCodexQueueMenu())
      Column() {
        if (this.chatMenuText.length > 0) {
          this.buildChatMenuAction('复制', '#FF222A3C', (): void => this.copyChatMenuMessage())
          this.buildChatMenuAction('选择性复制', '#FF222A3C', (): void => this.selectChatMenuMessage())
        }
        if (this.codexMenuCanCancel()) {
          if (this.chatMenuText.length > 0) {
            Divider().color('#FFE6E7EF').width('84%')
          }
          if (this.queueEditableFromMenu()) {
            this.buildChatMenuAction('编辑指令', '#FF554893', (): void => {
              const item = this.queueEditableFromMenu();
              if (item) this.openQueueEdit(item);
            })
          }
          if (this.codexQueueMenuNeedsRetry()) {
            this.buildChatMenuAction(this.codexQueueRetryConfirmId === this.codexQueueMenuId ? '确认重试' : '重试发送',
              '#FF175CD3', (): void => { this.retryCodexQueueFromMenu(); })
          }
          this.buildChatMenuAction(this.codexQueueCancelLabel(),
            '#FFC4320A', (): void => { this.cancelCodexQueueFromMenu(); })
        }
      }
      .width(154)
      .padding(7)
      .position({ x: this.codexQueueMenuX, y: this.codexQueueMenuY })
      .backgroundColor('#F5FFFFFF')
      .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THIN, {
        colorMode: ThemeColorMode.SYSTEM,
        adaptiveColor: AdaptiveColor.DEFAULT,
        scale: 0.92
      })
      .border({ width: 1, color: '#A8FFFFFF' })
      .borderRadius(15)
      .shadow({ radius: 22, color: '#34000000', offsetY: 7 })
      .scale({
        x: this.codexQueueMenuExpanded ? 1 : 0.82,
        y: this.codexQueueMenuExpanded ? 1 : 0.82,
        centerX: 0,
        centerY: 0
      })
      .opacity(this.codexQueueMenuExpanded ? 1 : 0)
      .translate({ y: this.codexQueueMenuExpanded ? 0 : -5 })
      .animation({ duration: 165, curve: Curve.FastOutSlowIn })
    }
    .width('100%')
    .height('100%')
    .zIndex(130)
  }

  @Builder
  buildFixedWideCodexDashboard() {
    Row({ space: 18 }) {
      Column({ space: 16 }) {
        this.buildCodexQuotaCard();
        Scroll() {
          Column() {
            this.buildCodexTaskCard();
          }
          .width('100%')
          .padding({ bottom: 2 })
        }
        .layoutWeight(1)
        .width('100%')
        .align(Alignment.TopStart)
        .scrollBar(BarState.Auto)
        .edgeEffect(EdgeEffect.Spring)
        .clip(true)
        .borderRadius(28)
      }
      .width(this.codexSidebarWidth())
      .height('100%')

      Column() {
        Column() {
          this.buildCodexDetailCard();
        }
        .width('100%')
      }
      .layoutWeight(1)
      .height('100%')
    }
    .width('100%')
    .height('100%')
    .alignItems(VerticalAlign.Top)
  }

  @Builder
  buildCodexQuotaCard() {
    Column({ space: 12 }) {
      Row() {
        Column({ space: 3 }) {
          Text('Codex 剩余额度')
            .fontSize(16)
            .fontWeight(FontWeight.Medium)
            .fontColor($r('app.color.text_primary'))
          Text(this.codexQuotaSubtitle())
            .fontSize(12)
            .fontColor($r('app.color.text_secondary'))
        }
        .layoutWeight(1)
        .alignItems(HorizontalAlign.Start)
        Blank()
        Text(this.codexAvailable && this.codexQuota.remainingPercent >= 0 ? `${Math.round(this.codexQuota.remainingPercent)}%` : '--')
          .fontSize(34)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.codexAvailable ? '#175CD3' : $r('app.color.text_secondary'))
      }
      .width('100%')
      Progress({ value: this.codexAvailable ? Math.max(0, this.codexQuota.remainingPercent) : 0,
        total: 100, type: ProgressType.Linear })
        .width('100%')
        .height(10)
        .color('#175CD3')
        .backgroundColor('#335C82D8')
        .borderRadius(5)
      Row() {
        Text(this.codexError.length > 0 ? this.codexSyncWarningText() :
          (this.codexAvailable ? this.codexResetText() : '等待电脑端 Codex'))
          .fontSize(12)
          .fontColor(this.codexAvailable ? $r('app.color.text_secondary') : '#B42318')
          .maxLines(2)
          .layoutWeight(1)
        Text(this.codexAvailable ? this.codexUsageText() : '')
          .fontSize(11)
          .fontColor($r('app.color.text_secondary'))
      }
      .width('100%')
    }
    .width('100%')
    .padding(18)
    .backgroundColor(this.codexGlassSurfaceColor())
    .backgroundBlurStyle(this.useTwoPaneCodexLayout() ? BlurStyle.NONE :
      BlurStyle.COMPONENT_ULTRA_THIN, {
      colorMode: ThemeColorMode.SYSTEM,
      adaptiveColor: AdaptiveColor.DEFAULT,
      scale: 0.9
    })
    .border({ width: 1, color: this.codexGlassBorderColor() })
    .borderRadius(28)
    .shadow({ radius: 28, color: this.codexGlassShadowColor(), offsetY: 10 })
  }

  @Builder
  buildCodexTaskCard() {
    Column({ space: 6 }) {
      Row() {
        Text('最近任务')
          .fontSize(18)
          .fontWeight(FontWeight.Bold)
          .fontColor($r('app.color.text_primary'))
        Blank()
        Row({ space: 16 }) {
          Text(this.codexLoading ? '刷新中…' : '刷新')
            .fontSize(13)
            .fontColor('#175CD3')
            .onClick(() => this.refreshCodex())
          Text(this.areCodexTasksExpanded ? '收起 ︿' : '展开 ﹀')
            .fontSize(13)
            .fontWeight(FontWeight.Medium)
            .fontColor('#175CD3')
            .onClick(() => this.toggleCodexTasks())
        }
      }
      .width('100%')
      if (this.areCodexTasksExpanded) {
        Row({ space: 8 }) {
          TextInput({ text: this.codexSearchText, placeholder: '搜索任务、目录或内容' })
            .layoutWeight(1)
            .height(38)
            .fontSize(13)
            .backgroundColor($r('app.color.input_background'))
            .borderRadius(12)
            .onChange((value: string) => {
              this.codexSearchText = value;
              this.codexTaskDisplayLimit = 10;
            })
          Button(this.showArchivedCodexTasks ? '含已归档' : '仅当前')
            .height(38)
            .fontSize(11)
            .padding({ left: 10, right: 10 })
            .backgroundColor(this.showArchivedCodexTasks ? '#1A175CD3' : Color.Transparent)
            .fontColor('#175CD3')
            .border({ width: 1, color: '#4D175CD3' })
            .borderRadius(12)
            .onClick(() => this.toggleArchivedCodexTasks())
        }
        .width('100%')
      }
      if (this.connectionMode !== 'lan') {
        Scroll() {
          Row({ space: 8 }) {
            ForEach(this.visibleGatewayDevices(), (device: GatewayPeerDevice) => {
              Button(`${device.online ? '●' : '○'} ${device.displayName || device.deviceId}`)
                .enabled(this.isConnected && this.activeConnectionTransport === 'gateway' && !this.gatewayChangeBusy)
                .height(34)
                .fontSize(11)
                .fontColor(device.deviceId === this.selectedGatewayBridgeId ? '#FFFFFFFF' : '#175CD3')
                .backgroundColor(device.deviceId === this.selectedGatewayBridgeId ?
                  '#FF175CD3' : '#14175CD3')
                .borderRadius(12)
                .onClick(() => {
                  this.handleGatewayDeviceTap(device);
                })
            }, (device: GatewayPeerDevice): string =>
              `${device.deviceId}:${device.online}:${device.displayName}`)
          }
        }
        .width('100%')
        .scrollable(ScrollDirection.Horizontal)
        .scrollBar(BarState.Off)
        Text(this.selectedGatewayDeviceStatusText())
          .width('100%')
          .fontSize(11)
          .fontColor(this.selectedGatewayDeviceOnline() ? '#067647' : '#B54708')
          .maxLines(2)
        if (this.gatewaySwitchConfirmId.length > 0) {
          Text(this.gatewaySwitchConfirmationText())
            .width('100%')
            .fontSize(11)
            .fontColor('#B54708')
            .padding({ left: 9, right: 9, top: 7, bottom: 7 })
            .backgroundColor('#FFFFFAEB')
            .borderRadius(10)
        }
        Row({ space: 8 }) {
          TextInput({ text: this.gatewayDeviceName, placeholder: '给这台电脑命名' })
            .maxLength(64)
            .enabled(this.canManageGatewayDevice())
            .layoutWeight(1)
            .height(34)
            .fontSize(12)
            .onChange((value: string) => this.gatewayDeviceName = value)
          Button('保存名称')
            .enabled(this.canManageGatewayDevice())
            .height(34)
            .fontSize(11)
            .onClick(() => this.renameSelectedGatewayDevice())
          Button(this.gatewayRevokeConfirm ? '再次点按撤销' : '撤销设备')
            .enabled(this.canManageGatewayDevice())
            .height(34)
            .fontSize(11)
            .fontColor('#B42318')
            .backgroundColor('#FFF1F0')
            .onClick(() => this.revokeSelectedGatewayDevice())
        }
        .width('100%')
      }
      if (!this.areCodexTasksExpanded) {
        if (this.selectedCodexTaskId.length > 0) {
          Row({ space: 11 }) {
            Stack({ alignContent: Alignment.Center }) {
              Text('')
                .width(18)
                .height(18)
                .borderRadius(9)
                .backgroundColor('#1A175CD3')
                .border({ width: 1, color: '#52175CD3' })
              Text('')
                .width(8)
                .height(8)
                .borderRadius(4)
                .backgroundColor(this.codexStatusColor(this.collapsedSelectedCodexStatus()))
                .shadow({ radius: 8, color: this.codexStatusColor(this.collapsedSelectedCodexStatus()) })
            }
            .width(20)
            .height(20)
            Column({ space: 3 }) {
              Text(this.selectedCodexTitle || '当前任务')
                .fontSize(15)
                .fontWeight(FontWeight.Medium)
                .fontColor($r('app.color.text_primary'))
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              Text(this.selectedCodexTaskSubtitle())
                .fontSize(11)
                .fontColor($r('app.color.text_secondary'))
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
            }
            .layoutWeight(1)
            .alignItems(HorizontalAlign.Start)
            Column({ space: 3 }) {
              Text('当前')
                .fontSize(11)
                .fontWeight(FontWeight.Medium)
                .fontColor('#175CD3')
                .padding({ left: 9, right: 9, top: 3, bottom: 3 })
                .backgroundColor('#1A175CD3')
                .border({ width: 1, color: '#4D175CD3' })
                .borderRadius(11)
              Text(this.codexStatusLabel(this.collapsedSelectedCodexStatus()))
                .fontSize(10)
                .fontColor(this.codexStatusColor(this.collapsedSelectedCodexStatus()))
            }
            .alignItems(HorizontalAlign.End)
          }
          .width('98%')
          .padding({ left: 12, right: 12, top: 12, bottom: 12 })
          .backgroundColor($r('app.color.glass_surface_strong'))
          .border({ width: 2, color: '#73175CD3' })
          .borderRadius(21)
          .shadow({ radius: 22, color: '#4A175CD3', offsetY: 8 })
          .translate({ y: -2 })
          .scale({ x: 1.015, y: 1.015 })
          .animation({ duration: 260, curve: Curve.EaseOut })
          .onClick(() => this.handleCodexTaskTap(this.selectedCodexTaskId))
        } else {
          Row() {
            Text('暂未选择任务')
              .fontSize(12)
              .fontColor($r('app.color.text_secondary'))
            Blank()
            Text('点击展开')
              .fontSize(12)
              .fontColor('#175CD3')
          }
          .width('100%')
          .padding({ top: 10, bottom: 8 })
          .onClick(() => this.toggleCodexTasks())
        }
      } else if (this.displayedCodexTasks().length === 0) {
        Text(this.codexAvailable ? '暂时没有可显示的 Codex 任务' : '连接电脑后读取 Codex 任务')
          .width('100%')
          .textAlign(TextAlign.Center)
          .fontSize(13)
          .fontColor($r('app.color.text_secondary'))
          .padding({ top: 24, bottom: 24 })
      } else {
        List({ space: 4 }) {
          ForEach(this.displayedCodexTasks().slice(0, this.codexTaskDisplayLimit), (task: CodexTask) => {
            ListItem() {
              Row({ space: 11 }) {
            if (this.selectedCodexTaskId === task.id) {
              Stack({ alignContent: Alignment.Center }) {
                Text('')
                  .width(18)
                  .height(18)
                  .borderRadius(9)
                  .backgroundColor('#1A175CD3')
                  .border({ width: 1, color: '#52175CD3' })
                Text('')
                  .width(8)
                  .height(8)
                  .borderRadius(4)
                  .backgroundColor(this.codexStatusColor(this.effectiveCodexStatus(task)))
                  .shadow({ radius: 8, color: this.codexStatusColor(this.effectiveCodexStatus(task)) })
              }
              .width(20)
              .height(20)
            } else {
              Text('')
                .width(9)
                .height(9)
                .borderRadius(5)
                .backgroundColor(this.codexStatusColor(this.effectiveCodexStatus(task)))
                .shadow({ radius: this.effectiveCodexStatus(task) === 'active' ? 8 : 0,
                  color: this.codexStatusColor(this.effectiveCodexStatus(task)) })
            }
            Column({ space: 3 }) {
              Text(task.title)
                .fontSize(15)
                .fontWeight(FontWeight.Medium)
                .fontColor($r('app.color.text_primary'))
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              Text(task.preview.length > 0 ? task.preview : this.shortPath(task.cwd))
                .fontSize(11)
                .fontColor($r('app.color.text_secondary'))
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              if (task.archived) {
                Text('已归档')
                  .fontSize(10)
                  .fontColor('#B54708')
              }
            }
            .layoutWeight(1)
            .alignItems(HorizontalAlign.Start)
            if (this.isCodexTaskPinned(task.id)) {
              Text('置顶')
                .fontSize(9)
                .fontColor('#175CD3')
            }
            if (this.selectedCodexTaskId === task.id) {
              Column({ space: 3 }) {
                Text('当前')
                  .fontSize(11)
                  .fontWeight(FontWeight.Medium)
                  .fontColor('#175CD3')
                  .padding({ left: 9, right: 9, top: 3, bottom: 3 })
                  .backgroundColor('#1A175CD3')
                  .border({ width: 1, color: '#4D175CD3' })
                  .borderRadius(11)
                Text(this.codexStatusLabel(this.effectiveCodexStatus(task)))
                  .fontSize(10)
                  .fontColor(this.codexStatusColor(this.effectiveCodexStatus(task)))
                if (this.codexTaskUnreadCount(task.id) > 0) {
                  Text(`${this.codexTaskUnreadCount(task.id)} 未读`)
                    .fontSize(10)
                    .fontColor('#FFFFFF')
                    .padding({ left: 7, right: 7, top: 2, bottom: 2 })
                    .backgroundColor('#175CD3')
                    .borderRadius(9)
                }
              }
              .alignItems(HorizontalAlign.End)
            } else {
              Column({ space: 4 }) {
                Text(this.codexStatusLabel(this.effectiveCodexStatus(task)))
                  .fontSize(11)
                  .fontColor(this.codexStatusColor(this.effectiveCodexStatus(task)))
                  .maxLines(1)
                if (this.codexTaskUnreadCount(task.id) > 0) {
                  Text(`${this.codexTaskUnreadCount(task.id)} 未读`)
                    .fontSize(10)
                    .fontColor('#FFFFFF')
                    .padding({ left: 7, right: 7, top: 2, bottom: 2 })
                    .backgroundColor('#175CD3')
                    .borderRadius(9)
                }
              }
              .alignItems(HorizontalAlign.End)
            }
              }
              .width(this.selectedCodexTaskId === task.id ? '94%' : '100%')
              .padding({ left: 12, right: 12, top: 12, bottom: 12 })
              .backgroundColor(this.selectedCodexTaskId === task.id ?
                $r('app.color.glass_surface_strong') : Color.Transparent)
              .border({
                width: this.selectedCodexTaskId === task.id ? 2 : 1,
                color: this.selectedCodexTaskId === task.id ? '#73175CD3' : Color.Transparent
              })
              .borderRadius(this.selectedCodexTaskId === task.id ? 21 : 17)
              .shadow({
                radius: this.selectedCodexTaskId === task.id ? 22 : 0,
                color: this.selectedCodexTaskId === task.id ? '#4A175CD3' : Color.Transparent,
                offsetY: this.selectedCodexTaskId === task.id ? 8 : 0
              })
              .translate({ y: 0 })
              .scale({ x: 1, y: 1 })
              .margin({
                left: this.selectedCodexTaskId === task.id ? 10 : 0,
                right: this.selectedCodexTaskId === task.id ? 10 : 0,
                top: this.selectedCodexTaskId === task.id ? 5 : 0,
                bottom: this.selectedCodexTaskId === task.id ? 11 : 0
              })
              .zIndex(this.selectedCodexTaskId === task.id ? 2 : 0)
              .animation({ duration: 260, curve: Curve.EaseOut })
              .onClick(() => this.handleCodexTaskTap(task.id))
              .gesture(
                LongPressGesture({ repeat: false })
                  .onAction((event: GestureEvent) => this.openCodexTaskMenu(task.id, event))
              )
            }
          }, (task: CodexTask): string => this.codexTaskRenderKey(task, 'list'))
          if (this.codexTaskDisplayLimit < this.displayedCodexTasks().length) {
            ListItem() {
              Text('继续向下滑动，加载更多')
                .width('100%')
                .textAlign(TextAlign.Center)
                .fontSize(11)
                .fontColor('#175CD3')
                .padding({ top: 12, bottom: 12 })
            }
          }
        }
        .width('100%')
        .height(this.codexTaskListViewportHeight())
        .padding({ left: 5, right: 5, top: 9, bottom: 14 })
        .scrollBar(BarState.Auto)
        .edgeEffect(EdgeEffect.Spring)
        .onReachEnd(() => this.loadMoreCodexTasks())
      }
    }
    .width('100%')
    .padding(16)
    .backgroundColor(this.codexGlassSurfaceColor())
    .backgroundBlurStyle(this.useTwoPaneCodexLayout() ? BlurStyle.NONE :
      BlurStyle.COMPONENT_ULTRA_THIN, {
      colorMode: ThemeColorMode.SYSTEM,
      adaptiveColor: AdaptiveColor.DEFAULT,
      scale: 0.88
    })
    .border({ width: 1, color: this.codexGlassBorderColor() })
    .borderRadius(28)
    .shadow({ radius: 28, color: this.codexGlassShadowColor(), offsetY: 10 })
  }

  @Builder
  buildCodexDetailCard() {
    Column() {
      this.buildCodexStudioFrame(false)
    }
    .width('100%')
    .height('100%')
    .backgroundColor('#FFFFFFFF')
    .border({ width: 1, color: '#FFD9DFEA' })
    .borderRadius(20)
    .clip(true)
    .onTouch((event: TouchEvent) => {
      this.handleCodexDetailTouch(event);
    })
  }

  @Builder
  buildCodexAssistantByline(timestamp: number) {
    Row({ space: 7 }) {
      Row() {
        Image($r('app.media.starly_reading_star')).width(18).height(18)
          .supportSvg2(true).accessibilityLevel('no')
      }
      .width(25).height(25).borderRadius(8).backgroundColor('#FFECEAFB').justifyContent(FlexAlign.Center)
      Text('Starly 助手').fontSize(14).fontColor('#FF202637').fontWeight(FontWeight.Medium)
      if (timestamp > 0) {
        Text(this.formatMessageTimestamp(timestamp)).fontSize(12).fontColor('#FF737C8D')
      }
    }
    .width('100%')
  }

  @Builder
  buildCodexDesktopStream(row: CodexTimelineRow) {
    Column({ space: 5 }) {
      if (this.codexFocusReading) {
        this.buildCodexAssistantByline(0)
        Text('桌面预览 · 同步中').fontSize(10).fontColor('#FF98A2B3')
      }
      if (row.liveText !== undefined) {
        CodexStreamingMarkdown({ stream: row.liveText, foreground: '#FF1A1C1F', transcript: !this.codexFocusReading,
          onBodyTap: (event: ClickEvent): void => this.handleCodexReadingTap(event) })
      }
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
    .padding({ top: 6, bottom: 6 })
    .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
      .onAction((event: GestureEvent): void =>
        this.openChatMessageMenu(formatCodexMessageForDisplay('assistant', row.liveText?.text ?? ''), event)))
  }

  private studioContextStart(row: CodexTimelineRow): number {
    if (!this.studioContextId || row.items.length <= 40) return -1;
    const index = row.items.findIndex((m: CodexMessage): boolean =>
      m.id === this.studioContextId || m.aliases.includes(this.studioContextId));
    if (index < 0) return -1;
    return this.studioContextLatest ? row.items.length - 24 : Math.max(0, Math.min(row.items.length - 24, index - 5));
  }

  private studioContextItems(row: CodexTimelineRow): CodexMessage[] {
    const start = this.studioContextStart(row);
    return start < 0 ? row.items : row.items.slice(start, start + 24);
  }

  @Builder
  buildStudioContextLink(row: CodexTimelineRow, earlier: boolean) {
    Button(earlier ? '展开前面 ' + this.studioContextStart(row) + ' 条记录' :
      '展开后面 ' + (row.items.length - this.studioContextStart(row) - 24) + ' 条记录')
      .height(32).fontSize(12).fontColor('#255CA0').backgroundColor('#EDF4FF')
      .onClick(() => {
        const target = this.studioContextItems(row)[0];
        this.studioContextId = '';
        if (earlier && target) this.studioJumpTo(target.id, false);
      })
  }

  @Builder
  buildCodexTurnProcess(row: CodexTimelineRow) {
    Column({ space: 0 }) {
      CodexExecutionRow({
        title: row.items.length === 0 ? '本轮过程' : (this.codexFocusReading ?
          '本轮过程 · ' + row.items.length + ' 项' : (row.summary || '命令执行失败')),
        transcript: !this.codexFocusReading,
        kind: row.items.find((item: CodexMessage): boolean => item.role === 'activity')?.activityKind ?? 'command',
        summary: true,
        disclosure: row.items.length > 0,
        expanded: this.isCodexTurnProcessExpanded(row),
        failureCount: row.failureCount,
        onActivate: () => this.activateCodexTurnProcess(row)
      })
      if (!this.isCodexTurnProcessExpanded(row) && this.stageImages(row).length > 0) {
        Scroll() {
          Row({ space: 7 }) {
            ForEach(this.stageImages(row), (frame: CodexResource, index: number): void => {
              Button({ type: ButtonType.Normal, stateEffect: false }) {
                CodexTranscriptFrame({ threadId: this.selectedCodexTaskId, resource: frame })
              }.width(58).height(38).padding(0).borderRadius(9).backgroundColor(Color.Transparent)
                .accessibilityText('查看第 ' + (index + 1) + ' 张原图')
                .onClick((event: ClickEvent): void => this.openStageImage(row, frame, event))
            }, (frame: CodexResource): string => frame.resourceId + ':' + frame.version)
          }
        }.scrollable(ScrollDirection.Horizontal).scrollBar(BarState.Off).align(Alignment.Start)
          .width('100%').padding({ left: 24, bottom: 5 })
      }
      if (this.isCodexTurnProcessExpanded(row)) {
        Column() {
          Column() {
            if (this.studioContextStart(row) > 0) {
              this.buildStudioContextLink(row, true)
            }
            Repeat<CodexMessage>(this.studioContextItems(row))
              .each((entry: RepeatItem<CodexMessage>) => {
                if (entry.item.role === 'activity') {
                  this.buildCodexInlineActivity(entry.item)
                } else {
                  Column() {
                    Text('过程说明').fontSize(11).fontColor('#FF667085')
                    this.buildCodexRemoteMessage(entry.item, '', false)
                  }.width('100%').alignItems(HorizontalAlign.Start).padding({ top: 6, bottom: 8 })
                }
              })
              .key((item: CodexMessage): string => item.id)
            if (this.studioContextStart(row) >= 0 && this.studioContextStart(row) + 24 < row.items.length) {
              this.buildStudioContextLink(row, false)
            }
          }
          .width('100%')
          .padding({ left: 7 })
          .border({ width: { left: 1 }, color: CODEX_EXECUTION_DETAIL_LINE })
        }
        .width('100%')
        .padding({ left: 15, top: 4 })
        .transition(codexFoldTransition())
      }
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  buildCodexTurnArtifacts(row: CodexTimelineRow) {
    Column({ space: 6 }) {
      Row({ space: 7 }) {
        Image($r('app.media.studio_layers')).width(17).height(17).accessibilityLevel('no')
        Text('本轮产物').fontSize(13).fontColor('#FF303750').fontWeight(FontWeight.Medium)
        Text(String(row.artifacts.length)).fontSize(12).fontColor('#FF626C80')
        Blank()
        if (row.artifacts.length > 3) {
          Button(this.codexExpandedArtifactKeys.includes(row.key) ? '收起' : '查看全部')
            .height(34).fontSize(12).fontColor('#FF514694').backgroundColor(Color.Transparent)
            .onClick((): void => this.toggleCodexTurnArtifacts(row.key))
        }
      }.width('100%')
      ForEach(row.artifacts.slice(0, this.codexExpandedArtifactKeys.includes(row.key) ? row.artifacts.length : 3),
        (artifact: CodexTurnArtifact): void => {
          if (artifact.resource !== undefined) {
            this.buildCodexResourceCard(artifact.resource)
          } else if (artifact.image.length > 0) {
            Button({ type: ButtonType.Normal }) {
              Row({ space: 8 }) {
                CodexInlinePreview({ source: artifact.image, threadId: this.selectedCodexTaskId, cover: true })
                  .width(30).height(30).borderRadius(5).clip(true)
                Text('查看图片').fontSize(13).fontColor('#FF514694')
              }.width('100%')
            }
            .width('100%').height(44).borderRadius(8).backgroundColor(Color.White)
            .onClick((event: ClickEvent) => this.openChatImage(artifact.image, event))
          }
        }, (artifact: CodexTurnArtifact): string => artifact.key)
    }
    .width('100%').padding(9).borderRadius(12).backgroundColor('#FFF6F7FC')
    .alignItems(HorizontalAlign.Start)
  }

  private toggleCodexTurnArtifacts(key: string): void {
    this.animateCodexFold((): void => {
      this.codexExpandedArtifactKeys = this.codexExpandedArtifactKeys.includes(key) ?
        this.codexExpandedArtifactKeys.filter((value: string): boolean => value !== key) :
        [...this.codexExpandedArtifactKeys, key];
    });
  }

  @Builder
  buildCodexPendingApprovalCards() {
    Scroll() {
      Column({ space: 5 }) {
        ForEach(this.studioPendingApprovals(), (approval: CodexApprovalRequest): void => {
          Button({ type: ButtonType.Normal }) {
            Row({ space: 7 }) {
              Image($r('app.media.codex_execution_warning')).width(16).height(16).accessibilityLevel('no')
              Text(approval.method.includes('requestUserInput') ?
                '待回答' : (approval.highRisk ? '高风险 · 待确认' : '待确认'))
                .fontSize(13).fontWeight(FontWeight.Medium).fontColor('#FF714B11')
              Text(approval.method.includes('requestUserInput') ? approval.questions[0]?.header || '需要你的回答' :
                '审阅执行请求')
                .layoutWeight(1).fontSize(12).fontColor('#FF714B11').maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              Text('查看').fontSize(12).fontColor('#FF714B11')
            }.width('100%').padding({ left: 10, right: 10 })
          }.width('100%').height(42).padding(0).borderRadius(9).backgroundColor('#FFFFF4DF')
            .onClick((): void => this.openApprovalFromAttention(approval.id))
        }, (approval: CodexApprovalRequest): string => approval.id)
      }.width('100%')
    }
    .width('100%').constraintSize({ maxWidth: 810, maxHeight: 122 }).scrollBar(BarState.Auto)
    .padding({ left: 12, right: 12, top: 3, bottom: 5 })
  }

  @Builder
  buildCodexInlineQuestions() {
    Scroll() {
      Column({ space: 5 }) {
        Repeat<CodexQuestionCardState>(this.visibleCodexQuestionCards())
          .each((entry: RepeatItem<CodexQuestionCardState>): void => {
            CodexQuestionCard({ card: entry.item,
              available: this.canReachCodexQuestion(entry.item),
              limit: Math.max(55, Math.min(152, Math.floor(this.layoutViewportHeight * 0.25))),
              onToggle: (): void => this.toggleCodexQuestion(entry.item.id),
              onHide: (): void => this.hideCodexQuestion(entry.item.id),
              onWaitAction: (token: string, action: string): Promise<boolean> =>
                this.controlPhoneWait(entry.item.id, token, action),
              onChoose: (id: string, value: string): void => this.chooseCodexQuestionAnswer(entry.item.id, id, value),
              onSubmit: (): void => { this.submitCodexQuestion(entry.item.id); }
            })
          }).key((card: CodexQuestionCardState): string => card.id + ':' + card.formRevision + ':' +
            card.phase + ':' + card.expanded + ':' + card.canReply + ':' + card.selectionRevision + ':' + card.waitToken)
      }.width('100%')
    }.width('100%').constraintSize({ maxWidth: 810, maxHeight: Math.max(100, Math.min(305,
      Math.floor(this.layoutViewportHeight * 0.43))) }).scrollBar(BarState.Auto)
      .padding({ left: 12, right: 12, top: 3 })
  }

  private isLiveTerminalActivity(message: CodexMessage): boolean {
    if (message.activityStatus !== 'running' ||
      (message.activityKind !== 'command' && message.activityKind !== 'tool') ||
      isSettledCodexTurn(message.turnState) || !this.canShowCodexTaskStatus()) return false;
    if (this.selectedCodexActiveTurnId) return message.turnId === this.selectedCodexActiveTurnId;
    return message.turnState === 'active' && this.selectedCodexStatus === 'active';
  }

  @Builder
  buildCodexInlineActivity(message: CodexMessage) {
    Column({ space: 0 }) {
      if (message.activityKind === 'image' &&
        (this.availableCodexActivityImages(message).length > 0 || transcriptThumbnail(message).length > 0)) {
        CodexTranscriptCard({ title: message.text || '查看图片', browser: false,
          threadId: this.selectedCodexTaskId, resource: this.availableCodexActivityImages(message)[0],
          caption: this.codexActivityImageLabel(message) || '图片预览', thumbnail: transcriptThumbnail(message),
          onOpen: (event: ClickEvent): void => this.activateCodexInlineActivity(message.id, event) })
      } else {
        if (!this.codexFocusReading) {
          ForEach(transcriptWebResources(message), (web: CodexResource) => {
            CodexTranscriptCard({ title: web.title || web.url, thumbnail: transcriptThumbnail(message),
              onOpen: (event: ClickEvent): void => this.openCodexInlineResource(web, false, event) })
          }, (web: CodexResource): string => web.url)
        }
        CodexExecutionRow({
          title: this.codexFocusReading ? message.text : transcriptActivityTitle(message),
          transcript: !this.codexFocusReading,
          kind: message.activityKind,
          runningTerminal: this.isLiveTerminalActivity(message),
          timestamp: message.timestamp > 0 ? this.formatMessageTimestamp(message.timestamp) : '',
          imageNote: message.activityKind === 'image' ? this.codexActivityImageLabel(message) : '',
          disclosure: this.canExpandCodexInlineActivity(message),
          expanded: this.canExpandCodexInlineActivity(message) && this.isCodexActivityOpen(message),
          failed: message.activityStatus === 'failed',
          opensImage: message.activityKind === 'image',
          hasImagePreview: message.activityKind === 'image' && this.availableCodexActivityImages(message).length > 0,
          onActivate: (event: ClickEvent) => this.activateCodexInlineActivity(message.id, event)
        })
      }
      if (this.canExpandCodexInlineActivity(message) && this.isCodexActivityOpen(message)) {
        Column() {
          Column({ space: 3 }) {
            if (!this.codexFocusReading) {
              Text(transcriptActivityState(message) +
                (message.timestamp > 0 ? '  ·  ' + this.formatMessageTimestamp(message.timestamp) : ''))
                .fontSize(12).fontColor('#FF777A7E').lineHeight(20)
            }
            CodexActivityDetailPanel({ message: message, threadId: this.selectedCodexTaskId,
              onMessageHold: (text: string, event: GestureEvent): void => this.openChatMessageMenu(text, event) })
          }
          .width('100%').alignItems(HorizontalAlign.Start)
          .padding({ left: this.codexFocusReading ? 9 : 15, right: 9, top: 3, bottom: 4 })
          .backgroundColor(this.codexFocusReading ? CODEX_EXECUTION_DETAIL_SURFACE : Color.Transparent)
          .border({ width: { left: this.codexFocusReading ? 0 : 1 }, color: '#FFE4E5E8' })
          .borderRadius(this.codexFocusReading ? 7 : 0)
        }
        .width('100%').padding({ left: this.codexFocusReading ? 28 : 7, right: 8, top: 0, bottom: 8 })
        .onAreaChange((_old: Area, area: Area): void => {
          if (Number(area.height) > Number(_old.height)) this.revealCodexActivity(message);
        })
        .transition(codexFoldTransition())
      }
    }
    .width('100%')
    .id('studio-activity-' + message.id)
    .backgroundColor(this.studioHighlight === message.id ? '#E4EEFF' : Color.Transparent)
    .borderRadius(9)
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  buildCodexResourceCard(resource: CodexResource) {
    CodexAttachmentChip({
      resource: resource, activeId: this.codexResourceDownloadingId,
      onOpen: (event: ClickEvent): void => {
        const origin = this.codexMotionOriginFor(event);
        if (resource.kind === 'visualization' && this.codexVisualizationId === resource.resourceId) {
          this.showCodexVisualization(resource.title, origin);
        } else if (codexPreviewKind(resource) === 'image') {
          this.openCodexInlineResource(resource, true, event);
        } else {
          this.openCodexResource(resource, false, resource.kind === 'visualization', origin);
        }
      }
    })
  }

  private loadAppVersionInfo(): void {
    try {
      const bundleInfo = bundleManager.getBundleInfoForSelfSync(
        bundleManager.BundleFlag.GET_BUNDLE_INFO_DEFAULT);
      if (bundleInfo.versionName.length > 0) {
        this.appVersionName = bundleInfo.versionName;
      }
      if (bundleInfo.versionCode > 0) {
        this.appVersionCode = bundleInfo.versionCode;
      }
    } catch (_error) {
      // Keep the build-time fallback so About remains available during previews.
    }
  }

  @Builder
  buildCodexConversationCover() {
    Stack({ alignContent: Alignment.TopStart }) {
      Column() {
        this.buildCodexStudioFrame(true)
      }
      .width('100%')
      .height('100%')
      .padding({ top: this.codexImmersive ? 0 : 38, bottom: this.keyboardInset })
      .backgroundColor('#FFFFFFFF')
      this.buildChatMessageOverlay()
      if (this.codexTaskMenuId.length > 0 && this.codexTaskRenameMode) {
        this.buildCodexTaskMenuOverlay();
      }
      if (this.approvalOverlayVisible && this.approvalId.length > 0 &&
        this.studioPendingApprovals().some((item: CodexApprovalRequest): boolean => item.id === this.approvalId)) {
        this.buildApprovalOverlay()
      }
    }
    .width('100%')
    .height('100%')
  }

  @Builder
  buildCodexStudioFrame(showBack: boolean) {
    Stack({ alignContent: Alignment.TopStart }) {
      Row() {
        if (this.studioRailVisible() && !this.codexReaderExpanded) {
          this.buildStudioNavigation(false)
        }
        Column() {
          if (showBack) {
            this.buildCodexConversationSurface(true)
          } else {
            this.buildCodexConversationSurface(false)
          }
        }
        .layoutWeight(1).height('100%').clip(true)
        .visibility(this.codexReaderExpanded && this.codexStudioWidth() >= 700 ? Visibility.None : Visibility.Visible)
        if (this.codexFilePanelOpen && this.codexStudioWidth() >= 700) {
          this.buildCodexFileInspector()
        }
      }
      .width('100%').height('100%')
      .accessibilityLevel(this.studioDrawerVisible() || (this.codexFilePanelOpen && this.codexStudioWidth() < 700) ?
        'no-hide-descendants' : 'auto')
      if (this.studioDrawerVisible()) {
        Row() {}
          .width('100%').height('100%').backgroundColor('#501B2438')
          .accessibilityText('关闭任务导航')
          .onClick(() => { this.codexStudioDrawer = false; })
        this.buildStudioNavigation(true)
      }
      if (this.codexFilePanelOpen && this.codexStudioWidth() < 700) {
        this.buildCodexFileSheet()
      }
    }
    .width('100%').height('100%').clip(true).backgroundColor(Color.White)
  }

  @Builder
  buildStudioNavigation(drawer: boolean) {
    Column() {
      Scroll() {
        Column({ space: 4 }) {
          Text('当前项目').fontSize(13).fontColor('#626C80').fontWeight(FontWeight.Medium)
          Row({ space: 9 }) {
            Image($r('app.media.studio_layers')).width(38).height(38).padding(8)
              .supportSvg2(true).colorFilter(codexIconTint('#59538C')).backgroundColor('#E5E4F6').borderRadius(12)
            Column({ space: 2 }) {
              Text(this.codexProjectName(this.selectedCodexCwd) || '未指定项目')
                .fontSize(16).fontWeight(FontWeight.Bold).fontColor('#202637')
                .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              Text('项目工作区').fontSize(12).fontColor('#626C80')
            }.layoutWeight(1).alignItems(HorizontalAlign.Start)
          }.width('100%').padding({ top: 9, bottom: 17 })
          Text('当前任务').fontSize(13).fontColor('#626C80')
          Row({ space: 8 }) {
            Image($r('app.media.studio_chat')).width(17).height(17)
              .supportSvg2(true).colorFilter(codexIconTint('#494486'))
            Text(this.codexNewTaskMode ? '新任务' : (this.selectedCodexTitle || 'Codex 任务'))
              .layoutWeight(1).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              .fontSize(14).fontWeight(FontWeight.Medium).fontColor('#494486')
          }.width('100%').padding(9).backgroundColor('#E9E7F7').borderRadius(9)
            .onClick(() => this.studioJumpTo(this.currentStudioOutline().firstId))
          Text('本轮定位').fontSize(13).fontColor('#626C80').margin({ top: 18, bottom: 4 })
          this.buildStudioJump('执行记录', $r('app.media.codex_execution_terminal'), this.currentStudioOutline().activityId)
          this.buildStudioJump('附件', $r('app.media.studio_layers'), this.currentStudioOutline().attachmentId, true)
          if (this.currentStudioOutline().files.length > 0) {
            Text('本轮文件').fontSize(13).fontColor('#626C80').margin({ top: 18, bottom: 4 })
            ForEach(this.currentStudioOutline().files, (file: StudioAttachment) => {
              Row({ space: 9 }) {
                Image(file.image || file.resource?.kind === 'image' ? $r('app.media.codex_execution_image') :
                  $r('app.media.codex_execution_file')).width(17).height(17)
                Text(file.label).fontSize(14).fontColor('#475168').layoutWeight(1)
                  .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
              }.width('100%').padding({ left: 7, right: 4, top: 8, bottom: 8 })
                .onClick((event: ClickEvent) => this.openStudioFile(file, event))
            }, (file: StudioAttachment): string => file.key)
          }
        }.width('100%').alignItems(HorizontalAlign.Start)
      }.width('100%').layoutWeight(1).align(Alignment.TopStart)
      if (drawer) {
        Button('关闭导航').width('100%').height(38).fontSize(14)
          .fontColor('#475168').backgroundColor(Color.Transparent)
          .onClick(() => { this.codexStudioDrawer = false; })
      }
      Button('返回任务列表').width('100%').height(40).fontSize(14)
        .fontColor('#494486').backgroundColor('#E9E7F7').borderRadius(10)
        .onClick(() => {
          this.codexStudioDrawer = false;
          if (this.isCodexConversationOpen) this.closeRemoteCodexConversation();
          else {
            this.resetCodexImmersion();
            this.codexStudioBrowseTasks = true;
          }
        })
    }
    .width(drawer ? Math.min(this.codexStudioWidth() * 0.85, 270) : 212)
    .height('100%').padding({ top: 23, left: 14, right: 14, bottom: 14 })
    .border({ width: { right: 1 }, color: '#E1E5ED' }).backgroundColor('#F6F7FB')
    .transition(codexFoldTransition())
  }

  @Builder
  buildStudioJump(label: string, glyph: Resource, id: string, reveal: boolean = false) {
    Row({ space: 9 }) {
      Image(glyph).width(17).height(17)
        .supportSvg2(true).colorFilter(codexIconTint('#626C80'))
      Text(label).fontSize(14).fontColor('#475168')
    }.width('100%').height(38).padding({ left: 7 }).enabled(id.length > 0)
      .opacity(id.length ? 1 : 0.55).onClick(() => this.studioJumpTo(id, reveal))
  }

  private currentStudioOutline(): StudioOutline {
    if (this.studioOutlineSource !== this.selectedCodexMessages || this.studioOutlineVersion !== this.codexDetailVersion) {
      this.studioOutlineCache = studioOutline(this.selectedCodexMessages);
      this.studioOutlineSource = this.selectedCodexMessages;
      this.studioOutlineVersion = this.codexDetailVersion;
    }
    return this.studioOutlineCache;
  }

  private studioJumpTo(id: string, reveal: boolean = false): void {
    this.codexStudioDrawer = false;
    if (!id) return;
    this.reviewTab = 'chat';
    this.pauseCodexChatFollowing();
    const generation = ++this.studioJumpGeneration;
    this.studioReadAnchor = '';
    this.studioHighlight = '';
    const rows = this.codexDisplayedRows;
    const index = codexTimelineIndexOf(rows, id);
    if (index < 0) return;
    const row = rows[index];
    this.studioContextLatest = false;
    this.studioContextId = reveal && row.kind === 'process' && row.items.length > 40 ? id : '';
    if (reveal && row.kind === 'process') {
      // A late desktop answer can split a process. Keep the part containing
      // the requested command open, not just the part with its old tail.
      const expanded = this.codexFocusReading ? this.codexFocusExpandedTurnItemIds : this.codexExpandedTurnItemIds;
      if (!expanded.includes(id)) {
        if (this.codexFocusReading) this.codexFocusExpandedTurnItemIds = [...expanded, id];
        else this.codexExpandedTurnItemIds = [...expanded, id];
      }
    }
    this.rememberCodexHistoryReadTarget(id);
    try { this.codexChatScroller.scrollToIndex(index, false, ScrollAlign.START); }
    catch (_error) { return; }
    const target = row.items.find((m: CodexMessage): boolean => m.id === id || m.aliases.includes(id));
    if (target?.role === 'activity' && (reveal || this.isCodexTurnProcessExpanded(row))) {
      this.studioReadAnchor = target.id;
      this.studioReadSlot = index;
      this.alignStudioActivity(target.id, this.selectedCodexTaskId, generation);
    }
  }

  private preserveStudioActivity(): void {
    if (this.reviewTab !== 'chat' || !this.codexChatUserBrowsing || this.codexChatJumping ||
      this.codexHistoryRestoring || this.codexHistoryLoadingOlder || this.codexHistoryTouchId >= 0) return;
    const id = this.studioReadAnchor;
    const slot = codexTimelineIndexOf(this.codexDisplayedRows, id);
    if (slot < 0) {
      this.studioReadAnchor = '';
      return;
    }
    const row = this.codexDisplayedRows[slot];
    const target = row.items.find((item: CodexMessage): boolean => item.id === id || item.aliases.includes(id));
    if (!target || target.role !== 'activity') return;
    this.studioReadSlot = slot;
    const generation = ++this.studioJumpGeneration;
    const thread = this.selectedCodexTaskId;
    setTimeout((): void => {
      if (this.studioJumpGeneration !== generation || thread !== this.selectedCodexTaskId ||
        this.studioReadAnchor !== id || !this.codexChatUserBrowsing || this.codexChatJumping ||
        this.codexHistoryRestoring || this.reviewTab !== 'chat') return;
      try {
        if (this.codexChatScroller.getItemRect(slot).height <= 0) {
          this.codexChatScroller.scrollToIndex(slot, false, ScrollAlign.START);
        }
      } catch (_error) {}
      this.alignStudioActivity(target.id, thread, generation, false);
    }, 32);
  }

  private alignStudioActivity(id: string, thread: string, generation: number, flash: boolean = true): void {
    // A list slot is the whole process. Wait for lazy layout and the fold,
    // then align the specific command. A touch always takes precedence.
    [42, 148, 390, 620].forEach((delay: number): void => {
      setTimeout((): void => {
        if (generation !== this.studioJumpGeneration || this.reviewTab !== 'chat' ||
          thread !== this.selectedCodexTaskId || !this.codexChatUserBrowsing || this.codexChatJumping) return;
        try {
          const ui = this.getUIContext();
          const utils = ui.getComponentUtils();
          const target = utils.getRectangleById('studio-activity-' + id);
          const view = utils.getRectangleById('starly-submit-viewport');
          if (!(target.size.height > 0 && view.size.height > 0)) return;
          const delta = ui.px2vp(target.windowOffset.y - view.windowOffset.y) - 12;
          if (Math.abs(delta) > 1) this.codexChatScroller.scrollBy(0, delta);
          if (flash && this.studioHighlight !== id) this.studioHighlight = id;
        } catch (_error) {}
      }, delay);
    });
    setTimeout((): void => {
      if (generation === this.studioJumpGeneration && this.studioHighlight === id) {
        this.getUIContext().animateTo({ duration: 260, curve: Curve.EaseOut }, (): void => {
          this.studioHighlight = '';
        });
      }
    }, 1550);
  }

  private openStudioFile(file: StudioAttachment, event: ClickEvent): void {
    this.codexStudioDrawer = false;
    this.pauseCodexChatFollowing();
    this.preserveCodexHistoryReadingPosition();
    if (file.image) this.openChatImage(file.image, event);
    else if (file.resource) {
      const r = file.resource;
      if (r.kind === 'visualization') this.openCodexResource(r, false, true, this.codexMotionOriginFor(event));
      else this.openCodexInlineResource(r, r.kind === 'image' && !r.previewUnavailableReason, event);
    }
  }

  private showInlineStudio(): boolean {
    return this.mainSection === 'codex' && this.taskEngine === 'codex' && this.useTwoPaneCodexLayout() &&
      !this.isCodexConversationOpen && !this.codexStudioBrowseTasks && this.selectedCodexTaskId.length > 0;
  }

  private codexStudioWidth(): number {
    if (this.isCodexConversationOpen || !this.useTwoPaneCodexLayout()) return this.layoutViewportWidth;
    return Math.max(280, this.mainShellWidth() - (this.codexStudioBrowseTasks ? this.codexSidebarWidth() + 18 : 0) - 2);
  }

  private studioRailVisible(): boolean {
    return this.codexStudioWidth() > 1040 && (!this.codexStudioBrowseTasks || this.isCodexConversationOpen);
  }

  private studioDrawerVisible(): boolean {
    return this.codexStudioDrawer && !this.studioRailVisible();
  }

  private studioPendingApprovals(): CodexApprovalRequest[] {
    return !this.selectedCodexTaskId ? [] : this.approvalQueue.filter(
      (item: CodexApprovalRequest): boolean => item.threadId === this.selectedCodexTaskId);
  }

  @Builder
  buildCodexConversationHeader(showBack: boolean) {
      Row({ space: 5 }) {
        if (!this.studioRailVisible()) {
          Button() {
            Image($r('app.media.studio_nav')).width(20).height(20)
          }.width(36).height(40).padding(0).borderRadius(10).backgroundColor(Color.Transparent)
            .accessibilityText('打开任务导航').onClick(() => { this.codexStudioDrawer = true; })
        }
        Column({ space: 2 }) {
          Text((this.codexProjectName(this.selectedCodexCwd) || '项目') + '  /  任务')
            .fontSize(12).fontColor('#737C8D').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text(this.codexNewTaskMode ? '新任务' : (this.selectedCodexTitle || 'Codex 任务'))
            .fontSize(18).fontWeight(FontWeight.Bold).fontColor('#202637')
            .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Stack() {
          CodexConnectionPill({
            label: this.titleConnectionLabel(),
            motionAllowed: showBack === this.isCodexConversationOpen,
            actionLabel: '连接与任务详情',
            onOpen: (): void => { this.codexStatusDetailsVisible = !this.codexStatusDetailsVisible; }
          })
        }.width(CODEX_CONNECTION_PILL_WIDTH).height(CODEX_CONNECTION_PILL_HEIGHT)
          .bindPopup(this.codexStatusDetailsVisible, {
            builder: this.buildCodexStatusDetailsPopup, placement: Placement.Bottom, popupColor: '#FFFFFFFF',
            transition: codexPopupTransition(), enableArrow: false, autoCancel: true, mask: false,
            onStateChange: (event: PopupVisibilityEvent): void => {
              if (!event.isVisible) this.codexStatusDetailsVisible = false;
            }
          })
        Button() {
          Image(this.codexFocusReading ? $r('app.media.studio_focus_active') : $r('app.media.studio_focus'))
            .width(18).height(18).objectFit(ImageFit.Contain).supportSvg2(true)
        }.width(34).height(38).padding(0).borderRadius(10)
          .backgroundColor(this.codexFocusReading ? '#EFEDFC' : Color.Transparent)
          .accessibilityText(this.codexFocusReading ? '恢复标准阅读' : '开启专注阅读')
          .onClick(() => this.toggleCodexFocusReading())
        Button() {
          Image($r('app.media.studio_more')).width(20).height(20)
        }.width(34).height(38).padding(0).backgroundColor(Color.Transparent).borderRadius(10)
          .accessibilityText('更多任务操作')
          .onClick(() => this.codexSettingsMenu = this.codexSettingsMenu === 'actions' ? '' : 'actions')
          .bindPopup(this.codexSettingsMenu === 'actions', {
            builder: this.buildCodexRemoteSettingsMenu,
            placement: Placement.BottomRight, popupColor: '#FFFFFFFF', transition: codexPopupTransition(),
            enableArrow: false, autoCancel: true, mask: false, targetSpace: 6,
            onStateChange: (event: PopupVisibilityEvent): void => {
              if (!event.isVisible && this.codexSettingsMenu === 'actions') this.codexSettingsMenu = '';
            }
          })
      }
      .width('100%').height(this.codexStudioWidth() < 700 ? 59 : 70)
      .alignItems(VerticalAlign.Center)
      .padding({ left: this.codexStudioWidth() < 700 ? 7 : 18, right: this.codexStudioWidth() < 700 ? 5 : 16 })
      .backgroundColor(Color.White).border({ width: { bottom: 1 }, color: '#E1E5ED' })
      .transition(codexReadingBarTransition(true))
  }

  private selectReviewTab(tab: string): void {
    if (this.reviewTab === tab || (tab !== 'chat' && (!this.selectedCodexTaskId ||
      this.codexNewTaskMode || this.codexImmersive || this.codexReplayRows.length))) return;
    this.getUIContext().animateTo(codexFoldTiming(), (): void => {
      this.reviewTab = tab;
    });
    if (tab !== 'chat') return;
    if (this.isCodexChatAtLatest()) this.markSelectedCodexRead();
    else if (this.codexChatPinnedToBottom && !this.codexChatUserBrowsing && !this.codexHistoryRestoring &&
      !this.codexHistoryLoadingOlder && !this.codexFilePanelOpen) this.scrollCodexChatToBottom(false, true);
  }

  private reviewCount(tab: string): number {
    if (tab === 'chat') return this.codexUnreadMessages;
    return this.reviewRecords(tab === 'log').length;
  }

  private reviewRecords(terminal: boolean): CodexMessage[] {
    const summary = this.currentStudioOutline();
    return terminal ? summary.commands : summary.changes;
  }

  @Builder
  buildReviewTab(tab: string, title: string) {
    Column() {
      Row({ space: 5 }) {
        Text(title).fontSize(13)
          .fontWeight(this.reviewTab === tab ? FontWeight.Medium : FontWeight.Regular)
          .fontColor(this.reviewTab === tab ? '#225FB7' : '#687185')
        if (this.reviewCount(tab) > 0) {
          Text(this.reviewCount(tab) > 99 ? '99+' : String(this.reviewCount(tab))).fontSize(10)
            .fontColor(this.reviewTab === tab ? '#225FB7' : '#687185')
            .backgroundColor(this.reviewTab === tab ? '#E3EEFF' : '#F1F3F7')
            .padding({ left: 5, right: 5, top: 1, bottom: 1 }).borderRadius(7)
        }
      }.height(36)
      Row().width(this.reviewTab === tab ? 35 : 0).height(2).borderRadius(2)
        .backgroundColor('#2464C4').animation(codexFoldTiming())
    }.layoutWeight(1).height(38)
      .accessibilityGroup(true).accessibilityText(title + (this.reviewCount(tab) ? '，' + this.reviewCount(tab) + ' 条' : '') +
        (this.reviewTab === tab ? '，已选择' : ''))
      .onClick(() => this.selectReviewTab(tab))
  }

  @Builder
  buildReviewHeader() {
    Row() {
      this.buildReviewTab('chat', '对话')
      this.buildReviewTab('diff', '变更')
      this.buildReviewTab('log', '终端')
    }.width('100%').backgroundColor(Color.White)
      .border({ width: { bottom: 0.5 }, color: '#E6EAF1' })
      .transition(codexReadingBarTransition(true))
  }

  @Builder
  buildReviewRecord(message: CodexMessage, terminal: boolean) {
    Column() {
      Row({ space: 9 }) {
        Image(terminal ? $r('app.media.codex_execution_terminal') : $r('app.media.studio_branch'))
          .width(17).height(17).supportSvg2(true).colorFilter(codexIconTint(terminal ? '#A4C4F7' : '#3265AD'))
        Column({ space: 4 }) {
          Text(transcriptActivityTitle(message)).fontSize(14).lineHeight(21)
            .fontColor(terminal ? '#EFF4FF' : '#1D304C').maxLines(3).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text(transcriptActivityState(message) +
            (message.timestamp > 0 ? '  ·  ' + this.formatMessageTimestamp(message.timestamp) : ''))
            .fontSize(11).fontColor(message.activityStatus === 'failed' ? (terminal ? '#FFAC98' : '#AF3816') :
              terminal ? '#9EB0CA' : '#62708A')
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Image($r('app.media.codex_execution_chevron')).width(15).height(15)
          .supportSvg2(true).colorFilter(codexIconTint(terminal ? '#ADBCD0' : '#64798F'))
          .rotate({ angle: this.reviewExpanded === message.id ? 0 : -90 })
          .animation(codexFoldTiming())
      }.width('100%').padding(13).onClick(() => {
        this.getUIContext().animateTo(codexFoldTiming(), (): void => {
          this.reviewExpanded = this.reviewExpanded === message.id ? '' : message.id;
        });
      })
      if (this.reviewExpanded === message.id) {
        Column({ space: 9 }) {
          if (message.activityDetail || message.activityDetailVersion === 1) {
            CodexActivityDetailPanel({ message: message, threadId: this.selectedCodexTaskId,
              onMessageHold: (text: string, event: GestureEvent): void => this.openChatMessageMenu(text, event) })
          } else {
            Text(message.text || '电脑未提供更多详情').fontSize(13).fontColor('#53637B')
              .copyOption(CopyOptions.LocalDevice)
          }
          Button('在对话中定位').height(32).fontSize(12).fontColor('#225FB7').backgroundColor('#E3EEFF')
            .onClick(() => this.studioJumpTo(message.id, true))
        }.width('100%').padding(12).alignItems(HorizontalAlign.Start).backgroundColor('#F7F9FC')
          .transition(codexFoldTransition())
      }
    }.width('100%').borderRadius(13).clip(true).backgroundColor(terminal ? '#202D41' : Color.White)
      .border({ width: 0.6, color: terminal ? '#32435A' : '#DFE6F0' })
  }

  @Builder
  buildReviewPane(terminal: boolean) {
    List({ space: 8 }) {
      ListItem() {
        Row() {
          Text(terminal ? '本轮命令' : '本轮文件变更').fontSize(15).fontWeight(FontWeight.Medium)
            .fontColor(terminal ? '#E6EEFD' : '#152B46').layoutWeight(1)
          Text(terminal ? '只读 · 执行记录' : '按执行顺序').fontSize(11).fontColor(terminal ? '#B0BED6' : '#62708A')
        }.width('100%').height(36)
      }
      if (this.reviewRecords(terminal).length === 0) {
        ListItem() {
          Text(this.codexDetailLoading ? '正在同步…' : terminal ? '本轮暂无命令记录' : '本轮暂无文件变更')
            .width('100%').height(84).textAlign(TextAlign.Center).fontSize(13).fontColor(terminal ? '#B0BED6' : '#708099')
        }
      }
      Repeat<CodexMessage>(this.reviewRecords(terminal))
        .each((entry: RepeatItem<CodexMessage>) => {
          ListItem() { this.buildReviewRecord(entry.item, terminal) }
        }).key((message: CodexMessage): string => this.selectedCodexTaskId + ':' + message.id + ':' +
          message.activityStatus + ':' + message.activityDetailVersion + ':' + message.text)
        .virtualScroll()
      if (!terminal && this.currentStudioOutline().sources.length) {
        ListItem() {
          Text('本轮引用的文件').width('100%').fontSize(14).fontWeight(FontWeight.Medium)
            .fontColor('#263C58').margin({ top: 10, bottom: 4 })
        }
        Repeat<StudioAttachment>(this.currentStudioOutline().sources)
          .each((file: RepeatItem<StudioAttachment>) => {
            ListItem() {
              Row({ space: 8 }) {
                Image($r('app.media.studio_folder')).width(17).height(17)
                  .supportSvg2(true).colorFilter(codexIconTint('#356BC2'))
                Text(file.item.label).layoutWeight(1).fontSize(13).fontColor('#25364F')
                  .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
                Text(file.item.resource?.unavailableReason ? '不可用' : '查看').fontSize(12).fontColor('#316AC1')
              }.width('100%').padding(14).backgroundColor(Color.White).borderRadius(12)
                .onClick((event: ClickEvent) => this.openStudioFile(file.item, event))
            }
          }).key((file: StudioAttachment): string => file.key)
            .virtualScroll()
      }
    }.width('100%').height('100%').cachedCount(2).padding({ top: 6, bottom: 16, left: 14, right: 14 })
      .backgroundColor(terminal ? '#131F30' : '#F3F6FC').scrollBar(BarState.Auto)
      .zIndex(5)
      .transition(codexFoldTransition())
  }

  @Builder
  buildCodexConversationSurface(showBack: boolean) {
    Column() {
      if (!this.codexImmersive) {
        this.buildCodexConversationHeader(showBack)
      }
      if (!this.codexImmersive && !this.codexNewTaskMode && this.selectedCodexTaskId && !this.codexReplayRows.length) {
        this.buildReviewHeader()
      }
      if (this.codexNewTaskMode) {
        Scroll() {
          Row({ space: 7 }) {
            ForEach(this.codexProjects(), (project: string) => {
              Button(this.codexProjectName(project))
                .height(32)
                .fontSize(10)
                .fontColor(project === this.selectedCodexCwd ? '#FFFFFFFF' : '#FF344054')
                .backgroundColor(project === this.selectedCodexCwd ? '#FF111111' : '#FFF2F4F7')
                .borderRadius(16)
                .onClick(() => {
                  this.switchCodexDraft('new:' + project);
                  this.selectedCodexCwd = project;
                })
            }, (project: string): string => `new-${project}`)
          }
          .padding({ left: 12, right: 12 })
        }
        .width('100%')
        .height(38)
        .scrollable(ScrollDirection.Horizontal)
        .scrollBar(BarState.Off)
      }

      Stack({ alignContent: Alignment.BottomEnd }) {
      List({ scroller: this.codexChatScroller }) {
        LazyForEach(this.codexTimelineDataSource, (row: CodexTimelineRow): void => {
            ListItem() {
              Column() {
              Column() {
                if (row.dateLabel.length > 0) {
                  Row({ space: 12 }) {
                    Divider().width(34).color('#FFE1E5ED')
                    Text(row.dateLabel).fontSize(12).fontColor('#FF737C8D')
                    Divider().width(34).color('#FFE1E5ED')
                  }
                  .width('100%').justifyContent(FlexAlign.Center).padding({ top: 4, bottom: 13 })
                }
                if (row.kind === 'tail') {
                  Row() {
                    if (!row.liveReplyVisible && !this.codexNewTaskMode && !this.isSelectedCodexWaitingForAnswer() &&
                      this.isSelectedCodexRunning() && this.codexReplayRows.length === 0) {
                      Row({ space: 5 }) {
                        if (row.thinking) {
                          CodexProcessingIndicator({ label: '正在思考' })
                        } else {
                          CodexProcessingIndicator()
                        }
                        CodexTurnProgress({ startedAt: transcriptTurnStart(this.selectedCodexMessages, this.selectedCodexActiveTurnId) })
                      }
                      .opacity(this.holdSubmitReceipt() ? 0 : 1)
                      .translate({ y: this.holdSubmitReceipt() ? 6 : 0 })
                      .animation({ duration: 365, curve: Curve.EaseOut })
                      .hitTestBehavior(this.holdSubmitReceipt() ? HitTestMode.None : HitTestMode.Default)
                      .onTouch((event: TouchEvent): void => { event.stopPropagation(); })
                      .onClick((): void => { this.codexProgressOpen = !this.codexProgressOpen; })
                      .bindPopup(this.codexProgressOpen, {
                        builder: this.buildCodexTurnDetails, placement: Placement.TopLeft, popupColor: Color.White,
                        transition: codexPopupTransition(), enableArrow: false, autoCancel: true, mask: false,
                        onStateChange: (event: PopupVisibilityEvent): void => {
                          if (!event.isVisible) this.codexProgressOpen = false;
                        }
                      })
                    }
                  }.width('100%').constraintSize({ minHeight: 8 }).padding({ bottom: 6 })
                } else if (row.kind === 'process') {
                  this.buildCodexTurnProcess(row)
                } else if (row.kind === 'artifacts') {
                  this.buildCodexTurnArtifacts(row)
                } else if (row.kind === 'turn-status') {
                  CodexExecutionRow({ title: row.summary, kind: 'tool', failed: row.hasFailure })
                } else if (row.kind === 'preview') {
                  this.buildCodexDesktopStream(row)
                } else if (row.items[0].role === 'activity') {
                  this.buildCodexInlineActivity(row.items[0])
                } else {
                  this.buildCodexRemoteMessage(row.items[0], row.previewText, row.showByline,
                    row.finalReply, row.hasArtifactShelf, row.liveText)
                }
              }
              .width('100%')
              .constraintSize({ minHeight: this.isCodexCommandFoldSource(row) ? this.codexCommandFold?.slotHeight : undefined })
              .opacity(this.isCodexCommandFoldSource(row) ? this.codexCommandFoldOpacity :
                (this.isCodexMessageArriving(row) ? 0.26 : 1))
              .translate({ y: this.isCodexCommandFoldSource(row) ?
                this.codexCommandFoldHeight - (this.codexCommandFold?.slotHeight ?? 0) :
                (this.isCodexMessageArriving(row) ? 9 : 0) })
              .scale({ x: this.isCodexMessageArriving(row) ? 0.98 : 1,
                y: this.isCodexMessageArriving(row) ? 0.98 : 1,
                centerX: row.items[0]?.role === 'user' ? '100%' : '0%', centerY: '100%' })
              // The source owns its gutter, so the last 12vp don't disappear
              // in a separate jump when the timeline removes the folded row.
              .padding({ bottom: row.kind === 'tail' ? 0 : (this.codexFocusReading ? CODEX_COMMAND_ROW_GAP :
                (row.items[0]?.role === 'user' || row.finalReply ? 16 : 7)) })
              }
              .width('100%')
              .constraintSize({ maxWidth: this.codexFocusReading ? 820 : 736 })
              .height(this.isCodexCommandFoldSource(row) ? this.codexCommandFoldHeight :
                (this.isIslandExitRow(row) ? this.islandExitHeight : undefined))
              .clip(this.isCodexCommandFoldSource(row) || this.isIslandExitRow(row))
              .opacity(this.isIslandExitRow(row) ? this.islandExitOpacity : 1)
              .translate({ x: this.isIslandExitRow(row) ? 15 * (1 - this.islandExitOpacity) : 0 })
              .scale({ x: this.isIslandExitRow(row) ? 0.96 + 0.04 * this.islandExitOpacity : 1,
                y: this.isIslandExitRow(row) ? 0.96 + 0.04 * this.islandExitOpacity : 1 })
              .enabled(!this.isIslandExitRow(row))
              .onAreaChange((oldArea: Area, area: Area): void => {
                // Late rich-text/image measurement must not leave a pinned final
                // answer above the bottom. Never move a reader browsing history.
                if (row.kind !== 'tail' && this.codexChatPinnedToBottom && !this.codexChatUserBrowsing &&
                  !this.codexHistoryRestoring && !this.codexHistoryLoadingOlder && this.codexHistoryReady &&
                  this.codexDisplayedRows[this.codexDisplayedRows.length - 2]?.key === row.key &&
                  Number(oldArea.height) > 0 && Number(area.height) > Number(oldArea.height) + 1) {
                  this.scrollCodexChatToBottom(false, true);
                }
              })
              .onVisibleAreaChange([0.06], (visible: boolean, ratio: number): void => {
                if (visible && ratio >= 0.06 && this.codexOpenStartedAt > 0 && row.kind === 'message' &&
                  row.items.length > 0 && row.items[0].role !== 'activity' && !row.items[0].id.startsWith('local-') &&
                  this.codexDisplayedRows.some((r: CodexTimelineRow): boolean => r.key === row.key)) {
                  this.measureCodexVisible(false);
                }
                this.onCodexMessageArrivalVisibility(row, visible && ratio >= 0.06);
              })
            }.height(this.isCodexCommandFoldSource(row) ? this.codexCommandFoldHeight :
              (this.isIslandExitRow(row) ? this.islandExitHeight : undefined))
          }, (row: CodexTimelineRow): string => this.codexTimelineNativeKey(row))
      }
      .height('100%')
      .width('100%')
      .padding({ left: this.codexStudioWidth() < 700 ? 16 : 26,
        right: this.codexStudioWidth() < 700 ? 16 : 26,
        top: this.codexImmersive ? 0 : 14, bottom: this.codexImmersive ? 0 : 18 })
      // In reading mode the margins belong to the ends of the content, not
      // the viewport. Intermediate lines can scroll all the way to both edges.
      .contentStartOffset(this.codexImmersive ? 14 : 0)
      .contentEndOffset(this.codexImmersive ? 18 : 0)
      .alignListItem(ListItemAlign.Center)
      .cachedCount(2)
      .accessibilityLevel(this.reviewTab === 'chat' ? 'auto' : 'no-hide-descendants')
      .hitTestBehavior(this.reviewTab === 'chat' ? HitTestMode.Default : HitTestMode.None)
      // Short content starts here. Latest-message positioning is a scroll,
      // not an instruction to pack the entire list against the composer.
      .stackFromEnd(false)
      .scrollBar(showBack ? BarState.Off : BarState.Auto)
      .edgeEffect(EdgeEffect.Spring, {
        alwaysEnabled: !this.codexNewTaskMode && (this.codexHistoryHasMore || this.codexHistoryExhausted)
      })
      .maintainVisibleContentPosition(true)
      // A regular click lets nested links, buttons and long presses win. Keep
      // the overlays (history shelf and jump-to-latest) outside its hit area.
      .onClick((event: ClickEvent): void => this.handleCodexReadingTap(event), 8)
      .onWillScroll((offset: number, _state: ScrollState, source: ScrollSource): void => {
        if (offset !== 0 && (source === ScrollSource.DRAG ||
          source === ScrollSource.SCROLL_BAR || source === ScrollSource.OTHER_USER_INPUT)) {
          this.codexReadingDownAt = 0;
          this.codexReadingResizePending = false;
          this.codexHistoryReadTarget = '';
          this.studioReadAnchor = '';
          this.studioJumpGeneration++;
          this.studioHighlight = '';
          if (offset < 0) this.codexHistoryGestureAt = Date.now();
          else this.codexHistoryGestureAt = 0;
          this.pauseCodexChatFollowing();
        }
      })
      .onScrollIndex((start: number, end: number): void => {
        this.codexFirstVisibleSlot = start;
        this.codexLastVisibleSlot = end;
        this.updateCodexChatEdge();
      })
      .onScrollStop(() => this.finishCodexChatUserScroll())
      .onDidScroll((): void => {
        this.updateCodexHistoryShelfVisibility();
        this.updateCodexChatEdge();
      })
      .onReachStart(() => this.maybeRevealCodexHistoryShelf())
      .onReachEnd(() => {
        if (this.codexChatJumping || this.codexChatUserBrowsing) this.finishCodexChatUserScroll();
        else if (this.isCodexChatAtLatest()) {
          this.codexChatPinnedToBottom = true;
          this.armCodexCommandArchive?.();
          this.markSelectedCodexRead();
        }
      })
      if (this.codexDisplayedRows.length <= 1) {
        Column({ space: 8 }) {
          if (!this.codexNewTaskMode && this.codexDetailLoading && this.codexFirstPreview.length > 0) {
            Text(this.codexFirstPreview)
              .fontSize(15).lineHeight(24).fontColor('#FF344054')
              .width('100%').maxLines(9).textOverflow({ overflow: TextOverflow.Ellipsis })
              .padding({ left: 20, right: 20, bottom: 6 })
              .onVisibleAreaChange([0.06], (visible: boolean, ratio: number): void => {
                if (visible && ratio >= 0.06 && this.codexFirstPreview && this.codexDetailLoading) {
                  this.measureCodexVisible(true);
                }
              })
          }
          Text(this.codexNewTaskMode ? '开始一个新的 Codex 任务' :
            (this.codexDetailLoading ? (this.codexFirstPreview ? '最近正文 · 正在同步完整对话…' :
              '正在同步对话…') : '还没有聊天记录'))
            .fontSize(this.codexNewTaskMode ? 18 : 13).fontColor('#FF667085')
          if (this.codexNewTaskMode) {
            Text('选择项目，在下方输入你的要求。')
              .fontSize(12).fontColor('#FF667085').textAlign(TextAlign.Center)
          }
        }
        .width('100%').height('100%').padding({ top: 48 }).hitTestBehavior(HitTestMode.None)
      }
      if (!this.codexNewTaskMode && (this.codexHistoryFeedbackCount > 0 ||
        (this.codexHistoryTopVisible && this.codexHistoryReady && (this.codexHistoryHasMore || this.codexHistoryExhausted)))) {
        Column() {
          CodexHistoryShelf({
            loading: this.codexHistoryLoadingOlder, error: this.codexHistoryReadError,
            armed: this.codexHistoryPullArmed,
            available: this.isConnected && this.codexHistoryTopVisible && this.codexHistoryHasMore,
            exhausted: this.codexHistoryExhausted, count: this.codexHistoryFeedbackCount,
            day: this.codexHistoryFeedbackDay,
            onLoad: (): void => { this.loadOlderCodexMessages(); },
            onSeam: (): void => { this.openCodexHistorySeam(); }
          })
        }.width('100%').alignItems(HorizontalAlign.Center).position({ x: 0, y: 4 })
          .hitTestBehavior(HitTestMode.Transparent).zIndex(2)
      }
      if (!this.codexNewTaskMode && this.codexReplayRows.length === 0 && this.codexDisplayedRows.length > 1 &&
        !this.codexChatPinnedToBottom && (this.codexChatAwayFromEnd || this.codexUnreadMessages > 0)) {
        Column() {
          CodexNewMessagePill({ count: this.codexUnreadMessages, jumping: this.codexChatJumping,
            onJump: (): void => { this.jumpToLatestCodexMessage(); } })
        }.padding({ right: 15, bottom: 13 }).zIndex(4)
        .transition(TransitionEffect.asymmetric(
          TransitionEffect.scale({ x: 0.58, y: 0.58, centerX: '85%', centerY: '50%' })
            .combine(TransitionEffect.translate({ y: 15 })).combine(TransitionEffect.opacity(0))
            .animation({ duration: 415, curve: curves.cubicBezierCurve(0.22, 1.34, 0.36, 1) }),
          TransitionEffect.scale({ x: 0.58, y: 0.58, centerX: '85%', centerY: '50%' })
            .combine(TransitionEffect.translate({ y: 12 })).combine(TransitionEffect.opacity(0))
            .animation({ duration: 265, curve: Curve.EaseInOut })))
      }
      if (this.codexReplayRows.length > 0) {
        this.buildCodexReplay()
        Row() {
          Button('返回完整对话').fontSize(13).fontColor('#FF554F87').backgroundColor('#FFF1EFFA')
            .onClick((): void => this.stopCodexReplay())
        }.width('100%').justifyContent(FlexAlign.Center).padding({ bottom: 8 }).zIndex(4)
      }
      if (this.reviewTab === 'diff') {
        this.buildReviewPane(false)
      } else if (this.reviewTab === 'log') {
        this.buildReviewPane(true)
      }
      if (this.submitPresentation().ticket !== 0) {
        Row() {
          CodexSubmitIsland({
            signal: this.submitPresentation(),
            sorting: this.queueSorting(),
            onSort: (stamp: string, from: number, to: number): void => {
              void this.applyQueueSort(this.submitPresentation().entries[0]?.lane ?? '', stamp, from, to);
            },
            raised: !this.codexChatPinnedToBottom && (this.codexChatAwayFromEnd || this.codexUnreadMessages > 0),
            onAction: (entry: IslandEntry, kind: string): void => { this.handleIslandAction(entry, kind); },
            actionable: this.submitReplacesPanel(),
            onLand: (ticket: number): void => {
              if (this.submitNotice.ticket !== ticket) return;
              this.submitLanded = ticket;
              if (this.submitNotice.phase === 'running' || this.submitNotice.phase === 'steered') {
                this.submitLandedRequest = this.submitNotice.request;
              }
            },
            onDismiss: (ticket: number): void => { this.submitFlow?.reset(ticket); }
          })
        }.width('100%').height('100%').justifyContent(FlexAlign.Center).zIndex(this.reviewTab === 'chat' ? 3 : 6)
        .hitTestBehavior(HitTestMode.Transparent)
        .transition(TransitionEffect.asymmetric(TransitionEffect.IDENTITY,
          TransitionEffect.opacity(0).animation({ duration: 145, curve: Curve.EaseOut })))
      }
      }.width('100%').layoutWeight(1)
        .id('starly-submit-viewport')
        .onAreaChange((oldArea: Area, area: Area): void => {
          const height = Number(area.height);
          const width = Number(area.width);
          if (Number.isFinite(height) && Number.isFinite(width) &&
            (height !== this.codexCommandViewportHeight || width !== this.codexCommandViewportWidth)) {
            this.codexCommandViewportHeight = height;
            this.codexCommandViewportWidth = width;
            if (this.codexReadingResizePending) {
              this.restoreCodexReadingPosition(oldArea, area);
            } else if (Number(oldArea.height) > 0 && Number(oldArea.height) !== height &&
              this.codexHistoryReady && !this.codexHistoryRestoring && !this.codexHistoryLoadingOlder &&
              this.codexChatPinnedToBottom && !this.codexChatUserBrowsing && !this.codexChatViewerKind &&
              !this.codexFilePanelOpen && !this.codexNewTaskMode) {
              // The keyboard, queue and composer can resize after the final delta.
              this.scrollCodexChatToBottom(false, true);
            }
            if (this.codexCommandFold !== undefined) {
              this.interruptCodexCommandFold();
              this.armCodexCommandArchive();
            }
          }
        })
        .onTouch((event: TouchEvent) => this.handleCodexHistoryTouch(event))

      if (!this.codexImmersive) {
        Column() {
          if (this.studioPendingApprovals().length > 0) {
            this.buildCodexPendingApprovalCards()
          }
          if (this.visibleCodexQuestionCards().length > 0) {
            this.buildCodexInlineQuestions()
          }
          Column() {
            this.buildCodexRemoteComposer()
            if (this.selectedCodexTaskId.length > 0 && !this.codexNewTaskMode) {
              CodexTaskMetricsFooter({ metrics: this.visibleCodexMetrics(true), threadId: this.selectedCodexTaskId })
            }
          }
          .width('100%')
          .constraintSize({ maxWidth: 810 })
        }
        .width('100%')
        .transition(codexReadingBarTransition(false))
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor('#FFFFFFFF')
  }

  @Builder
  buildCodexTurnDetails() {
    Column({ space: 6 }) {
      Text('本轮进度').fontSize(12).fontColor('#FF73767A')
      Text(this.codexProgressTitle()).fontSize(14).fontColor('#FF1A1C1F').maxLines(2)
      if (this.selectedCodexActiveTurnId && this.selectedCodexMessages.some(
        (item: CodexMessage): boolean => item.turnId === this.selectedCodexActiveTurnId &&
        (item.role === 'assistant' || item.role === 'activity'))) {
        Button('重播本轮', { type: ButtonType.Normal }).width('100%').height(40).fontSize(13)
          .fontColor('#FF1A1C1F').backgroundColor('#FFF4F4F5').borderRadius(9)
          .accessibilityDescription('仅回看本机收到的内容，不重新执行')
          .onClick((): void => { this.codexProgressOpen = false; this.toggleCodexReplay(); })
      }
    }.width(236).alignItems(HorizontalAlign.Start).padding(14)
  }

  private showCodexProgress(): boolean {
    return !this.codexNewTaskMode && !this.isSelectedCodexWaitingForAnswer() &&
      this.isSelectedCodexRunning();
  }

  private codexProgressTitle(): string {
    const source = this.codexReplayRows.length > 0 ? this.codexReplayRows : this.selectedCodexMessages;
    for (let i = source.length - 1; i >= 0; i--) {
      const item = source[i];
      if (item.turnId !== this.selectedCodexActiveTurnId || item.id.startsWith('local-')) continue;
      if (item.role === 'activity') return transcriptActivityTitle(item);
      if (item.role === 'assistant') return '正在回复';
    }
    return '处理中';
  }

  // Replay is an isolated, read-only viewport. Live sync and the real list's
  // scroll anchors keep running; no queue operation or command is replayed.
  private toggleCodexReplay(): void {
    if (this.codexReplayRows.length > 0) {
      this.stopCodexReplay();
      return;
    }
    this.codexReplaySnapshot = transcriptTurnItems(removeShadowedCodexCommands(this.selectedCodexMessages),
      this.selectedCodexActiveTurnId);
    if (this.codexReplaySnapshot.length === 0) return;
    this.reviewTab = 'chat';
    this.submitFlow?.reset();
    this.codexReplayTurn = this.selectedCodexActiveTurnId;
    this.codexReplayFollow = true;
    this.advanceCodexReplay();
  }

  private advanceCodexReplay(): void {
    this.codexReplayTimer = -1;
    if (!this.showCodexProgress() || this.codexReplayTurn !== this.selectedCodexActiveTurnId ||
      this.codexReplayRows.length >= this.codexReplaySnapshot.length) {
      this.stopCodexReplay();
      return;
    }
    if (this.codexProgressOpen || this.codexChatViewerKind || this.codexFilePanelOpen || this.chatMenuText ||
      this.codexReplayRows.some((item: CodexMessage): boolean =>
        item.role === 'activity' && this.isCodexActivityOpen(item))) {
      this.codexReplayTimer = setTimeout((): void => this.advanceCodexReplay(), 400);
      return;
    }
    const item = this.codexReplaySnapshot[this.codexReplayRows.length];
    this.getUIContext().animateTo({ duration: 320, curve: Curve.EaseOut }, (): void => {
      this.codexReplayRows.push(item);
    });
    if (this.codexReplayFollow && this.codexReplayRows.length > 1) {
      this.codexReplayScroller.scrollToIndex(this.codexReplayRows.length - 1, true, ScrollAlign.END);
    }
    this.codexReplayTimer = setTimeout((): void => this.advanceCodexReplay(), item.role === 'activity' ? 940 : 1550);
  }

  private stopCodexReplay(): void {
    if (this.codexReplayTimer >= 0) clearTimeout(this.codexReplayTimer);
    this.codexReplayTimer = -1;
    this.codexProgressOpen = false;
    this.codexReplayTurn = '';
    this.codexReplaySnapshot = [];
    if (this.codexReplayRows.length > 0) this.codexReplayRows = [];
  }

  @Builder
  buildCodexReplay() {
    List({ scroller: this.codexReplayScroller, space: 7 }) {
      ForEach(this.codexReplayRows, (message: CodexMessage) => {
        ListItem() {
          Column() {
            if (message.role === 'activity') {
              this.buildCodexInlineActivity(message)
            } else {
              this.buildCodexRemoteMessage(message, '', false)
            }
          }.width('100%').constraintSize({ maxWidth: 736 })
            .transition(TransitionEffect.OPACITY.combine(TransitionEffect.translate({ y: 7 }))
              .animation({ duration: 360, curve: Curve.EaseOut }))
        }
      }, (message: CodexMessage): string => message.id)
    }.width('100%').height('100%').backgroundColor(Color.White).zIndex(3)
      .alignListItem(ListItemAlign.Center).padding({ left: 16, right: 16 })
      .contentStartOffset(16).contentEndOffset(56)
      .onWillScroll((_offset: number, _state: ScrollState, source: ScrollSource): void => {
        if (source === ScrollSource.DRAG || source === ScrollSource.OTHER_USER_INPUT) this.codexReplayFollow = false;
      })
      .onReachEnd((): void => { this.codexReplayFollow = true; })

  }

  @Builder
  buildCodexDeliveryBadge(message: CodexMessage, item: CodexQueueItem | undefined) {
    Row({ space: 5 }) {
      if (item && item.state === 'running' && !item.verifying) {
        Stack() {
          Image($r('app.media.codex_composer_check')).width(12).height(12).supportSvg2(true)
        }.width(14).height(14).borderRadius(7).backgroundColor('#FF167653')
        .id('starly-receipt-' + item.queueId)
      }
      Text(this.codexMessageDeliveryLabel(message, item))
        .fontSize(12).fontColor(this.codexMessageDeliveryColor(message, false, item)).flexShrink(1)
    }
    .flexShrink(1)
    .opacity(this.hideSubmitBadge(message, item) ? 0 : 1)
    .animation({ duration: 191, curve: Curve.EaseInOut })
  }

  @Builder
  buildCodexRemoteMessage(message: CodexMessage, previewText: string, showByline: boolean,
    finalReply: boolean = false, hasArtifactShelf: boolean = false, stream?: CodexTimelineText) {
    Column({ space: 5 }) {
      if (showByline && this.codexFocusReading) {
        this.buildCodexAssistantByline(message.timestamp)
      }
      if (previewText.length > 0 && this.codexFocusReading) {
        Text('桌面预览 · 同步中').fontSize(12).fontColor('#FF626C80')
      }
      if (finalReply && this.codexFocusReading) {
        Text('最终回复').fontSize(12).fontWeight(FontWeight.Medium).fontColor('#FF514694')
          .padding({ left: 7, right: 7, top: 3, bottom: 3 }).borderRadius(6).backgroundColor('#FFF0EEFC')
      }
      Column() {
        if (stream !== undefined) {
          CodexStreamingMarkdown({ stream: stream, transcript: !this.codexFocusReading,
            onBodyTap: (event: ClickEvent): void => this.handleCodexReadingTap(event),
            foreground: !this.codexFocusReading ? '#FF1A1C1F' :
              (message.phase === 'commentary' ? '#FF475067' : '#FF343D50') })
        } else if (message.text.trim().length > 0 || message.images.length > 0 || message.resources.length > 0) {
          if (message.role === 'user' && message.images.length === 0 && message.resources.length === 0 &&
            /^[a-zA-Z0-9\u3400-\u9fff ，。！？、：；（）!?]+$/.test(message.text)) {
            Text(message.text).fontSize(16).lineHeight(25).fontColor('#FF2E3550').copyOption(CopyOptions.LocalDevice)
              .constraintSize({ maxWidth: this.codexChatBubbleContentWidth() })
              .onClick((event: ClickEvent): void => this.handleCodexReadingTap(event), 8)
          } else {
            CodexMarkdownView({ source: previewText.length > 0 ? previewText : message.text, messageRole: message.role,
              threadId: this.selectedCodexTaskId,
              transcript: message.role === 'assistant' && !this.codexFocusReading,
              onBodyTap: (event: ClickEvent): void => this.handleCodexReadingTap(event),
              widthLimit: message.role === 'user' ? this.codexChatBubbleContentWidth() : 0,
              foreground: message.role === 'user' ? '#FF2E3550' :
                (!this.codexFocusReading ? '#FF1A1C1F' : (message.phase === 'commentary' ? '#FF475067' : '#FF343D50')),
              resources: message.resources, images: message.images, indexedAttachments: hasArtifactShelf,
              resourceDownloadingId: this.codexResourceDownloadingId,
              visualizationId: this.codexVisualizationId,
              visualizationFragment: this.codexVisualizationFragment,
              onCloseVisualization: (): void => this.closeCodexVisualization(true),
              onExpandVisualization: (title: string, event?: ClickEvent): void =>
                this.showCodexVisualization(title, this.codexMotionOriginFor(event)),
              onOpenResource: (resource: CodexResource, preview: boolean, event?: ClickEvent): void => {
                this.openCodexInlineResource(resource, preview, event);
              },
              onOpenImage: (source: string, event?: ClickEvent): void => this.openChatImage(source, event) })
          }
        }
      }
      .constraintSize({ maxWidth: message.role === 'user' ? this.codexChatBubbleWidth() : '100%' })
      .alignItems(HorizontalAlign.Start)
      .padding(message.role === 'user' ? {
        left: CODEX_USER_BUBBLE_HORIZONTAL_PADDING, right: CODEX_USER_BUBBLE_HORIZONTAL_PADDING, top: 9, bottom: 9
      } : 0)
      .backgroundColor(message.role === 'user' ? '#FFEEF0FB' : Color.Transparent)
      .borderRadius(message.role === 'user' ?
        { topLeft: 15, topRight: 15, bottomLeft: 15, bottomRight: 4 } : 0)
      if (message.role === 'user' || message.deliveryState.length > 0 ||
        (this.codexFocusReading && (!showByline || (message.phase !== 'commentary' && previewText.length === 0))) ||
        (!this.codexFocusReading && (finalReply || (!message.turnId && message.phase !== 'commentary')))) {
        Row({ space: 8 }) {
          if (message.deliveryState.length > 0 && !isClosedCodexQueueReceipt(message.deliveryState)) {
            this.buildCodexDeliveryBadge(message, this.codexQueueItemForMessage(message))
          }
          if (!showByline || !this.codexFocusReading) {
            Text(this.formatMessageTimestamp(message.timestamp))
              .fontSize(12).fontColor('#FF737C8D')
          }
          if (message.role !== 'user' && message.phase !== 'commentary' &&
            previewText.length === 0 && message.text.trim().length > 0) {
            Button('复制')
              .height(26)
              .fontSize(12)
              .fontColor('#FF667085')
              .backgroundColor(Color.Transparent)
              .onClick(() => this.copyCodexMessage(formatCodexMessageForDisplay(message.role, stream?.text ?? message.text)))
          }
        }
      }
    }
    .width('100%')
    .alignItems(message.role === 'user' ? HorizontalAlign.End : HorizontalAlign.Start)
    .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
      .onAction((event: GestureEvent): void => this.openCodexQueueMenu(message, event, previewText, stream)))
  }

  private refreshImageProgress(): void {
    const progress: Record<string, number> = {};
    const staged = this.codexImages.some((image: CodexComposerImage): boolean => this.imageUploads.progress(image) !== -2);
    for (const image of this.codexImages) {
      const percent = this.imageUploads.progress(image);
      // A single commit cannot mix stage IDs and raw bytes. Give untracked
      // photos in a mixed batch an actionable retry rather than a dead send.
      progress[image.key.toString()] = staged && percent === -2 ? -1 : percent;
    }
    this.uploadProgress = progress;
  }

  private codexImagePeerOffline(): boolean {
    return !this.isConnected || (this.activeConnectionTransport === 'gateway' && !this.selectedGatewayDeviceOnline());
  }

  private imageProgressText(progress: number = -2): string {
    if (this.codexImagePeerOffline()) return '等待电脑上线';
    if (progress === -2) return !this.codexNewTaskMode && this.codexDeliveryMode === 'native_queue' &&
      !this.nativeQueueImages ? '需新版电脑端' : '发送时上传';
    if (progress === 100) return '已上传';
    return progress === 0 ? '待上传' : progress + '%';
  }

  @Builder
  buildLocalVideoPreview() {
    CodexLocalVideo({ uri: this.composerVideoUri, dismiss: (): void => { this.composerVideoVisible = false; } })
  }

  private composerMaxHeight(hasAttachments: boolean): number {
    // Limit the viewport, never the lines: TextArea must retain a scrollable
    // text layout even after the keyboard is dismissed or the draft restored.
    const available = this.layoutViewportHeight - this.keyboardInset - (hasAttachments ? 92 : 0);
    return Math.max(48, Math.min(224, Math.floor(available * 0.28), available - 280));
  }

  private composerFileSize(size: number): string {
    if (size < 1024) return size + ' B';
    if (size < 1048576) return Math.ceil(size / 1024) + ' KB';
    return (size / 1048576).toFixed(1) + ' MB';
  }

  @Builder
  buildComposerImage(image: CodexComposerImage, index: number) {
    Column({ space: 2 }) {
      Stack({ alignContent: Alignment.TopEnd }) {
        if (image.fileName) {
          Row({ space: 6 }) {
            Stack() {
              if (image.isVideo) {
                if (image.poster) {
                  Image(image.poster).width(46).height(46).objectFit(ImageFit.Cover)
                }
                Text('▶').fontColor(Color.White).fontSize(12).padding(5)
                  .backgroundColor('#85000000').borderRadius(16)
              } else {
                Image($r('app.media.codex_execution_file')).width(23).height(23).supportSvg2(true)
              }
            }.width(46).height(46).borderRadius(8).clip(true).backgroundColor('#FFE4E6F4')
            Column({ space: 4 }) {
              Text(image.fileName).fontSize(12).fontColor('#FF202539').maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              Text((image.duration ? image.duration + ' · ' : '') + this.composerFileSize(image.size))
                .fontSize(10).fontColor('#FF59617B').maxLines(1)
            }.alignItems(HorizontalAlign.Start).layoutWeight(1)
          }.padding({ left: 4, right: 10 }).width(168).height(54).backgroundColor('#FFF1F3FA')
          .borderRadius(10).margin({ top: 5, right: 5 })
          .accessibilityText((image.isVideo ? '播放 ' : '附件 ') + image.fileName)
          .onClick(() => {
            if (image.isVideo) {
              this.composerVideoUri = image.uri;
              this.composerVideoVisible = true;
            }
          })
        } else {
          Image(image.uri).width(54).height(54).borderRadius(10).objectFit(ImageFit.Cover)
            .margin({ top: 5, right: 5 })
            .accessibilityText('预览第 ' + (index + 1) + ' 张图片')
            .onClick((event: ClickEvent) => this.openChatImage(image.uri, event))
        }
        Button('×', { type: ButtonType.Circle }).width(23).height(23)
          .fontSize(15).fontColor(Color.White).backgroundColor('#D632374B')
          .accessibilityText('移除第 ' + (index + 1) + ' 个附件')
          .onClick(() => this.removeCodexImage(image.uri))
      }
      if (this.uploadProgress[image.key.toString()] === -1 && !this.codexImagePeerOffline()) {
        Button(image.fileName ? '重试 · ' + (this.imageUploads.failure(image) || '继续上传') : '重新上传')
          .fontSize(11).fontColor('#FF943A42').height(24).width(image.fileName ? 172 : 66)
          .backgroundColor('#FFFFEDED').padding(0).enabled(this.isConnected)
          .onClick((): void => this.retryComposerImage(image))
      } else {
        Text(this.imageProgressText(this.uploadProgress[image.key.toString()])).fontSize(11).height(24)
          .fontColor(!this.codexImagePeerOffline() && this.uploadProgress[image.key.toString()] === 100 ? '#FF157157' : '#FF575487')
      }
    }.width(image.fileName ? 174 : 68)
  }

  @Builder
  buildShareOffer(inTask: boolean) {
    Row({ space: 6 }) {
      Image(this.sharedUris[0]).width(34).height(34).objectFit(ImageFit.Cover).borderRadius(7)
      Column({ space: 2 }) {
        Text('相册分享 · ' + this.sharedUris.length + ' 张').fontSize(13).fontColor('#FF34304C')
        Text(!inTask ? '请选择接收任务' : (!this.isConnected ? '请先连接电脑' :
          (this.sharedUris.length + this.codexImages.length > CODEX_IMAGE_LIMIT ? '最多添加 9 张' : '确认后加入草稿')))
          .fontSize(11).fontColor('#FF667085')
      }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      if (inTask) {
        Button('添加到此任务').fontSize(12).height(34).backgroundColor('#FF5A529D')
          .enabled(this.isConnected && !this.codexImagePicking &&
            this.sharedUris.length + this.codexImages.length <= CODEX_IMAGE_LIMIT)
          .onClick(() => this.chooseCodexImage(this.sharedUris))
      }
      Button('忽略').fontSize(12).height(34).padding({ left: 8, right: 8 })
        .backgroundColor(Color.Transparent).fontColor('#FF535D6B')
        .onClick((): void => sharedImageInbox.dismiss())
    }.width('100%').padding(8).borderRadius(12).backgroundColor('#FFF5F4FD')
  }

  @Builder
  buildCodexRemoteComposer() {
    Column({ space: 6 }) {
      if (this.sharedUris.length) this.buildShareOffer(true)
      if (!this.codexNewTaskMode && this.selectedCodexGoal.goalId.length > 0) {
        this.buildCodexGoalBar()
      }
      if (!this.codexNewTaskMode && this.codexStudioQueueItems().length > 0 &&
        !this.submitReplacesPanel() && !this.submitPresentation().entries.length) {
        this.buildCodexQueuePanel()
      }
      if (this.codexImages.length > 0 || this.codexImagePicking) {
        Row({ space: 8 }) {
          Scroll() {
            Row({ space: 6 }) {
              ForEach(this.codexImages, (image: CodexComposerImage, index: number) => {
                this.buildComposerImage(image, index)
              }, (image: CodexComposerImage): string => image.key.toString())
            }
          }
          .scrollable(ScrollDirection.Horizontal).scrollBar(BarState.Off).layoutWeight(1)
          .bindContentCover($$this.composerVideoVisible, this.buildLocalVideoPreview())
          Column({ space: 3 }) {
            Text(this.codexImagePicking ? '处理中…' : this.codexImages.length + ' / ' + CODEX_IMAGE_LIMIT)
              .fontSize(11).fontColor('#FF667085')
            Button(this.codexImagePicking ? '取消添加' : '清空')
              .height(28).fontSize(11).fontColor('#FF56516F').backgroundColor('#FFF1F1F7')
              .onClick(() => {
                if (this.codexImagePicking) {
                  this.codexImageGeneration++;
                  this.codexImagePicking = false;
                } else {
                  this.getUIContext().animateTo(codexFoldTiming(), () => this.clearCodexImage());
                }
              })
          }
        }
        .height(86).width('100%')
        .transition(codexComposerAttachmentTransition())
      }
      if (this.shouldShowStudioComposerFeedback() && (!this.showSubmitIsland() || this.codexComposerFeedbackError) &&
        !this.islandOwnsFeedback()) {
        Row({ space: 6 }) {
          Text(this.codexComposerFeedback).layoutWeight(1).fontSize(12)
            .fontColor(this.codexComposerFeedbackError ? '#FF943A42' : '#FF475067')
          if (this.codexComposerFeedbackError && !this.codexNewTaskMode && this.codexReceiptForReview()) {
            Button('核对').fontSize(12).height(30).fontColor('#FF56516F').backgroundColor(Color.Transparent)
              .onClick(() => { this.reviewCodexReceipt(); })
          }
          Button('收起').fontSize(11).height(30).fontColor('#FF56516F').backgroundColor(Color.Transparent)
            .accessibilityDescription('只收起提示，不取消或重发指令')
            .onClick(() => { this.codexComposerFeedback = ''; })
        }.width('100%').borderRadius(9).padding({ left: 9, right: 3 })
        .backgroundColor(this.codexComposerFeedbackError ? '#FFFFF5F5' : '#FFF5F6FA')
        .transition(codexFoldTransition())
      }
      Column({ space: 3 }) {
        Row({ space: 3 }) {
          TextArea({ text: this.codexCommand, placeholder: this.visibleCodexPrediction() ||
            (this.codexNewTaskMode ? '向 Codex 提问…' : '继续向 Codex 提问…') })
            .layoutWeight(1)
            .constraintSize({ minHeight: 40,
              maxHeight: this.composerMaxHeight(this.codexImages.length > 0 || this.codexImagePicking) })
            .wordBreak(WordBreak.BREAK_WORD)
            .barState(BarState.Auto)
            .fontSize(15)
            .fontColor('#FF202637')
            .placeholderColor(this.visibleCodexPrediction() ? '#FF969DAA' : '#FF737C8D')
            .backgroundColor(Color.Transparent)
            .padding({ left: 3, right: 8, top: 3, bottom: 3 })
            .onChange((value: string) => {
              if (value && this.codexPredictionEnabled) this.clearCodexPrediction();
              this.codexCommand = value;
            })
          if (this.visibleCodexPrediction()) {
            Button('采用').height(31).fontSize(12).fontColor('#FF594F91').backgroundColor('#FFF1EFFB')
              .padding({ left: 11, right: 11 }).accessibilityText('将建议填入草稿，不发送')
              .onClick(() => this.acceptCodexPrediction())
            Button('×').width(30).height(32).fontSize(17).fontColor('#FF737C8D')
              .backgroundColor(Color.Transparent).accessibilityText('忽略本条建议')
              .onClick(() => this.clearCodexPrediction())
          }
        }.width('100%')
        Row({ space: 5 }) {
          if (this.codexDeliveryMode === 'native_queue' && !this.codexNewTaskMode) {
            this.buildStudioNativeQueueSettings()
          } else {
            Scroll() {
              Row({ space: 4 }) {
                this.buildStudioDeliveryBadge()
                this.buildStudioComposerOptions()
              }
            }.scrollable(ScrollDirection.Horizontal).scrollBar(BarState.Off).layoutWeight(1)
          }
          Button({ type: ButtonType.Normal, stateEffect: false }) {
            Image($r('app.media.codex_composer_plus'))
              .width(17)
              .height(17)
              .supportSvg2(true)
              .hitTestBehavior(HitTestMode.None)
              .rotate({ z: 1, angle: this.codexSettingsMenu === 'attachments' ? 45 : 0 })
              .animation(codexFoldTiming())
          }
            .width(38)
            .height(38)
            .padding(0)
            .backgroundColor(this.codexSettingsMenu === 'attachments' ? '#FFE6E3F7' : '#FFF2F3F9')
            .borderRadius(10)
            .scale({ x: this.codexAttachmentPressed ? 0.9 : 1, y: this.codexAttachmentPressed ? 0.9 : 1 })
            .animation(codexPressTiming(this.codexAttachmentPressed))
            .enabled(this.isConnected && !this.codexImagePicking && this.codexImages.length < CODEX_IMAGE_LIMIT)
            .accessibilityText('添加附件')
            .onTouch((event: TouchEvent): void => {
              if (event.type === TouchType.Down) this.codexAttachmentPressed = true;
              else if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.codexAttachmentPressed = false;
            })
            .onClick(() => this.codexSettingsMenu = this.codexSettingsMenu === 'attachments' ? '' : 'attachments')
            .bindPopup(this.codexSettingsMenu === 'attachments', {
              builder: this.buildCodexAttachmentMenu,
              placement: Placement.TopLeft,
              popupColor: '#FFFFFFFF',
              enableArrow: false,
              autoCancel: true,
              mask: false,
              targetSpace: 8,
              transition: codexPopupTransition(true),
              onStateChange: (event: PopupVisibilityEvent): void => {
                if (!event.isVisible && this.codexSettingsMenu === 'attachments') this.codexSettingsMenu = '';
              }
            })
          if (this.codexVoiceListening) {
            Button('■')
              .width(38)
              .height(38)
              .padding(0)
              .fontSize(15)
              .fontColor('#FFD92D20')
              .backgroundColor('#FFFFE4E0')
              .accessibilityText('结束录音')
              .borderRadius(10)
              .onClick(() => this.toggleCodexVoiceInput())
          } else {
            Button({ type: ButtonType.Normal }) {
              Image($r('app.media.codex_studio_mic'))
                .width(21)
                .height(21)
                .objectFit(ImageFit.Contain)
            }
            .width(38)
            .height(38)
            .padding(0)
            .backgroundColor('#FFF2F3F9')
            .borderRadius(10)
            .accessibilityText('语音输入')
            .onClick(() => this.toggleCodexVoiceInput())
          }
          if (this.selectedCodexActiveTurnId.length > 0 && !this.codexNewTaskMode &&
            !this.canSendRemoteCodexComposer()) {
            Button({ type: ButtonType.Normal }) {
              Rect().width(15).height(15).radius(1).fill(Color.White)
            }
              .width(38)
              .height(38)
              .padding(0)
              .backgroundColor('#FF3D395F')
              .borderRadius(10)
              .accessibilityText('停止当前任务')
              .onClick(() => this.stopCodexTask())
          } else {
            Button({ type: ButtonType.Normal, stateEffect: false }) {
              Stack() {
                if (this.shouldShowCodexComposerConfirmation()) {
                  Image($r('app.media.codex_composer_check'))
                    .width(19).height(19).supportSvg2(true)
                    .hitTestBehavior(HitTestMode.None)
                    .transition(codexConfirmationTransition())
                } else {
                  Image($r('app.media.codex_composer_send'))
                    .width(19).height(19).supportSvg2(true)
                    .hitTestBehavior(HitTestMode.None)
                }
              }
            }
              .width(38)
              .height(38)
              .padding(0)
              .opacity(this.canSendRemoteCodexComposer() || this.shouldShowCodexComposerConfirmation() ? 1 : 0.42)
              .backgroundColor(this.shouldShowCodexComposerConfirmation() ? '#FF267457' : '#FF3D395F')
              .borderRadius(10)
              .scale({ x: this.codexSendPressed ? 0.9 : 1, y: this.codexSendPressed ? 0.9 : 1 })
              .animation(codexPressTiming(this.codexSendPressed))
              .accessibilityText(this.shouldShowCodexComposerConfirmation() ? '电脑已确认收到指令' : '发送指令')
              .enabled(this.canSendRemoteCodexComposer())
              .onTouch((event: TouchEvent): void => {
                if (event.type === TouchType.Down) this.codexSendPressed = true;
                else if (event.type === TouchType.Up || event.type === TouchType.Cancel) this.codexSendPressed = false;
              })
              .onClick(() => this.sendRemoteCodexComposer())
          }
        }
        .width('100%')
        .alignItems(VerticalAlign.Center)
      }
      .width('100%')
      .padding({ left: 10, right: 10, top: 7, bottom: 6 })
      .backgroundColor(Color.White)
      .border({ width: 1, color: '#FFD8DCE8' })
      .borderRadius(16)
    }
    .width('100%')
    .padding({ left: 12, right: 12, top: 7,
      bottom: this.selectedCodexTaskId.length > 0 && !this.codexNewTaskMode ? 0 : 8 })
    .backgroundColor(Color.White)
  }

  @Builder
  buildStudioNativeQueueSettings() {
    NativeQueueControl({
      metrics: this.visibleCodexMetrics(true),
      threadId: this.selectedCodexTaskId,
      activeTurnId: this.selectedCodexActiveTurnId,
      computer: this.isConnected ? remoteInputClient.bridgeComputerKey() : '',
      pending: this.nativeTurnDraft(),
      reviewRequest: this.nativeReviewRequest,
      onDraft: (computer: string, thread: string, selection?: NativeSelection): boolean =>
        this.updateNativeTurnDraft(computer, thread, selection),
      onApplied: (value: NativeSettingsView): void => this.nativeSettingsApplied(value)
    }).layoutWeight(1).accessibilityDescription('模型跟随电脑，可修改后续轮次设置。权限跟随电脑。')
  }

  @Builder
  buildStudioDeliveryBadge() {
    Row({ space: 4 }) {
      Image($r('app.media.codex_studio_queue')).width(15).height(15).supportSvg2(true)
      Text(this.codexNewTaskMode ? '后台创建' : (this.codexDeliveryMode === 'native_queue' ? '原生队列' :
        (this.codexDeliveryMode === 'cdp' ? 'CDP 桌面' : (this.codexDeliveryMode === 'desktop' ? '桌面输入' : '后台发送'))))
        .maxLines(1).fontSize(11).fontColor('#FF554F87')
    }.height(24).padding({ left: 6, right: 6 }).borderRadius(7).backgroundColor('#FFF1EFFA')
  }

  @Builder
  buildStudioComposerOptions() {
    Row({ space: 4 }) {
      Button(this.selectedCodexModelLabel() + ' ›')
        .height(28)
        .fontSize(11)
        .fontColor('#FF344054')
        .backgroundColor('#FFF4F5F9')
        .borderRadius(7)
        .padding({ left: 7, right: 7 })
        .onClick(() => this.codexSettingsMenu =
          this.codexSettingsMenu === 'main' ? '' : 'main')
        .bindPopup(this.isCodexModelSettingsMenu(), {
          builder: this.buildCodexRemoteSettingsMenu,
          placement: Placement.TopLeft,
          popupColor: '#B8FFFFFF',
          transition: codexPopupTransition(),
          backgroundBlurStyle: BlurStyle.COMPONENT_ULTRA_THIN,
          enableArrow: false,
          autoCancel: true,
          mask: false,
          targetSpace: 6,
          onStateChange: (event: PopupVisibilityEvent): void => {
            if (!event.isVisible && this.isCodexModelSettingsMenu()) this.codexSettingsMenu = '';
          }
        })
      Button(this.codexPermissionLabel())
        .height(28)
        .fontSize(11)
        .fontColor(this.codexDeliveryMode !== 'native_queue' && this.codexPermissionMode === 'fullAccess' ?
          '#FFB42318' : '#FF344054')
        .backgroundColor('#FFF4F5F9')
        .borderRadius(7)
        .padding({ left: 7, right: 7 })
        .onClick(() => this.codexSettingsMenu =
          this.codexSettingsMenu === 'permissions' ? '' : 'permissions')
        .bindPopup(this.codexSettingsMenu === 'permissions', {
          builder: this.buildCodexRemoteSettingsMenu,
          placement: Placement.TopLeft,
          popupColor: '#B8FFFFFF',
          transition: codexPopupTransition(),
          backgroundBlurStyle: BlurStyle.COMPONENT_ULTRA_THIN,
          enableArrow: false,
          autoCancel: true,
          mask: false,
          targetSpace: 6,
          onStateChange: (event: PopupVisibilityEvent): void => {
            if (!event.isVisible && this.codexSettingsMenu === 'permissions') this.codexSettingsMenu = '';
          }
        })
    }
  }

  @Builder
  buildCodexAttachmentMenu() {
    Column({ space: 6 }) {
      Text('添加附件')
        .width('100%')
        .fontSize(13)
        .fontColor('#FF182233')
        .fontWeight(FontWeight.Medium)
        .padding({ left: 5, top: 4, bottom: 2 })
      Button({ type: ButtonType.Normal }) {
        Row({ space: 8 }) {
          Image($r('app.media.codex_execution_image')).width(18).height(18).supportSvg2(true)
          Text((remoteInputClient.canStageFiles() ? '图片和视频 · 可选 ' : '图片 · 可选 ') +
            (CODEX_IMAGE_LIMIT - this.codexImages.length) + ' 项').fontSize(12).fontColor('#FF182233')
        }
        .width('100%')
      }
      .width('100%')
      .height(46)
      .borderRadius(11)
      .backgroundColor('#FFEEF2F8')
      .enabled(this.isConnected && !this.codexImagePicking)
      .onClick(() => {
        this.codexSettingsMenu = '';
        this.chooseCodexImage();
      })
      Button({ type: ButtonType.Normal }) {
        Row({ space: 8 }) {
          Image($r('app.media.codex_execution_file')).width(18).height(18).supportSvg2(true)
          Text('选择文件').fontSize(12).fontColor('#FF182233')
        }.width('100%')
      }.width('100%').height(46).borderRadius(11).backgroundColor('#FFEEF2F8')
      .enabled(!this.codexImagePicking && remoteInputClient.canStageFiles())
      .onClick(() => {
        this.codexSettingsMenu = '';
        this.chooseCodexImage([], true);
      })
      Text(this.codexImagePeerOffline() ? '附件保留在草稿中，电脑上线后可发送' :
        !this.codexNewTaskMode && this.codexDeliveryMode === 'native_queue' && !this.nativeQueueImages ?
        '原生队列发图需要支持此功能的新版 PC Bridge' : !remoteInputClient.canStageFiles() ?
        '视频和文件需连接已核验的新版 PC Bridge' :
        '选择后预上传 · 图片压缩后每张 6 MB、共 12 MB\n视频和文件每个限 ' +
        (this.activeConnectionTransport === 'gateway' ? '200 MB（公网）' : '1 GB（局域网）'))
        .fontSize(10).fontColor('#FF667085').margin({ top: 6 })
    }
    .width(218)
    .padding(10)
  }

  @Builder
  buildQueueSortButton(lane: string, title: string) {
    if (movableQueue(this.orderEntries(lane))) {
      Button(this.reorderLane === lane ? '完成排序' : title).height(30).fontSize(12)
        .fontColor('#FF544890').backgroundColor('#FFF1EFFB')
        .onClick((): void => { this.reorderLane = this.reorderLane === lane ? '' : lane; })
    }
  }

  @Builder
  buildCodexQueuePanel() {
    Column({ space: 3 }) {
      if (this.islandDetails) {
        Button('收回浮岛').fontSize(12).height(30).backgroundColor('#FFF1EFFB').fontColor('#FF554786')
          .onClick((): void => { this.islandDetails = ''; })
      }
      if (this.codexStudioQueueItems().length > 1) {
        Button({ type: ButtonType.Normal }) {
          Row({ space: 6 }) {
            Text('本任务的指令 · ' + this.codexStudioQueueItems().length)
              .fontSize(12).fontWeight(FontWeight.Medium).fontColor('#FF4B4777')
            Blank()
            CodexDisclosureChevron({ expanded: this.codexQueuePanelExpanded, compact: true })
          }.width('100%')
        }.width('100%').height(32).padding({ left: 5, right: 5 }).backgroundColor(Color.Transparent)
        .accessibilityDescription(this.codexQueuePanelExpanded ? '收起其他指令' : '展开其他指令')
        .onClick(() => this.animateCodexFold(() => { this.codexQueuePanelExpanded = !this.codexQueuePanelExpanded; }))
      }
      if (this.codexQueuePanelExpanded && this.codexStudioQueueItems().length > 1) {
        Row({ space: 7 }) {
          this.buildQueueSortButton('native_queued', '原生队列排序')
          this.buildQueueSortButton('queued', '待发送排序')
        }.width('100%')
      }
      if (this.codexQueuePanelExpanded && this.reorderLane && movableQueue(this.orderEntries(this.reorderLane))) {
        CodexQueueDragList({
          items: this.orderEntries(this.reorderLane), compact: true, saving: this.queueSorting(),
          onMove: (stamp: string, from: number, to: number): void => {
            void this.applyQueueSort(this.reorderLane, stamp, from, to);
          }
        })
      } else {
      Scroll() {
        Column({ space: 5 }) {
          ForEach(this.visibleStudioQueueItems(),
            (item: CodexQueueItem) => {
              this.buildStudioQueueReceipt(item)
            }, (item: CodexQueueItem): string => this.codexStudioReceiptKey(item))
        }.width('100%')
      }.width('100%').constraintSize({ maxHeight: 150 }).scrollBar(BarState.Auto)
      }
    }.width('100%')
    .transition(codexFoldTransition())
  }

  @Builder
  buildCodexSteerAction(item: CodexQueueItem) {
    Button(this.codexQueueContinueItemId === item.queueId ? '引导中…' : '引导插队')
      .height(32).borderRadius(9).padding({ left: 11, right: 11 }).fontSize(12)
      .fontColor(Color.White).backgroundColor('#FF524987')
      .accessibilityDescription('将这条排队指令追加到正在执行的同一轮')
      .enabled(this.canControlQueueItem(item.queueId) && this.codexQueueContinueItemId.length === 0 &&
        !this.isSelectedCodexWaitingForAnswer())
      .onClick(() => this.continueCodexQueueItemById(item.queueId, 'steer', item.steerTurnId))
  }

  @Builder
  buildStudioQueueReceipt(item: CodexQueueItem) {
    Column({ space: 3 }) {
      Row({ space: 7 }) {
        Image($r('app.media.codex_studio_queue')).width(16).height(16).supportSvg2(true)
        Text(this.codexStudioQueueTitle(item))
          .layoutWeight(1).maxLines(2).fontSize(13).fontWeight(FontWeight.Medium)
          .fontColor(item.state === 'running' ? '#FF17624F' : '#FF4B4777')
          .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
            .onAction((event: GestureEvent): void => this.openChatMessageMenu(item.text, event, item)))
        if (!this.isConnected) {
          Text('离线记录').fontSize(11).fontColor('#FF714B11')
        } else if (item.canEditSettings && this.canControlQueueItem(item.queueId)) {
          NativeQueueControl({
            threadId: this.selectedCodexTaskId,
            computer: this.codexMetricsComputerKey(),
            queueId: item.queueId
          })
        } else if (this.isCodexQueueItemSteerable(item) ||
          (this.codexQueueContinueItemId === item.queueId && this.codexQueueActionKind === 'steer')) {
          this.buildCodexSteerAction(item)
        }
      }.width('100%')
      if (this.showStudioQueuePrompt(item)) {
        Text((item.hasImage ? item.imageCount + ' 张图片' + (item.text ? ' · ' : '') : '') +
          (formatCodexMessageForDisplay('user', item.text) || (item.hasImage ? '' : '指令')))
          .width('100%').fontColor('#FF38435B').fontSize(12).maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
            .onAction((event: GestureEvent): void => this.openChatMessageMenu(item.text, event, item)))
      }
      Text(this.codexStudioQueueHint(item))
        .width('100%').fontSize(12).fontColor('#FF505970')
      if (this.isCodexQueueItemCancelable(item)) {
        Row({ space: 6 }) {
          if (this.isCodexQueueItemContinuable(item) || this.isCodexQueueItemRestorable(item) ||
            (this.codexQueueContinueItemId === item.queueId && this.codexQueueActionKind !== 'steer')) {
            Button(this.codexQueueContinueItemId === item.queueId ? '核对中…' :
              (this.isCodexQueueItemRestorable(item) ? '放回队列' : '继续执行'))
              .height(32).borderRadius(7).padding({ left: 10, right: 10 }).fontSize(12)
              .fontColor('#FF444065').backgroundColor(Color.White).border({ width: 1, color: '#FFD2D6E2' })
              .enabled(this.canControlQueueItem(item.queueId) && this.codexQueueContinueItemId.length === 0)
              .accessibilityDescription('继续执行这条已入队的原指令')
              .onClick(() => this.continueCodexQueueItemById(item.queueId,
                this.isCodexQueueItemRestorable(item) ? 'restore' : 'continue'))
          }
          if (this.isCodexQueueItemRetryable(item)) {
            Button(this.codexQueueRetryConfirmId === item.queueId ? '确认重试' : '重试')
              .height(32).borderRadius(7).padding({ left: 10, right: 10 }).fontSize(12)
              .fontColor('#FF444065').backgroundColor(Color.White).border({ width: 1, color: '#FFD2D6E2' })
              .enabled(this.canControlQueueItem(item.queueId))
              .onClick(() => this.retryCodexQueueItemById(item.queueId))
          }
          if (item.deliveryMode === 'native_queue' && !this.isCodexQueueItemRetryable(item) &&
            !this.isCodexQueueItemRestorable(item) &&
            (item.state === 'waiting_user' || item.state === 'native_submitting' || item.verifying)) {
            Button('查回执').height(32).borderRadius(7).padding({ left: 10, right: 10 }).fontSize(12)
              .fontColor('#FF444065').backgroundColor(Color.White).border({ width: 1, color: '#FFD2D6E2' })
              .enabled(this.canControlQueueItem(item.queueId))
              .onClick(() => this.checkStudioReceipt(item))
          }
          if (item.canEditText) {
            Button('编辑').height(32).borderRadius(7).padding({ left: 10, right: 10 }).fontSize(12)
              .fontColor('#FF544890').backgroundColor('#FFEEEAFB')
              .enabled(this.canControlQueueItem(item.queueId))
              .onClick((): void => this.openQueueEdit(item))
          }
          Button(this.isCodexQueueItemRestorable(item) || this.isCodexQueueItemRetryable(item) ? '取消指令' :
            (item.state === 'waiting_user' && item.deliveryMode === 'native_queue' ? '取消或关闭' : '取消排队'))
            .height(32).borderRadius(7).padding({ left: 10, right: 10 }).fontSize(12)
            .fontColor('#FF444065').backgroundColor(Color.White).border({ width: 1, color: '#FFD2D6E2' })
            .enabled(this.canControlQueueItem(item.queueId))
            .onClick(() => this.cancelCodexQueueItemById(item.queueId))
        }.width('100%')
      }
    }.width('100%').alignItems(HorizontalAlign.Start)
    .padding({ left: 11, right: 11, top: 7, bottom: 7 })
    .backgroundColor(item.state === 'running' ? '#FFEFF8F3' : '#FFF7F5FF')
    .border({ width: 1, color: item.state === 'running' ? '#FFC7E3D3' : '#FFD7D2E9' }).borderRadius(12)
  }

  @Builder
  buildCodexGoalBar() {
    Column({ space: 5 }) {
      Button({ type: ButtonType.Normal }) {
        Row({ space: 6 }) {
        Text('◎')
          .fontSize(13)
          .fontColor('#FF667085')
        Text('目标')
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor('#FF202124')
        Text(this.codexGoalStatusLabel())
          .fontSize(10)
          .fontColor(this.codexGoalStatusColor())
        if (!this.codexGoalExpanded) {
          Text(this.selectedCodexGoal.objective)
            .layoutWeight(1)
            .fontSize(10)
            .fontColor('#FF667085')
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
        } else {
          Blank()
        }
        Text(this.formatCodexGoalElapsed())
          .fontSize(9)
          .fontColor('#FF98A2B3')
          CodexDisclosureChevron({ expanded: this.codexGoalExpanded, compact: true })
        }
        .width('100%')
      }
      .width('100%')
      .height(44)
      .padding(0)
      .backgroundColor(Color.Transparent)
      .accessibilityDescription(this.codexGoalExpanded ? '收起目标' : '展开目标')
      .onClick(() => this.animateCodexFold(() => { this.codexGoalExpanded = !this.codexGoalExpanded; }))
      if (this.codexGoalExpanded) {
        Column({ space: 5 }) {
        if (this.codexGoalEditing) {
          Column({ space: 5 }) {
          TextArea({ text: this.codexGoalObjectiveDraft, placeholder: '目标内容' })
            .width('100%')
            .height(82)
            .fontSize(12)
            .maxLength(4000)
            .enabled(!this.codexGoalBusy)
            .onChange((value: string) => this.codexGoalObjectiveDraft = value)
          TextInput({ text: this.codexGoalBudgetDraft, placeholder: 'Token 预算（留空不限）' })
            .width('100%')
            .height(34)
            .fontSize(11)
            .type(InputType.Number)
            .maxLength(13)
            .enabled(!this.codexGoalBusy)
            .onChange((value: string) => this.codexGoalBudgetDraft = value)
          Text('修改目标文字会重置用量统计；只修改预算会保留统计。')
            .fontSize(9)
            .fontColor('#FF98A2B3')
          Row({ space: 8 }) {
            Button('取消')
              .height(30)
              .fontSize(11)
              .enabled(!this.codexGoalBusy)
              .onClick(() => this.animateCodexFold(() => { this.codexGoalEditing = false; }))
            Button(this.codexGoalBusy ? '保存中…' : '保存修改')
              .height(30)
              .fontSize(11)
              .enabled(this.isConnected && !this.codexGoalBusy)
              .onClick(() => this.submitCodexGoalAction('edit'))
          }
          }
          .width('100%')
          .alignItems(HorizontalAlign.Start)
          .transition(codexFoldTransition())
        } else {
          Column({ space: 5 }) {
          Text(this.selectedCodexGoal.objective)
            .width('100%')
            .fontSize(11)
            .lineHeight(17)
            .fontColor('#FF475467')
            .maxLines(5)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
          Text(`已用 ${this.selectedCodexGoal.tokensUsed} Token · 预算 ${this.selectedCodexGoal.tokenBudget > 0 ?
            this.selectedCodexGoal.tokenBudget.toString() : '不限'}`)
            .fontSize(9)
            .fontColor('#FF98A2B3')
          Row({ space: 8 }) {
            if (this.selectedCodexGoal.status !== 'complete') {
              Button(this.codexGoalBusy ? '处理中…' :
                (this.selectedCodexGoal.status === 'active' ? '暂停目标' : '继续目标'))
                .height(30)
                .fontSize(11)
                .enabled(this.isConnected && !this.codexGoalBusy)
                .onClick(() => this.submitCodexGoalAction(
                  this.selectedCodexGoal.status === 'active' ? 'pause' : 'resume'))
            }
            Button(this.selectedCodexGoal.status === 'complete' ? '修改为新目标' : '修改')
              .height(30)
              .fontSize(11)
              .enabled(this.isConnected && !this.codexGoalBusy)
              .onClick(() => this.animateCodexFold(() => this.beginCodexGoalEdit()))
          }
          Text('暂停停止目标后续自动推进；当前执行可用停止按钮终止。')
            .fontSize(9)
            .fontColor('#FF98A2B3')
          }
          .width('100%')
          .alignItems(HorizontalAlign.Start)
          .transition(codexFoldTransition())
        }
        if (this.codexGoalFeedback.length > 0) {
          Text(this.codexGoalFeedback)
            .fontSize(10)
            .fontColor('#FF667085')
            .width('100%')
        }
        }
        .width('100%')
        .alignItems(HorizontalAlign.Start)
        .transition(codexFoldTransition())
      }
    }
    .width('100%')
    .padding({ left: 10, right: 10, top: 7, bottom: 7 })
    .backgroundColor('#FFF9FAFB')
    .border({ width: 1, color: '#FFE4E7EC' })
    .borderRadius(11)
  }

  @Builder
  buildCodexRemoteSettingsMenu() {
    Column() {
      ForEach([this.codexSettingsMenu], (pane: string) => {
        Column() {
          this.buildCodexRemoteSettingsPane(pane)
        }
        .width('100%')
        .transition(codexFoldTransition())
      }, (pane: string): string => pane)
    }
    .width(this.codexSettingsMenu === 'models' ? 176 :
      (this.codexSettingsMenu === 'permissions' ? 140 :
        (this.codexSettingsMenu === 'actions' ? 140 : 152)))
    .constraintSize({ maxHeight: 260 })
    .padding(6)
    .backgroundColor(Color.Transparent)
  }

  @Builder
  buildCodexRemoteSettingsPane(pane: string) {
    Column({ space: 3 }) {
      if (pane === 'actions') {
        Button(this.codexDetailLoading ? '正在刷新…' : '刷新任务')
          .width('100%').height(40).fontSize(13).fontColor('#475168').backgroundColor(Color.Transparent)
          .enabled(!this.codexNewTaskMode && this.isConnected && !this.codexDetailLoading)
          .onClick(() => {
            this.codexSettingsMenu = '';
            if (!this.codexDetailRequestPending) this.codexDetailRetryCount = 0;
            this.requestSelectedCodexThread(true);
          })
        Button(this.isCodexTaskPinned(this.selectedCodexTaskId) ? '取消置顶' : '在 Starly 置顶')
          .width('100%')
          .height(40)
          .fontSize(12)
          .fontColor('#FF344054')
          .backgroundColor(Color.Transparent)
          .enabled(!this.codexNewTaskMode && this.selectedCodexTaskId.length > 0)
          .onClick(() => {
            this.codexSettingsMenu = '';
            this.toggleCodexTaskPinned(this.selectedCodexTaskId);
          })
        Button('重命名任务')
          .width('100%')
          .height(40)
          .fontSize(12)
          .fontColor('#FF344054')
          .backgroundColor(Color.Transparent)
          .enabled(!this.codexNewTaskMode && this.selectedCodexTaskId.length > 0 && this.isConnected)
          .onClick(() => {
            this.codexSettingsMenu = '';
            this.codexTaskMenuId = this.selectedCodexTaskId;
            this.codexTaskRenameText = this.selectedCodexTitle || 'Codex 任务';
            this.codexTaskRenameMode = true;
          })
        Button('标记为未读并返回')
          .width('100%')
          .height(40)
          .fontSize(12)
          .fontColor('#FF344054')
          .backgroundColor(Color.Transparent)
          .enabled(!this.codexNewTaskMode && this.selectedCodexTaskId.length > 0)
          .onClick(() => {
            const threadId = this.selectedCodexTaskId;
            this.codexSettingsMenu = '';
            this.closeRemoteCodexConversation();
            this.markCodexTaskUnread(threadId);
          })
        Button(this.selectedCodexArchived ? '恢复任务' : '归档任务')
          .width('100%')
          .height(40)
          .fontSize(12)
          .fontColor('#FF344054')
          .backgroundColor(Color.Transparent)
          .enabled(!this.codexNewTaskMode && !this.isSelectedCodexRunning())
          .onClick(() => {
            this.codexSettingsMenu = '';
            this.toggleSelectedCodexArchived();
          })
      } else if (pane === 'models') {
        Row() {
          Text('选择模型')
            .fontSize(11)
            .fontWeight(FontWeight.Bold)
          Blank()
          Button('‹')
            .width(28)
            .height(28)
            .fontSize(18)
            .padding(0)
            .backgroundColor(Color.Transparent)
            .onClick(() => this.changeCodexSettingsPane('main'))
        }
        .width('100%')
        Scroll() {
          Column({ space: 3 }) {
            ForEach(this.codexModels, (model: CodexModelOption) => {
              Button(`${model.displayName}${model.model === this.selectedCodexModel ? '  ✓' : ''}`)
                .width('100%')
                .height(34)
                .fontSize(11)
                .fontColor('#FF111111')
                .backgroundColor(Color.Transparent)
                .onClick(() => this.selectCodexModel(model))
            }, (model: CodexModelOption): string => model.model)
          }
          .width('100%')
        }
        .width('100%')
        .height(Math.min(this.codexModels.length * 37, 216))
        .scrollBar(BarState.Auto)
        .edgeEffect(EdgeEffect.Spring)
      } else if (pane === 'effort') {
        ForEach(this.codexReasoningEfforts(), (effort: string) => {
          Button(`${this.codexEffortLabelFor(effort)}${effort === this.selectedCodexEffort ? '  ✓' : ''}`)
            .width('100%')
            .height(34)
            .fontSize(11)
            .fontColor('#FF111111')
            .backgroundColor(Color.Transparent)
            .onClick(() => this.selectCodexEffort(effort))
        }, (effort: string): string => effort)
      } else if (pane === 'permissions') {
        ForEach(['default', 'autoApprove', 'readOnly', 'fullAccess'], (mode: string) => {
          Button(`${this.codexPermissionLabelFor(mode)}${mode === this.codexPermissionMode ? '  ✓' : ''}`)
            .width('100%')
            .height(mode === 'fullAccess' && this.codexFullAccessConfirm ? 42 : 34)
            .fontSize(11)
            .fontColor(mode === 'fullAccess' ? '#FFB42318' : '#FF111111')
            .backgroundColor(Color.Transparent)
            .onClick(() => this.selectCodexPermission(mode))
        }, (mode: string): string => mode)
      } else if (pane === 'speed') {
        ForEach(this.codexServiceTierOptions(), (tier: string) => {
          Button(`${this.codexServiceTierLabel(tier)}${tier === this.selectedCodexServiceTier ? '  ✓' : ''}`)
            .width('100%')
            .height(34)
            .fontSize(11)
            .fontColor('#FF111111')
            .backgroundColor(Color.Transparent)
            .onClick(() => this.selectCodexServiceTier(tier))
        }, (tier: string): string => tier || 'standard')
      } else {
        Row({ space: 6 }) {
          Text('模型')
            .fontSize(11)
            .fontColor('#FF344054')
          Blank()
          Text(this.selectedCodexModelLabel())
            .fontSize(10)
            .fontColor('#FF98A2B3')
            .maxLines(1)
          Text('›')
            .fontSize(18)
            .fontColor('#FF98A2B3')
        }
          .width('100%')
          .height(36)
          .padding({ left: 9, right: 7 })
          .onClick(() => this.changeCodexSettingsPane('models'))
        Row({ space: 6 }) {
          Text('推理强度')
            .fontSize(11)
            .fontColor('#FF344054')
          Blank()
          Text(this.codexEffortLabel())
            .fontSize(10)
            .fontColor('#FF98A2B3')
          Text('›')
            .fontSize(18)
            .fontColor('#FF98A2B3')
        }
          .width('100%')
          .height(36)
          .padding({ left: 9, right: 7 })
          .backgroundColor('#0A000000')
          .borderRadius(7)
          .onClick(() => this.changeCodexSettingsPane('effort'))
        Row({ space: 6 }) {
          Text('速度')
            .fontSize(11)
            .fontColor('#FF344054')
          Blank()
          Text(this.codexServiceTierLabel(this.selectedCodexServiceTier))
            .fontSize(10)
            .fontColor('#FF98A2B3')
          Text('›')
            .fontSize(18)
            .fontColor('#FF98A2B3')
        }
          .width('100%')
          .height(36)
          .padding({ left: 9, right: 7 })
          .onClick(() => this.changeCodexSettingsPane('speed'))
      }
    }
    .width('100%')
  }

  @Builder
  buildLegacyCodexConversationCover() {
    Stack({ alignContent: Alignment.TopStart }) {
      this.buildAmbientBackground();
      Row() {
        Column({ space: 14 }) {
        Row({ space: 12 }) {
          Column({ space: 3 }) {
            Text(this.selectedCodexTitle || 'Codex 完整对话')
              .fontSize(20)
              .fontWeight(FontWeight.Bold)
              .fontColor($r('app.color.text_primary'))
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
            Text(`显示最近 ${this.visibleCodexMessageCount()} 条 · 可上下滑动查看`)
              .fontSize(12)
              .fontColor($r('app.color.text_secondary'))
          }
          .layoutWeight(1)
          .alignItems(HorizontalAlign.Start)
          Button('关闭')
            .height(40)
            .fontColor('#175CD3')
            .backgroundColor($r('app.color.glass_surface_strong'))
            .border({ width: 1, color: $r('app.color.glass_border') })
            .borderRadius(14)
            .onClick(() => {
              this.isCodexConversationOpen = false;
              this.requestSelectedCodexThread(true);
            })
        }
        .width('100%')

        Row({ space: 8 }) {
          ForEach([5, 10, 15], (limit: number) => {
            Button(`${limit} 条`)
              .layoutWeight(1)
              .height(42)
              .fontSize(13)
              .fontWeight(this.codexConversationLimit === limit ? FontWeight.Bold : FontWeight.Normal)
              .fontColor(this.codexConversationLimit === limit ? '#175CD3' :
                $r('app.color.text_secondary'))
              .backgroundColor(this.codexConversationLimit === limit ?
                $r('app.color.glass_surface_strong') : Color.Transparent)
              .border({
                width: 1,
                color: this.codexConversationLimit === limit ? '#52175CD3' :
                  $r('app.color.glass_border')
              })
              .borderRadius(14)
              .onClick(() => {
                this.codexConversationLimit = limit;
              })
          }, (limit: number): string => `codex-message-limit-${limit}`)
        }
        .width('100%')
        .padding(4)
        .backgroundColor($r('app.color.input_background'))
        .borderRadius(18)

        Scroll() {
          Column({ space: 12 }) {
            ForEach(this.visibleCodexMessages(), (message: CodexMessage, index: number) => {
              Column({ space: 8 }) {
                Row() {
                  Text(message.role === 'user' ? '你' : 'Codex')
                    .fontSize(13)
                    .fontWeight(FontWeight.Bold)
                    .fontColor(message.role === 'user' ? '#175CD3' : '#067647')
                  Blank()
                  Text(this.formatMessageTimestamp(message.timestamp))
                    .fontSize(11)
                    .fontColor($r('app.color.text_secondary'))
                }
                .width('100%')
                Text(formatCodexMessageForDisplay(message.role, message.text))
                  .width('100%')
                  .fontSize(15)
                  .lineHeight(23)
                  .fontColor($r('app.color.text_primary'))
                  .copyOption(CopyOptions.LocalDevice)
                if (message.images.length > 0) {
                  ForEach(message.images, (source: string, imageIndex: number) => {
                    CodexInlinePreview({ source: source, threadId: this.selectedCodexTaskId })
                      .width('100%')
                      .height(280)
                      .backgroundColor('#12000000')
                      .borderRadius(16).clip(true)
                      .onClick((event: ClickEvent) => this.openChatImage(source, event))
                  }, (_source: string, imageIndex: number): string =>
                    `${message.turnId}-full-image-${imageIndex}`)
                }
                if (message.resources.length > 0) {
                  ForEach(message.resources, (resource: CodexResource) => {
                    this.buildCodexResourceCard(resource)
                  }, (resource: CodexResource, index: number): string =>
                    `${message.id}-full-resource-${resource.resourceId || resource.url || 'missing-' + index}`)
                }
              }
              .width('100%')
              .alignItems(HorizontalAlign.Start)
              .padding(15)
              .backgroundColor($r('app.color.glass_surface'))
              .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THIN, {
                colorMode: ThemeColorMode.SYSTEM,
                adaptiveColor: AdaptiveColor.DEFAULT,
                scale: 0.9
              })
              .border({ width: 1, color: $r('app.color.glass_border') })
              .borderRadius(20)
              .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
                .onAction((event: GestureEvent): void => this.openCodexQueueMenu(message, event)))
            }, (message: CodexMessage, index: number): string =>
              `${message.turnId}-${message.role}-${index}`)
          }
          .width('100%')
          .padding({ bottom: 24 })
        }
        .layoutWeight(1)
        .width('100%')
        .scrollBar(BarState.Auto)
        }
        .width(this.conversationPanelWidth())
        .height('100%')
        .padding({ top: 58, bottom: 12 })
      }
      .width('100%')
      .height('100%')
      .justifyContent(FlexAlign.Center)
    }
    .width('100%')
    .height('100%')
    .backgroundColor($r('app.color.page_background'))
  }

  @Builder
  buildComposerCard() {
    Column({ space: 14 }) {
      Row() {
        Text('语音文字')
          .fontSize(18)
          .fontWeight(FontWeight.Bold)
          .fontColor($r('app.color.text_primary'))
        Blank()
        if (this.draft.length > 0) {
          Text('清空')
            .fontSize(13)
            .fontColor('#B42318')
            .onClick(() => {
              this.editVoiceDraft('');
            })
        }
      }
      TextArea({ text: this.draft, placeholder: '按住下方按钮说话，也可以直接输入文字' })
        .id('voiceDraftEditor')
        .height(150)
        .fontSize(17)
        .fontColor($r('app.color.text_primary'))
        .placeholderColor(this.voiceSecondaryTextColor())
        .backgroundColor(this.voiceInnerSurfaceColor())
        .border({ width: 1, color: this.codexGlassBorderColor() })
        .borderRadius(20)
        .padding(12)
        .onChange((value: string) => {
          this.editVoiceDraft(value);
        })
      Column({ space: 10 }) {
        Stack({ alignContent: Alignment.Center }) {
          Button() {
            Column({ space: 2 }) {
              Text(this.voiceButtonText())
                .fontSize(17)
                .fontWeight(FontWeight.Medium)
                .fontColor($r('app.color.text_primary'))
              Text('按住说话，松手停止识别')
                .fontSize(11)
                .fontColor(this.voiceSecondaryTextColor())
            }
            .width('100%')
            .justifyContent(FlexAlign.Center)
          }
            .width('100%')
            .height(66)
            .padding(0)
            .backgroundColor(this.voiceActionSurfaceColor())
            .backgroundBlurStyle(this.useTwoPaneCodexLayout() ? BlurStyle.NONE : BlurStyle.COMPONENT_ULTRA_THIN, {
              colorMode: ThemeColorMode.SYSTEM,
              adaptiveColor: AdaptiveColor.DEFAULT,
              scale: 0.82
            })
            .border({ width: 1, color: this.codexGlassBorderColor() })
            .borderRadius(33)
            .visualEffect(this.isVoicePressing ? this.voiceActiveEffect : this.voiceRestEffect)
            .shadow({
              radius: this.isVoicePressing ? 34 : 24,
              color: this.voiceLightShadow(),
              offsetY: this.isVoicePressing ? 4 : 10
            })
            .zIndex(1)
            .onTouch((event: TouchEvent) => {
              this.handleVoiceTouch(event);
            })

          Row() {
            Stack({ alignContent: Alignment.Center }) {
              Text('发送')
                .width(104)
                .height(48)
                .textAlign(TextAlign.Center)
                .fontSize(15)
                .fontWeight(FontWeight.Medium)
                .fontColor($r('app.color.text_primary'))
                .backgroundColor(this.voiceActionSurfaceColor())
                .border({
                  width: this.voiceGestureAction === VoiceGestureAction.Send ? 2 : 1,
                  color: this.voiceGestureAction === VoiceGestureAction.Send ? '#FFFFFFFF' : this.codexGlassBorderColor()
                })
                .borderRadius(24)
                .visualEffect(this.voiceGestureAction === VoiceGestureAction.Send ?
                  this.targetLightEffect : this.voiceRestEffect)
                .shadow({
                  radius: this.voiceGestureAction === VoiceGestureAction.Send ? 28 : 18,
                  color: this.voiceGestureAction === VoiceGestureAction.Send ? '#8FFFFFFF' : '#26000000',
                  offsetY: 6
                })
                .zIndex(1)
            }
              .width(104)
              .height(48)
            Blank()
            Stack({ alignContent: Alignment.Center }) {
              Text('编辑')
                .width(104)
                .height(48)
                .textAlign(TextAlign.Center)
                .fontSize(15)
                .fontWeight(FontWeight.Medium)
                .fontColor($r('app.color.text_primary'))
                .backgroundColor(this.voiceActionSurfaceColor())
                .border({
                  width: this.voiceGestureAction === VoiceGestureAction.Edit ? 2 : 1,
                  color: this.voiceGestureAction === VoiceGestureAction.Edit ? '#FFFFFFFF' : this.codexGlassBorderColor()
                })
                .borderRadius(24)
                .visualEffect(this.voiceGestureAction === VoiceGestureAction.Edit ?
                  this.targetLightEffect : this.voiceRestEffect)
                .shadow({
                  radius: this.voiceGestureAction === VoiceGestureAction.Edit ? 28 : 18,
                  color: this.voiceGestureAction === VoiceGestureAction.Edit ? '#8FFFFFFF' : '#26000000',
                  offsetY: 6
                })
                .zIndex(1)
            }
              .width(104)
              .height(48)
          }
          .width('88%')
          .opacity(this.isVoicePressing ? 1 : 0)
          .translate({ y: this.isVoicePressing ? -70 : -48 })
          .scale({ x: this.isVoicePressing ? 1 : 0.92, y: this.isVoicePressing ? 1 : 0.92 })
          .animation({ duration: 180, curve: Curve.EaseOut })
          .hitTestBehavior(HitTestMode.None)
          .zIndex(2)
        }
        .width('100%')
        .height(66)
      }
      .width('100%')
      Tabs({
        barPosition: BarPosition.Start,
        index: this.submitMode === 'ctrl_enter' ? 0 : 1,
        controller: this.submitTabsController
      }) {
        TabContent() {
          Text('发送文字后使用 Ctrl + 回车')
            .width('100%')
            .height(30)
            .textAlign(TextAlign.Center)
            .fontSize(12)
            .fontColor(this.voiceSecondaryTextColor())
        }
        .tabBar(this.buildSubmitModeTab(0, 'Ctrl + 回车'))

        TabContent() {
          Text('发送文字后只按一次回车')
            .width('100%')
            .height(30)
            .textAlign(TextAlign.Center)
            .fontSize(12)
            .fontColor(this.voiceSecondaryTextColor())
        }
        .tabBar(this.buildSubmitModeTab(1, '回车'))
      }
      .width('100%')
      .height(82)
      .barHeight(46)
      .barMode(BarMode.Fixed)
      .scrollable(true)
      .animationDuration(280)
      .onChange((index: number) => {
        this.submitMode = index === 0 ? 'ctrl_enter' : 'enter';
      })
      .padding({ top: 4, bottom: 2, left: 6, right: 6 })
      .backgroundColor(this.voiceInnerSurfaceColor())
      .backgroundBlurStyle(this.useTwoPaneCodexLayout() ? BlurStyle.NONE : BlurStyle.COMPONENT_ULTRA_THIN, {
        colorMode: ThemeColorMode.SYSTEM,
        adaptiveColor: AdaptiveColor.DEFAULT,
        scale: 0.72
      })
      .border({ width: 1, color: this.codexGlassBorderColor() })
      .borderRadius(22)
      Row({ space: 10 }) {
        Button(this.pendingDraftSendId ? '等待确认…' : '发送文字')
          .layoutWeight(1)
          .height(50)
          .fontSize(16)
          .fontColor(this.isConnected ? $r('app.color.accent_primary') : this.voiceSecondaryTextColor())
          .backgroundColor(this.isConnected ? this.voiceActionSurfaceColor() : '#80D0D5DD')
          .backgroundBlurStyle(this.useTwoPaneCodexLayout() ? BlurStyle.NONE : BlurStyle.COMPONENT_ULTRA_THIN, {
            colorMode: ThemeColorMode.SYSTEM,
            adaptiveColor: AdaptiveColor.DEFAULT,
            scale: 0.78
          })
          .border({ width: 1, color: this.codexGlassBorderColor() })
          .borderRadius(13)
          .shadow({ radius: 14, color: $r('app.color.glass_shadow'), offsetY: 5 })
          .enabled(this.isConnected && !this.pendingDraftSendId && this.draft.trim().length > 0)
          .onClick(() => this.sendDraft())
        Button('仅按回车')
          .width(104)
          .height(50)
          .fontSize(15)
          .fontColor($r('app.color.text_primary'))
          .backgroundColor(this.voiceActionSurfaceColor())
          .border({ width: 1, color: this.codexGlassBorderColor() })
          .borderRadius(13)
          .enabled(this.isConnected)
          .onClick(() => remoteInputClient.sendEnter())
      }
    }
    .width('100%')
    .padding(16)
    .backgroundColor(this.codexGlassSurfaceColor())
    .backgroundBlurStyle(this.useTwoPaneCodexLayout() ? BlurStyle.NONE : BlurStyle.COMPONENT_ULTRA_THIN, {
      colorMode: ThemeColorMode.SYSTEM,
      adaptiveColor: AdaptiveColor.DEFAULT,
      scale: 0.92
    })
    .border({ width: 1, color: this.codexGlassBorderColor() })
    .borderRadius(28)
    .shadow({ radius: 30, color: this.codexGlassShadowColor(), offsetY: 12 })
  }

  @Builder
  buildSubmitModeTab(index: number, label: string) {
    Row() {
      Text(label)
        .fontSize(14)
        .fontWeight(this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ?
          FontWeight.Medium : FontWeight.Regular)
        .fontColor(this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ?
          $r('app.color.text_primary') : this.voiceSecondaryTextColor())
        .animation({ duration: 240, curve: Curve.EaseOut })
    }
    .width('94%')
    .height(38)
    .justifyContent(FlexAlign.Center)
    .backgroundColor(this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ?
      this.voiceActionSurfaceColor() : Color.Transparent)
    .border({
      width: 1,
      color: this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ?
        this.codexGlassBorderColor() : Color.Transparent
    })
    .borderRadius(19)
    .shadow({
      radius: this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ? 10 : 0,
      color: this.codexGlassShadowColor(),
      offsetY: 3
    })
    .scale({
      x: this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ? 1 : 0.94,
      y: this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ? 1 : 0.94
    })
    .opacity(this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ? 1 : 0.72)
    .translate({
      y: this.submitMode === (index === 0 ? 'ctrl_enter' : 'enter') ? 0 : 1
    })
    .animation({ duration: 260, curve: Curve.EaseOut })
    .parallelGesture(
      PanGesture({ direction: PanDirection.Horizontal, distance: 8 })
        .onActionEnd((event: GestureEvent) => {
          this.changeSubmitModeByTabSwipe(event.offsetX);
        })
    )
  }

  @Builder
  buildSafetyHint() {
    Text('发送前请先在电脑上点中目标输入框。Starly 不会主动切换窗口，也不会读取电脑上的文字。')
      .fontSize(12)
      .lineHeight(19)
      .fontColor(this.voiceSecondaryTextColor())
      .padding({ left: 16, right: 16, top: 12, bottom: 12 })
      .backgroundColor(this.codexGlassSurfaceColor())
      .backgroundBlurStyle(this.useTwoPaneCodexLayout() ? BlurStyle.NONE : BlurStyle.COMPONENT_ULTRA_THIN, {
        colorMode: ThemeColorMode.SYSTEM,
        adaptiveColor: AdaptiveColor.DEFAULT,
        scale: 0.7
      })
      .border({ width: 1, color: this.codexGlassBorderColor() })
      .borderRadius(18)
  }

  private mainShellWidth(): number {
    if (this.layoutViewportWidth < 600) {
      return Math.max(280, this.layoutViewportWidth - 36);
    }
    if (this.layoutViewportWidth < 900) {
      return Math.min(880, Math.max(520, this.layoutViewportWidth - 32));
    }
    if (this.layoutViewportWidth < 1280) {
      return Math.min(1120, Math.max(760, this.layoutViewportWidth - 48));
    }
    // On 2-in-1/desktop windows keep a readable maximum while using the
    // additional horizontal space for the task sidebar and chat pane.
    return Math.min(1480, Math.max(960, this.layoutViewportWidth - 96));
  }

  private voiceContentWidth(): number {
    const maxWidth = this.layoutViewportWidth >= 1280 ? 1040 :
      (this.layoutViewportWidth >= 900 ? 880 : 760);
    return Math.min(this.mainSectionViewportWidth, maxWidth);
  }

  private mainTabsWidth(): number {
    return Math.min(this.mainSectionViewportWidth, 480);
  }

  private pairingPanelWidth(): number {
    const maxWidth = this.layoutViewportWidth >= 1100 ? 640 : 520;
    const outerPadding = this.layoutViewportWidth < 600 ? 36 : 48;
    return Math.min(maxWidth, Math.max(280, this.layoutViewportWidth - outerPadding));
  }

  private conversationPanelWidth(): number {
    const outerPadding = this.layoutViewportWidth < 600 ? 36 : 72;
    const maxWidth = this.layoutViewportWidth >= 1280 ? 1200 : 960;
    return Math.min(maxWidth, Math.max(280, this.layoutViewportWidth - outerPadding));
  }

  private codexRemoteHomeWidth(): number {
    // The Remote card lives inside the centered main shell. Using the full
    // window width here makes the card wider than its clipped parent on
    // phones, cutting off both rounded sides and the edge content.
    const shellWidth = this.mainShellWidth();
    const measuredWidth = this.mainSectionViewportWidth > 0 ?
      this.mainSectionViewportWidth : shellWidth;
    const availableWidth = Math.min(shellWidth, measuredWidth);
    if (availableWidth < 900) {
      return Math.max(280, availableWidth);
    }
    const maxWidth = availableWidth >= 1280 ? 1240 : 960;
    return Math.min(maxWidth, Math.max(520, availableWidth - 48));
  }

  private useTwoPaneCodexLayout(): boolean {
    // Use the measured content width when available, but allow the layout to
    // settle from the window width during the first render. This avoids a
    // desktop briefly rendering the phone layout after a resize.
    const measuredWidth = Math.max(this.mainSectionViewportWidth, this.layoutViewportWidth);
    return measuredWidth >= 900;
  }

  private codexSidebarWidth(): number {
    return this.mainSectionViewportWidth >= 1180 ? 420 : 360;
  }

  private codexGlassSurfaceColor(): ResourceColor {
    return this.useTwoPaneCodexLayout() ?
      $r('app.color.codex_glass_surface_wide') : $r('app.color.glass_surface');
  }

  private codexGlassBorderColor(): ResourceColor {
    return this.useTwoPaneCodexLayout() ?
      $r('app.color.codex_glass_border_wide') : $r('app.color.glass_border');
  }

  private codexGlassShadowColor(): ResourceColor {
    return this.useTwoPaneCodexLayout() ?
      $r('app.color.codex_glass_shadow_wide') : $r('app.color.glass_shadow');
  }

  private voiceInnerSurfaceColor(): ResourceColor {
    return this.useTwoPaneCodexLayout() ?
      $r('app.color.voice_inner_surface_wide') : $r('app.color.input_background');
  }

  private voiceActionSurfaceColor(): ResourceColor {
    return this.useTwoPaneCodexLayout() ?
      $r('app.color.voice_action_surface_wide') : $r('app.color.glass_surface_strong');
  }

  private voiceSecondaryTextColor(): ResourceColor {
    return this.useTwoPaneCodexLayout() ?
      $r('app.color.voice_text_secondary_wide') : $r('app.color.text_secondary');
  }

  private codexTaskListViewportHeight(): number {
    const loadedCount = Math.min(this.codexTaskDisplayLimit, this.displayedCodexTasks().length);
    const visibleRows = Math.min(loadedCount, this.useTwoPaneCodexLayout() ? 7 : 5);
    const preferredHeight = visibleRows * 64;
    if (!this.useTwoPaneCodexLayout()) {
      return Math.max(68, preferredHeight);
    }
    // Quota card, task-card chrome and vertical gaps consume roughly 300vp
    // above the list in the wide sidebar. Cap the list so short tablet/PC
    // windows keep the sidebar and detail pane inside the viewport.
    const availableHeight = Math.max(180, this.layoutViewportHeight - 300);
    return Math.max(180, Math.min(preferredHeight, availableHeight));
  }

  private codexDetailCardHeight(): number {
    if (this.useTwoPaneCodexLayout()) {
      return Math.max(500, this.layoutViewportHeight - 152);
    }
    return 720;
  }

  private codexChatBubbleWidth(): number {
    const width = this.codexStudioWidth();
    const sidebar = this.studioRailVisible() ? 212 : 0;
    const inspector = this.codexFilePanelOpen && width >= 700 ? Math.min(390, Math.max(272, width * 0.26)) : 0;
    const content = Math.min(810, Math.max(100, width - sidebar - inspector - (width < 700 ? 32 : 52)));
    return content * (width < 700 ? 0.92 : 0.85);
  }

  private codexChatBubbleContentWidth(): number {
    // A percentage-width Markdown child can otherwise take the outer
    // maxWidth and extend into the bubble's horizontal padding.
    return this.codexChatBubbleWidth() - 2 * CODEX_USER_BUBBLE_HORIZONTAL_PADDING;
  }

  private getContext(): common.UIAbilityContext {
    return this.getUIContext().getHostContext() as common.UIAbilityContext;
  }

  private approvalDisplayKind(): string {
    if (this.approvalIsQuestion()) return '请根据任务上下文选择或填写回答';
    if (this.approvalKind.includes('commandExecution')) {
      return '命令执行';
    }
    if (this.approvalKind.includes('fileChange')) {
      return '文件修改';
    }
    if (this.approvalKind.includes('permissions')) {
      return '权限提升';
    }
    return '待确认操作';
  }

  private notifyCodexTurn(threadId: string, eventId: string, failed: boolean): void {
    const looking = this.readingForeground && !this.codexNewTaskMode && threadId === this.selectedCodexTaskId &&
      (this.isCodexConversationOpen || this.showInlineStudio());
    taskNotificationService.publishTurn(this.getContext(), remoteInputClient.bridgeComputerKey(), threadId,
      eventId, failed, this.codexTaskNotificationLabel(threadId), looking);
  }

  private codexTaskNotificationLabel(threadId: string): string {
    for (let index = 0; index < this.codexTasks.length; index += 1) {
      if (this.codexTasks[index].id === threadId) {
        return this.codexTasks[index].title || '请打开 Starly 查看详情';
      }
    }
    return '请打开 Starly 查看详情';
  }

  private codexAttentionTaskTitle(threadId: string): string {
    const task = this.codexTasks.find((item: CodexTask): boolean => item.id === threadId);
    return task?.title || 'Codex 任务';
  }

  private codexAttentionQueueItems(): CodexQueueItem[] {
    return this.codexQueueItems.filter((item: CodexQueueItem): boolean =>
      item.state === 'failed' || item.state === 'waiting_user' || item.state === 'waiting_unlock').slice(0, 6);
  }

  private codexAttentionQuestions(): CodexQuestionCardState[] {
    return this.codexQuestionCards.filter((card: CodexQuestionCardState): boolean => card.open());
  }

  private openApprovalFromAttention(approvalId: string): void {
    if (this.approvalSubmitting) return;
    const approval = this.approvalQueue.find((item: CodexApprovalRequest): boolean => item.id === approvalId);
    if (approval === undefined) return;
    this.approvalQueue = [approval, ...this.approvalQueue.filter(
      (item: CodexApprovalRequest): boolean => item.id !== approvalId)];
    this.showNextApproval();
    this.approvalOverlayVisible = true;
  }

  private approvalIsQuestion(): boolean {
    return this.approvalKind.includes('requestUserInput');
  }

  private activeCodexQuestions(): CodexInputQuestion[] {
    const approval = this.approvalQueue.find((item: CodexApprovalRequest): boolean => item.id === this.approvalId);
    return approval?.questions ?? [];
  }

  private codexAnswerValue(questionId: string): string {
    return this.approvalAnswers.find((item: CodexInputAnswer): boolean => item.questionId === questionId)?.value ?? '';
  }

  private setCodexAnswer(questionId: string, value: string): void {
    if (this.approvalSubmitting || this.approvalUncertain ||
      !this.activeCodexQuestions().some((item: CodexInputQuestion): boolean => item.id === questionId && !item.isSecret)) return;
    const answer = new CodexInputAnswer();
    answer.questionId = questionId;
    answer.value = value.slice(0, 4000);
    this.approvalAnswers = [...this.approvalAnswers.filter(
      (item: CodexInputAnswer): boolean => item.questionId !== questionId), answer];
  }

  private canSubmitCodexAnswers(): boolean {
    const questions = this.activeCodexQuestions();
    return questions.length > 0 && questions.length <= 10 && questions.every((question: CodexInputQuestion): boolean => {
      const value = this.codexAnswerValue(question.id).trim();
      return !question.isSecret && question.id.length > 0 && value.length > 0 &&
        (question.isOther || !question.options.length ||
          question.options.some((option: CodexInputOption): boolean => option.label === value));
    });
  }

  private addCodexApproval(approval: CodexApprovalRequest, notify: boolean): void {
    if (this.isInlineCodexQuestion(approval)) {
      this.approvalAvailable = true;
      this.addCodexQuestion(approval, notify);
      return;
    }
    if (approval.id.length === 0 || this.dismissedApprovalIds.has(approval.id) ||
      this.approvalQueue.some((item: CodexApprovalRequest): boolean => item.id === approval.id)) return;
    this.approvalAvailable = true;
    if (this.codexImmersive && approval.threadId === this.selectedCodexTaskId) this.setCodexImmersion(false);
    this.approvalQueue = [...this.approvalQueue, approval];
    if (this.approvalId.length === 0) {
      this.showNextApproval();
      this.approvalOverlayVisible = true;
    }
    this.statusText = approval.method.includes('requestUserInput') ? 'Codex 等待回答' : 'Codex 正在等待手机审批';
    this.statusIsError = approval.highRisk;
    if (notify) {
      taskNotificationService.publish(approval.method.includes('requestUserInput') ? 'Codex 等待回答' : 'Codex 等待审批',
        '请打开 Starly 查看并处理',
        `approval-${approval.id}`, approval.threadId);
    }
  }

  private showNextApproval(): void {
    const approval = this.approvalQueue[0];
    const previousId = this.approvalId;
    this.clearApprovalSecondConfirmTimer();
    this.approvalSecondConfirm = false;
    if (approval === undefined) {
      this.approvalId = '';
      this.approvalUncertain = false;
      this.approvalOverlayVisible = false;
      this.approvalAnswers = [];
      return;
    }
    this.approvalId = approval.id;
    if (previousId !== approval.id) this.approvalAnswers = [];
    this.approvalKind = approval.method;
    this.approvalCommand = approval.command;
    this.approvalCwd = approval.cwd;
    this.approvalReason = approval.reason;
    this.approvalPermissions = approval.permissions;
    this.approvalRiskReason = approval.riskReason;
    this.approvalHighRisk = approval.highRisk;
    this.approvalUncertain = this.approvalUncertainIds.has(approval.id);
  }

  private applyCodexApprovalSnapshot(approvals: CodexApprovalRequest[], available: boolean): void {
    if (!available) {
      this.suspendApprovalInteraction();
      return;
    }
    this.approvalAvailable = true;
    const incoming = approvals.filter((item: CodexApprovalRequest): boolean =>
      item.id.length > 0 && !this.dismissedApprovalIds.has(item.id));
    incoming.forEach((item: CodexApprovalRequest): void => {
      if (!this.approvalQueue.some((previous: CodexApprovalRequest): boolean => previous.id === item.id)) {
        taskNotificationService.publish(item.method.includes('requestUserInput') ? 'Codex 等待回答' : 'Codex 等待审批',
          '请打开 Starly 查看并处理', `approval-${item.id}`, item.threadId);
      }
    });
    const active = this.approvalQueue.find((item: CodexApprovalRequest): boolean => item.id === this.approvalId);
    if (active !== undefined) {
      const currentIndex = incoming.findIndex((item: CodexApprovalRequest): boolean => item.id === active.id);
      if (currentIndex >= 0) {
        const current = incoming.splice(currentIndex, 1)[0];
        incoming.unshift(current);
      } else if (this.approvalSubmitting || this.approvalUncertainIds.has(active.id)) {
        if (this.approvalSubmitting) this.markApprovalDecisionUncertain();
        incoming.unshift(active);
      }
    }
    // A repeated queue snapshot must not cancel a user's second confirmation.
    // A replaced form/command with the same ID must not inherit it or its answers.
    const sameActive = active !== undefined && active.id === incoming[0]?.id &&
      (active.details ? active.details === incoming[0].details : JSON.stringify(active) === JSON.stringify(incoming[0]));
    this.approvalQueue = incoming;
    if (sameActive) return;
    this.approvalAnswers = [];
    this.showNextApproval();
  }

  private finishApproval(approvalId: string, confirmed: boolean): void {
    if (approvalId.length === 0) return;
    this.dismissedApprovalIds.add(approvalId);
    this.approvalUncertainIds.delete(approvalId);
    this.approvalQueue = this.approvalQueue.filter((item: CodexApprovalRequest): boolean => item.id !== approvalId);
    if (this.approvalPendingApprovalId === approvalId) {
      remoteInputClient.stopPendingGatewayRetry(this.approvalPendingRequestId);
      if (this.approvalDecisionTimer >= 0) clearTimeout(this.approvalDecisionTimer);
      this.approvalDecisionTimer = -1;
      this.approvalPendingRequestId = '';
      this.approvalPendingApprovalId = '';
      this.approvalSubmitting = false;
    }
    if (confirmed) this.statusText = '已提交，请查看任务结果';
    if (this.approvalId === approvalId) this.showNextApproval();
  }

  private markApprovalDecisionUncertain(): void {
    if (this.approvalPendingApprovalId.length === 0) return;
    remoteInputClient.stopPendingGatewayRetry(this.approvalPendingRequestId);
    this.approvalUncertainIds.add(this.approvalPendingApprovalId);
    if (this.approvalDecisionTimer >= 0) clearTimeout(this.approvalDecisionTimer);
    this.approvalDecisionTimer = -1;
    this.approvalSubmitting = false;
    this.approvalUncertain = this.approvalId === this.approvalPendingApprovalId;
    this.statusText = '审批结果待核对，请查看电脑';
    this.statusIsError = true;
    // Keep the request id so a late authenticated acknowledgement can settle it.
  }

  private suspendApprovalInteraction(): void {
    this.approvalAvailable = false;
    this.clearApprovalSecondConfirmTimer();
    this.approvalSecondConfirm = false;
    if (this.approvalSubmitting) this.markApprovalDecisionUncertain();
  }

  private canRespondToApproval(): boolean {
    return this.approvalId.length > 0 && this.isConnected && this.approvalAvailable &&
      (this.activeConnectionTransport !== 'gateway' || this.selectedGatewayDeviceOnline()) &&
      !this.approvalSubmitting && !this.approvalUncertain;
  }

  private beginApprovalSubmission(): string {
    const requestId = remoteInputClient.createRequestId();
    this.approvalPendingRequestId = requestId;
    this.approvalPendingApprovalId = this.approvalId;
    this.approvalSubmitting = true;
    this.clearApprovalSecondConfirmTimer();
    this.approvalSecondConfirm = false;
    // Start before crossing the native socket boundary. Even a lost send()
    // callback must not lock all subsequent decisions.
    this.approvalDecisionTimer = setTimeout((): void => {
      if (this.approvalSubmitting && this.approvalPendingRequestId === requestId) this.markApprovalDecisionUncertain();
    }, 12000);
    return requestId;
  }

  private async submitApprovalDecision(decision: string): Promise<void> {
    if (!this.canRespondToApproval() || this.approvalIsQuestion() ||
      (decision !== 'decline' && (decision !== 'accept' || (this.approvalHighRisk && !this.approvalSecondConfirm)))) return;
    const requestId = this.beginApprovalSubmission();
    const sent = await remoteInputClient.decideCodexApproval(this.approvalId, decision, requestId).catch((): boolean => false);
    if (!sent && this.approvalSubmitting && this.approvalPendingRequestId === requestId) this.markApprovalDecisionUncertain();
  }

  private async submitCodexAnswers(): Promise<void> {
    if (!this.canRespondToApproval() || !this.approvalIsQuestion() || !this.canSubmitCodexAnswers()) return;
    const requestId = this.beginApprovalSubmission();
    const sent = await remoteInputClient.answerCodexQuestion(this.approvalId, this.approvalAnswers, requestId)
      .catch((): boolean => false);
    if (!sent && this.approvalSubmitting && this.approvalPendingRequestId === requestId) this.markApprovalDecisionUncertain();
  }

  private isInlineCodexQuestion(approval: CodexApprovalRequest): boolean {
    return approval.method === CODEX_QUESTION_METHOD && (approval.isBlocking !== false ||
      (approval.desktopAsync === true && approval.id.startsWith('native-question-async-')));
  }

  private visibleCodexQuestionCards(): CodexQuestionCardState[] {
    if (this.codexNewTaskMode || this.selectedCodexTaskId.length === 0) return [];
    const cards = this.codexQuestionCards.filter((card: CodexQuestionCardState): boolean =>
      card.threadId === this.selectedCodexTaskId && card.open() && !card.hidden);
    const focused = cards.find((card: CodexQuestionCardState): boolean => card.id === this.requestedQuestionId);
    if (focused) return [focused, ...cards.filter((card: CodexQuestionCardState): boolean => card.id !== focused.id)];
    return cards;
  }

  private isSelectedCodexWaitingForAnswer(): boolean {
    return this.codexQuestionCards.some((card: CodexQuestionCardState): boolean =>
      !card.desktopAsync && card.threadId === this.selectedCodexTaskId && (card.phase === 'pending' || card.phase === 'submitting'));
  }

  private desktopQuestionStatus(): string {
    if (!this.isConnected) return '未连接';
    if (this.activeConnectionTransport === 'gateway' && !this.selectedGatewayDeviceOnline()) return '电脑离线';
    if (this.nativeQuestionSource === 'disabled') return '电脑未开启监听';
    if (this.nativeQuestionSource === 'legacy') return '未开启或需更新 Bridge';
    if (!this.nativeQuestionSource) return '正在核对';
    if (!this.nativeQuestionAvailable) return '已开启，等待共享服务';
    const asyncForm = this.codexQuestionCards.find((card: CodexQuestionCardState): boolean =>
      card.desktopAsync && card.threadId === this.selectedCodexTaskId && card.phase === 'pending');
    if (asyncForm && asyncForm.id.startsWith('native-question-async-first-') &&
      this.canReachCodexQuestion(asyncForm)) return '手机优先 · 等待回答';
    if (asyncForm) return this.canReachCodexQuestion(asyncForm) ? '桌面提问可回答' : '桌面提问 · 暂不能回传';
    if (this.nativeQuestionSource === 'desktop-only') return '桌面监听中 · 共享服务未连接';
    return this.codexQuestionCards.some((card: CodexQuestionCardState): boolean =>
      card.native() && card.threadId === this.selectedCodexTaskId && card.phase === 'pending') ? '等待回答' : '监听就绪';
  }

  private canReachCodexQuestion(card: CodexQuestionCardState): boolean {
    return this.isConnected && (this.activeConnectionTransport !== 'gateway' || this.selectedGatewayDeviceOnline()) &&
      this.taskEngine !== 'deepseek' && !this.codexNewTaskMode && card.threadId === this.selectedCodexTaskId &&
      card.canReply && (card.native() ? this.nativeQuestionAvailable &&
        (this.nativeQuestionSource !== 'desktop-only' || (card.desktopAsync && card.replyRoute === 'bridge')) &&
        (!card.desktopAsync || this.nativeQuestionSource !== 'shared-only') : this.approvalAvailable);
  }

  private replaceCodexQuestion(next: CodexQuestionCardState): void {
    this.codexQuestionCards = this.codexQuestionCards.map((card: CodexQuestionCardState): CodexQuestionCardState =>
      card.id === next.id ? next : card);
  }

  private addCodexQuestion(approval: CodexApprovalRequest, notify: boolean): void {
    if (!approval.id || !approval.threadId) return;
    const existing = this.codexQuestionCards.find((item: CodexQuestionCardState): boolean => item.id === approval.id);
    // Reconnecting to the same loaded turn can replay a still-pending form.
    // Do not revive any card we have already attempted to answer.
    if (existing !== undefined && (existing.requestId || existing.threadId !== approval.threadId ||
      (existing.phase !== 'closed' && existing.phase !== 'pending'))) return;
    const questions = approval.questions.some((item: CodexInputQuestion): boolean => item.isSecret) ? [] : approval.questions;
    if (existing?.phase === 'pending') {
      if (JSON.stringify(existing.questions) === JSON.stringify(questions) &&
        existing.canReply === (approval.canReply !== false) && existing.desktopAsync === (approval.desktopAsync === true) &&
        existing.replyRoute === (approval.replyRoute ?? '') && existing.waitToken === (approval.waitToken ?? '') &&
        (existing.waitUntil === (approval.waitUntil ?? 0) || (existing.waitUntil > 0 && approval.waitUntil > 0 &&
          Math.abs(existing.waitUntil - approval.waitUntil) < 1000))) return;
      // Keep the user's position but never reuse a choice for a changed prompt,
      // even if the computer sent the same field ID and option labels.
      const refreshed = existing.copy();
      refreshed.canReply = approval.canReply !== false;
      refreshed.replyRoute = approval.replyRoute ?? '';
      refreshed.waitToken = approval.waitToken ?? '';
      refreshed.waitUntil = approval.waitUntil ?? 0;
      refreshed.desktopAsync = approval.desktopAsync === true;
      refreshed.questions = questions;
      refreshed.formRevision++;
      refreshed.answers = existing.answers.filter((answer: CodexInputAnswer): boolean => {
        const oldField = existing.questions.find((field: CodexInputQuestion): boolean => field.id === answer.questionId);
        const field = questions.find((item: CodexInputQuestion): boolean => item.id === answer.questionId);
        return field !== undefined && oldField !== undefined && JSON.stringify(field) === JSON.stringify(oldField);
      });
      this.replaceCodexQuestion(refreshed);
      return;
    }
    const card = new CodexQuestionCardState();
    card.id = approval.id;
    card.canReply = approval.canReply !== false;
    card.replyRoute = approval.replyRoute ?? '';
    card.waitToken = approval.waitToken ?? '';
    card.waitUntil = approval.waitUntil ?? 0;
    card.desktopAsync = approval.desktopAsync === true;
    card.threadId = approval.threadId;
    // Never keep or show the contents of a prompt marked secret.
    card.questions = questions;
    card.expanded = !this.codexQuestionCards.some((item: CodexQuestionCardState): boolean =>
      item.threadId === card.threadId && item.open() && item.expanded);
    const retained = this.codexQuestionCards.filter((item: CodexQuestionCardState): boolean =>
      item.id !== card.id && (item.open() || item.threadId !== card.threadId));
    // Cap historical receipts only. Active questions must remain actionable.
    this.codexQuestionCards = [...retained.filter((item: CodexQuestionCardState, index: number): boolean =>
      item.open() || index >= retained.length - 48), card];
    if (this.codexImmersive && existing === undefined && card.threadId === this.selectedCodexTaskId) {
      this.setCodexImmersion(false);
    }
    if (notify && existing === undefined) taskNotificationService.publish(card.desktopAsync ? 'Codex 桌面提问' : 'Codex 等待回答', '打开 Starly 查看并处理',
      `question-${card.id}`, card.threadId, card.id);
    this.focusRequestedCodexQuestion();
  }

  private applyCodexQuestionSnapshot(approvals: CodexApprovalRequest[], available: boolean, native: boolean,
    nativeState: string = 'enabled'): void {
    if (native) {
      this.nativeQuestionAvailable = available;
      this.nativeQuestionSource = nativeState;
      if (nativeState === 'disabled') {
        // Explicitly disabled is different from losing connectivity. Do not
        // infer that a still-pending desktop prompt has actually been answered.
        if (this.codexQuestionCards.some((card: CodexQuestionCardState): boolean =>
          card.native() && card.phase === 'pending')) {
          this.codexQuestionCards = this.codexQuestionCards.filter((card: CodexQuestionCardState): boolean =>
            !card.native() || card.phase !== 'pending');
        }
        if (this.requestedQuestionId.startsWith(CODEX_NATIVE_QUESTION_PREFIX)) {
          this.requestedQuestionId = '';
          this.requestedQuestionThread = '';
          try { this.getUIContext().getPromptAction().showToast({ message: '桌面提问监听未开启，请在电脑端查看' }); } catch (_error) {}
        }
        return;
      }
    }
    // Phone-first offers are held by Bridge itself, not the shared or desktop
    // observer. An empty authoritative Bridge snapshot also ends these cards
    // during a desktop reconnect. Never infer this from a legacy connection.
    if (native && nativeState !== 'legacy' && (!available || nativeState === 'shared-only')) {
      this.codexQuestionCards.forEach((card: CodexQuestionCardState): void => {
        if (card.id.startsWith('native-question-async-first-') &&
          !approvals.some((a: CodexApprovalRequest): boolean => a.id === card.id)) {
          this.closeCodexQuestionFromComputer(card.id);
        }
      });
    }
    if (!available) return;
    const questions = approvals.filter((approval: CodexApprovalRequest): boolean => this.isInlineCodexQuestion(approval));
    const incoming = new Set<string>(questions.map((approval: CodexApprovalRequest): string => approval.id));
    // A complete, authenticated snapshot removes stale questions, but a
    // missing id alone is never evidence that our selection was accepted.
    this.codexQuestionCards.forEach((card: CodexQuestionCardState): void => {
      if (card.native() !== native || incoming.has(card.id)) return;
      // Each feed is authoritative only for its own questions. One can
      // reconnect before the other even within the same Bridge session.
      if (native && (card.desktopAsync ? nativeState === 'shared-only' : nativeState === 'desktop-only')) return;
      this.closeCodexQuestionFromComputer(card.id);
    });
    questions.forEach((approval: CodexApprovalRequest): void => this.addCodexQuestion(approval, true));
    this.focusRequestedCodexQuestion();
    if (this.requestedQuestionId && this.requestedQuestionThread === this.selectedCodexTaskId &&
      this.requestedQuestionId.startsWith(CODEX_NATIVE_QUESTION_PREFIX) === native &&
      !(native && (this.requestedQuestionId.startsWith('native-question-async-') ?
        nativeState === 'shared-only' : nativeState === 'desktop-only')) &&
      !this.codexQuestionCards.some((card: CodexQuestionCardState): boolean =>
        card.id === this.requestedQuestionId && card.threadId === this.requestedQuestionThread)) {
      this.requestedQuestionId = '';
      this.requestedQuestionThread = '';
      try { this.getUIContext().getPromptAction().showToast({ message: '该问题已在电脑端处理或已过期' }); } catch (_error) {}
    }
  }

  private focusRequestedCodexQuestion(): void {
    if (!this.requestedQuestionId || this.selectedCodexTaskId !== this.requestedQuestionThread) return;
    const target = this.codexQuestionCards.find((card: CodexQuestionCardState): boolean =>
      card.id === this.requestedQuestionId && card.threadId === this.requestedQuestionThread);
    if (target === undefined) return;
    if (!target.open()) {
      this.requestedQuestionId = '';
      this.requestedQuestionThread = '';
      return;
    }
    if (!target.hidden && target.expanded && !this.codexQuestionCards.some((card: CodexQuestionCardState): boolean =>
      card.threadId === target.threadId && card.id !== target.id && card.expanded)) return;
    this.codexQuestionCards = this.codexQuestionCards.map((card: CodexQuestionCardState): CodexQuestionCardState => {
      if (card.threadId !== target.threadId || (card.id === target.id ? card.expanded && !card.hidden : !card.expanded)) return card;
      const next = card.copy();
      next.expanded = card.id === target.id;
      if (next.expanded) next.hidden = false;
      return next;
    });
  }

  private hideCodexQuestion(id: string): void {
    const card = this.codexQuestionCards.find((item: CodexQuestionCardState): boolean => item.id === id);
    if (!card || !card.open() || card.hidden || card.threadId !== this.selectedCodexTaskId) return;
    const next = card.copy();
    next.expanded = false;
    next.hidden = true;
    if (this.requestedQuestionId === id) {
      this.requestedQuestionId = '';
      this.requestedQuestionThread = '';
    }
    this.getUIContext().animateTo(codexFoldTiming(), (): void => this.replaceCodexQuestion(next));
    try {
      this.getUIContext().getPromptAction().showToast({ message: '仅在本机隐藏，可从「需要处理」重新打开' });
    } catch (_error) {}
  }

  private toggleCodexQuestion(id: string): void {
    const current = this.codexQuestionCards.find((card: CodexQuestionCardState): boolean => card.id === id);
    if (current === undefined || !current.open() || current.hidden || current.threadId !== this.selectedCodexTaskId) return;
    const expand = !current.expanded;
    this.requestedQuestionId = '';
    this.requestedQuestionThread = '';
    this.getUIContext().animateTo(codexFoldTiming(), (): void => {
      this.codexQuestionCards = this.codexQuestionCards.map((card: CodexQuestionCardState): CodexQuestionCardState => {
        if (card.threadId !== current.threadId || (card.id !== id && !expand)) return card;
        const next = card.copy();
        next.expanded = card.id === id && expand;
        return next;
      });
    });
  }

  private chooseCodexQuestionAnswer(cardId: string, questionId: string, value: string): void {
    const current = this.codexQuestionCards.find((card: CodexQuestionCardState): boolean => card.id === cardId);
    if (current === undefined || current.hidden || current.phase !== 'pending' || current.threadId !== this.selectedCodexTaskId ||
      !current.questions.some((item: CodexInputQuestion): boolean => item.id === questionId && !item.isSecret)) return;
    const answer = new CodexInputAnswer();
    answer.questionId = questionId;
    answer.value = value.slice(0, 4000);
    const next = current.copy();
    if (current.questions.some((field: CodexInputQuestion): boolean => field.id === questionId &&
      field.options.some((option: CodexInputOption): boolean => option.label === value))) next.selectionRevision++;
    next.answers = [...next.answers.filter((item: CodexInputAnswer): boolean => item.questionId !== questionId), answer];
    this.replaceCodexQuestion(next);
  }

  private async controlPhoneWait(id: string, token: string, action: string): Promise<boolean> {
    const card = this.codexQuestionCards.find((item: CodexQuestionCardState): boolean => item.id === id);
    if (!card || !token || token !== card.waitToken || card.phase !== 'pending' || card.hidden ||
      !this.canReachCodexQuestion(card) || card.waitExpired(Date.now())) return false;
    return await remoteInputClient.controlPhoneQuestion(id, token, action);
  }

  private async submitCodexQuestion(id: string): Promise<void> {
    const card = this.codexQuestionCards.find((item: CodexQuestionCardState): boolean => item.id === id);
    if (card === undefined || card.hidden || !this.canReachCodexQuestion(card) || !card.ready()) return;
    const next = card.copy();
    const requestId = remoteInputClient.createRequestId();
    next.requestId = requestId;
    next.phase = 'submitting';
    this.replaceCodexQuestion(next);
    const timer = setTimeout((): void => { this.settleCodexQuestion(requestId, 'uncertain'); }, 12000);
    this.codexQuestionTimers.set(requestId, timer);
    if (!await remoteInputClient.answerCodexQuestion(id, next.answers, requestId).catch((): boolean => false)) {
      this.settleCodexQuestion(requestId, 'uncertain');
    }
  }

  private settleCodexQuestion(requestId: string, phase: string): boolean {
    if (!requestId) return false;
    const card = this.codexQuestionCards.find((item: CodexQuestionCardState): boolean => item.requestId === requestId);
    if (card === undefined || (card.phase !== 'submitting' && card.phase !== 'uncertain')) return false;
    const timer = this.codexQuestionTimers.get(requestId);
    if (timer !== undefined) clearTimeout(timer);
    this.codexQuestionTimers.delete(requestId);
    if (phase === 'uncertain') remoteInputClient.stopPendingGatewayRetry(requestId);
    const next = card.copy();
    next.phase = phase;
    if (phase === 'answered') {
      next.expanded = false;
      next.answers = [];
      if (this.requestedQuestionId === next.id) {
        this.requestedQuestionId = '';
        this.requestedQuestionThread = '';
      }
      this.getUIContext().animateTo(codexFoldTiming(), (): void => this.replaceCodexQuestion(next));
      try { this.getUIContext().getPromptAction().showToast({ message: '电脑已收到回答' }); } catch (_error) {}
    } else {
      this.replaceCodexQuestion(next);
    }
    return true;
  }

  private closeCodexQuestionFromComputer(id: string): boolean {
    const card = this.codexQuestionCards.find((item: CodexQuestionCardState): boolean => item.id === id);
    if (card === undefined) return false;
    if (card.phase !== 'pending') return true; // Allow the matching reply to arrive separately.
    const next = card.copy();
    next.phase = 'closed';
    next.expanded = false;
    next.answers = [];
    if (this.requestedQuestionId === id) {
      this.requestedQuestionId = '';
      this.requestedQuestionThread = '';
    }
    this.replaceCodexQuestion(next);
    return true;
  }

  private resetCodexQuestionCards(): void {
    this.codexQuestionTimers.forEach((timer: number, id: string): void => {
      clearTimeout(timer);
      remoteInputClient.stopPendingGatewayRetry(id);
    });
    this.codexQuestionTimers.clear();
    this.codexQuestionCards = [];
    this.nativeQuestionAvailable = false;
    this.nativeQuestionSource = '';
    this.requestedQuestionId = '';
    this.requestedQuestionThread = '';
    this.pendingNotificationQuestionId = '';
  }

  private armApprovalSecondConfirm(): void {
    this.clearApprovalSecondConfirmTimer();
    this.approvalSecondConfirm = true;
    this.approvalSecondConfirmTimer = setTimeout(() => {
      this.approvalSecondConfirmTimer = -1;
      this.approvalSecondConfirm = false;
    }, 8000);
  }

  private clearApprovalSecondConfirmTimer(): void {
    if (this.approvalSecondConfirmTimer >= 0) {
      clearTimeout(this.approvalSecondConfirmTimer);
      this.approvalSecondConfirmTimer = -1;
    }
  }

  private async initializePage(): Promise<void> {
    try {
      const config = await pairingStore.load(this.getContext());
      this.applyConfig(config);
      this.codexUiComputerKey = this.codexUiKey(config);
      const state = await codexUiStateStore.load(this.getContext(), this.codexUiComputerKey);
      this.applyCodexUiState(state);
      this.preparePendingNotificationTask();
      if (config.isComplete() && !this.isConnected && !remoteInputClient.hasPendingConnection()) {
        this.statusText = '正在连接电脑…';
        await remoteInputClient.connect(config);
      }
    } catch (error) {
      this.statusText = `读取配对信息失败：${JSON.stringify(error)}`;
      this.statusIsError = true;
    }
  }

  private applyCodexUiState(state: CodexUiState): void {
    this.restoredCodexTaskId = state.selectedThreadId;
    // Legacy saves may point at the retired standalone dictation page.
    this.mainSection = 'codex';
    this.codexLastSeenMessageIds = state.lastSeenMessageIds;
    this.codexUnreadCounts = state.unreadCounts;
    this.pinnedCodexThreadIds = state.pinnedThreadIds;
    this.selectedCodexModel = state.selectedModel;
    this.selectedCodexEffort = state.selectedEffort || 'medium';
    this.codexPermissionMode = state.permissionMode || 'default';
    this.selectedCodexServiceTier = state.selectedServiceTier;
    this.codexDeliveryMode = state.deliveryMode === 'desktop' || state.deliveryMode === 'cdp' ||
      state.deliveryMode === 'native_queue' ?
      state.deliveryMode : 'background';
    remoteInputClient.setDesktopStreaming(false);
    this.desktopSubmitMode = state.desktopSubmitMode === 'ctrl_enter' ? 'ctrl_enter' : 'enter';
    this.restoreCodexDataCache(state);
    this.receiptReadFailed = state.receiptReadFailed;
    state.openReceipts.forEach((ref: CodexReceiptRef): void => {
      if (this.pendingCodexSends.has(ref.requestId) || this.codexQueueItems.some((item: CodexQueueItem): boolean =>
        item.queueId === ref.requestId && item.threadId === ref.threadId)) return;
      const pending = new PendingCodexSend();
      pending.threadId = ref.threadId;
      pending.requestId = ref.requestId;
      pending.startedAt = ref.startedAt;
      pending.deliveryMode = 'native_queue';
      pending.restored = true;
      pending.awaitingAck = true;
      pending.feedbackSuperseded = true;
      this.pendingCodexSends.set(ref.requestId, pending);
    });
    if (state.openReceipts.length > 0) {
      if (state.openReceipts.length !== this.pendingCodexSends.size) void this.saveOpenCodexReceipts();
      this.syncCodexReceiptClocks(this.receiptChannelOnline());
    }
  }

  private serializeCodexCacheWindow(header: Record<string, Object>, recent: CodexMessage[]): string {
    const limit = 800000;
    // The common case should only serialize once per save. Preflight the
    // largest fields without allocating a copy of every inline image.
    const minimum = (item: CodexMessage): number => item.text.length + item.activityDetail.length +
      item.images.reduce((sum: number, data: string): number => sum + data.length, 0);
    let total = 0;
    for (const item of recent) {
      total += minimum(item);
      if (total > limit) break;
    }
    if (total <= limit) {
      header['messages'] = recent;
      const full = JSON.stringify(header);
      if (full.length <= limit) return full;
    }
    // Retain the newest contiguous suffix. Never truncate a message, split a
    // UTF-16 link range or build a huge JSON string just to discard it.
    const rows: CodexMessage[] = [];
    header['messages'] = rows;
    let available = limit - JSON.stringify(header).length;
    for (let i = recent.length - 1; i >= 0; i--) {
      let item = recent[i];
      if (item.text.length > available) break;
      let size = minimum(item);
      if (size <= available) size = JSON.stringify(item).length;
      if (size > available && (item.images.length || item.activityDetail)) {
        // Keep the caption, image count and references when a preview alone
        // fills the cache. The live copy and Bridge payload stay unchanged.
        item = this.cloneCodexMessage(item);
        item.imageCount = codexMessageImageCount(item);
        item.images = [];
        item.activityDetail = '';
        item.renderKey = '';
        size = JSON.stringify(item).length;
      }
      if (size > available) break;
      rows.push(item);
      available -= size + 1;
    }
    if (recent.length && !rows.length) return '';
    if (rows.length < recent.length) header['hasMoreBefore'] = true;
    rows.reverse();
    const serialized = JSON.stringify(header);
    return serialized.length <= limit ? serialized : '';
  }

  private currentCodexUiState(): CodexUiState {
    const state = new CodexUiState();
    state.selectedThreadId = this.selectedCodexTaskId || this.restoredCodexTaskId;
    state.mainSection = this.mainSection;
    state.lastSeenMessageIds = this.codexLastSeenMessageIds;
    state.unreadCounts = this.codexUnreadCounts;
    state.pinnedThreadIds = this.pinnedCodexThreadIds;
    state.selectedModel = this.selectedCodexModel;
    state.selectedEffort = this.selectedCodexEffort;
    state.permissionMode = this.codexPermissionMode;
    state.selectedServiceTier = this.selectedCodexServiceTier;
    state.deliveryMode = this.codexDeliveryMode;
    state.desktopSubmitMode = this.desktopSubmitMode;
    state.cacheSavedAt = Date.now();
    if (this.codexTasks.length > 0 || this.codexModels.length > 0) {
      state.cachedSnapshotJson = JSON.stringify({
        available: this.codexAvailable,
        error: '',
        quota: this.codexQuota,
        threads: this.codexTasks,
        models: this.codexModels
      });
    }
    if (this.selectedCodexTaskId.length > 0) {
      const recent = recentCodexConversationMessages(this.selectedCodexMessages);
      const header: Record<string, Object> = {
        'id': this.selectedCodexTaskId,
        'title': this.selectedCodexTitle,
        'preview': this.codexTaskPreview(this.selectedCodexTaskId),
        'status': this.selectedCodexStatus,
        'cwd': this.selectedCodexCwd,
        'updatedAt': this.selectedCodexUpdatedAt,
        'archived': this.selectedCodexArchived,
        'activeTurnId': this.selectedCodexActiveTurnId,
        'hasMoreBefore': this.codexHistoryHasMore || (recent.length > 0 &&
          recent[0].id !== this.selectedCodexMessages[0]?.id),
        'timelineVersion': this.selectedCodexTimelineVersion,
        'updateMode': 'latest',
        'model': this.selectedCodexModel,
        'goal': this.selectedCodexGoal,
        'effort': this.selectedCodexEffort,
        'permissionMode': this.codexPermissionMode,
        'serviceTier': this.selectedCodexServiceTier
      };
      state.cachedThreadJson = this.serializeCodexCacheWindow(header, recent);
      const refreshed: Record<string, string> = {};
      Object.keys(this.codexThreadCaches).forEach((key: string): void => {
        if (key !== this.selectedCodexTaskId) refreshed[key] = this.codexThreadCaches[key];
      });
      if (state.cachedThreadJson.length > 0) {
        refreshed[this.selectedCodexTaskId] = state.cachedThreadJson;
      }
      const keys = Object.keys(refreshed);
      let size = keys.reduce((total: number, key: string): number => total + refreshed[key].length, 0);
      while (keys.length > 6 || size > 2500000) {
        const oldest = keys.shift();
        if (oldest !== undefined) size -= refreshed[oldest].length;
      }
      const bounded: Record<string, string> = {};
      keys.forEach((key: string): void => { bounded[key] = refreshed[key]; });
      this.codexThreadCaches = bounded;
    }
    state.cachedThreads = this.codexThreadCaches;
    return state;
  }

  private restoreCodexDataCache(state: CodexUiState): void {
    this.codexThreadCaches = {};
    if (state.cacheSavedAt <= 0 || Date.now() - state.cacheSavedAt > 30 * 24 * 60 * 60 * 1000) {
      return;
    }
    this.codexThreadCaches = state.cachedThreads;
    try {
      if (state.cachedSnapshotJson.length > 0) {
        const snapshotSource = JSON.parse(state.cachedSnapshotJson) as Record<string, Object>;
        const snapshot = parseCodexSnapshot(snapshotSource);
        if (snapshot.threads.length > 0 || snapshot.models.length > 0) {
          this.codexTasks = snapshot.threads;
          this.codexModels = snapshot.models;
          this.codexQuota = snapshot.quota;
          this.codexAvailable = snapshot.available;
          this.codexError = '';
          this.codexArchivedTasksLoaded = snapshot.threads.some(
            (task: CodexTask): boolean => task.archived);
          this.codexCacheRestored = true;
        }
      }
      const cachedSelection = this.codexTasks.some(
        (task: CodexTask): boolean => task.id === this.restoredCodexTaskId) ?
        this.restoredCodexTaskId : (this.codexTasks[0]?.id ?? '');
      if (cachedSelection.length > 0) {
        this.switchCodexDraft('thread:' + cachedSelection);
        this.selectedCodexTaskId = cachedSelection;
        this.codexOpeningRecentWindow = true;
        this.prepareSelectedCodexTask(cachedSelection);
      }
      const current = cachedSelection === state.selectedThreadId ? state.cachedThreadJson : '';
      this.showCachedCodexThread(cachedSelection, current || this.codexThreadCaches[cachedSelection] || '');
      this.codexInitialSyncPending = this.codexCacheRestored;
    } catch (_error) {
      this.codexCacheRestored = false;
    }
  }

  private showCachedCodexThread(threadId: string, serialized: string): void {
    if (!serialized || !threadId || threadId !== this.selectedCodexTaskId) return;
    try {
      const detail = parseCodexThread(JSON.parse(serialized) as Object);
      if (detail.id !== threadId) return;
      detail.updateMode = 'latest';
      this.applyCodexThreadDetail(detail, '', true);
      this.selectedCodexTimelineVersion = detail.timelineVersion;
      this.codexTimelineCacheLegacy = detail.timelineVersion < 2;
      this.codexHistoryReady = true;
    } catch (_error) {
      // An unreadable task cache must not invalidate the catalog or block live reads.
    }
  }

  private scheduleCodexUiStateSave(): void {
    if (this.codexComputerSwitching || this.codexUiStateSaveTimer >= 0) {
      return;
    }
    this.codexUiStateSaveTimer = setTimeout(() => {
      this.codexUiStateSaveTimer = -1;
      codexUiStateStore.save(this.getContext(), this.codexUiComputerKey,
        this.currentCodexUiState()).catch((): void => {});
    }, 750);
  }

  private flushCodexUiState(): void {
    if (this.codexComputerSwitching) return;
    if (this.codexUiStateSaveTimer >= 0) {
      clearTimeout(this.codexUiStateSaveTimer);
      this.codexUiStateSaveTimer = -1;
    }
    codexUiStateStore.save(this.getContext(), this.codexUiComputerKey,
      this.currentCodexUiState()).catch((): void => {});
  }

  private async discoverPairingComputers(): Promise<void> {
    if (this.isDiscoveringComputers || this.isPairingWithCode) {
      return;
    }
    this.isDiscoveringComputers = true;
    this.pairingDiscoveryMessage = '正在查找同一局域网内的电脑…';
    try {
      const computers = await pairingDiscoveryService.discover();
      this.discoveredComputers = [...computers];
      if (computers.length === 0) {
        this.selectedComputerKey = '';
        this.pairingDiscoveryMessage = '没有发现电脑';
      } else {
        const matchingGatewayComputer = this.selectedGatewayBridgeId.length > 0 ?
          computers.find((computer: DiscoveredComputer): boolean =>
            computer.deviceId.length > 0 && computer.deviceId === this.selectedGatewayBridgeId) : undefined;
        if (matchingGatewayComputer !== undefined) {
          this.selectedComputerKey = matchingGatewayComputer.key();
          this.pairingDiscoveryMessage =
            `已发现公网配对的同一台电脑 ${matchingGatewayComputer.name}`;
          return;
        }
        if (this.selectedGatewayBridgeId.length > 0 && !this.readConfigFromForm().hasLan()) {
          this.selectedComputerKey = '';
          this.pairingDiscoveryMessage =
            `发现 ${computers.length} 台电脑，但没有匹配当前公网电脑`;
          return;
        }
        let selectionStillExists = false;
        for (let index = 0; index < computers.length; index += 1) {
          if (computers[index].key() === this.selectedComputerKey) {
            selectionStillExists = true;
            break;
          }
        }
        if (!selectionStillExists) {
          this.selectedComputerKey = computers[0].key();
        }
        this.pairingDiscoveryMessage = `已发现 ${computers.length} 台电脑`;
      }
    } catch (error) {
      this.discoveredComputers = [];
      this.selectedComputerKey = '';
      this.pairingDiscoveryMessage = `搜索失败：${error}`;
    } finally {
      this.isDiscoveringComputers = false;
    }
  }

  private selectedPairingComputer(): DiscoveredComputer | null {
    for (let index = 0; index < this.discoveredComputers.length; index += 1) {
      const computer = this.discoveredComputers[index];
      if (computer.key() === this.selectedComputerKey) {
        return computer;
      }
    }
    return null;
  }

  private async pairSelectedComputer(): Promise<void> {
    if (this.isPairingWithCode || this.isPublicPairing) {
      return;
    }
    const computer = this.selectedPairingComputer();
    if (computer === null) {
      this.pairingDiscoveryMessage = '请先选择要连接的电脑';
      return;
    }
    this.isPairingWithCode = true;
    this.pairingDiscoveryMessage = `正在与 ${computer.name} 配对…`;
    try {
      const previous = this.readConfigFromForm();
      const alreadyVerified = previous.hasGateway() && computer.deviceId.length > 0 &&
        previous.targetDeviceId === computer.deviceId && this.currentGatewayIdentityVerified();
      const identity = !alreadyVerified && computer.deviceId.length > 0 ?
        await publicPairingService.createIdentity().catch((): PairingConfig | null => null) : null;
      const lanConfig = await pairingDiscoveryService.pair(computer, this.pairingCode,
        identity?.gatewayPublicKey ?? '');
      const invite = identity !== null && lanConfig.publicInvite !== null ?
        await publicPairingService.openLanInvitation(lanConfig.publicInvite, lanConfig.publicInviteKey, identity)
          .catch((): PublicPairingRequest | null => null) : null;
      const config = this.mergeLanPairing(lanConfig);
      config.mode = alreadyVerified ? 'auto' : 'lan';
      await pairingStore.save(this.getContext(), config);
      this.applyConfig(config);
      this.pairingCode = '';
      this.statusText = '配对成功，正在连接电脑…';
      this.statusIsError = false;
      this.closePairingAfterConnect = alreadyVerified;
      if (!alreadyVerified && invite === null) {
        this.pairingDiscoveryMessage = '局域网已配对，未收到有效公网邀请。请重试或在「公网配对」扫码。';
        this.statusText = this.pairingDiscoveryMessage;
      }
      // An invitation expires independently of the LAN socket handshake.
      const connecting = this.connectPairedComputer(config).catch((): boolean => false);
      if (invite !== null && identity !== null && this.isPairingOverlayMounted) {
        this.pairingNetworkMode = 'public';
        await this.pairPublicGateway(invite, identity, computer.deviceId);
      } else if (!await connecting) {
        this.pairingDiscoveryMessage = '配对信息已保存，但连接电脑失败';
      }
    } catch (error) {
      this.pairingDiscoveryMessage = `${error}`.replace('Error: ', '');
      this.statusText = this.pairingDiscoveryMessage;
      this.statusIsError = true;
    } finally {
      this.isPairingWithCode = false;
    }
  }

  private async scanPairingCode(): Promise<void> {
    if (!canIUse('SystemCapability.Multimedia.Scan.ScanBarcode')) {
      this.statusText = '当前设备不支持扫码，请手动填写配对信息';
      this.statusIsError = false;
      return;
    }
    try {
      const result = await scanBarcode.startScanForResult(this.getContext());
      const scannedConfig = parsePairingUri(result.originalValue);
      if (scannedConfig === null) {
        this.statusText = '这不是有效的 Starly 配对二维码';
        this.statusIsError = true;
        return;
      }
      const config = scannedConfig.mode === 'gateway' ?
        this.mergeGatewayPairing(scannedConfig) : this.mergeLanPairing(scannedConfig);
      this.applyConfig(config);
      await this.saveAndConnect();
    } catch (_error) {
      this.statusText = '扫码已取消或不可用，可手动填写配对信息';
      this.statusIsError = false;
    }
  }

  private connectPairedComputer(config: PairingConfig): Promise<boolean> {
    const key = this.codexUiKey(config);
    if (key !== this.codexUiComputerKey) {
      this.activateCodexComputer(key);
    } else if (remoteInputClient.changesLanPairing(config)) {
      // A different Bridge can occupy the same LAN address. Do not restore
      // the previous editor or an in-flight cache read into this pairing.
      this.codexComputerSwitchGeneration++;
      this.codexComputerSwitching = false;
      this.resetCodexComputerView();
    }
    return remoteInputClient.connect(config);
  }

  private async saveAndConnect(): Promise<void> {
    const config = this.readConfigFromForm();
    config.mode = config.hasGateway() ? 'auto' : 'lan';
    if (!config.isComplete()) {
      this.statusText = '请填写有效的电脑地址、端口和配对密钥';
      this.statusIsError = true;
      return;
    }
    try {
      await pairingStore.save(this.getContext(), config);
    } catch (error) {
      this.statusText = `${error}`;
      this.statusIsError = true;
      return;
    }
    this.statusText = '正在连接电脑…';
    this.statusIsError = false;
    this.closePairingAfterConnect = true;
    await this.connectPairedComputer(config);
  }

  private async clearPairing(): Promise<void> {
    await remoteInputClient.disconnect();
    try {
      await pairingStore.clear(this.getContext());
    } catch (error) {
      this.statusText = `${error}`;
      this.statusIsError = true;
      return;
    }
    this.codexComputerSwitchGeneration++;
    this.codexComputerSwitching = false;
    if (this.codexUiStateSaveTimer >= 0) clearTimeout(this.codexUiStateSaveTimer);
    this.codexUiStateSaveTimer = -1;
    this.codexUiComputerKey = 'unpaired';
    this.resetCodexComputerView();
    this.host = '';
    this.portText = '8765';
    this.token = '';
    this.gatewayPairingId = '';
    this.gatewayToken = '';
    this.phoneDeviceId = '';
    this.gatewayDeviceCredential = '';
    this.gatewaySessionToken = '';
    this.gatewayPrivateKey = '';
    this.gatewayPublicKey = '';
    this.gatewayPeerPublicKeysJson = '{}';
    this.gatewayVerifiedPeerKeysJson = '{}';
    this.gatewayBridgeDevices = [];
    this.selectedGatewayBridgeId = '';
    this.isConnected = false;
    this.statusText = '配对信息已清除';
    this.statusIsError = false;
  }

  private handleVoiceTouch(event: TouchEvent): void {
    if (event.changedTouches.length === 0) {
      return;
    }
    const point = event.changedTouches[0];
    if (event.type === TouchType.Down) {
      if (this.codexVoiceTarget) this.cancelCodexVoiceInput();
      this.voiceStartX = point.x;
      this.voiceStartY = point.y;
      this.voiceGestureAction = VoiceGestureAction.Keep;
      this.isVoicePressing = true;
      this.pendingVoiceSend = false;
      this.editVoiceDraft('');
      this.voicePressSequence += 1;
      this.beginVoiceHold(this.voicePressSequence);
      return;
    }
    if (event.type === TouchType.Move && this.isVoicePressing) {
      const deltaX = point.x - this.voiceStartX;
      const deltaY = point.y - this.voiceStartY;
      if (deltaY < -36 && deltaX < -28) {
        this.voiceGestureAction = VoiceGestureAction.Send;
      } else if (deltaY < -36 && deltaX > 28) {
        this.voiceGestureAction = VoiceGestureAction.Edit;
      } else {
        this.voiceGestureAction = VoiceGestureAction.Keep;
      }
      return;
    }
    if ((event.type === TouchType.Up || event.type === TouchType.Cancel) && this.isVoicePressing) {
      const action = event.type === TouchType.Cancel ? VoiceGestureAction.Keep : this.voiceGestureAction;
      this.finishVoiceHold(action);
    }
  }

  private async beginVoiceHold(sequence: number): Promise<void> {
    const started = await speechService.start();
    if (sequence !== this.voicePressSequence) return;
    if (!started) {
      this.isVoicePressing = false;
      this.pendingVoiceSend = false;
      return;
    }
    if (!this.isVoicePressing) {
      await speechService.stop();
    }
  }

  private async finishVoiceHold(action: VoiceGestureAction): Promise<void> {
    this.isVoicePressing = false;
    this.voiceGestureAction = VoiceGestureAction.Keep;
    this.pendingVoiceSend = action === VoiceGestureAction.Send;
    if (action === VoiceGestureAction.Send) {
      this.statusText = '正在整理并发送语音…';
    } else if (action === VoiceGestureAction.Edit) {
      this.statusText = '正在整理识别文字…';
    } else {
      this.statusText = '正在整理识别结果…';
    }
    await speechService.stop();
    if (action === VoiceGestureAction.Edit) {
      try {
        this.getUIContext().getFocusController().requestFocus('voiceDraftEditor');
      } catch (_error) {
      }
    }
  }

  private voiceButtonText(): string {
    if (!this.isVoicePressing) {
      return '按住说话';
    }
    if (this.voiceGestureAction === VoiceGestureAction.Send) {
      return '松手发送';
    }
    if (this.voiceGestureAction === VoiceGestureAction.Edit) {
      return '松手编辑';
    }
    return '松手停止识别';
  }

  private voiceLightShadow(): ResourceColor {
    return this.isVoicePressing ? '#A6FFFFFF' : '#2E000000';
  }

  private changeSubmitModeByTabSwipe(offsetX: number): void {
    if (Math.abs(offsetX) < 18) {
      return;
    }
    const targetIndex = offsetX > 0 ? 1 : 0;
    const targetMode = targetIndex === 0 ? 'ctrl_enter' : 'enter';
    if (this.submitMode === targetMode) {
      return;
    }
    this.submitTabsController.changeIndex(targetIndex);
  }

  private beginMainSectionSwipe(): void {
    this.isMainSectionSwipeBlocked = this.isCodexDetailTouching || this.showInlineStudio() || this.isCodexConversationOpen ||
      this.codexFilePanelOpen || this.isPairingOverlayMounted;
    if (this.isMainSectionSwipeBlocked) {
      this.mainSectionDragOffset = 0;
      return;
    }
    if (this.mainSectionAnimating || this.isVoicePressing || this.isPairingExpanded) {
      return;
    }
    this.mainSectionDragOffset = 0;
  }

  private updateMainSectionSwipe(offsetX: number): void {
    if (this.isMainSectionSwipeBlocked || this.mainSectionAnimating || this.isVoicePressing || this.isPairingExpanded ||
      this.mainSectionViewportWidth <= 0) {
      return;
    }
    let nextOffset = offsetX;
    const isOutsideEdge = (this.taskEngine === 'codex' && nextOffset > 0) ||
      (this.taskEngine === 'deepseek' && nextOffset < 0);
    if (isOutsideEdge) {
      nextOffset *= 0.12;
    }
    const limit = this.mainSectionViewportWidth;
    this.mainSectionDragOffset = Math.max(-limit, Math.min(limit, nextOffset));
  }

  private finishMainSectionSwipe(offsetX: number): void {
    if (this.isMainSectionSwipeBlocked) {
      this.isMainSectionSwipeBlocked = false;
      this.mainSectionDragOffset = 0;
      return;
    }
    if (this.mainSectionAnimating || this.isVoicePressing || this.isPairingExpanded) {
      this.mainSectionDragOffset = 0;
      return;
    }
    this.updateMainSectionSwipe(offsetX);
    const threshold = Math.min(72, this.mainSectionViewportWidth * 0.2);
    if (this.taskEngine === 'codex' && this.mainSectionDragOffset < -threshold) {
      this.settleMainSection('deepseek');
      return;
    }
    if (this.taskEngine === 'deepseek' && this.mainSectionDragOffset > threshold) {
      this.settleMainSection('codex');
      return;
    }
    this.cancelMainSectionSwipe();
  }

  private cancelMainSectionSwipe(): void {
    if (this.isMainSectionSwipeBlocked) {
      this.isMainSectionSwipeBlocked = false;
      this.mainSectionDragOffset = 0;
      return;
    }
    if (this.mainSectionAnimating || this.mainSectionDragOffset === 0) {
      return;
    }
    this.mainSectionAnimating = true;
    this.getUIContext().animateTo({
      duration: 220,
      curve: Curve.Friction,
      onFinish: () => {
        this.mainSectionDragOffset = 0;
        this.mainSectionAnimating = false;
      }
    }, () => {
      this.mainSectionDragOffset = 0;
    });
  }

  private animateMainSectionTo(targetSection: string): void {
    if (targetSection === this.taskEngine || this.mainSectionAnimating) {
      return;
    }
    this.settleMainSection(targetSection);
  }

  private settleMainSection(targetSection: string): void {
    const currentDragOffset = this.mainSectionDragOffset;
    const adjustedOffset = targetSection === 'deepseek' ?
      currentDragOffset + this.mainSectionViewportWidth :
      currentDragOffset - this.mainSectionViewportWidth;
    this.mainSectionAnimating = true;
    this.submitFlow?.reset();
    this.taskEngine = targetSection;
    this.mainSectionDragOffset = adjustedOffset;
    if (targetSection === 'codex') this.onMainSectionChanged(targetSection);
    this.getUIContext().animateTo({
      duration: 320,
      curve: Curve.FastOutSlowIn,
      onFinish: () => {
        this.mainSectionDragOffset = 0;
        this.mainSectionAnimating = false;
      }
    }, () => {
      this.mainSectionDragOffset = 0;
    });
  }

  private openCodexConversation(): void {
    if (this.mainSection !== 'codex') {
      this.mainSection = 'codex';
      this.mainSectionDragOffset = 0;
      this.onMainSectionChanged('codex');
    }
    this.isCodexConversationOpen = true;
  }

  private onMainSectionChanged(targetSection: string): void {
    if (targetSection !== 'codex') this.resetCodexImmersion();
    this.scheduleCodexUiStateSave();
    if (targetSection === 'codex') {
      this.refreshCodex();
      this.startCodexAutoRefresh();
    } else {
      this.stopCodexAutoRefresh();
    }
  }

  private togglePairingPanel(): void {
    if (this.isPairingOverlayMounted) {
      this.closePairingPanel();
      return;
    }
    this.pairingPanelOffsetX = 0;
    this.pairingPanelOffsetY = 0;
    this.isPairingOverlayMounted = true;
    this.discoverPairingComputers();
    if (this.pairingOverlayShowTimer >= 0) {
      clearTimeout(this.pairingOverlayShowTimer);
    }
    this.pairingOverlayShowTimer = setTimeout(() => {
      this.pairingOverlayShowTimer = -1;
      if (!this.isPairingOverlayMounted) {
        return;
      }
      this.getUIContext().animateTo({
        duration: 280,
        curve: Curve.FastOutSlowIn
      }, () => {
        this.isPairingExpanded = true;
      });
    }, 16);
  }

  private closePairingPanel(): void {
    this.closePairingAfterConnect = false;
    if (!this.isPairingOverlayMounted) {
      return;
    }
    if (this.pairingOverlayShowTimer >= 0) {
      clearTimeout(this.pairingOverlayShowTimer);
      this.pairingOverlayShowTimer = -1;
    }
    if (!this.isPairingExpanded) {
      this.isPairingOverlayMounted = false;
      return;
    }
    this.getUIContext().animateTo({
      duration: 260,
      curve: Curve.FastOutSlowIn,
      onFinish: () => {
        this.isPairingOverlayMounted = false;
      }
    }, () => {
      this.isPairingExpanded = false;
    });
  }

  private selectPairingNetworkMode(mode: string): void {
    if (this.isPublicPairing || this.isPairingWithCode) return;
    this.pairingNetworkMode = mode === 'public' ? 'public' : 'lan';
    this.publicPairingVerification = '';
    if (this.pairingNetworkMode === 'lan' && this.discoveredComputers.length === 0) {
      this.discoverPairingComputers();
    }
  }

  private async selectConnectionMode(mode: string): Promise<void> {
    if (this.isPublicPairing || this.isPairingWithCode) return;
    const nextMode = mode === 'gateway' ? 'gateway' : (mode === 'lan' ? 'lan' : 'auto');
    const config = this.readConfigFromForm();
    if (nextMode === 'auto' && (!config.hasLan() || !config.hasGateway())) {
      this.statusText = this.connectionModeHint();
      this.statusIsError = true;
      this.selectPairingNetworkMode('lan');
      return;
    }
    if (nextMode === 'lan' && !config.hasLan()) {
      this.statusText = '尚未完成局域网配对';
      this.statusIsError = true;
      return;
    }
    if (nextMode === 'gateway' && !config.hasGateway()) {
      this.statusText = '尚未完成公网配对';
      this.statusIsError = true;
      return;
    }
    config.mode = nextMode;
    this.connectionMode = nextMode;
    await pairingStore.save(this.getContext(), config);
    this.statusText = nextMode === 'auto' ? '已启用局域网优先、公网兜底' :
      (nextMode === 'lan' ? '已切换为仅局域网' : '已切换为仅公网');
    this.statusIsError = false;
    await this.connectPairedComputer(config);
  }

  private async scanPublicPairingCode(): Promise<void> {
    if (!canIUse('SystemCapability.Multimedia.Scan.ScanBarcode')) {
      this.publicPairingStatus = '当前设备不支持扫码，请输入 8 位公网配对码';
      return;
    }
    try {
      const result = await scanBarcode.startScanForResult(this.getContext());
      const request = parsePublicPairingUri(result.originalValue);
      if (request === null) {
        this.publicPairingStatus = '这不是有效的 Starly 公网配对二维码';
        this.statusIsError = true;
        return;
      }
      await this.pairPublicGateway(request);
    } catch (_error) {
      if (!this.isPublicPairing) {
        this.publicPairingStatus = '扫码已取消或不可用';
      }
    }
  }

  private async pairPublicGateway(request: PublicPairingRequest | null,
    lanIdentity: PairingConfig | null = null, lanBridgeId: string = ''): Promise<void> {
    if (this.isPublicPairing) {
      return;
    }
    this.isPublicPairing = true;
    this.publicPairingConfirmed = false;
    this.publicPairingVerification = '';
    const lanConfig = this.readConfigFromForm();
    this.publicPairingStatus = lanIdentity === null ? '正在连接公网配对服务…' :
      '局域网已配对，正在自动连接公网配对服务…';
    try {
      const gatewayConfig = await publicPairingService.pair(
        request, lanIdentity === null ? this.publicPairingCode : '', this.gatewayUrl,
        (message: string, verificationCode: string): void => {
          this.publicPairingStatus = message;
          this.publicPairingVerification = verificationCode;
        }, lanIdentity, lanBridgeId);
      if (lanIdentity !== null && (this.host !== lanConfig.host ||
        Number(this.portText) !== lanConfig.port || this.token !== lanConfig.token)) {
        throw new Error('局域网配对已改变，请重新配对');
      }
      const config = this.mergeGatewayPairing(gatewayConfig);
      await pairingStore.save(this.getContext(), config);
      this.applyConfig(config);
      this.publicPairingCode = '';
      this.publicPairingVerification = '';
      this.publicPairingStatus = '公网配对成功，正在连接电脑…';
      this.statusText = '公网配对成功';
      this.statusIsError = false;
      const needsLanPairing = !config.hasLan();
      this.closePairingAfterConnect = !needsLanPairing;
      await this.connectPairedComputer(config);
      if (needsLanPairing) {
        await this.prepareLanPairingAfterGateway(config.targetDeviceId);
      }
    } catch (error) {
      this.publicPairingVerification = '';
      this.publicPairingConfirmed = false;
      this.publicPairingStatus = (lanIdentity === null ? '' : '局域网配对仍可用；公网未开通：') +
        `${error}`.replace('Error: ', '');
      this.statusText = this.publicPairingStatus;
      this.statusIsError = true;
    } finally {
      this.isPublicPairing = false;
    }
  }

  private async prepareLanPairingAfterGateway(targetDeviceId: string): Promise<void> {
    this.pairingNetworkMode = 'lan';
    await this.discoverPairingComputers();
    const matched = this.discoveredComputers.find(
      (computer: DiscoveredComputer): boolean => computer.deviceId.length > 0 &&
        computer.deviceId === targetDeviceId);
    if (matched !== undefined) {
      this.selectedComputerKey = matched.key();
      this.pairingDiscoveryMessage =
        `已发现同一台电脑 ${matched.name}，请输入电脑端 6 位局域网配对码`;
      this.statusText = '公网已连接；补充局域网配对后将自动优先直连';
      this.statusIsError = false;
      return;
    }
    this.selectedComputerKey = '';
    this.pairingDiscoveryMessage =
      '公网已连接，但未在当前局域网发现同一台电脑；连接同一 Wi-Fi 后重新搜索';
    this.statusText = '当前使用公网中继；完成局域网配对后可自动优先直连';
    this.statusIsError = false;
  }

  private handleCodexDetailTouch(event: TouchEvent): void {
    if (event.type === TouchType.Down) {
      this.isCodexDetailTouching = true;
    } else if (event.type === TouchType.Up || event.type === TouchType.Cancel) {
      this.isCodexDetailTouching = false;
    }
  }

  private beginPairingPanelDrag(): void {
    this.pairingPanelDragStartX = this.pairingPanelOffsetX;
    this.pairingPanelDragStartY = this.pairingPanelOffsetY;
  }

  private updatePairingPanelDrag(offsetX: number, offsetY: number): void {
    const horizontalLimit = Math.max(0,
      (this.layoutViewportWidth - this.pairingPanelWidth()) / 2 - 12);
    const verticalLimit = Math.max(0,
      (this.layoutViewportHeight - this.pairingPanelHeight) / 2 - 12);
    this.pairingPanelOffsetX = Math.max(-horizontalLimit,
      Math.min(horizontalLimit, this.pairingPanelDragStartX + offsetX));
    this.pairingPanelOffsetY = Math.max(-verticalLimit,
      Math.min(verticalLimit, this.pairingPanelDragStartY + offsetY));
  }

  private clampPairingPanelOffset(): void {
    const horizontalLimit = Math.max(0,
      (this.layoutViewportWidth - this.pairingPanelWidth()) / 2 - 12);
    const verticalLimit = Math.max(0,
      (this.layoutViewportHeight - this.pairingPanelHeight) / 2 - 12);
    this.pairingPanelOffsetX = Math.max(-horizontalLimit,
      Math.min(horizontalLimit, this.pairingPanelOffsetX));
    this.pairingPanelOffsetY = Math.max(-verticalLimit,
      Math.min(verticalLimit, this.pairingPanelOffsetY));
  }

  private startCodexAutoRefresh(): void {
    if (this.codexAutoRefreshTimer >= 0) {
      return;
    }
    this.codexRelativeTimeNow = Date.now();
    this.codexReconcileTick = 0;
    this.codexAutoRefreshTimer = setInterval(() => {
      // Date.now() alone is not reactive in ArkUI. Advance State so relative
      // task times are recomputed while the Codex task list is visible.
      this.codexRelativeTimeNow = Date.now();
      if (!this.isConnected || this.mainSection !== 'codex' || remoteInputClient.checkingGateway?.() ||
        (this.activeConnectionTransport === 'gateway' && !this.selectedGatewayDeviceOnline())) {
        return;
      }
      this.codexReconcileTick = this.codexReconcileTick % 24 + 1;
      const tick = this.codexReconcileTick;
      const active = this.selectedCodexStatus === 'active' || !!this.selectedCodexActiveTurnId;
      const visible = this.taskEngine === 'codex' && !this.codexNewTaskMode &&
        (this.isCodexConversationOpen || this.showInlineStudio());
      const goal = visible && this.selectedCodexGoal.goalId.length > 0;
      const foreground = this.readingForeground !== false;
      const healthy = visible && !this.codexOpeningRecentWindow && !this.codexDetailRetryCount &&
        remoteInputClient.canResumeCodexThread?.(this.selectedCodexTaskId) === true;
      const recentPush = this.codexRelativeTimeNow - this.codexLastLiveUpdate < 15000;
      // Metrics expire after 18 s. Skip hidden charts; keep the active one live.
      if (foreground && (active || tick % 2 === 0 || !this.codexMetricsReceivedAt)) {
        void this.refreshCodexMetrics?.();
      }
      // Preserve legacy repair cadence when the cursor/watch is uncertain.
      // Goals have independent state and cannot rely on text replay alone.
      const quiet = this.codexLastLiveUpdate > 0 && this.codexRelativeTimeNow - this.codexLastLiveUpdate >= 300000;
      const interval = healthy && !active && !goal && !this.useTwoPaneCodexLayout() ? (quiet ? 24 : 12) : 6;
      if (tick % interval !== 0) {
        if (goal && (!healthy || tick % 3 === 0)) {
          this.requestSelectedCodexThread();
        }
        return;
      }
      // Still force a full safety check at 120 s and when an active task goes quiet.
      this.refreshCodexAutomatically(healthy && !goal && tick !== 24 && (!active || recentPush));
    }, 5000);
  }

  private stopCodexAutoRefresh(): void {
    if (this.codexAutoRefreshTimer < 0) {
      return;
    }
    clearInterval(this.codexAutoRefreshTimer);
    this.codexAutoRefreshTimer = -1;
  }

  private codexMetricsComputerKey(): string {
    return this.activeConnectionTransport + ':' + (this.selectedGatewayDevice()?.deviceId ?? '');
  }

  private visibleCodexMetrics(forTask: boolean): CodexMetrics {
    if (!this.isConnected || this.codexMetricsReceivedAt <= 0 ||
      this.codexMetricsScope !== this.codexMetricsComputerKey() ||
      this.codexRelativeTimeNow - this.codexMetricsReceivedAt > 18000 ||
      (forTask && this.codexMetrics.threadId !== this.selectedCodexTaskId)) return new CodexMetrics();
    return this.codexMetrics;
  }

  private nativeEditRevision: number = 0;

  private nativeTurnDraft(): NativeTurnDraft {
    const computer = remoteInputClient.bridgeComputerKey();
    return this.nativeTurnDrafts.find((entry: NativeTurnDraft): boolean =>
      entry.threadId === this.selectedCodexTaskId && entry.computer === computer) ?? new NativeTurnDraft();
  }

  private updateNativeTurnDraft(computer: string, thread: string, selection?: NativeSelection): boolean {
    if (this.nativeDraftsLoading || !computer || !thread || thread !== this.selectedCodexTaskId ||
      computer !== remoteInputClient.bridgeComputerKey()) return false;
    const others = this.nativeTurnDrafts.filter((entry: NativeTurnDraft): boolean =>
      entry.computer !== computer || entry.threadId !== thread);
    if (selection) {
      if (others.length >= 32) return false;
      const draft = new NativeTurnDraft();
      draft.computer = computer;
      draft.threadId = thread;
      draft.model = selection.model;
      draft.effort = selection.effort;
      draft.serviceTier = selection.serviceTier;
      others.push(draft);
    }
    this.nativeTurnDrafts = others;
    if (!selection && this.codexComposerFeedbackThreadId === thread &&
      this.codexComposerFeedback.startsWith('下一轮预选待生效')) {
      this.setCodexComposerFeedback(thread, '预选已核对，草稿已保留，请手动发送');
    }
    codexUiStateStore.saveNativeDrafts(this.getContext(), JSON.stringify(others)).catch((): void => {
      this.setCodexComposerFeedback(thread, '预选未能保存到手机，重新打开后请先核对设置', true);
    });
    return true;
  }

  private nativeSendBlocked(): boolean {
    if (this.nativeDraftsLoading || !remoteInputClient.bridgeComputerKey()) {
      this.setCodexComposerFeedback(this.selectedCodexTaskId, '正在恢复下一轮预选，请稍后发送');
      return true;
    }
    if (!this.nativeTurnDraft().model) return false;
    this.setCodexComposerFeedback(this.selectedCodexTaskId,
      '下一轮预选待生效，请先核对应用或选择跟随电脑。未发送，草稿已保留', true);
    this.nativeReviewRequest++;
    return true;
  }

  private nativeSettingsApplied(result: NativeSettingsView): void {
    if (!this.isConnected || !result.applied || result.queueId || result.threadId !== this.selectedCodexTaskId) return;
    this.nativeEditRevision++;
    const metrics = this.visibleCodexMetrics(true);
    metrics.threadId = result.threadId;
    metrics.model = result.model;
    metrics.effort = result.effort;
    metrics.speedTier = nativeSpeedKey(result.serviceTier);
    metrics.settingsSource = result.temporary ? 'saved' : 'daemon';
    this.codexMetrics = metrics;
    this.codexMetricsScope = this.codexMetricsComputerKey();
    this.codexMetricsReceivedAt = Date.now();
  }

  private async refreshCodexMetrics(): Promise<void> {
    if (!this.isConnected || this.mainSection !== 'codex' ||
      (this.activeConnectionTransport === 'gateway' && !this.selectedGatewayDeviceOnline())) return;
    const computerKey = this.codexMetricsComputerKey();
    const threadId = !this.codexNewTaskMode && (this.isCodexConversationOpen || this.showInlineStudio()) ?
      this.selectedCodexTaskId : '';
    const queueSettings = threadId.length > 0 && this.codexDeliveryMode === 'native_queue';
    const editRevision = this.nativeEditRevision;
    const metrics = await remoteInputClient.requestCodexMetrics(threadId, queueSettings);
    if (editRevision !== this.nativeEditRevision) return;
    if (!metrics || metrics.threadId !== threadId || !this.isConnected || this.mainSection !== 'codex' ||
      computerKey !== this.codexMetricsComputerKey() || (threadId.length > 0 && threadId !== this.selectedCodexTaskId)) return;
    this.codexMetrics = metrics;
    this.codexMetricsScope = computerKey;
    this.codexMetricsReceivedAt = Date.now();
  }

  private resumeCodexLanReads(): void {
    // A promoted probe doesn't emit a disconnected state. The old socket's
    // reads are already retired; release their UI guards as well. The normal
    // reconnect handler below will request the current window exactly once.
    if (this.codexDetailRequestPending || this.codexDetailRetryTimer >= 0) {
      this.clearCodexDetailTimers();
      this.codexDetailRetryCount = 0;
      this.codexDetailLoading = false;
      this.codexLoading = false;
    }
    const current = this.mainSection === 'codex' && !this.codexComputerSwitching &&
      this.shouldPollSelectedCodexDetail();
    if (this.codexHistoryLoadingOlder && this.codexHistoryRequestId) {
      const visited = this.codexHistoryRequestedCursors;
      const cursor = visited[visited.length - 1];
      if (current && cursor && Date.now() < this.codexHistoryDeadline) {
        remoteInputClient.cancelCodexThreadRead(this.codexHistoryRequestId);
        this.codexHistoryRequestedCursors = visited.slice(0, -1);
        // Retry only this unfinished page, retaining the buffered text, scroll
        // anchor and original deadline instead of starting a second pagination.
        this.requestOlderCodexHistoryPage(cursor);
      } else if (!this.commitPartialCodexHistory()) {
        this.clearCodexHistoryRequest();
      }
    }
    if (this.codexResourceRequestId) {
      if (current && this.codexResourceRequestThreadId === this.selectedCodexTaskId &&
        this.codexResourceDownloadingId) {
        remoteInputClient.cancelCodexResource(this.codexResourceRequestId);
        this.requestCurrentCodexResource();
      } else {
        this.clearCodexResourceRequest();
      }
    }
  }

  private shouldPollSelectedCodexDetail(): boolean {
    if (this.taskEngine === 'deepseek' || this.codexNewTaskMode || this.selectedCodexTaskId.length === 0) {
      return false;
    }
    return this.isCodexConversationOpen || this.showInlineStudio() || this.selectedCodexStatus === 'active' ||
      this.selectedCodexActiveTurnId.length > 0 ||
      this.pendingCodexThreadId === this.selectedCodexTaskId;
  }

  private async refreshCodexAutomatically(resumeContent: boolean = false): Promise<void> {
    if (this.codexAutoRefreshInFlight || !this.isConnected || this.mainSection !== 'codex') {
      return;
    }
    this.codexAutoRefreshInFlight = true;
    try {
      // Capture the visible task now. The client paces both requests and
      // retires stale IDs on navigation; a catalog callback must not gate it.
      const reads: Promise<void | boolean>[] = [];
      if (!this.codexDetailRequestPending && !this.codexDetailLoading && this.shouldPollSelectedCodexDetail()) {
        reads.push(this.requestSelectedCodexThread(false, resumeContent));
      }
      reads.push(remoteInputClient.requestCodexSnapshot(this.showArchivedCodexTasks));
      await Promise.all(reads);
    } finally {
      this.codexAutoRefreshInFlight = false;
    }
  }

  private async requestSelectedCodexThread(force: boolean = false, resumeContent: boolean = false): Promise<void> {
    const threadId = this.selectedCodexTaskId;
    if (!this.isConnected || this.mainSection !== 'codex' || this.taskEngine === 'deepseek' ||
      this.codexNewTaskMode || threadId.length === 0) {
      return;
    }
    if (this.activeConnectionTransport === 'gateway' && !this.selectedGatewayDeviceOnline()) {
      // Opening a cached conversation offline changes the next subscription,
      // not the send queue. Presence will read this exact window on return.
      remoteInputClient.watchCodexThread(threadId).catch((): boolean => false);
      this.codexDetailLoading = false;
      this.codexLoading = false;
      return;
    }
    if (this.codexDetailRequestPending || (!force && this.codexDetailLoading)) {
      return;
    }
    if (this.codexDetailRetryTimer >= 0) {
      clearTimeout(this.codexDetailRetryTimer);
      this.codexDetailRetryTimer = -1;
    }
    this.codexFirstPreview = '';
    this.codexDetailLoading = this.selectedCodexMessages.length === 0;
    this.codexLoading = true;
    const requestToken = ++this.codexDetailRequestToken;
    const requestId = remoteInputClient.createRequestId();
    this.codexDetailRequestPending = true;
    this.codexDetailPendingRequestId = requestId;
    this.clearCodexDetailWatchdog();
    const expire = (): void => {
      if (requestToken !== this.codexDetailRequestToken ||
        threadId !== this.selectedCodexTaskId || !this.codexDetailRequestPending ||
        this.codexDetailPendingRequestId !== requestId) {
        return;
      }
      if (this.codexLocalPreviewId === requestId) {
        this.codexLocalPreviewId = '';
        this.codexDetailWatchdogTimer = setTimeout(expire, 22000);
        return;
      }
      this.codexDetailWatchdogTimer = -1;
      remoteInputClient.cancelCodexThreadRead(requestId);
      this.codexDetailRequestPending = false;
      this.codexDetailPendingRequestId = '';
      this.codexDetailLoading = false;
      this.codexLoading = false;
      this.codexDetailSyncNotice = '电脑读取较慢，保留已加载内容';
      this.scheduleCodexDetailRetry(threadId, 500);
    };
    this.codexDetailWatchdogTimer = setTimeout(expire, 12000);
    // Replaying deltas alone cannot replace an unconfirmed local opening cache.
    const requested = await remoteInputClient.requestCodexThread(threadId, '', 15, requestId,
      resumeContent && !this.codexOpeningRecentWindow, this.codexOpeningRecentWindow && this.codexDetailLoading);
    if (!requested && requestToken === this.codexDetailRequestToken &&
      this.selectedCodexTaskId === threadId &&
      this.codexDetailPendingRequestId === requestId) {
      this.clearCodexDetailWatchdog();
      this.codexDetailRequestPending = false;
      this.codexDetailPendingRequestId = '';
      this.codexDetailLoading = false;
      this.codexLoading = false;
      this.scheduleCodexDetailRetry(threadId, 300);
    }
  }

  private scheduleCodexDetailRetry(threadId: string, delayMs: number, resumeContent: boolean = false): void {
    if (threadId.length === 0 || threadId !== this.selectedCodexTaskId ||
      this.mainSection !== 'codex' || !this.isConnected || this.taskEngine === 'deepseek' ||
      this.codexNewTaskMode || this.codexDetailRetryTimer >= 0) {
      return;
    }
    if (this.codexDetailRetryCount >= 3) {
      this.codexDetailSyncNotice = '暂未同步到最新内容，请刷新任务';
      return;
    }
    this.codexDetailRetryCount += 1;
    const timer = setTimeout(() => {
      if (this.codexDetailRetryTimer !== timer) return;
      this.codexDetailRetryTimer = -1;
      if (threadId === this.selectedCodexTaskId && this.mainSection === 'codex' &&
        this.taskEngine !== 'deepseek' && !this.codexNewTaskMode && this.isConnected) {
        this.codexDetailSyncNotice = '正在补读对话…';
        this.requestSelectedCodexThread(true, resumeContent);
      }
    }, delayMs);
    this.codexDetailRetryTimer = timer;
  }

  private clearCodexDetailWatchdog(): void {
    this.codexLocalPreviewId = '';
    if (this.codexDetailWatchdogTimer >= 0) {
      clearTimeout(this.codexDetailWatchdogTimer);
      this.codexDetailWatchdogTimer = -1;
    }
  }

  private measureCodexVisible(preview: boolean): void {
    if (!this.codexOpenStartedAt || (preview && this.codexPreviewMeasured) ||
      this.codexNewTaskMode || this.taskEngine === 'deepseek' || this.mainSection !== 'codex') return;
    const elapsed = Date.now() - this.codexOpenStartedAt;
    if (preview) this.codexPreviewMeasured = true;
    else this.codexOpenStartedAt = 0;
    remoteInputClient.recordCodexVisible(elapsed, preview);
  }

  private clearCodexDetailTimers(): void {
    this.codexFirstPreview = '';
    if (this.codexDetailPendingRequestId) remoteInputClient.cancelCodexThreadRead(this.codexDetailPendingRequestId);
    this.clearCodexDetailWatchdog();
    if (this.codexDetailRetryTimer >= 0) {
      clearTimeout(this.codexDetailRetryTimer);
      this.codexDetailRetryTimer = -1;
    }
    this.codexDetailRequestPending = false;
    this.codexDetailPendingRequestId = '';
    this.codexDetailSyncNotice = '';
    this.codexDetailRequestToken += 1;
  }

  private editVoiceDraft(value: string): void {
    // Clearing and entering the same text again creates a new draft too.
    if (value !== this.draft) this.pendingDraftText = '';
    this.draft = value;
  }

  private finishDraftSend(): void {
    if (this.pendingDraftTimer >= 0) clearTimeout(this.pendingDraftTimer);
    this.pendingDraftTimer = -1;
    this.pendingDraftSendId = '';
    this.pendingDraftText = '';
  }

  private async sendDraft(): Promise<void> {
    if (this.pendingDraftSendId || !this.draft.trim()) return;
    const requestId = remoteInputClient.createRequestId();
    this.pendingDraftSendId = requestId;
    this.pendingDraftText = this.draft;
    this.pendingDraftTimer = setTimeout((): void => {
      if (this.pendingDraftSendId !== requestId) return;
      this.finishDraftSend();
      remoteInputClient.stopPendingGatewayRetry(requestId);
      this.statusText = '未收到回执，请先核对电脑上的输入内容，避免重复发送。';
      this.statusIsError = true;
    }, 15000);
    const sent = await remoteInputClient.sendText(this.pendingDraftText, this.submitMode, requestId)
      .catch((): boolean => false);
    if (this.pendingDraftSendId !== requestId) return;
    if (sent) {
      this.statusText = '已发送，等待电脑确认…';
      this.statusIsError = false;
    } else {
      this.finishDraftSend();
      this.statusText = '发送未确认，请检查连接和电脑上的输入内容。';
      this.statusIsError = true;
    }
  }

  private async refreshCodex(): Promise<void> {
    if (this.isConnected && this.activeConnectionTransport === 'gateway' && !this.selectedGatewayDeviceOnline()) {
      this.codexLoading = false;
      this.codexInitialSyncPending = false;
      this.codexError = '电脑离线，重新上线后将自动同步';
      return;
    }
    if (!this.isConnected) {
      this.codexAvailable = false;
      this.codexError = '请先连接电脑';
      return;
    }
    this.codexLoading = true;
    await remoteInputClient.requestCodexSnapshot(this.showArchivedCodexTasks);
    await remoteInputClient.requestCodexQueueSnapshot();
    void this.refreshCodexMetrics?.();
  }

  private async selectCodexTask(threadId: string, pendingText: string = '',
    pendingImage: string = ''): Promise<void> {
    this.queueEditing = undefined;
    this.resetChatMessageMenu();
    this.resetCodexCommandArchive?.();
    this.codexViewerFollowThread = '';
    this.closeCodexFilePanel();
    this.closeCodexChatViewer();
    this.resetCodexComposerMotion();
    this.clearCodexResourceRequest();
    this.closeCodexVisualization();
    this.codexDesktopStreamText = '';
    remoteInputClient.setDesktopStreaming(this.codexDeliveryMode === 'cdp' &&
      (this.isCodexConversationOpen || this.useTwoPaneCodexLayout()));
    this.codexGoalEditing = false;
    this.codexGoalFeedback = '';
    this.pauseCodexChatFollowing();
    this.clearCodexDetailTimers();
    this.clearCodexHistoryRequest();
    this.codexHistoryTopVisible = false;
    this.codexDetailRetryCount = 0;
    this.codexContextRepair.reset();
    const previousThreadId = this.selectedCodexTaskId;
    if (previousThreadId.length > 0 && this.codexHistoryReady) this.currentCodexUiState();
    if (previousThreadId.length > 0 && this.selectedCodexStatus !== 'notLoaded') {
      this.rememberCodexTaskStatus(previousThreadId, this.selectedCodexStatus);
    }
    if (previousThreadId.length > 0) {
      this.codexUnreadCounts[previousThreadId] = this.codexUnreadMessages;
    }
    this.switchCodexDraft('thread:' + threadId);
    this.codexNewTaskMode = false;
    this.selectedCodexTaskId = threadId;
    this.codexChatUserBrowsing = false;
    this.codexOpenStartedAt = Date.now();
    this.codexPreviewMeasured = false;
    this.codexLastLiveUpdate = Date.now();
    this.codexChatAwayFromEnd = false;
    this.codexLastVisibleSlot = -1;
    this.codexFirstVisibleSlot = 0;
    this.prepareSelectedCodexTask(threadId);
    this.selectedCodexGoal = new CodexGoal();
    this.codexGoalExpanded = false;
    this.selectedCodexMessages = [];
    this.codexExpandedTurnItemIds = [];
    this.codexFocusExpandedTurnItemIds = [];
    this.codexExpandedActivityIds = [];
    this.codexExpandedArtifactKeys = [];
    this.codexFrozenTurnGroups = new Map<string, string>();
    this.selectedCodexActiveTurnId = '';
    this.codexHistoryHasMore = false;
    this.codexHistoryLoadingOlder = false;
    this.codexHistoryReady = false;
    this.codexOpeningRecentWindow = true;
    this.selectedCodexTimelineVersion = 0;
    this.codexTimelineCacheLegacy = false;
    this.codexHistoryExhausted = false;
    this.codexHistoryCursor = '';
    this.codexChatPinnedToBottom = true;
    this.codexUnreadMessages = this.codexUnreadCounts[threadId] ?? 0;
    if (pendingText.length > 0 || pendingImage.length > 0) {
      this.appendPendingCodexMessage(pendingText, pendingImage);
    }
    this.reconcileSelectedCodexQueueMessages();
    this.codexDetailVersion += 1;
    this.codexDetailLoading = false;
    this.codexLoading = false;
    this.showCachedCodexThread(threadId, this.codexThreadCaches[threadId] ?? '');
    this.scheduleCodexUiStateSave();
    // Opening a task also covers the two-pane view and notification navigation.
    // Arm only after restoring the cache, before the normal live detail request.
    this.armCodexPredictionCheck(false);
    await this.requestSelectedCodexThread(true);
    void this.refreshCodexMetrics?.();
  }

  private async sendCodexCommand(submitMode: string): Promise<void> {
    if (this.codexPredictionEnabled) this.clearCodexPrediction();
    if (this.selectedCodexTaskId.length === 0 || this.codexImagePicking || this.codexComputerSwitching) {
      return;
    }
    if (this.receiptReadFailed && this.codexDeliveryMode === 'native_queue') {
      this.setCodexComposerFeedback(this.selectedCodexTaskId, '无法读取本机回执，未发送。请检查存储并重新打开 Starly', true);
      return;
    }
    const restored = Array.from(this.pendingCodexSends.values()).find((send: PendingCodexSend): boolean =>
      send.restored && send.threadId === this.selectedCodexTaskId);
    if (restored) {
      this.setCodexComposerFeedback(restored.threadId, restored.retryable ?
        '上次发送尚无回执，请核对后再发。当前草稿已保留' : '正在核对上次发送的指令，当前草稿已保留', restored.retryable);
      void remoteInputClient.requestCodexQueueReceipt(restored.threadId, restored.requestId);
      return;
    }
    if (this.codexImages.length > 0 && this.codexImagePeerOffline()) {
      this.setCodexComposerFeedback(this.selectedCodexTaskId, '电脑离线，附件尚未提交，草稿已保留', true);
      return;
    }
    if (this.codexDeliveryMode === 'native_queue' && this.codexImages.length > 0 && !this.nativeQueueImages) {
      this.statusText = '电脑未确认支持原生队列发图，请更新 PC Bridge 或切换发送模式，草稿已保留';
      this.statusIsError = true;
      this.setCodexComposerFeedback(this.selectedCodexTaskId, this.statusText, true);
      return;
    }
    const staged = this.codexImages.length ? this.imageUploads.references(this.codexImages) : [];
    if (staged === undefined) {
      this.setCodexComposerFeedback(this.selectedCodexTaskId, '请等待附件上传完成，或重试失败的附件', true);
      return;
    }
    let pending = this.pendingCodexComposerDraft();
    if (pending !== undefined && !pending.retryable) {
      this.focusCodexSendFeedback(pending);
      this.setCodexComposerFeedback(pending.threadId, '这条指令正在等待电脑确认，未重复发送');
      return;
    }
    if (!this.isConnected) {
      this.setCodexComposerFeedback(this.selectedCodexTaskId, '电脑未连接，草稿已保留', true);
      return;
    }
    if (pending?.deliveryMode === 'native_queue') {
      // A missing transport ACK cannot authorize another native submission.
      // Explicitly unsent writes are removed below; an ACK may still arrive.
      this.focusCodexSendFeedback(pending);
      this.setCodexComposerFeedback(pending.threadId, '未收到电脑回执，已请求核对原指令，不会重发。草稿已保留', true);
      void remoteInputClient.requestCodexQueueReceipt(pending.threadId, pending.requestId);
      return;
    }
    if (this.codexDeliveryMode === 'native_queue' && this.nativeSendBlocked()) return;
    if (pending !== undefined && Date.now() - pending.startedAt > 60 * 60 * 1000) {
      this.setCodexComposerFeedback(pending.threadId, '原指令的发送结果长期未确认，请先核对电脑任务记录', true);
      return;
    }
    if (pending === undefined) {
      // Timed out requests keep their IDs for explicit retries, not a slot in
      // the transport. Bound retained drafts independently of in-flight sends.
      const outstanding = Array.from(this.pendingCodexSends.values());
      if (outstanding.filter((item: PendingCodexSend): boolean => !item.retryable).length >= 32) {
        this.setCodexComposerFeedback(this.selectedCodexTaskId, '正在提交的指令较多，请稍后再试', true);
        return;
      }
      const retainedImageSize = this.codexImages.length > 0 ? outstanding.reduce(
        (sum: number, item: PendingCodexSend): number => sum +
          item.images.reduce((size: number, image: CodexComposerImage): number => size + image.data.length, 0), 0) : 0;
      if (outstanding.length >= 128 || (retainedImageSize > 0 && retainedImageSize +
        this.codexImages.reduce((size: number, image: CodexComposerImage): number => size + image.data.length, 0) >
          32 * 1024 * 1024)) {
        this.setCodexComposerFeedback(this.selectedCodexTaskId, '待核对草稿已达上限，请先核对之前的提交', true, true);
        return;
      }
      pending = new PendingCodexSend();
      pending.requestId = remoteInputClient.createRequestId();
      pending.threadId = this.selectedCodexTaskId;
      pending.text = this.codexCommand.trim();
      pending.images = this.codexImages.slice();
      pending.submitMode = submitMode;
      pending.model = this.selectedCodexModel;
      pending.effort = this.selectedCodexEffort;
      pending.permissionMode = this.codexPermissionMode;
      pending.serviceTier = this.selectedCodexServiceTier;
      pending.deliveryMode = this.codexDeliveryMode;
      pending.startedAt = Date.now();
      this.pendingCodexSends.set(pending.requestId, pending);
    } else {
      // Explicit retry: preserve the request ID, but bind the receipt to
      // the selection the user actually chose for this attempt.
      pending.images = this.codexImages.slice();
    }
    const requestId = pending.requestId;
    const attempt = ++pending.attempt;
    pending.awaitingAck = false;
    pending.onlineMs = 0;
    pending.sampleAt = -1;
    pending.retryable = false;
    pending.failureReason = '';
    pending.verificationRequested = false;
    this.focusCodexSendFeedback(pending);
    this.setCodexComposerFeedback(pending.threadId, pending.images.length && !staged.length ?
      '正在上传 ' + pending.images.length + ' 张图片，等待电脑确认…' : '正在提交，等待电脑确认…');
    this.islandDetails = '';
    this.submitFlow?.begin(pending.threadId, requestId, pending.images.length > 0 && !staged.length);
    let sent = false;
    if (pending.deliveryMode === 'native_queue') {
      // Publish the local guard before yielding. If storage fails there is
      // no recoverable identity, so don't cross the transport boundary.
      const computer = this.codexUiComputerKey;
      const saved = await this.saveOpenCodexReceipts();
      if (this.pendingCodexSends.get(requestId) !== pending || computer !== this.codexUiComputerKey) return;
      if (!saved || !this.isConnected) {
        this.clearPendingCodexAcknowledgement(requestId);
        if (!pending.feedbackSuperseded) this.setCodexComposerFeedback(pending.threadId, saved ?
          '电脑已断开，未发送，草稿已保留' : '本机回执记录未保存，未发送，请检查存储空间', true);
        return;
      }
    }
    if (attempt === 1) remoteInputClient.trackUnsentCommand?.(requestId);
    try {
      sent = pending.images.length > 0 ?
        await remoteInputClient.sendImageToCodex(
          pending.threadId, pending.text, pending.images.map((image: CodexComposerImage): string => image.data),
          'image/jpeg', pending.submitMode,
          pending.model, pending.effort, pending.permissionMode, pending.serviceTier, pending.deliveryMode, requestId, staged) :
        await remoteInputClient.sendToCodex(
          pending.threadId, pending.text, pending.submitMode, pending.model, pending.effort,
          pending.permissionMode, pending.serviceTier, pending.deliveryMode, requestId);
    } catch (_error) {
      // No transport result is proof of non-delivery. Keep the original ID.
    }
    const unsent = attempt === 1 && remoteInputClient.takeUnsentCommand?.(requestId);
    if (this.pendingCodexSends.get(requestId) !== pending || pending.attempt !== attempt) return;
    if (!sent && unsent) {
      this.clearPendingCodexAcknowledgement(requestId);
      if (!pending.feedbackSuperseded) {
        const reason = pending.failureReason;
        this.setCodexComposerFeedback(pending.threadId, reason ?
          reason + '。指令尚未提交，草稿已保留' : '指令尚未提交，草稿已保留，请检查连接', true);
      }
      return;
    }
    if (pending.retryable) return;
    if (!sent && pending.deliveryMode !== 'native_queue') {
      this.markCodexSendRetryable(requestId, '未确认提交成功，请检查连接');
      return;
    }
    pending.awaitingAck = true;
    if (!sent && !pending.feedbackSuperseded) {
      this.setCodexComposerFeedback(pending.threadId, '未确认提交成功，正在核对原指令，不会重发');
    }
    if (!this.codexNewTaskMode && this.selectedCodexTaskId === pending.threadId) {
      const localId = `local-${requestId}`;
      if (this.selectedCodexMessages.some((message: CodexMessage): boolean => message.id === localId)) {
        this.updatePendingCodexMessage(requestId, 'sending');
      } else {
        const fileNames = pending.images.filter((image: CodexComposerImage): boolean => !!image.fileName)
          .map((image: CodexComposerImage): string => image.fileName).join('、');
        this.appendPendingCodexMessage(pending.text || fileNames,
          pending.images.filter((image: CodexComposerImage): boolean => !image.fileName)
            .map((image: CodexComposerImage): string => image.uri), requestId);
      }
    }
    this.scheduleCodexAcknowledgementCheck(requestId, pending.threadId);
  }

  private async createCodexTask(): Promise<void> {
    if (this.pendingCodexCreateId.length > 0 || this.selectedCodexCwd.length === 0 || this.codexImagePicking ||
      this.codexCommand.trim().length === 0) {
      return;
    }
    if (this.codexImages.length > 0 && this.codexImagePeerOffline()) {
      this.codexCreateFeedback('电脑离线，附件尚未提交，草稿已保留', true);
      return;
    }
    const staged = this.codexImages.length ? this.imageUploads.references(this.codexImages) : [];
    if (staged === undefined) {
      this.codexCreateFeedback('请等待附件上传完成，或重试失败的附件', true);
      return;
    }
    const requestId = remoteInputClient.createRequestId();
    this.pendingCodexCreateId = requestId;
    this.pendingCodexCreateText = this.codexCommand.trim();
    this.pendingCodexCreateKey = this.codexDraftKey;
    this.pendingCodexCreateImages = this.codexImages.slice();
    this.codexCreateFeedback('正在创建任务，等待电脑确认…', false);
    this.submitFlow?.begin('', requestId);
    // Allow image transfer and thread/turn startup. A lost receipt cannot
    // block future drafts indefinitely, and creation is never auto-retried.
    this.pendingCodexCreateTimer = setTimeout((): void => {
      if (this.pendingCodexCreateId !== requestId) return;
      this.finishCodexCreate();
      this.codexCreateFeedback('未收到创建回执，请先检查任务列表，避免重复创建。', true);
      if (this.isConnected) remoteInputClient.requestCodexSnapshot();
    }, 120000);
    const sent = await remoteInputClient.createCodexTask(
      this.selectedCodexCwd, this.codexCommand, this.selectedCodexModel,
      this.selectedCodexEffort, this.codexPermissionMode, this.selectedCodexServiceTier,
      this.pendingCodexCreateImages.map((image: CodexComposerImage): string => image.data),
      'image/jpeg', 'background', requestId, staged)
      .catch((): boolean => false);
    if (!sent && this.pendingCodexCreateId === requestId) {
      this.finishCodexCreate();
      this.codexCreateFeedback('创建结果未确认，请检查任务列表。草稿已保留。', true);
    }
  }

  private finishCodexCreate(): void {
    if (this.pendingCodexCreateImages?.length) this.imageUploads.invalidate(this.pendingCodexCreateImages);
    if (this.pendingCodexCreateTimer >= 0) clearTimeout(this.pendingCodexCreateTimer);
    this.pendingCodexCreateTimer = -1;
    this.pendingCodexCreateId = '';
    this.pendingCodexCreateText = '';
    this.pendingCodexCreateKey = '';
    this.pendingCodexCreateImages = [];
  }

  private codexCreateFeedback(message: string, error: boolean): void {
    this.statusText = message;
    this.statusIsError = error;
    if (!this.codexNewTaskMode) return;
    if (error) this.submitFlow?.reset();
    this.codexComposerFeedbackThreadId = '';
    this.codexComposerFeedback = message;
    this.codexComposerFeedbackError = error;
  }

  private handleCreatedCodexTask(threadId: string, requestId: string): void {
    if (threadId.length === 0 || requestId.length === 0 || requestId !== this.pendingCodexCreateId) return;
    const unchanged = this.codexDraftKey === this.pendingCodexCreateKey &&
      this.codexCommand.trim() === this.pendingCodexCreateText &&
      CodexComposerDraft.sameSelection(this.codexImages, this.pendingCodexCreateImages) && !this.codexImagePicking;
    this.codexDrafts.acknowledge(this.pendingCodexCreateKey, this.pendingCodexCreateText, this.pendingCodexCreateImages);
    this.finishCodexCreate();
    const shouldOpen = unchanged && this.codexNewTaskMode && this.isCodexConversationOpen;
    if (unchanged) {
      this.codexCommand = '';
      this.clearCodexImage();
    }
    if (shouldOpen) {
      const creating = this.submitNotice;
      this.codexNewTaskMode = false;
      this.pendingCodexThreadId = threadId;
      // Canonical history supplies the user item. No extra local echo or timer.
      this.selectCodexTask(threadId);
      this.submitFlow?.created(creating, requestId, threadId);
    } else {
      this.submitFlow?.receipt('', requestId, 'created');
    }
    this.codexCreateFeedback('新 Codex 任务已创建', false);
    if (this.codexNewTaskMode && this.submitNotice?.request === requestId) this.codexComposerFeedback = '';
    remoteInputClient.requestCodexSnapshot();
  }

  private retryComposerImage(image: CodexComposerImage): void {
    if (!remoteInputClient.canStageImages() || (!this.codexNewTaskMode &&
      this.codexDeliveryMode === 'native_queue' && !this.nativeQueueImages)) {
      const reason = !remoteInputClient.canStageImages() ? '请确认已连接支持预上传的新版电脑端' : '请先切换到支持图片的发送模式';
      if (this.codexNewTaskMode) this.codexCreateFeedback(reason, true);
      else this.setCodexComposerFeedback(this.selectedCodexTaskId, reason, true);
      return;
    }
    this.imageUploads.start(this.codexImages);
    this.imageUploads.retry(image);
  }

  private removeCodexImage(uri: string): void {
    ++this.codexImageGeneration;
    this.codexImagePicking = false;
    const removed = this.codexImages.filter((image: CodexComposerImage): boolean => image.uri === uri);
    this.getUIContext().animateTo(codexFoldTiming(), () => {
      this.codexImages = this.codexImages.filter((image: CodexComposerImage): boolean => image.uri !== uri);
    });
    this.imageUploads.remove(removed);
  }

  private async chooseCodexImage(shared: string[] = [], documents: boolean = false): Promise<void> {
    const remaining = CODEX_IMAGE_LIMIT - this.codexImages.length;
    if (!this.isConnected || this.codexImagePicking || remaining <= 0) return;
    const generation = ++this.codexImageGeneration;
    this.codexImagePicking = true;
    let failure = '所选附件无法读取，请重新选择';
    try {
      const uris = shared.length ? shared : documents ? await imageTransferService.pickFiles(remaining) :
        await imageTransferService.pickImages(remaining, remoteInputClient.canStageFiles());
      if (generation !== this.codexImageGeneration || !uris.length) return;
      // Stage the selection as a whole; never leave a partially encoded batch in the editor.
      const selection = this.codexImages.slice();
      let total = selection.reduce((sum: number, image: CodexComposerImage): number =>
        sum + (image.fileName ? 0 : image.size), 0);
      for (const uri of uris) {
        if (selection.some((image: CodexComposerImage): boolean => image.uri === uri)) continue;
        if (selection.length >= CODEX_IMAGE_LIMIT) {
          failure = '每条消息最多添加 ' + CODEX_IMAGE_LIMIT + ' 个附件';
          throw new Error(failure);
        }
        if (documents || /\.(mp4|mov|m4v|webm|mkv|avi|3gp)(?:[?#]|$)/i.test(uri)) {
          if (!remoteInputClient.canStageFiles()) {
            failure = '视频和文件需要已核验的新版 PC Bridge';
            throw new Error(failure);
          }
          try {
            const file = await imageTransferService.prepareFile(uri, remoteInputClient.fileUploadLimit());
            if (generation !== this.codexImageGeneration) return;
            selection.push(file);
          } catch (error) {
            failure = (error as Error).message || failure;
            throw new Error(failure);
          }
          continue;
        }
        const encoded = await imageTransferService.encodeImage(uri);
        if (generation !== this.codexImageGeneration || (shared.length && shared !== this.sharedUris)) return;
        total += encoded.byteLength;
        if (total > CODEX_IMAGE_BYTES) {
          failure = '压缩后合计超过 12 MB，请减少本次选图数量';
          throw new Error(failure);
        }
        selection.push(new CodexComposerImage(uri, encoded.dataUrl, encoded.byteLength));
      }
      if (selection.length === this.codexImages.length) {
        failure = '所选附件已添加';
        throw new Error(failure);
      }
      this.getUIContext().animateTo(codexFoldTiming(), () => { this.codexImages = selection; });
      if (this.codexNewTaskMode || this.codexDeliveryMode !== 'native_queue' || this.nativeQueueImages) {
        this.imageUploads.start(selection);
      }
      this.refreshImageProgress();
      if (shared.length && this.sharedUris === shared) sharedImageInbox.dismiss();
      this.statusText = '已添加 ' + selection.length + ' 个附件';
      this.statusIsError = false;
    } catch (_error) {
      if (generation !== this.codexImageGeneration) return;
      if (this.codexNewTaskMode) this.codexCreateFeedback(failure, true);
      else this.setCodexComposerFeedback(this.selectedCodexTaskId, failure, true);
    } finally {
      if (generation === this.codexImageGeneration) this.codexImagePicking = false;
    }
  }

  private async stopCodexTask(): Promise<void> {
    if (this.selectedCodexActiveTurnId.length === 0) {
      return;
    }
    await remoteInputClient.interruptCodex(
      this.selectedCodexTaskId, this.selectedCodexActiveTurnId);
  }

  private prepareSelectedCodexTask(threadId: string): void {
    for (let index = 0; index < this.codexTasks.length; index += 1) {
      const task = this.codexTasks[index];
      if (task.id === threadId) {
        this.selectedCodexTitle = task.title;
        this.selectedCodexCwd = task.cwd;
        this.selectedCodexArchived = task.archived;
        this.selectedCodexStatus = this.resolvedCodexStatus(task.id, task.status);
        this.selectedCodexUpdatedAt = task.updatedAt;
        if (this.useTwoPaneCodexLayout() && task.cwd.length > 0 &&
          !this.expandedCodexProjects.includes(task.cwd)) {
          this.expandedCodexProjects = [...this.expandedCodexProjects, task.cwd];
        }
        return;
      }
    }
    this.selectedCodexTitle = '任务详情';
    this.selectedCodexCwd = '';
    this.selectedCodexArchived = false;
    this.selectedCodexStatus = 'notLoaded';
    this.selectedCodexUpdatedAt = 0;
  }

  private codexTaskPreview(threadId: string): string {
    const task = this.codexTasks.find(
      (item: CodexTask): boolean => item.id === threadId);
    return task?.preview ?? '';
  }

  private async toggleArchivedCodexTasks(): Promise<void> {
    const next = !this.showArchivedCodexTasks;
    this.showArchivedCodexTasks = next;
    if (!next && this.selectedCodexProject && this.selectedCodexProject !== '__starly_chats__' &&
      !this.codexProjectIndex().has(this.selectedCodexProject)) {
      this.selectedCodexProject = '';
      this.scheduleCodexUiStateSave();
    }
    this.codexTaskDisplayLimit = 10;
    if (!next || this.codexArchivedTasksLoaded || !this.isConnected) {
      return;
    }
    this.codexLoading = true;
    const requested = await remoteInputClient.requestCodexSnapshot(true);
    if (!requested) {
      this.codexLoading = false;
    }
  }

  private toggleCodexTasks(): void {
    this.getUIContext().animateTo({ duration: 240, curve: Curve.EaseOut }, () => {
      this.areCodexTasksExpanded = !this.areCodexTasksExpanded;
    });
  }

  private loadMoreCodexTasks(): void {
    const displayedCount = this.displayedCodexTasks().length;
    if (!this.areCodexTasksExpanded || this.codexTaskDisplayLimit >= displayedCount) {
      return;
    }
    this.codexTaskDisplayLimit = Math.min(this.codexTaskDisplayLimit + 10, displayedCount);
  }

  private displayedCodexTasks(): CodexTask[] {
    const query = this.codexSearchText.trim().toLowerCase();
    return this.sortCodexTasksWithPinned(this.codexTasks.filter((task: CodexTask): boolean =>
      this.matchesCodexTask(task, query)));
  }

  private matchesCodexTask(task: CodexTask, query: string): boolean {
    return (!task.archived || this.showArchivedCodexTasks) && (query.length === 0 ||
      `${task.title}\n${task.preview}\n${task.cwd}`.toLowerCase().includes(query));
  }

  private codexProjects(): string[] {
    return Array.from(this.codexProjectIndex().keys());
  }

  private codexProjectIndex(query: string = ''): Map<string, number> {
    // Read the visible snapshot once, never scan all tasks inside a sort comparator.
    const latest = new Map<string, number>();
    this.codexTasks.forEach((task: CodexTask): void => {
      if (!this.matchesCodexTask(task, query)) return;
      const cwd = task.cwd.trim();
      if (cwd.length > 0 && (latest.has(cwd) || !this.isCodexGeneratedChatWorkspace(cwd))) {
        latest.set(cwd, Math.max(latest.get(cwd) ?? 0, task.updatedAt));
      }
    });
    return latest;
  }

  private isCodexGeneratedChatWorkspace(cwd: string): boolean {
    const normalized = cwd.trim().replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
    return /\/documents\/codex\/\d{4}-\d{2}-\d{2}\/[^/]+$/.test(normalized);
  }

  private isCodexSendOperation(operation: string): boolean {
    return operation === 'codex_send' || operation === 'codex_image_send';
  }

  private pendingCodexComposerDraft(): PendingCodexSend | undefined {
    const text = this.codexCommand.trim();
    return Array.from(this.pendingCodexSends.values()).find((pending: PendingCodexSend): boolean =>
      !pending.restored && pending.threadId === this.selectedCodexTaskId && pending.text === text &&
      CodexComposerDraft.sameImages(pending.images, this.codexImages));
  }

  private focusCodexSendFeedback(current: PendingCodexSend): void {
    // Bubbles keep their individual states, but the composer has just one
    // feedback slot. An older timer or ACK must not take that slot back.
    this.pendingCodexSends.forEach((item: PendingCodexSend): void => {
      if (item.threadId === current.threadId) item.feedbackSuperseded = item.requestId !== current.requestId;
    });
  }

  private setCodexComposerFeedback(threadId: string, message: string, error: boolean = false,
    atCapacity: boolean = false, receipt: string = ''): void {
    if (this.codexNewTaskMode || this.selectedCodexTaskId !== threadId) return;
    if (!receipt) this.submitFlow?.reset();
    this.codexReceiptLimitReached = atCapacity;
    this.codexComposerReceiptId = receipt;
    this.codexComposerFeedbackThreadId = threadId;
    this.codexComposerFeedback = message;
    this.codexComposerFeedbackError = error;
  }

  private markCodexSendRetryable(requestId: string, reason: string): void {
    const pending = this.pendingCodexSends.get(requestId);
    if (pending === undefined) return;
    if (pending.timer >= 0) clearTimeout(pending.timer);
    pending.timer = -1;
    pending.retryable = true;
    pending.failureReason = reason;
    if (!this.codexNewTaskMode && this.selectedCodexTaskId === pending.threadId) {
      this.updatePendingCodexMessage(requestId, 'receipt_unknown');
    }
    if (!pending.feedbackSuperseded) {
      this.setCodexComposerFeedback(pending.threadId, pending.deliveryMode === 'native_queue' ?
        `${reason}。请核对原指令，草稿已保留，不会重发。` : `${reason}。草稿已保留，重试沿用原编号。`, true,
        false, pending.deliveryMode === 'native_queue' ? requestId : '');
    }
  }

  private clearAcknowledgedCodexComposer(requestId: string): void {
    const pending = this.pendingCodexSends.get(requestId);
    if (pending === undefined) {
      return;
    }
    remoteInputClient.retireCodexSubmission?.(requestId);
    const matchesDraft = !pending.restored && !pending.feedbackSuperseded && !this.codexNewTaskMode && this.selectedCodexTaskId === pending.threadId &&
      !this.codexImagePicking && this.codexCommand.trim() === pending.text &&
      CodexComposerDraft.sameSelection(this.codexImages, pending.images);
    if (matchesDraft) {
      this.codexCommand = '';
      if (pending.images.length > 0) this.clearCodexImage();
    } else if (!pending.restored) {
      this.codexDrafts.acknowledge('thread:' + pending.threadId, pending.text, pending.images);
    }
    if (!pending.feedbackSuperseded && !this.codexNewTaskMode && this.selectedCodexTaskId === pending.threadId) {
      const inIsland = this.submitNotice?.request === requestId && this.submitNotice.thread === pending.threadId;
      this.setCodexComposerFeedback(pending.threadId, inIsland ? '' : '电脑已确认收到指令', false, false, requestId);
      this.submitFlow?.receipt(pending.threadId, requestId, 'sent');
    }
    this.clearPendingCodexAcknowledgement(requestId);
    if (matchesDraft) this.showCodexComposerConfirmation();
  }

  private codexReceiptForReview(): PendingCodexSend | undefined {
    const current = this.pendingCodexComposerDraft();
    if (current?.retryable) return current;
    const unresolved = Array.from(this.pendingCodexSends.values()).filter(
      (item: PendingCodexSend): boolean => item.retryable);
    return unresolved.find((item: PendingCodexSend): boolean => item.threadId === this.selectedCodexTaskId) ??
      (this.codexReceiptLimitReached ? unresolved[0] : undefined);
  }

  private async reviewCodexReceipt(): Promise<void> {
    const pending = this.codexReceiptForReview();
    if (!pending) return;
    const attempt = pending.attempt;
    const name = this.codexTasks.find((task: CodexTask): boolean => task.id === pending.threadId)?.title ??
      pending.threadId;
    try {
      const answer = await this.getUIContext().getPromptAction().showDialog({
        title: '请先核对电脑任务记录',
        message: name + ' · ' + new Date(pending.startedAt).toLocaleString() + '\n' +
          pending.text.substring(0, 90) + (pending.images.length ? '（附件 ' + pending.images.length + ' 个）' : '') +
          '\n只关闭本机的待确认记录，不取消或重发，草稿保留。再次发送会作为新指令。',
        buttons: [{ text: '保留', color: '#56516F' }, { text: '已核对，关闭', color: '#943A42' }]
      });
      if (answer.index !== 1 || this.pendingCodexSends.get(pending.requestId) !== pending ||
        pending.attempt !== attempt || !pending.retryable) return;
      this.clearPendingCodexAcknowledgement(pending.requestId);
      if (this.selectedCodexTaskId === pending.threadId) {
        this.selectedCodexMessages = this.selectedCodexMessages.filter(
          (row: CodexMessage): boolean => row.id !== 'local-' + pending.requestId);
        this.codexDetailVersion++;
        this.setCodexComposerFeedback(pending.threadId, '已关闭本机待确认记录，未重发');
        this.scheduleCodexUiStateSave();
      }
    } catch (_error) { /* Dismissal keeps the receipt and retry ID. */ }
  }

  private clearPendingCodexAcknowledgement(requestId: string): void {
    const pending = this.pendingCodexSends.get(requestId);
    if (pending === undefined) {
      return;
    }
    if (pending.timer >= 0) {
      clearTimeout(pending.timer);
    }
    this.pendingCodexSends.delete(requestId);
    if (pending.deliveryMode === 'native_queue') void this.saveOpenCodexReceipts();
  }

  private async saveOpenCodexReceipts(): Promise<boolean> {
    const items = Array.from(this.pendingCodexSends.values()).filter(
      (pending: PendingCodexSend): boolean => pending.deliveryMode === 'native_queue');
    try {
      await codexUiStateStore.saveReceipts(this.getContext(), this.codexUiComputerKey, items);
      return true;
    } catch (_error) {
      return false;
    }
  }

  private clearAllPendingCodexAcknowledgements(): void {
    this.pendingCodexSends.forEach((pending: PendingCodexSend): void => {
      if (pending.timer >= 0) {
        clearTimeout(pending.timer);
      }
    });
    this.pendingCodexSends.clear();
  }

  private receiptChannelOnline(): boolean {
    return this.isConnected && this.readingForeground !== false &&
      (this.activeConnectionTransport !== 'gateway' || this.selectedGatewayDeviceOnline());
  }

  private syncCodexReceiptClocks(online: boolean, routeChanged: boolean = false): void {
    this.pendingCodexSends.forEach((pending: PendingCodexSend): void => {
      if (!pending.awaitingAck) return;
      if (!online || routeChanged) {
        if (pending.sampleAt >= 0) pending.onlineMs += Math.max(0, Date.now() - pending.sampleAt);
        pending.sampleAt = -1;
        pending.clockGeneration++;
        if (pending.timer >= 0) clearTimeout(pending.timer);
        pending.timer = -1;
      }
      if (online && pending.sampleAt < 0) {
        // Reconnects only issue reads. Even a previously timed-out send
        // may have obtained a receipt while this phone was offline.
        void remoteInputClient.requestCodexQueueReceipt(pending.threadId, pending.requestId);
        if (!pending.retryable) this.scheduleCodexAcknowledgementCheck(pending.requestId, pending.threadId);
      }
    });
  }

  private scheduleCodexAcknowledgementCheck(requestId: string, threadId: string): void {
    const pending = this.pendingCodexSends.get(requestId);
    if (!pending || pending.retryable || !threadId || pending.threadId !== threadId || !this.receiptChannelOnline()) return;
    if (pending.timer >= 0) clearTimeout(pending.timer);
    const generation = ++pending.clockGeneration;
    const attempt = pending.attempt;
    pending.sampleAt = Date.now();
    const due = pending.verificationRequested ? 20000 : 4000;
    const current = (): boolean => this.pendingCodexSends.get(requestId) === pending &&
      pending.attempt === attempt && pending.clockGeneration === generation && !pending.retryable;
    pending.timer = setTimeout((): void => {
      if (!current()) return;
      pending.timer = -1;
      pending.onlineMs = due;
      pending.sampleAt = -1;
      if (!this.receiptChannelOnline()) return;
      if (!pending.verificationRequested) {
        pending.verificationRequested = true;
        if (!pending.feedbackSuperseded) this.setCodexComposerFeedback(threadId, '正在核对电脑端发送结果，不会重发');
        this.updatePendingCodexMessage(requestId, 'checking_receipt');
        void remoteInputClient.requestCodexQueueReceipt(threadId, requestId);
        this.scheduleCodexAcknowledgementCheck(requestId, threadId);
        return;
      }
      // Let the final read win before surfacing a manual review. If the
      // route changes during it, the next connected interval owns the read.
      pending.sampleAt = Date.now();
      remoteInputClient.requestCodexQueueReceipt(threadId, requestId).then((): void => {
        if (!current() || !this.receiptChannelOnline()) return;
        pending.sampleAt = -1;
        this.markCodexSendRetryable(requestId, '电脑尚未确认收到指令');
      });
    }, Math.max(0, due - pending.onlineMs));
  }

  private restoreCodexHomeProjects(): void {
    const epoch = this.codexProjectPreferenceEpoch;
    codexUiStateStore.loadProjectsCollapsed(this.getContext()).then((collapsed: boolean): void => {
      if (epoch === this.codexProjectPreferenceEpoch) this.codexHomeProjectsCollapsed = collapsed;
    }).catch((): void => {});
  }

  private toggleCodexHomeProjects(): void {
    this.codexProjectPreferenceEpoch += 1;
    this.codexHomeProjectsCollapsed = !this.codexHomeProjectsCollapsed;
    codexUiStateStore.saveProjectsCollapsed(this.getContext(), this.codexHomeProjectsCollapsed).catch((): void => {
      try {
        this.getUIContext().getPromptAction().showToast({ message: '项目列表状态未能保存，下次打开会恢复' });
      } catch (_error) {}
    });
  }

  private codexHomeProjects(): string[] {
    const latest = this.codexProjectIndex();
    const projects = Array.from(latest.keys());
    projects.sort((left: string, right: string): number =>
      (latest.get(right) ?? 0) - (latest.get(left) ?? 0));
    return projects;
  }

  private codexProjectName(cwd: string): string {
    if (cwd.length === 0 || cwd === '__starly_chats__') {
      return '聊天';
    }
    const normalized = cwd.replace(/\\/g, '/');
    const parts = normalized.split('/').filter((part: string): boolean => part.length > 0);
    return parts.length > 0 ? parts[parts.length - 1] : cwd;
  }

  private codexRemoteHomeTasks(): CodexTask[] {
    const query = this.codexSearchText.trim().toLowerCase();
    return this.sortCodexTasksWithPinned(this.codexTasks.filter((task: CodexTask): boolean => {
      if (this.selectedCodexProject === '__starly_chats__') {
        if (!this.isCodexGeneratedChatWorkspace(task.cwd)) {
          return false;
        }
      } else if (this.selectedCodexProject.length > 0 && task.cwd.trim() !== this.selectedCodexProject) {
        return false;
      }
      return this.matchesCodexTask(task, query);
    }));
  }

  private codexDesktopProjects(): string[] {
    const query = this.codexSearchText.trim().toLowerCase();
    const latest = this.codexProjectIndex(query);
    const projects = Array.from(latest.keys());
    projects.sort((left: string, right: string): number => {
      const timeDifference = (latest.get(right) ?? 0) - (latest.get(left) ?? 0);
      return timeDifference !== 0 ? timeDifference :
        this.codexProjectName(left).localeCompare(this.codexProjectName(right));
    });
    return projects;
  }

  private codexTasksForDesktopProject(project: string): CodexTask[] {
    const query = this.codexSearchText.trim().toLowerCase();
    const tasks = this.codexTasks.filter((task: CodexTask): boolean =>
      task.cwd.trim() === project && this.matchesCodexTask(task, query));
    return this.sortCodexTasksWithPinned(tasks);
  }

  private isCodexProjectExpanded(project: string): boolean {
    return this.expandedCodexProjects.includes(project);
  }

  private toggleCodexProject(project: string): void {
    const expanded = [...this.expandedCodexProjects];
    const index = expanded.indexOf(project);
    if (index >= 0) {
      expanded.splice(index, 1);
    } else {
      expanded.push(project);
    }
    this.expandedCodexProjects = expanded;
  }

  private async openDesktopCodexTask(threadId: string, project: string): Promise<void> {
    this.codexStudioBrowseTasks = false;
    this.codexStudioDrawer = false;
    if (!this.isCodexProjectExpanded(project)) {
      this.toggleCodexProject(project);
    }
    this.codexNewTaskMode = false;
    this.codexSettingsMenu = '';
    await this.selectCodexTask(threadId);
  }

  private sortCodexTasksWithPinned(tasks: CodexTask[]): CodexTask[] {
    const result = [...tasks];
    const positions = new Map<string, number>();
    this.pinnedCodexThreadIds.forEach((id: string, index: number): void => {
      if (!positions.has(id)) positions.set(id, index);
    });
    result.sort((left: CodexTask, right: CodexTask): number => {
      const leftIndex = positions.get(left.id) ?? Number.MAX_SAFE_INTEGER;
      const rightIndex = positions.get(right.id) ?? Number.MAX_SAFE_INTEGER;
      return leftIndex !== rightIndex ? leftIndex - rightIndex : right.updatedAt - left.updatedAt;
    });
    return result;
  }

  private codexTaskRenderKey(task: CodexTask, prefix: string): string {
    const pinned = this.isCodexTaskPinned(task.id) ? 1 : 0;
    const selected = this.selectedCodexTaskId === task.id ? 1 : 0;
    const syncing = this.codexInitialSyncPending ? 1 : 0;
    return `${prefix}:${task.id}:${task.updatedAt}:${this.effectiveCodexStatus(task)}:` +
      `${task.title}:${task.preview}:${task.cwd}:${task.archived ? 1 : 0}:` +
      `${pinned}:${this.codexTaskUnreadCount(task.id)}:${selected}:${syncing}:` +
      `${this.isConnected ? 1 : 0}:${this.codexAvailable ? 1 : 0}`;
  }

  private formatCodexRelativeTime(timestamp: number): string {
    if (timestamp <= 0) {
      return '';
    }
    const seconds = timestamp > 100000000000 ? Math.floor(timestamp / 1000) : timestamp;
    const elapsed = Math.max(0, Math.floor(this.codexRelativeTimeNow / 1000) - seconds);
    if (elapsed < 60) {
      return '刚刚';
    }
    if (elapsed < 3600) {
      return `${Math.floor(elapsed / 60)}分钟`;
    }
    if (elapsed < 86400) {
      return `${Math.floor(elapsed / 3600)}小时`;
    }
    return `${Math.floor(elapsed / 86400)}天`;
  }

  private beginCodexGoalEdit(): void {
    this.codexGoalEditSource = this.cloneCodexGoal(this.selectedCodexGoal);
    this.codexGoalEditThreadId = this.selectedCodexTaskId;
    this.codexGoalObjectiveDraft = this.selectedCodexGoal.objective;
    this.codexGoalBudgetDraft = this.selectedCodexGoal.tokenBudget > 0 ?
      this.selectedCodexGoal.tokenBudget.toString() : '';
    this.codexGoalFeedback = '';
    this.codexGoalEditing = true;
    this.codexGoalExpanded = true;
  }

  private finishCodexGoalRequest(): void {
    if (this.codexGoalActionTimer >= 0) clearTimeout(this.codexGoalActionTimer);
    this.codexGoalActionTimer = -1;
    this.codexGoalPendingRequestId = '';
    this.codexGoalBusy = false;
  }

  private async submitCodexGoalAction(action: string): Promise<void> {
    if (!this.isConnected || this.codexGoalBusy || this.selectedCodexGoal.goalId.length === 0) return;
    const threadId = this.selectedCodexTaskId;
    if (action === 'edit' && this.codexGoalEditThreadId !== threadId) return;
    const objective = this.codexGoalObjectiveDraft.trim();
    const budgetText = this.codexGoalBudgetDraft.trim();
    const budget = budgetText.length > 0 ? Number(budgetText) : null;
    if (action === 'edit' && (objective.length === 0 || objective.length > 4000 ||
      (budget !== null && (!/^[0-9]+$/.test(budgetText) || !Number.isSafeInteger(budget) ||
        budget <= 0 || budget > 1000000000000)))) {
      this.codexGoalFeedback = '请输入目标内容，预算需为正整数或留空';
      return;
    }
    const requestId = remoteInputClient.createRequestId();
    this.codexGoalPendingRequestId = requestId;
    this.codexGoalPendingThreadId = threadId;
    this.codexGoalPendingAction = action;
    this.codexGoalBusy = true;
    this.codexGoalFeedback = '正在等待电脑确认…';
    this.codexGoalActionTimer = setTimeout((): void => {
      if (this.codexGoalPendingRequestId !== requestId) return;
      this.finishCodexGoalRequest();
      if (this.selectedCodexTaskId === threadId) {
        this.codexGoalFeedback = '暂未收到操作结果，请刷新确认后再操作';
        this.requestSelectedCodexThread(true);
      }
    }, 15000);
    const sent = await remoteInputClient.changeCodexGoal(threadId, action,
      action === 'edit' ? this.codexGoalEditSource : this.selectedCodexGoal,
      action === 'edit' ? objective : '', action === 'edit' ? budget : null, requestId);
    if (!sent && this.codexGoalPendingRequestId === requestId) {
      this.finishCodexGoalRequest();
      this.codexGoalFeedback = '目标操作未发送，请检查连接';
    }
  }

  private applySyncedCodexGoal(goal: CodexGoal): void {
    const current = this.selectedCodexGoal;
    if (goal.goalId.length === 0 && goal.updatedAt === 0) {
      // Legacy full details have no timestamp for an absent goal. Do not
      // invent a timestamp: a transient busy SQLite read must remain recoverable.
      if (current.goalId.length > 0) {
        this.selectedCodexGoal = this.cloneCodexGoal(goal);
        this.codexGoalEditing = false;
        this.codexGoalExpanded = false;
      }
      return;
    }
    if (goal.updatedAt < current.updatedAt) return;
    if (current.goalId !== goal.goalId) {
      this.codexGoalEditing = false;
      this.codexGoalExpanded = false;
    } else if (current.updatedAt === goal.updatedAt && current.createdAt === goal.createdAt &&
      current.objective === goal.objective && current.status === goal.status &&
      current.tokenBudget === goal.tokenBudget && current.tokensUsed === goal.tokensUsed &&
      current.timeUsedSeconds === goal.timeUsedSeconds) return;
    this.selectedCodexGoal = this.cloneCodexGoal(goal);
  }

  private codexGoalStatusLabel(): string {
    const labels: Record<string, string> = {
      'active': '进行中',
      'paused': '已暂停',
      'blocked': '已阻塞',
      'usage_limited': '使用受限',
      'budget_limited': '预算受限',
      'complete': '已完成'
    };
    return labels[this.selectedCodexGoal.status] ?? '目标';
  }

  private codexGoalStatusColor(): string {
    if (this.selectedCodexGoal.status === 'complete') {
      return '#FF067647';
    }
    if (this.selectedCodexGoal.status === 'blocked') {
      return '#FFB42318';
    }
    if (this.selectedCodexGoal.status === 'usage_limited' ||
      this.selectedCodexGoal.status === 'budget_limited') {
      return '#FFB54708';
    }
    if (this.selectedCodexGoal.status === 'active') {
      return '#FF175CD3';
    }
    return '#FF667085';
  }

  private formatCodexGoalElapsed(): string {
    let seconds = Math.max(0, this.selectedCodexGoal.timeUsedSeconds);
    if (this.selectedCodexGoal.status === 'active' && this.selectedCodexGoal.updatedAt > 0) {
      seconds += Math.max(0, Math.floor(
        (this.codexRelativeTimeNow - this.selectedCodexGoal.updatedAt) / 1000));
    }
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    if (hours > 0) {
      return `${hours}小时${minutes}分`;
    }
    if (minutes > 0) {
      return `${minutes}分钟`;
    }
    return `${seconds}秒`;
  }

  private cloneCodexGoal(source: CodexGoal): CodexGoal {
    const goal = new CodexGoal();
    goal.goalId = source.goalId;
    goal.objective = source.objective;
    goal.status = source.status;
    goal.tokenBudget = source.tokenBudget;
    goal.tokensUsed = source.tokensUsed;
    goal.timeUsedSeconds = source.timeUsedSeconds;
    goal.createdAt = source.createdAt;
    goal.updatedAt = source.updatedAt;
    return goal;
  }

  private codexDisplayText(value: string): string {
    return value
      .replace(/^#{1,6}\s+/gm, '')
      .replace(/\[([^\]]+)\]\([^\)]+\)/g, '$1')
      .replace(/::codex-inline-vis\{[^\}]+\}/g, '可视化内容请在电脑端查看')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/\*\*([^*]+)\*\*/g, '$1');
  }

  private async copyCodexMessage(text: string): Promise<boolean> {
    if (!text.length) return false;
    try {
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, text);
      const property = data.getProperty();
      property.shareOption = pasteboard.ShareOption.LOCALDEVICE;
      data.setProperty(property);
      await pasteboard.getSystemPasteboard().setData(data);
    } catch (_error) {
      try {
        this.getUIContext().getPromptAction().showToast({ message: '复制失败，请重试' });
      } catch (_toastError) {}
      return false;
    }
    try {
      this.getUIContext().getPromptAction().showToast({ message: '已复制到本机剪贴板' });
    } catch (_toastError) {}
    return true;
  }

  private codexDetailStatusLabel(): string {
    if (!this.isConnected) return '电脑离线';
    if (!this.codexAvailable) return '状态待同步';
    if (this.codexDetailLoading && !this.codexHistoryReady) return '同步中';
    if (this.isSelectedCodexRunning()) return '正在执行';
    const status = this.resolvedCodexStatus(this.selectedCodexTaskId, this.selectedCodexStatus);
    if (status === 'interrupted') return '已中断';
    if (status === 'systemError') return '异常';
    if (status === 'idle') return '空闲';
    return '状态待同步';
  }

  private codexStatusDetailsText(): string {
    const task = this.codexTasks.find((item: CodexTask): boolean => item.id === this.selectedCodexTaskId);
    if (task === undefined || task.statusSource.length === 0) {
      return '状态来源：等待电脑端核对\n最近核对：暂无';
    }
    const source = task.statusSource === 'app-server' ? 'Codex 实时接口' :
      (task.statusSource === 'local-history' ? '电脑本地任务记录' : '等待确认');
    let event = '';
    if (task.statusEvent === 'task_started') event = '任务开始';
    else if (task.statusEvent === 'task_complete') event = '任务完成';
    else if (task.statusEvent === 'turn_aborted') event = '任务中断';
    return `状态来源：${source}\n最近核对：${this.formatMessageTimestamp(task.statusObservedAt)}` +
      (event.length > 0 ? `\n最近事件：${event}` : '');
  }

  @Builder
  buildCodexStatusDetailsPopup() {
    Column({ space: 8 }) {
      Text('连接与任务').fontSize(14).fontWeight(FontWeight.Medium).fontColor('#FF202637')
      Text((this.gatewayDeviceName || '当前电脑') + ' · ' + this.titleConnectionLabel()).fontSize(13).fontColor('#FF475467')
      Text(codexConnectionMotion(this.titleConnectionLabel()).hint).fontSize(11).fontColor('#FF475467')
      Text('任务：' + (this.codexNewTaskMode ? '尚未创建' : this.codexDetailStatusLabel())).fontSize(13).fontColor('#FF475467')
      if (this.codexDeliveryMode === 'native_queue') {
        Text('桌面提问：' + this.desktopQuestionStatus())
          .fontSize(12).fontColor(this.isConnected && this.nativeQuestionAvailable ? '#FF167557' : '#FF737C8D')
        Text('手机优先 · 下次提问等待时长').fontSize(12).fontColor('#FF475467')
        Row({ space: 3 }) {
          ForEach([2, 5, 10, 30, 0], (minutes: number): void => {
            Button(minutes === 0 ? '始终' : minutes.toString() + '分')
              .height(33).layoutWeight(1).padding(0).borderRadius(8).fontSize(11)
              .accessibilityText(minutes === 0 ? '始终等待手机回答' : '等待' + minutes + '分钟')
              .backgroundColor(this.phoneWaitMinutes === minutes ? '#FF554F87' : '#FFF0EFF9')
              .fontColor(this.phoneWaitMinutes === minutes ? Color.White : '#FF56516F')
              .onClick((): void => this.updatePhoneWait(minutes))
          }, (minutes: number): string => minutes.toString())
        }.width('100%')
        Text('需在新版 Bridge 启用手机优先。首台确认收题的设备决定时长，全部离线时转电脑。')
          .fontSize(11).fontColor('#FF737C8D').lineHeight(16)
      }
      if (this.codexDetailSyncNotice.length > 0) {
        Text('内容：' + this.codexDetailSyncNotice).fontSize(11).fontColor('#FF735415')
      }
      Text(this.codexStatusDetailsText()).fontSize(11).lineHeight(18).fontColor('#FF475467')
      if (!this.codexNewTaskMode && this.codexReceiptForReview()) {
        Button('核对待确认的指令').height(32).fontSize(12).fontColor('#FF56516F').backgroundColor('#FFF0EFF9')
          .onClick(() => {
            this.codexStatusDetailsVisible = false;
            this.reviewCodexReceipt();
          })
      }
    }
    .width(230)
    .alignItems(HorizontalAlign.Start)
    .padding(12)
  }

  private updatePhoneWait(minutes: number): void {
    if (![2, 5, 10, 30, 0].includes(minutes)) return;
    this.phoneWaitEdited = true;
    this.phoneWaitMinutes = minutes;
    remoteInputClient.phoneWaitMinutes = minutes;
    codexUiStateStore.savePhoneWait(this.getContext(), minutes).catch((): void => {
      try { this.getUIContext().getPromptAction().showToast({ message: '等待时长仅本次有效，未能保存' }); } catch (_error) {}
    });
  }

  private openRemoteCodexTask(threadId: string): void {
    this.reviewTab = 'chat';
    this.reviewExpanded = '';
    if (threadId !== this.selectedCodexTaskId) this.transcriptKernel?.reset();
    this.codexStudioBrowseTasks = false;
    this.codexStudioDrawer = false;
    this.codexChatUserBrowsing = false;
    this.codexNewTaskMode = false;
    this.codexSettingsMenu = '';
    if (this.useTwoPaneCodexLayout()) {
      this.isCodexConversationOpen = false;
      this.selectCodexTask(threadId);
      setTimeout(() => {
        if (!this.codexChatUserBrowsing && !this.isCodexConversationOpen && this.selectedCodexTaskId === threadId) {
          this.performCodexChatBottomScroll(false);
          if (this.isCodexChatAtLatest()) this.markSelectedCodexRead();
        }
      }, 320);
      return;
    }
    this.isCodexConversationOpen = true;
    this.selectCodexTask(threadId);
    // The content cover has its own entrance animation. Re-anchor once it is
    // fully laid out even when the thread response arrived immediately.
    setTimeout(() => {
      if (!this.codexChatUserBrowsing && this.isCodexConversationOpen && this.selectedCodexTaskId === threadId) {
        this.performCodexChatBottomScroll(false);
        if (this.isCodexChatAtLatest()) this.markSelectedCodexRead();
      }
    }, 520);
  }

  private handleNotificationTaskOpen(threadId: string, questionId: string = ''): void {
    if (threadId.length === 0) {
      return;
    }
    this.pendingNotificationThreadId = threadId;
    this.pendingNotificationQuestionId = questionId;
    this.preparePendingNotificationTask();
    this.reviewTab = 'chat';
    this.reviewExpanded = '';
    this.openPendingNotificationTask();
  }

  private preparePendingNotificationTask(): void {
    if (this.pendingNotificationThreadId.length === 0) {
      return;
    }
    this.taskEngine = 'codex';
    if (this.mainSection !== 'codex') {
      this.mainSection = 'codex';
      this.mainSectionDragOffset = 0;
      this.scheduleCodexUiStateSave();
    }
  }

  private openPendingNotificationTask(): void {
    if (!this.isConnected || this.pendingNotificationThreadId.length === 0) {
      return;
    }
    this.preparePendingNotificationTask();
    const threadId = this.pendingNotificationThreadId;
    const questionId = this.pendingNotificationQuestionId;
    this.pendingNotificationThreadId = '';
    this.pendingNotificationQuestionId = '';
    this.requestedQuestionId = questionId;
    this.requestedQuestionThread = questionId ? threadId : '';
    if (this.codexImmersive && threadId === this.selectedCodexTaskId) this.setCodexImmersion(false);
    if (this.codexNewTaskMode || threadId !== this.selectedCodexTaskId ||
      (!this.isCodexConversationOpen && !this.showInlineStudio())) {
      this.openRemoteCodexTask(threadId);
    } else if (!questionId) {
      this.armCodexPredictionCheck(true);
    }
    if (questionId) {
      this.focusRequestedCodexQuestion();
      remoteInputClient.requestCodexQueueSnapshot();
    }
    remoteInputClient.requestCodexSnapshot();
    this.startCodexAutoRefresh();
  }

  private openNewCodexTask(): void {
    this.reviewTab = 'chat';
    this.reviewExpanded = '';
    this.transcriptKernel?.reset();
    this.codexContextRepair.reset();
    this.codexViewerFollowThread = '';
    this.closeCodexFilePanel();
    this.clearCodexHistoryRequest();
    this.codexHistoryTopVisible = false;
    this.clearCodexResourceRequest();
    this.codexStudioDrawer = false;
    this.codexDesktopStreamText = '';
    const selectedProject = this.selectedCodexProject === '__starly_chats__' ? '' :
      this.selectedCodexProject;
    const project = selectedProject || this.codexProjects()[0] || '';
    if (project.length === 0) {
      this.statusText = '请先在电脑 Codex 中打开一个项目';
      this.statusIsError = true;
      return;
    }
    this.clearCodexDetailTimers();
    this.pauseCodexChatFollowing();
    remoteInputClient.watchCodexThread('').catch((): boolean => false);
    this.switchCodexDraft('new:' + project);
    this.codexNewTaskMode = true;
    this.selectedCodexTaskId = '';
    this.selectedCodexTitle = '新任务';
    this.selectedCodexCwd = project;
    this.selectedCodexGoal = new CodexGoal();
    this.codexGoalExpanded = false;
    this.selectedCodexMessages = [];
    this.selectedCodexActiveTurnId = '';
    this.selectedCodexStatus = 'notLoaded';
    this.codexHistoryReady = false;
    this.codexHistoryHasMore = false;
    this.selectedCodexTimelineVersion = 0;
    this.codexTimelineCacheLegacy = false;
    this.codexHistoryExhausted = false;
    this.codexHistoryCursor = '';
    this.codexHistoryLoadingOlder = false;
    this.codexDetailLoading = false;
    this.pendingCodexThreadId = '';
    this.codexSettingsMenu = '';
    this.isCodexConversationOpen = true;
  }

  private closeRemoteCodexConversation(): void {
    this.transcriptKernel?.reset();
    // Read the native edge before dismissing the cover. Closing in the middle
    // of a conversation must not advance the persisted read cursor.
    const sawLatest = (!this.reviewTab || this.reviewTab === 'chat') && !this.codexNewTaskMode && !this.codexChatViewerKind && !this.codexFilePanelOpen &&
      this.isCodexChatAtLatest();
    if (this.codexFollowVerifyTimer >= 0) clearTimeout(this.codexFollowVerifyTimer);
    this.codexFollowVerifyTimer = -1;
    this.codexViewerFollowThread = '';
    if (this.codexChatScrollTimer >= 0) clearTimeout(this.codexChatScrollTimer);
    this.codexChatScrollTimer = -1;
    if (this.keyboardChatScrollTimer >= 0) clearTimeout(this.keyboardChatScrollTimer);
    this.keyboardChatScrollTimer = -1;
    if (this.codexPredictionEnabled) this.clearCodexPrediction();
    this.resetCodexImmersion();
    this.queueEditing = undefined;
    this.resetChatMessageMenu();
    this.closeCodexFilePanel();
    this.codexStudioDrawer = false;
    this.codexStudioBrowseTasks = true;
    this.closeCodexChatViewer();
    this.resetCodexComposerMotion();
    this.codexDesktopStreamText = '';
    remoteInputClient.setDesktopStreaming(false);
    this.clearCodexResourceRequest();
    this.closeCodexVisualization();
    // A late watchdog must not resubscribe after watchCodexThread('').
    if (this.codexDetailRequestPending) this.codexLoading = false;
    this.clearCodexDetailTimers();
    this.codexDetailLoading = false;
    this.clearCodexHistoryRequest();
    this.codexContextRepair.reset();
    this.codexHistoryTopVisible = false;
    this.codexImageGalleryResources = [];
    this.codexGoalEditing = false;
    this.codexGoalFeedback = '';
    remoteInputClient.watchCodexThread('').catch((): boolean => false);
    this.codexSettingsMenu = '';
    this.codexFullAccessConfirm = false;
    if (this.codexVoiceTarget) this.cancelCodexVoiceInput();
    this.isCodexConversationOpen = false;
    if (this.codexNewTaskMode) {
      this.codexNewTaskMode = false;
      this.selectedCodexTaskId = '';
      this.selectedCodexMessages = [];
    } else if (sawLatest) {
      this.markSelectedCodexRead();
    }
  }

  private codexMotionOriginFor(event?: ClickEvent): CodexMotionOrigin | undefined {
    if (event === undefined) return undefined;
    return codexMotionOriginAt(event.windowX ?? event.screenX, event.windowY ?? event.screenY,
      this.layoutViewportWidth, this.layoutViewportHeight);
  }

  private openChatImage(source: string, event?: ClickEvent): void {
    if (source.length === 0) return;
    codexThumbnails.unwatch('open-chat-inline');
    this.codexImageGalleryResources = [];
    if (source.startsWith('starly-frame:')) {
      const thread = this.selectedCodexTaskId;
      const origin = this.codexMotionOriginFor(event);
      codexThumbnails.watchFrame('open-chat-inline', thread, source, (loaded: string): void => {
        if (this.selectedCodexTaskId !== thread || this.mainSection !== 'codex') return;
        if (loaded) this.showChatImage(loaded, false, origin);
        else this.getUIContext().getPromptAction().showToast({ message: '预览已失效，请刷新任务重试' });
      }, true);
      return;
    }
    this.showChatImage(source, false, this.codexMotionOriginFor(event));
  }

  private openCodexInlineResource(resource: CodexResource, previewImage: boolean, event?: ClickEvent): void {
    codexThumbnails.unwatch('open-chat-inline');
    const origin = this.codexMotionOriginFor(event);
    if ((previewImage || codexPreviewKind(resource) === 'image') && codexPreviewKind(resource) === 'image' &&
      canTransferCodexResource(resource)) {
      if (this.codexResourceDownloadingId.length > 0) return;
      this.codexImageGalleryResources = [resource];
      this.openCodexActivityImageAt(0, origin);
      return;
    }
    this.openCodexResource(resource, false, false, origin);
  }

  private stageImages(row: CodexTimelineRow): CodexResource[] {
    const seen = new Set<string>();
    const frames: CodexResource[] = [];
    for (const item of row.items) {
      if (item.role !== 'activity' || item.activityKind !== 'image') continue;
      for (const resource of this.availableCodexActivityImages(item)) {
        if (!resource.hasThumbnail || seen.has(resource.resourceId)) continue;
        seen.add(resource.resourceId);
        frames.push(resource);
      }
    }
    return frames;
  }

  private openStageImage(row: CodexTimelineRow, frame: CodexResource, event: ClickEvent): void {
    if (this.codexResourceDownloadingId) return;
    const current = resolveCodexTimelineProcess(this.codexDisplayedRows, row);
    if (current === undefined) return;
    const images = this.stageImages(current);
    const index = images.findIndex((image: CodexResource): boolean =>
      image.resourceId === frame.resourceId && image.version === frame.version);
    if (index < 0) return;
    this.codexImageGalleryResources = images;
    this.openCodexActivityImageAt(index, this.codexMotionOriginFor(event));
  }

  private openCodexActivityImages(message: CodexMessage, event?: ClickEvent): void {
    if (this.codexResourceDownloadingId.length > 0) return;
    const resources = this.availableCodexActivityImages(message);
    if (resources.length === 0) {
      try { this.getUIContext().getPromptAction().showToast({ message: '图片不可用，可能已被删除或无法恢复' }); } catch (_error) {}
      return;
    }
    this.codexImageGalleryResources = resources;
    this.openCodexActivityImageAt(0, event === undefined ? undefined : this.codexMotionOriginFor(event));
  }

  private availableCodexActivityImages(message: CodexMessage): CodexResource[] {
    return message.resources.filter((resource: CodexResource): boolean =>
      codexPreviewKind(resource) === 'image' && (resource.downloadable || hasCodexPreviewProtocol(resource)));
  }

  private codexActivityImageLabel(message: CodexMessage): string {
    const available = this.availableCodexActivityImages(message).length;
    if (!available && message.images?.length > 0 && transcriptThumbnail(message)) return '';
    if (available === 0) {
      const reason = message.resources.find((resource: CodexResource): boolean =>
        resource.unavailableReason.length > 0)?.unavailableReason ?? '';
      return reason.length > 0 ? codexResourceUnavailableText(reason) : '图片不可用';
    }
    return available < message.imageCount ? `可查看 ${available}/${message.imageCount} 张` : '';
  }

  private openCodexActivityImageAt(index: number, origin?: CodexMotionOrigin): void {
    if (index < 0 || index >= this.codexImageGalleryResources.length ||
      this.codexResourceDownloadingId.length > 0) return;
    this.codexImageGalleryPendingIndex = index;
    this.openCodexResource(this.codexImageGalleryResources[index], true, false, origin);
  }

  private closeCodexImageGallery(): void {
    if (this.codexResourcePreviewImage) this.clearCodexResourceRequest();
    this.codexImageGalleryResources = [];
  }

  private showChatImage(source: string, isGallery: boolean, origin?: CodexMotionOrigin, name: string = ''): void {
    const currentIndex = this.codexImageGalleryIndex;
    const galleryCount = isGallery ? this.codexImageGalleryResources.length : 1;
    if (isGallery && this.codexChatViewerKind === 'gallery') {
      const gallery = this.codexImagePresentation;
      this.getUIContext().animateTo(codexFoldTiming(), () => {
        gallery.direction = currentIndex >= gallery.index ? 1 : -1;
        gallery.source = source;
        gallery.name = name;
        gallery.index = currentIndex;
        gallery.count = galleryCount;
        gallery.revision += 1;
      });
      return;
    }
    const initial = new CodexImagePresentation();
    initial.source = source;
    initial.name = name;
    initial.index = isGallery ? currentIndex : 0;
    initial.count = galleryCount;
    this.codexImagePresentation = initial;
    const gallery = this.codexImagePresentation;
    this.presentCodexChatViewer(isGallery ? 'gallery' : 'image', () => {
      this.buildCodexChatImageDialog(gallery);
    }, origin);
  }

  @Builder
  buildCodexChatImageDialog(gallery: CodexImagePresentation) {
    ChatImageViewer({
      presentation: gallery,
      onSave: (value: string, name: string): Promise<boolean> => this.saveChatImage(value, name),
      onClose: (): void => this.closeCodexChatViewer(),
      onPrevious: (): void => this.openCodexActivityImageAt(gallery.index - 1),
      onNext: (): void => this.openCodexActivityImageAt(gallery.index + 1)
    })
  }

  @Builder
  buildCodexFileContents(compact: boolean) {
    if (this.codexReaderResource) {
      ForEach([this.codexReaderInstance], (_key: number) => {
        CodexAttachmentViewer({
          resource: this.codexReaderResource, thread: this.selectedCodexTaskId,
          onExpand: (expanded: boolean): void => { this.codexReaderExpanded = expanded; },
          onSaveLegacy: (): void => {
            if (this.codexReaderResource) this.openCodexResource(this.codexReaderResource,false,false,undefined,true);
          },
          onClose: (): void => this.closeCodexFilePanel()
        })
      }, (key: number): string => key.toString())
    } else {
      CodexSourceViewer({
      name: this.codexFilePanelName, preview: this.codexFilePanelPreview, compact: compact,
      onPage: (line: number): void => this.pageCodexFile(line),
      onQuote: (line: number, text: string): void => this.quoteStudioLine(line, text),
      onSave: (): void => { if (this.codexFilePanelPayload) this.saveCodexResource(this.codexFilePanelPayload); },
      onClose: (): void => this.closeCodexFilePanel()
      })
    }
  }

  @Builder
  buildCodexFileInspector() {
    Column() { this.buildCodexFileContents(false) }
      .width(this.codexReaderExpanded ? '100%' : Math.min(390, Math.max(272, this.codexStudioWidth() * 0.26))).height('100%')
      .border({ width: { left: 1 }, color: '#FFE1E5ED' }).backgroundColor('#FFFAFBFE')
      .transition(codexFoldTransition())
  }

  @Builder
  buildCodexFileSheet() {
    Stack({ alignContent: Alignment.Bottom }) {
      Row().width('100%').height('100%').backgroundColor('#551B2438')
        .accessibilityText('关闭文件').onClick(() => this.closeCodexFilePanel())
      Column() { this.buildCodexFileContents(true) }
        .width('100%').height(this.codexReaderExpanded ? '100%' : '84%')
        .constraintSize({ maxHeight: this.codexReaderResource ? '100%' : 440 })
        .backgroundColor('#FFFAFBFE').borderRadius({ topLeft: 18, topRight: 18 }).clip(true)
        .transition(codexViewerTransition(this.codexFilePanelOrigin))
    }.width('100%').height('100%')
  }

  @Builder
  buildCodexChatVisualizationDialog(fragment: string, title: string) {
    CodexVisualizationViewer({
      fragment: fragment, title: title,
      onClose: (): void => this.closeCodexChatViewer()
    })
  }

  private releaseCodexChatViewer(epoch: number): void {
    if (epoch !== this.codexChatViewerEpoch || this.codexChatViewerKind.length === 0) return;
    const wasGallery = this.codexChatViewerKind === 'gallery';
    this.codexChatViewerEpoch += 1;
    this.codexChatViewerKind = '';
    this.codexChatViewerId = -1;
    if (wasGallery) this.closeCodexImageGallery();
    if (this.codexFilePanelOpen) return;
    const resume = !!this.codexViewerFollowThread && this.codexViewerFollowThread === this.selectedCodexTaskId;
    this.codexViewerFollowThread = '';
    if (resume && !this.codexHistoryLoadingOlder && !this.codexChatJumping) {
      // A gallery is not a scroll gesture. Keep new messages unread if the
      // conversation grew beyond the viewport while the dialog covered it.
      this.finishCodexChatUserScroll();
    }
  }

  private closeCodexChatViewer(): void {
    codexThumbnails.unwatch('open-chat-inline');
    if (this.codexChatViewerKind.length === 0) return;
    const id = this.codexChatViewerId;
    this.releaseCodexChatViewer(this.codexChatViewerEpoch);
    if (id >= 0) {
      try { this.getUIContext().getPromptAction().closeCustomDialog(id); } catch (_error) {}
    }
  }

  private async presentCodexChatViewer(kind: string, builder: CustomBuilder, origin?: CodexMotionOrigin): Promise<void> {
    this.closeCodexChatViewer();
    if (!this.codexFilePanelOpen) {
      this.codexViewerFollowThread = this.codexChatPinnedToBottom && !this.codexChatUserBrowsing &&
        !this.codexChatJumping ? this.selectedCodexTaskId : '';
    }
    this.pauseCodexChatFollowing();
    this.codexChatViewerKind = kind;
    const epoch = ++this.codexChatViewerEpoch;
    try {
      const prompt = this.getUIContext().getPromptAction();
      const id = await prompt.openCustomDialog({
        builder: builder,
        alignment: DialogAlignment.Center,
        width: '100%',
        height: '100%',
        cornerRadius: 0,
        autoCancel: true,
        maskColor: '#AD000000',
        dialogTransition: codexViewerTransition(origin),
        maskTransition: codexViewerMaskTransition(),
        onWillDismiss: (action: DismissDialogAction): void => {
          this.releaseCodexChatViewer(epoch);
          action.dismiss();
        },
        onDidDisappear: (): void => this.releaseCodexChatViewer(epoch)
      });
      if (epoch === this.codexChatViewerEpoch) this.codexChatViewerId = id;
      else {
        try { prompt.closeCustomDialog(id); } catch (_error) {}
      }
    } catch (_error) {
      if (epoch === this.codexChatViewerEpoch) {
        this.releaseCodexChatViewer(epoch);
        try { this.getUIContext().getPromptAction().showToast({ message: '预览无法打开，请重试' }); } catch (_toast) {}
      }
    }
  }

  private formatCodexResourceSize(size: number): string {
    if (size >= 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`;
    if (size >= 1024) return `${Math.ceil(size / 1024)} KB`;
    return `${size} B`;
  }

  private async openCodexResource(resource: CodexResource, previewImage: boolean = false,
    visualizationFullscreen: boolean = false, origin?: CodexMotionOrigin, explicitSave: boolean = false): Promise<void> {
    const kind = codexPreviewKind(resource);
    const transferable = canTransferCodexResource(resource);
    if (!explicitSave && (kind === 'web' || ((transferable || hasCodexPreviewProtocol(resource)) &&
      kind !== 'visualization' && !(kind === 'image' && transferable) && !(kind === 'source' && transferable)))) {
      this.clearCodexResourceRequest();
      if (this.codexChatViewerKind === 'gallery') this.closeCodexChatViewer();
      this.beginCodexFilePreview();
      this.codexFilePanelPayload = undefined; this.codexFilePanelText = '';
      this.codexReaderExpanded = false; this.codexReaderInstance++;
      this.codexReaderResource = resource; this.codexFilePanelOrigin = origin;
      this.animateCodexFold(() => { this.codexFilePanelOpen = true; });
      return;
    }
    if (!canTransferCodexResource(resource)) {
      this.statusText = codexResourceUnavailableText(resource.unavailableReason);
      this.statusIsError = true;
      try { this.getUIContext().getPromptAction().showToast({ message: this.statusText }); } catch (_toastError) {}
      return;
    }
    if (this.codexResourceDownloadingId.length > 0) return;
    this.codexResourceDownloadingId = resource.resourceId;
    this.codexResourceRequestThreadId = this.selectedCodexTaskId;
    this.codexResourceRequestVersion = resource.version;
    this.codexResourceRequestLine = resource.line > 0 ? resource.line : (canReadCodexTextResource(resource) ? 1 : 0);
    this.codexResourceMotionOrigin = origin;
    this.codexResourceExplicitSave = explicitSave;
    this.codexResourcePreviewImage = !explicitSave && (previewImage || kind === 'image');
    this.codexResourcePreviewVisualization = resource.kind === 'visualization';
    this.codexResourceVisualizationFullscreen = visualizationFullscreen;
    await this.requestCurrentCodexResource();
  }

  private async requestCurrentCodexResource(): Promise<void> {
    if (this.codexResourceRequestTimer >= 0) clearTimeout(this.codexResourceRequestTimer);
    const requestId = remoteInputClient.createRequestId();
    this.codexResourceRequestId = requestId;
    this.codexResourceRequestTimer = setTimeout((): void => {
      if (this.codexResourceRequestId !== requestId) return;
      this.clearCodexResourceRequest();
      this.statusText = '附件读取超时，请重试';
      this.statusIsError = true;
      try { this.getUIContext().getPromptAction().showToast({ message: this.statusText }); } catch (_toastError) {}
    }, 30000);
    this.statusText = '正在从电脑读取附件…';
    this.statusIsError = false;
    const sent = await remoteInputClient.requestCodexResource(
      this.codexResourceDownloadingId, requestId, this.codexResourceRequestVersion)
      .catch((): boolean => false);
    if (!sent && this.codexResourceRequestId === requestId) {
      this.clearCodexResourceRequest();
      this.statusText = '附件请求发送失败，请检查连接';
      this.statusIsError = true;
      try { this.getUIContext().getPromptAction().showToast({ message: this.statusText }); } catch (_toastError) {}
    }
  }

  private clearCodexResourceRequest(): void {
    if (this.codexResourceRequestTimer >= 0) {
      clearTimeout(this.codexResourceRequestTimer);
      this.codexResourceRequestTimer = -1;
    }
    if (this.codexResourceRequestId.length > 0) {
      remoteInputClient.cancelCodexResource(this.codexResourceRequestId);
    }
    this.codexResourceDownloadingId = '';
    this.codexResourceRequestId = '';
    this.codexResourceRequestThreadId = '';
    this.codexResourceRequestVersion = '';
    this.codexResourceRequestLine = 0;
    this.codexResourceMotionOrigin = undefined;
    this.codexResourceExplicitSave = false;
    this.codexResourcePreviewImage = false;
    this.codexResourcePreviewVisualization = false;
    this.codexResourceVisualizationFullscreen = false;
  }

  private closeCodexVisualization(animated: boolean = false): void {
    if (this.codexChatViewerKind === 'visualization') this.closeCodexChatViewer();
    if (animated) {
      this.animateCodexFold(() => {
        this.codexVisualizationId = '';
        this.codexVisualizationFragment = '';
      });
    } else {
      this.codexVisualizationId = '';
      this.codexVisualizationFragment = '';
    }
  }

  private showCodexVisualization(title: string, origin?: CodexMotionOrigin): void {
    if (this.codexVisualizationFragment.length === 0) return;
    const fragment = this.codexVisualizationFragment;
    this.presentCodexChatViewer('visualization', () => {
      this.buildCodexChatVisualizationDialog(fragment, title || '交互预览');
    }, origin);
  }

  private showConnectionLog(): void {
    this.connectionLogViewer?.close();
    this.connectionLogViewer = new CustomDialogController({
      builder: ConnectionLogViewer(),
      customStyle: true,
      alignment: DialogAlignment.Center,
      width: '90%',
      autoCancel: true
    });
    this.connectionLogViewer.open();
  }

  private receiveCodexResource(resource: CodexResourcePayload): void {
    if (resource.requestId.length === 0 || resource.requestId !== this.codexResourceRequestId ||
      resource.resourceId !== this.codexResourceDownloadingId) return;
    const targetThread = this.codexResourceRequestThreadId;
    const line = this.codexResourceRequestLine;
    const previewImage = this.codexResourcePreviewImage;
    const explicitSave = this.codexResourceExplicitSave;
    const previewVisualization = this.codexResourcePreviewVisualization;
    const visualizationFullscreen = this.codexResourceVisualizationFullscreen;
    const origin = this.codexResourceMotionOrigin;
    this.clearCodexResourceRequest();
    if (targetThread !== this.selectedCodexTaskId) return;
    if (explicitSave) { this.saveCodexResource(resource); return; }
    if (previewVisualization) {
      try {
        if (resource.mimeType.toLowerCase() !== 'text/html' || resource.size <= 0 || resource.size > 1_000_000 ||
          resource.data.length === 0 || resource.data.length > 1_333_336) {
          throw new Error('可视化内容不可用或超过预览上限');
        }
        const fragment = codexResourceService.decodeSource(resource.data);
        if (fragment.length === 0 || fragment.length > 1_000_000 || fragment.includes('\u0000')) {
          throw new Error('可视化内容格式无效');
        }
        this.animateCodexFold(() => {
          this.codexVisualizationId = resource.resourceId;
          this.codexVisualizationFragment = fragment;
        });
        this.statusText = '已加载隔离预览';
        this.statusIsError = false;
        if (visualizationFullscreen) this.showCodexVisualization(resource.name, origin);
      } catch (_error) {
        this.statusText = '交互预览不可用，请在电脑端查看';
        this.statusIsError = true;
        try { this.getUIContext().getPromptAction().showToast({ message: this.statusText }); } catch (_toastError) {}
      }
      return;
    }
    if (previewImage) {
      if (!/^(image\/(png|jpeg|webp|gif|bmp))$/.test(resource.mimeType) || resource.data.length === 0) {
        this.statusText = '图片内容不可用';
        this.statusIsError = true;
        try { this.getUIContext().getPromptAction().showToast({ message: this.statusText }); } catch (_toastError) {}
        return;
      }
      this.codexImageGalleryIndex = this.codexImageGalleryPendingIndex;
      this.showChatImage(`data:${resource.mimeType};base64,${resource.data}`, true, origin, resource.name);
      this.statusText = '已打开图片';
      this.statusIsError = false;
      return;
    }
    if (line <= 0) {
      const info = new CodexSourcePreview();
      info.error = '此文件没有可显示的正文，可另存原件。';
      this.showCodexSourcePreview(resource, info, '', origin);
      return;
    }
    try {
      const text = codexResourceService.decodeSource(resource.data);
      const preview = makeCodexSourcePreview(text, line, resource.name);
      this.showCodexSourcePreview(resource, preview, text, origin);
      this.statusText = preview.found ? '已打开源码预览' : '源码中没有指定的行';
      this.statusIsError = !preview.found;
    } catch (_error) {
      const unavailable = new CodexSourcePreview();
      unavailable.error = '无法按 UTF-8 或带标记的 UTF-16 文本预览，可另存原始文件。';
      this.showCodexSourcePreview(resource, unavailable, '', origin);
      this.statusText = unavailable.error;
      this.statusIsError = true;
      try { this.getUIContext().getPromptAction().showToast({ message: this.statusText }); } catch (_toastError) {}
    }
  }

  private beginCodexFilePreview(): void {
    // A stacked image viewer and file reader share the original follow intent.
    if (!this.codexFilePanelOpen && !this.codexChatViewerKind) {
      this.codexViewerFollowThread = this.codexChatPinnedToBottom && !this.codexChatUserBrowsing &&
        !this.codexChatJumping ? this.selectedCodexTaskId : '';
    }
    this.pauseCodexChatFollowing();
    this.preserveCodexHistoryReadingPosition();
  }

  private showCodexSourcePreview(resource: CodexResourcePayload, preview: CodexSourcePreview,
    text: string, origin?: CodexMotionOrigin): void {
    this.beginCodexFilePreview();
    this.codexReaderResource = undefined; this.codexReaderExpanded = false;
    this.codexFilePanelPayload = resource;
    this.codexFilePanelThread = this.selectedCodexTaskId;
    this.codexFilePanelText = text;
    this.codexFilePanelOrigin = origin;
    this.codexFilePanelName = resource.name;
    this.codexFilePanelPreview = preview;
    this.animateCodexFold(() => { this.codexFilePanelOpen = true; });
  }

  private quoteStudioLine(line: number, text: string): void {
    if (!this.codexFilePanelOpen || !this.codexFilePanelPayload || !this.selectedCodexTaskId ||
      this.codexFilePanelThread !== this.selectedCodexTaskId || this.codexNewTaskMode ||
      this.taskEngine !== 'codex' || this.codexVoiceTarget || this.codexVoiceListening ||
      !this.codexFilePanelPreview.lines.some(row => row.number === line && row.text === text)) return;
    const next = studioQuoteDraft(this.codexCommand, this.codexFilePanelName || '附件', line, text);
    if (next === this.codexCommand) return;
    if (this.codexPredictionEnabled) this.clearCodexPrediction();
    this.codexCommand = next;
    this.closeCodexFilePanel();
    this.selectReviewTab('chat');
    if (this.codexImmersive) this.setCodexImmersion(false);
  }

  private pageCodexFile(line: number): void {
    if (!this.codexFilePanelOpen || !this.codexFilePanelPayload || !this.codexFilePanelText) return;
    const next = makeCodexSourcePreview(this.codexFilePanelText, line, this.codexFilePanelName);
    if (!next.found && next.lines.length > 0) {
      next.targetLine = next.lines[0].number;
      next.found = true;
    }
    if (next.lines.length > 0) this.codexFilePanelPreview = next;
  }

  private closeCodexFilePanel(): void {
    if (!this.codexFilePanelOpen && !this.codexFilePanelPayload) return;
    this.codexFilePanelOpen = false;
    this.codexReaderResource = undefined; this.codexReaderExpanded = false;
    if (this.codexResourceExplicitSave) this.clearCodexResourceRequest();
    this.codexFilePanelPayload = undefined;
    this.codexFilePanelText = '';
    this.codexFilePanelOrigin = undefined;
    this.codexFilePanelName = '';
    this.codexFilePanelThread = '';
    this.codexFilePanelPreview = new CodexSourcePreview();
    if (this.codexChatViewerKind) return;
    const resume = !!this.codexViewerFollowThread && this.codexViewerFollowThread === this.selectedCodexTaskId;
    this.codexViewerFollowThread = '';
    if (resume && !this.codexHistoryLoadingOlder && !this.codexChatJumping) this.finishCodexChatUserScroll();
  }

  private async saveCodexResource(resource: CodexResourcePayload): Promise<void> {
    try {
      await codexResourceService.saveBase64(this.getContext(), resource.name, resource.data);
      this.statusText = `已保存：${resource.name}`;
      this.statusIsError = false;
    } catch (error) {
      const message = String(error);
      this.statusText = message.includes('已取消保存') ? '已取消保存' : `附件保存失败：${message}`;
      this.statusIsError = !message.includes('已取消保存');
    }
  }

  private async saveChatImage(source: string, name: string = ''): Promise<boolean> {
    try {
      const saved = await codexResourceService.saveImageSource(this.getContext(), source, name);
      this.statusText = saved.length > 0 ? '图片已保存' : '图片未保存';
      this.statusIsError = false;
      return saved.length > 0;
    } catch (error) {
      const message = String(error);
      this.statusText = message.includes('已取消保存') ? '已取消保存' : `图片保存失败：${message}`;
      this.statusIsError = !message.includes('已取消保存');
      return false;
    }
  }

  private switchCodexDraft(key: string): void {
    if (key === this.codexDraftKey) return;
    this.submitFlow?.reset();
    if (this.codexVoiceTarget) this.cancelCodexVoiceInput();
    const saved = new CodexComposerDraft(this.codexCommand, this.codexImages);
    const restored = this.codexDrafts.swap(this.codexDraftKey, key, saved);
    this.codexDraftKey = key;
    this.clearCodexImage(true);
    this.codexCommand = restored.text;
    this.codexImages = restored.images;
    if (this.codexImages.some((image: CodexComposerImage): boolean => !!image.fileName)) {
      this.imageUploads.resumeBatch(this.codexImages);
    }
    this.refreshImageProgress();
    this.codexReceiptLimitReached = false;
    this.codexComposerFeedback = '';
    this.codexComposerReceiptId = '';
    if (key.startsWith('new:') && this.pendingCodexCreateId) {
      this.codexComposerFeedbackThreadId = '';
      this.codexComposerFeedback = '正在等待上一个新任务的创建回执…';
      this.codexComposerFeedbackError = false;
    }
  }

  private clearCodexImage(keepUploads: boolean = false): void {
    if (!keepUploads && this.codexImages.length) this.imageUploads.remove(this.codexImages);
    this.codexImageGeneration += 1;
    this.codexImagePicking = false;
    this.codexImages = [];
  }

  private canSendRemoteCodexComposer(): boolean {
    const hasContent = this.codexCommand.trim().length > 0 || this.codexImages.length > 0;
    if (!hasContent || !this.isConnected || this.codexImagePicking ||
      (this.codexImages.length > 0 && this.codexImagePeerOffline())) {
      return false;
    }
    if (this.codexImages.some((image: CodexComposerImage): boolean => {
      const percent = this.uploadProgress[image.key.toString()] ?? -2;
      return image.fileName ? percent !== 100 : percent !== -2 && percent !== 100;
    })) return false;
    return this.codexNewTaskMode ? !this.pendingCodexCreateId && this.selectedCodexCwd.length > 0 &&
      this.codexCommand.trim().length > 0 : this.selectedCodexTaskId.length > 0;
  }

  // Build one presentation from the verified desk queue plus a local motion
  // ticket. Rendering is read-only: no activation, retries or new submissions.
  private submitPresentation(): CodexSubmitSignal {
    const empty = new CodexSubmitSignal();
    if (!this.readingForeground || this.codexImmersive || this.mainSection !== 'codex' ||
      this.taskEngine !== 'codex' || this.codexReplayRows.length ||
      (!this.isCodexConversationOpen && !this.showInlineStudio())) return empty;
    const base = this.showSubmitIsland() ? this.submitNotice : empty;
    const thread = this.selectedCodexTaskId;
    if (!thread || this.codexNewTaskMode) return base;
    if (!this.receiptChannelOnline() || this.islandDetails || this.isSelectedCodexWaitingForAnswer()) {
      return base.phase === 'lookup' || base.phase === 'steering' || base.phase === 'waking' ? empty : base;
    }
    const context = new IslandQueueContext();
    context.turn = this.selectedCodexActiveTurnId;
    context.controlId = this.codexQueueContinueItemId;
    context.controlKind = this.codexQueueActionKind;
    context.checkId = this.islandCheck;
    context.cancelId = this.pendingQueueControls.find((action: PendingQueueControl): boolean =>
      action.threadId === thread && action.action === 'cancel')?.queueId ?? '';
    if (this.codexComposerFeedbackThreadId === thread) {
      context.feedbackId = this.codexComposerReceiptId;
      context.feedback = this.codexComposerFeedback;
    }
    if (this.codexComposerFeedbackError && context.feedbackId && !this.codexReceiptLimitReached) {
      const review = this.codexReceiptForReview();
      if (review?.threadId === thread && review.deliveryMode === 'native_queue' && review.requestId === context.feedbackId) {
        context.pendingReview = review.requestId;
      }
    }
    return projectIsland(thread, base, this.codexStudioQueueItems(), context);
  }

  private islandOwnsFeedback(): boolean {
    const entries = this.submitPresentation().entries;
    if (!entries.length) return false;
    if (this.codexComposerReceiptId) {
      return entries.some((entry: IslandEntry): boolean => entry.id === this.codexComposerReceiptId &&
        (entry.action === 'occupied' || entry.action === 'lookup' || !this.codexComposerFeedbackError));
    }
    return false;
  }

  private handleIslandAction(entry: IslandEntry, kind: string): void {
    if (this.selectedCodexTaskId !== entry.thread || !this.receiptChannelOnline() ||
      this.codexQueueContinueItemId || this.islandCheck || this.isSelectedCodexWaitingForAnswer()) return;
    const fresh = this.submitPresentation().entries.find((v: IslandEntry): boolean =>
      v.thread === entry.thread && v.id === entry.id && v.action === entry.action && v.turn === entry.turn);
    if (!fresh || !this.canControlQueueItem(entry.id)) return;
    const item = this.codexQueueItems.find((v: CodexQueueItem): boolean =>
      v.queueId === entry.id && v.threadId === entry.thread);
    if (kind === 'edit') {
      if (item && entry.editable && item.textRevision === entry.textRevision) this.openQueueEdit(item);
      return;
    }
    if (kind === 'details') {
      if (item) {
        this.submitFlow?.reset();
        this.islandDetails = entry.id;
        this.codexQueuePanelExpanded = true;
      } else if (this.codexReceiptForReview()?.requestId === entry.id) {
        void this.reviewCodexReceipt();
      }
      return;
    }
    if (kind === 'cancel') {
      if (item && this.isCodexQueueItemCancelable(item)) {
        if (!this.islandExitRow) this.islandCancelTarget = entry.id;
        void this.cancelCodexQueueItemById(entry.id);
      }
      return;
    }
    if (kind !== fresh.action) return;
    if (kind === 'steer' || kind === 'activate') {
      if (!item || item.verifying || (kind === 'steer' && !fresh.turn)) return;
      void this.continueCodexQueueItemById(entry.id, kind === 'steer' ? 'steer' : 'continue', fresh.turn);
    } else if (kind === 'lookup' || kind === 'occupied') {
      void this.probeIsland(entry);
    }
  }

  private async probeIsland(entry: IslandEntry): Promise<void> {
    const generation = ++this.islandReadGeneration;
    const current = (): boolean => generation === this.islandReadGeneration &&
      this.selectedCodexTaskId === entry.thread && this.islandCheck === entry.id;
    this.islandCheck = entry.id;
    if (!this.submitNotice.ticket || this.submitNotice.request === entry.id) {
      this.codexComposerReceiptId = entry.id;
      this.codexComposerFeedbackThreadId = entry.thread;
      this.submitFlow?.control(entry.thread, entry.id, 'lookup');
    }
    const started = Date.now();
    const found = await remoteInputClient.requestCodexQueueReceipt(entry.thread, entry.id)
      .catch((): boolean => false);
    if (!current()) return;
    const finish = (): void => {
      if (!current()) return;
      this.islandCheck = '';
      const row = this.codexQueueItems.find((v: CodexQueueItem): boolean =>
        v.queueId === entry.id && v.threadId === entry.thread);
      if (row?.state === 'running' || row?.state === 'completed') return;
      if (this.submitNotice.request === entry.id && this.submitNotice.phase === 'lookup') {
        this.submitFlow?.reset(this.submitNotice.ticket);
      }
      if (!this.receiptChannelOnline()) return;
      if (found && row && entry.id === this.codexComposerReceiptId && this.codexComposerFeedbackError &&
        row.state === 'native_queued' && !row.verifying) {
        this.codexComposerFeedback = '';
        this.codexComposerFeedbackError = false;
      }
      if (this.submitPresentation().entries.some((v: IslandEntry): boolean =>
        v.id === entry.id && v.action === entry.action)) {
        try {
          this.getUIContext().getPromptAction().showToast({ message: !found ? '暂未取得新回执，未重发' :
            (entry.action === 'occupied' ? '电脑仍在使用此任务' : '尚未确认执行，未重发') });
        } catch (_error) {}
      }
    };
    // Leave time for the read animation only; a real execution event wins immediately.
    setTimeout(finish, Math.max(0, 400 - (Date.now() - started)));
  }

  private showSubmitIsland(): boolean {
    return this.submitNotice.ticket > 0 && this.readingForeground && !this.codexImmersive &&
      this.mainSection === 'codex' && this.taskEngine === 'codex' && this.codexReplayRows.length === 0 &&
      (this.isCodexConversationOpen || this.showInlineStudio()) &&
      (this.codexNewTaskMode ? !this.submitNotice.thread : this.submitNotice.thread === this.selectedCodexTaskId);
  }

  private holdSubmitReceipt(): boolean {
    // The thread status may report active before the original queue ID is
    // confirmed. Reserve the tail's space, but reveal it only at handoff.
    return (this.submitLanded !== this.submitNotice.ticket && this.showSubmitIsland()) ||
      this.submitPresentation().entries.length > 0;
  }

  private hideSubmitBadge(message: CodexMessage, item: CodexQueueItem | undefined): boolean {
    if (item?.deliveryMode === 'native_queue' && item.state !== 'running' &&
      this.isCodexQueueItemCancelable(item) && this.submitPresentation().entries.some(
        (entry: IslandEntry): boolean => entry.id === item.queueId)) return true;
    if (!this.showSubmitIsland() || this.submitLanded === this.submitNotice.ticket) return false;
    if (!item) return message.id === 'local-' + this.submitNotice.request && message.deliveryState === 'sending';
    if (this.submitNotice.phase === 'steered' && this.submitNotice.request === item.queueId && item.state === 'running') return true;
    return this.submitNotice.request === item.queueId && !submitNeedsPanel(item.state, item.error, item.verifying) &&
      (item.state === 'running' || this.submitReplacesPanel());
  }

  private submitReplacesPanel(): boolean {
    if (!this.showSubmitIsland() || !this.submitNotice.thread || !this.isConnected ||
      this.codexChatUserBrowsing || this.codexQueueContinueItemId || this.pendingQueueControls.length > 0) return false;
    const items = this.codexStudioQueueItems();
    if (items.length !== 1) return false;
    const item = items[0];
    // Routine dispatch checks stay in place. A tap exposes the real queue;
    // actions, network errors and any unknown notice take precedence.
    return item.queueId === this.submitNotice.request && !submitNeedsPanel(item.state, item.error, item.verifying) &&
      !this.isCodexQueueItemSteerable(item) && !this.isCodexQueueItemContinuable(item) &&
      (item.state === 'queued' || item.state === 'native_submitting' || item.state === 'native_queued');
  }

  private resetCodexComposerMotion(): void {
    this.islandCancelTarget = '';
    this.islandReadGeneration++;
    this.islandCheck = '';
    this.islandDetails = '';
    this.submitFlow?.reset();
    if (this.codexComposerConfirmationTimer >= 0) clearTimeout(this.codexComposerConfirmationTimer);
    this.codexComposerConfirmationTimer = -1;
    this.codexComposerConfirmed = false;
    this.codexSendPressed = false;
    this.codexAttachmentPressed = false;
  }

  private showCodexComposerConfirmation(): void {
    if (this.submitNotice.ticket) return;
    if (this.mainSection !== 'codex' || (!this.isCodexConversationOpen && !this.useTwoPaneCodexLayout())) return;
    this.resetCodexComposerMotion();
    try {
      this.getUIContext().animateTo(codexFoldTiming(), () => { this.codexComposerConfirmed = true; });
    } catch (_error) { return; }
    this.codexComposerConfirmationTimer = setTimeout((): void => {
      this.codexComposerConfirmationTimer = -1;
      try {
        this.getUIContext().animateTo(codexFoldTiming(), () => { this.codexComposerConfirmed = false; });
      } catch (_error) { this.codexComposerConfirmed = false; }
    }, 850);
  }

  private shouldShowCodexComposerConfirmation(): boolean {
    return this.codexComposerConfirmed && !this.canSendRemoteCodexComposer();
  }

  private async sendRemoteCodexComposer(): Promise<void> {
    this.codexSettingsMenu = '';
    if (this.reviewTab && this.reviewTab !== 'chat') this.selectReviewTab('chat');
    if (this.codexNewTaskMode) {
      await this.createCodexTask();
    } else {
      const submitMode = this.codexDeliveryMode === 'desktop' ? this.desktopSubmitMode : 'enter';
      await this.sendCodexCommand(submitMode);
    }
  }

  private cancelCodexVoiceInput(): void {
    this.voicePressSequence++;
    this.codexVoiceTarget = false;
    this.codexVoiceListening = false;
    speechService.release().catch((): void => {});
  }

  private async toggleCodexVoiceInput(): Promise<void> {
    if (this.codexVoiceListening) {
      await speechService.stop();
      return;
    }
    if (this.isVoicePressing) return;
    const sequence = ++this.voicePressSequence;
    this.pendingVoiceSend = false;
    this.codexVoiceTarget = true;
    const started = await speechService.start();
    if (!started && sequence === this.voicePressSequence) {
      this.codexVoiceTarget = false;
      this.codexVoiceListening = false;
    }
  }

  private selectedCodexModelOption(): CodexModelOption | undefined {
    return this.codexModels.find(
      (model: CodexModelOption): boolean => model.model === this.selectedCodexModel);
  }

  private isCodexModelSettingsMenu(): boolean {
    return this.codexSettingsMenu === 'main' || this.codexSettingsMenu === 'models' ||
      this.codexSettingsMenu === 'effort' || this.codexSettingsMenu === 'speed';
  }

  private changeCodexSettingsPane(pane: string): void {
    this.getUIContext().animateTo(codexFoldTiming(), () => { this.codexSettingsMenu = pane; });
  }

  private selectedCodexModelLabel(): string {
    const model = this.selectedCodexModelOption();
    return model?.displayName || this.selectedCodexModel || '默认模型';
  }

  private codexReasoningEfforts(): string[] {
    const model = this.selectedCodexModelOption();
    const efforts = model?.supportedReasoningEfforts.map(
      (option: CodexReasoningOption): string => option.effort) ?? [];
    if (efforts.length > 0) {
      return efforts;
    }
    const fallback = this.selectedCodexEffort || model?.defaultReasoningEffort || 'medium';
    return [fallback];
  }

  private codexEffortLabel(): string {
    return this.codexEffortLabelFor(this.selectedCodexEffort);
  }

  private codexEffortLabelFor(effort: string): string {
    if (effort === 'low') return '低';
    if (effort === 'medium') return '中';
    if (effort === 'high') return '高';
    if (effort === 'xhigh') return '超高';
    if (effort === 'max') return '最高';
    if (effort === 'ultra') return 'Ultra（自动委派）';
    return effort;
  }

  private selectCodexModel(model: CodexModelOption): void {
    this.selectedCodexModel = model.model;
    if (!model.supportedReasoningEfforts.some(
      (option: CodexReasoningOption): boolean => option.effort === this.selectedCodexEffort)) {
      this.selectedCodexEffort = model.defaultReasoningEffort || 'medium';
    }
    this.selectedCodexServiceTier = '';
    this.codexSettingsMenu = '';
    this.scheduleCodexUiStateSave();
  }

  private selectCodexEffort(effort: string): void {
    this.selectedCodexEffort = effort;
    this.codexSettingsMenu = '';
    this.scheduleCodexUiStateSave();
  }

  private codexPermissionLabel(): string {
    return this.codexPermissionLabelFor(this.codexPermissionMode);
  }

  private codexPermissionLabelFor(mode: string): string {
    if (mode === 'autoApprove') return '自动审批';
    if (mode === 'readOnly') return '只读';
    if (mode === 'fullAccess') return this.codexFullAccessConfirm ? '再次点按：完全访问' : '完全访问权限';
    return '默认权限';
  }

  private selectCodexPermission(mode: string): void {
    if (mode === 'fullAccess' && !this.codexFullAccessConfirm) {
      this.codexFullAccessConfirm = true;
      this.statusText = '完全访问将取消沙箱和审批；请再次点按确认';
      this.statusIsError = true;
      return;
    }
    this.codexPermissionMode = mode;
    this.codexFullAccessConfirm = false;
    this.codexSettingsMenu = '';
    this.statusText = mode === 'fullAccess' ? '已启用完全访问权限' : '运行权限已更新';
    this.statusIsError = mode === 'fullAccess';
    this.scheduleCodexUiStateSave();
  }

  private codexServiceTierOptions(): string[] {
    const available = this.selectedCodexModelOption()?.serviceTiers ?? [];
    const result: string[] = [''];
    for (let index = 0; index < available.length; index += 1) {
      const tier = available[index];
      if (tier.length > 0 && tier !== 'default' && !result.includes(tier)) {
        result.push(tier);
      }
    }
    return result;
  }

  private codexServiceTierLabel(tier: string): string {
    if (tier.length === 0 || tier === 'default') return '标准';
    if (tier === 'priority' || tier === 'fast') return '快速（1.5×）';
    return tier;
  }

  private selectCodexServiceTier(tier: string): void {
    this.selectedCodexServiceTier = tier;
    this.codexSettingsMenu = '';
    this.scheduleCodexUiStateSave();
  }

  private selectCodexDeliveryMode(mode: string): void {
    if (this.codexPredictionEnabled) this.clearCodexPrediction();
    this.codexDeliveryMode = mode === 'desktop' || mode === 'cdp' || mode === 'native_queue' ?
      mode : 'background';
    if (this.codexImages.length && (this.codexDeliveryMode !== 'native_queue' || this.nativeQueueImages)) {
      this.imageUploads.start(this.codexImages);
    }
    if (this.codexPredictionEnabled) this.armCodexPredictionCheck(true);
    this.codexDesktopStreamText = '';
    remoteInputClient.setDesktopStreaming(this.codexDeliveryMode === 'cdp' &&
      (this.isCodexConversationOpen || this.useTwoPaneCodexLayout()));
    this.statusText = this.codexDeliveryMode === 'native_queue' ? '已切换为 Codex 原生队列，可点模型行查看任务设置，权限跟随电脑' :
      (this.codexDeliveryMode === 'cdp' ? '已切换为 CDP 桌面发送' :
      (this.codexDeliveryMode === 'desktop' ? '已切换为桌面输入框发送' : '已切换为默认发送模式'));
    this.statusIsError = false;
    this.scheduleCodexUiStateSave();
  }

  private selectDesktopSubmitMode(mode: string): void {
    this.desktopSubmitMode = mode === 'ctrl_enter' ? 'ctrl_enter' : 'enter';
    this.statusText = this.desktopSubmitMode === 'ctrl_enter' ?
      '桌面发送按钮将使用 Ctrl + 回车' : '桌面发送按钮将使用回车';
    this.statusIsError = false;
    this.scheduleCodexUiStateSave();
  }

  private async toggleSelectedCodexArchived(): Promise<void> {
    if (this.selectedCodexTaskId.length === 0 || this.isSelectedCodexRunning()) {
      return;
    }
    const next = !this.selectedCodexArchived;
    const sent = await remoteInputClient.setCodexArchived(this.selectedCodexTaskId, next);
    if (sent) {
      this.selectedCodexArchived = next;
      this.statusText = next ? '正在归档任务…' : '正在恢复任务…';
      this.statusIsError = false;
      setTimeout(() => remoteInputClient.requestCodexSnapshot(), 350);
    }
  }

  private codexTaskForMenu(): CodexTask | undefined {
    return this.codexTasks.find(
      (task: CodexTask): boolean => task.id === this.codexTaskMenuId);
  }

  private codexTaskMenuTitle(): string {
    return this.codexTaskForMenu()?.title || 'Codex 任务';
  }

  private openCodexTaskMenu(threadId: string, event: GestureEvent): void {
    const menuWidth = 176;
    const menuHeight = 184;
    const finger = event.fingerList.length > 0 ? event.fingerList[0] : undefined;
    const touchX = finger?.globalX ?? this.layoutViewportWidth / 2;
    const touchY = finger?.globalY ?? this.layoutViewportHeight / 2;
    this.codexTaskMenuX = touchX + menuWidth + 16 <= this.layoutViewportWidth ?
      touchX + 8 : Math.max(8, touchX - menuWidth - 8);
    this.codexTaskMenuY = touchY + menuHeight + 16 <= this.layoutViewportHeight ?
      touchY + 8 : Math.max(8, touchY - menuHeight - 8);
    if (this.codexTaskMenuAnimationTimer >= 0) {
      clearTimeout(this.codexTaskMenuAnimationTimer);
      this.codexTaskMenuAnimationTimer = -1;
    }
    this.codexTaskMenuExpanded = false;
    this.codexTaskMenuId = threadId;
    this.codexTaskRenameMode = false;
    this.codexTaskRenameText = '';
    this.triggerCodexTaskMenuHaptic();
    this.codexTaskMenuAnimationTimer = setTimeout(() => {
      this.codexTaskMenuAnimationTimer = -1;
      this.codexTaskMenuExpanded = true;
    }, 12);
  }

  private openCodexQueueMenu(message: CodexMessage, event: GestureEvent,
    previewText: string = '', stream?: CodexTimelineText): void {
    // Take a snapshot of what was visible at press time, not a reference to
    // a live timeline entry that can be replaced while the user is selecting.
    const source = stream?.text ?? (previewText || message.text);
    let text = formatCodexMessageForDisplay(message.role, source);
    if (!text.trim().length) {
      text = message.resources.map((resource: CodexResource): string => resource.title || resource.name)
        .filter((label: string): boolean => !!label).join('\n');
    }
    this.openChatMessageMenu(text, event, this.codexQueueItemForMessage(message));
  }

  private openChatMessageMenu(text: string, event: GestureEvent, item?: CodexQueueItem): void {
    const queued = item !== undefined && item.threadId === this.selectedCodexTaskId &&
      this.isCodexQueueItemCancelable(item);
    const snapshot = text.trim().length > 0 ? text : '';
    if (!snapshot && !queued) return;
    this.resetChatMessageMenu();
    const menuWidth = 154;
    const actions = (snapshot ? 2 : 0) + (queued ? 1 : 0) + (queued && item?.canEditText ? 1 : 0) +
      (queued && item !== undefined && this.isCodexQueueItemRetryable(item) ? 1 : 0);
    const menuHeight = 18 + actions * 44;
    const finger = event.fingerList[0];
    const touchX = finger?.globalX ?? this.layoutViewportWidth / 2;
    const touchY = finger?.globalY ?? this.layoutViewportHeight / 2;
    const bottom = this.layoutViewportHeight - this.keyboardInset - menuHeight - 12;
    this.codexQueueMenuX = touchX + menuWidth + 16 <= this.layoutViewportWidth ?
      touchX + 8 : Math.max(8, touchX - menuWidth - 8);
    this.codexQueueMenuY = Math.max(38, Math.min(bottom,
      touchY + 8 <= bottom ? touchY + 8 : touchY - menuHeight - 8));
    this.chatMenuText = snapshot;
    this.codexQueueMenuId = queued && item !== undefined ? item.queueId : '';
    this.triggerCodexTaskMenuHaptic();
    this.codexQueueMenuAnimationTimer = setTimeout((): void => {
      this.codexQueueMenuAnimationTimer = -1;
      this.codexQueueMenuExpanded = true;
    }, 12);
  }

  private codexMenuCanCancel(): boolean {
    return !!this.codexQueueMenuId && this.codexQueueItems.some((item: CodexQueueItem): boolean =>
      item.queueId === this.codexQueueMenuId && item.threadId === this.selectedCodexTaskId &&
      this.isCodexQueueItemCancelable(item));
  }

  private codexQueueCancelLabel(): string {
    const item = this.codexQueueItems.find((row: CodexQueueItem): boolean => row.queueId === this.codexQueueMenuId);
    if (!item || item.state !== 'waiting_user') return '取消排队';
    return item.deliveryMode === 'native_queue' && !this.isCodexQueueItemRetryable(item) &&
      !this.isCodexQueueItemRestorable(item) ? '核对并取消或关闭' : '取消这条指令';
  }

  private copyChatMenuMessage(): void {
    const text = this.chatMenuText;
    if (!text) return;
    this.closeCodexQueueMenu();
    this.copyCodexMessage(text);
  }

  private selectChatMenuMessage(): void {
    if (!this.chatMenuText) return;
    this.codexQueueMenuExpanded = false;
    this.codexQueueMenuId = '';
    this.chatSelectionOpen = true;
  }

  private resetChatMessageMenu(): void {
    this.clearQueueRetryConfirmation();
    if (this.codexQueueMenuAnimationTimer >= 0) clearTimeout(this.codexQueueMenuAnimationTimer);
    this.codexQueueMenuAnimationTimer = -1;
    this.codexQueueMenuExpanded = false;
    this.codexQueueMenuId = '';
    this.chatMenuText = '';
    this.chatSelectionOpen = false;
  }

  private closeCodexQueueMenu(): void {
    this.clearQueueRetryConfirmation();
    if (this.codexQueueMenuAnimationTimer >= 0) clearTimeout(this.codexQueueMenuAnimationTimer);
    this.codexQueueMenuExpanded = false;
    this.codexQueueMenuAnimationTimer = setTimeout((): void => this.resetChatMessageMenu(), 145);
  }

  private async cancelCodexQueueFromMenu(): Promise<void> {
    const queueId = this.codexQueueMenuId;
    if (queueId.length === 0) {
      return;
    }
    this.closeCodexQueueMenu();
    await this.cancelCodexQueueItemById(queueId);
  }

  private closeCodexTaskMenu(): void {
    if (this.codexTaskMenuId.length === 0) {
      return;
    }
    if (this.codexTaskMenuAnimationTimer >= 0) {
      clearTimeout(this.codexTaskMenuAnimationTimer);
    }
    this.codexTaskMenuExpanded = false;
    this.codexTaskMenuAnimationTimer = setTimeout(() => {
      this.codexTaskMenuAnimationTimer = -1;
      this.codexTaskMenuId = '';
      this.codexTaskRenameMode = false;
      this.codexTaskRenameText = '';
    }, 150);
  }

  private triggerCodexTaskMenuHaptic(): void {
    const effect: vibrator.VibratePreset = {
      type: 'preset',
      effectId: vibrator.HapticFeedback.EFFECT_SOFT,
      count: 1
    };
    const attribute: vibrator.VibrateAttribute = { usage: 'touch' };
    try {
      vibrator.startVibration(effect, attribute).catch((): void => {});
    } catch (_error) {
      // Some tablets and emulators do not include a vibrator.
    }
  }

  private isCodexTaskPinned(threadId: string): boolean {
    return this.pinnedCodexThreadIds.includes(threadId);
  }

  private toggleCodexTaskPinned(threadId: string): void {
    const next = [...this.pinnedCodexThreadIds];
    const index = next.indexOf(threadId);
    if (index >= 0) {
      next.splice(index, 1);
      this.statusText = '已取消置顶';
    } else {
      next.unshift(threadId);
      this.statusText = '任务已置顶';
    }
    this.pinnedCodexThreadIds = next;
    this.statusIsError = false;
    this.scheduleCodexUiStateSave();
    this.closeCodexTaskMenu();
  }

  private markCodexTaskUnread(threadId: string): void {
    const next: Record<string, number> = {};
    Object.keys(this.codexUnreadCounts).forEach((key: string): void => {
      next[key] = this.codexUnreadCounts[key];
    });
    next[threadId] = Math.max(1, next[threadId] ?? 0);
    this.codexUnreadCounts = next;
    this.codexLastSeenMessageIds[threadId] = '';
    if (threadId === this.selectedCodexTaskId) {
      this.codexUnreadMessages = next[threadId];
    }
    this.statusText = '已标记为未读';
    this.statusIsError = false;
    this.scheduleCodexUiStateSave();
    this.closeCodexTaskMenu();
  }

  private openCodexTaskRename(): void {
    this.codexTaskRenameText = this.codexTaskMenuTitle();
    this.codexTaskRenameMode = true;
  }

  private async renameCodexTaskFromMenu(): Promise<void> {
    const threadId = this.codexTaskMenuId;
    const name = this.codexTaskRenameText.trim();
    if (threadId.length === 0 || name.length === 0) {
      return;
    }
    const sent = await remoteInputClient.renameCodexTask(threadId, name);
    if (!sent) {
      return;
    }
    const tasks = [...this.codexTasks];
    const taskIndex = tasks.findIndex((task: CodexTask): boolean => task.id === threadId);
    if (taskIndex >= 0) {
      const task = this.cloneCodexTask(tasks[taskIndex]);
      task.title = name;
      tasks[taskIndex] = task;
      this.codexTasks = tasks;
    }
    if (threadId === this.selectedCodexTaskId) {
      this.selectedCodexTitle = name;
    }
    this.statusText = '正在重命名任务…';
    this.statusIsError = false;
    this.closeCodexTaskMenu();
    setTimeout(() => remoteInputClient.requestCodexSnapshot(), 350);
  }

  private isCodexTaskMenuRunning(): boolean {
    const task = this.codexTaskForMenu();
    return task !== undefined && this.effectiveCodexStatus(task) === 'active';
  }

  private async archiveCodexTaskFromMenu(): Promise<void> {
    const threadId = this.codexTaskMenuId;
    if (threadId.length === 0 || this.isCodexTaskMenuRunning()) {
      return;
    }
    const sent = await remoteInputClient.setCodexArchived(threadId, true);
    if (!sent) {
      return;
    }
    if (threadId === this.selectedCodexTaskId) {
      this.selectedCodexArchived = true;
    }
    this.statusText = '正在归档任务…';
    this.statusIsError = false;
    this.closeCodexTaskMenu();
    setTimeout(() => remoteInputClient.requestCodexSnapshot(), 350);
  }

  private handleCodexTaskTap(threadId: string): void {
    const now = Date.now();
    const isDoubleTap = threadId === this.lastCodexTaskTapId &&
      now - this.lastCodexTaskTapAt <= 450;
    this.lastCodexTaskTapId = threadId;
    this.lastCodexTaskTapAt = now;
    if (isDoubleTap && threadId === this.selectedCodexTaskId) {
      this.lastCodexTaskTapId = '';
      this.lastCodexTaskTapAt = 0;
      this.toggleCodexTasks();
      return;
    }
    if (threadId !== this.selectedCodexTaskId) {
      this.selectCodexTask(threadId);
    }
  }

  private applyCodexQueueSnapshot(items: CodexQueueItem[]): void {
    const previous = this.codexQueueItems;
    this.codexQueueSnapshotKnown = true;
    this.codexQueueItems = [...items];
    if (this.islandDetails && !items.some((row: CodexQueueItem): boolean =>
      row.queueId === this.islandDetails && this.isCodexQueueItemCancelable(row))) this.islandDetails = '';
    items.forEach((item: CodexQueueItem): void => this.confirmCodexQueueReceipt(item));
    this.reconcileSelectedCodexQueueMessages(previous);
  }

  private applyCodexQueueEvent(item: CodexQueueItem): void {
    const items = [...this.codexQueueItems];
    const existingIndex = items.findIndex(
      (current: CodexQueueItem): boolean => current.queueId === item.queueId);
    if (existingIndex >= 0) {
      items[existingIndex] = item;
    } else {
      items.push(item);
    }
    this.codexQueueItems = items;
    if (this.islandDetails && this.islandDetails === item.queueId &&
      !this.isCodexQueueItemCancelable(item)) this.islandDetails = '';
    this.confirmCodexQueueReceipt(item);
    if (item.state === 'running') {
      this.pendingCodexThreadId = item.threadId;
      this.rememberCodexTaskStatus(item.threadId, 'active');
      if (item.threadId === this.selectedCodexTaskId) {
        this.selectedCodexStatus = 'active';
      }
    } else if (item.state === 'waiting_user' || item.state === 'completed' ||
      item.state === 'failed' || isClosedCodexQueueReceipt(item.state)) {
      if (!this.hasRunningCodexQueueItem(item.threadId) && this.pendingCodexThreadId === item.threadId) {
        this.pendingCodexThreadId = '';
      }
      if (item.threadId !== this.selectedCodexTaskId || this.codexNewTaskMode) return;
      if (item.state === 'waiting_user') {
        this.statusText = item.error.length > 0 ? `发送已暂停：${item.error}` : '发送已暂停，请检查电脑';
        this.statusIsError = true;
      } else if (item.state === 'failed') {
        this.statusText = item.error.length > 0 ? `排队任务失败：${item.error}` : '排队任务执行失败';
        this.statusIsError = true;
      } else if (item.state === 'canceled') {
        this.statusText = '已取消排队任务';
        this.statusIsError = false;
      } else if (item.state === 'delivered') {
        this.statusText = '电脑已收到，未确认本轮完成';
        this.statusIsError = false;
      } else if (item.state === 'unconfirmed') {
        this.statusText = '已关闭待确认，是否执行仍未知；不会重发';
        this.statusIsError = false;
      }
    }
    this.reconcileSelectedCodexQueueMessages();
    if (item.state === 'completed' && item.threadId === this.selectedCodexTaskId) {
      setTimeout((): void => {
        if (item.threadId === this.selectedCodexTaskId && this.isConnected) {
          this.requestSelectedCodexThread(true);
          remoteInputClient.requestCodexSnapshot();
        }
      }, 120);
    }
  }

  private confirmCodexQueueReceipt(item: CodexQueueItem): void {
    const pending = this.pendingCodexSends.get(item.queueId);
    if (pending !== undefined && pending.threadId === item.threadId) {
      this.clearAcknowledgedCodexComposer(item.queueId);
    }
    // Only the last correlated local receipt may update this presentation. Replaying
    // other phones' history or yesterday's terminal entries must not produce fresh cards.
    if (this.codexComposerReceiptId !== item.queueId || this.codexComposerFeedbackThreadId !== item.threadId ||
      this.selectedCodexTaskId !== item.threadId) return;
    this.submitFlow?.receipt(item.threadId, item.queueId, item.state,
      submitNeedsPanel(item.state, item.error, item.verifying) || item.canContinue || !!item.steerTurnId,
      item.error, !!nativeIslandAction(item, this.selectedCodexActiveTurnId));
    if (item.state === 'running') {
      // A receipt also supersedes a delayed "resume and check" reply or
      // transport timeout for this same action. Keep the ID for completion.
      this.codexComposerFeedback = '';
      this.codexComposerFeedbackError = false;
    } else if (item.state === 'failed') {
      this.setCodexComposerFeedback(item.threadId, item.error || '电脑收到指令，但执行失败', true);
    } else if (item.state === 'canceled') {
      this.setCodexComposerFeedback(item.threadId, this.islandCancelTarget === item.queueId ? '' : '指令已取消');
    } else if (item.state === 'completed') {
      if ((this.submitNotice?.ticket && this.submitNotice.request === item.queueId) ||
        this.submitLandedRequest === item.queueId) {
        this.codexComposerFeedback = '';
        this.submitLandedRequest = '';
        this.codexComposerReceiptId = '';
      } else {
        this.setCodexComposerFeedback(item.threadId, '这条指令已完成');
      }
    } else if (item.state === 'delivered') {
      this.setCodexComposerFeedback(item.threadId, '电脑已收到，未确认本轮完成');
    } else if (item.state === 'unconfirmed') {
      this.setCodexComposerFeedback(item.threadId, '已关闭待确认，是否执行仍未知；不会重发');
    }
  }

  private hasRunningCodexQueueItem(threadId: string): boolean {
    return this.codexQueueItems.some(
      (item: CodexQueueItem): boolean => item.threadId === threadId && item.state === 'running');
  }

  private isCodexQueueItemVisible(item: CodexQueueItem): boolean {
    return item.state === 'queued' || item.state === 'running' ||
      item.state === 'native_submitting' || item.state === 'native_queued' ||
      item.state === 'waiting_unlock' || item.state === 'waiting_user' ||
      item.state === 'failed';
  }

  private isCodexQueueItemCancelable(item: CodexQueueItem): boolean {
    return item.state === 'queued' || item.state === 'native_queued' || item.state === 'native_submitting' ||
      item.state === 'waiting_unlock' || item.state === 'waiting_user';
  }

  private isCodexQueueItemContinuable(item: CodexQueueItem): boolean {
    return item.canContinue === true && item.state === 'native_queued' &&
      item.deliveryMode === 'native_queue' && item.position === 1;
  }

  private isCodexQueueItemSteerable(item: CodexQueueItem): boolean {
    return item.threadId === this.selectedCodexTaskId && item.state === 'native_queued' &&
      item.deliveryMode === 'native_queue' && !item.hasImage && !!item.steerTurnId &&
      (this.selectedCodexActiveTurnId.length === 0 || item.steerTurnId === this.selectedCodexActiveTurnId);
  }

  private isCodexQueueItemRestorable(item: CodexQueueItem): boolean {
    return item.canRestoreToQueue === true && item.state === 'waiting_user' && item.deliveryMode === 'native_queue';
  }

  private isCodexQueueItemRetryable(item: CodexQueueItem): boolean {
    return item.state === 'waiting_user' && (item.deliveryMode !== 'native_queue' ||
      (item.canRetryNative === true && item.startedAt === 0 && !item.receiptTurnId &&
        !item.steerTurnId && !item.canRestoreToQueue));
  }

  private clearCodexQueueContinueRequest(): void {
    if (this.codexQueueContinueTimer >= 0) clearTimeout(this.codexQueueContinueTimer);
    this.codexQueueContinueTimer = -1;
    this.codexQueueContinueItemId = '';
    this.codexQueueActionKind = '';
    this.codexQueueContinueRequestId = '';
    this.codexQueueContinueThreadId = '';
  }

  private finishCodexQueueContinueRequest(requestId: string, message: string, error: boolean): void {
    if (requestId.length === 0 || requestId !== this.codexQueueContinueRequestId) return;
    const threadId = this.codexQueueContinueThreadId;
    const queueId = this.codexQueueContinueItemId;
    this.clearCodexQueueContinueRequest();
    if (this.selectedCodexTaskId === threadId && this.codexComposerReceiptId === queueId) {
      const current = this.codexQueueItems.find((item: CodexQueueItem): boolean =>
        item.threadId === threadId && item.queueId === queueId);
      if (!current || (current.state !== 'running' && current.state !== 'completed')) {
        this.setCodexComposerFeedback(threadId, message, error, false, queueId);
        // Action acknowledgments don't certify execution. Drop the in-flight
        // control, but keep the same owner for the eventual running event.
        if (this.submitNotice?.request === queueId &&
          (this.submitNotice.phase === 'steering' || this.submitNotice.phase === 'waking')) {
          if (current?.state === 'native_queued') this.submitFlow?.control(threadId, queueId, 'queued');
          else this.submitFlow?.reset(this.submitNotice.ticket);
        }
        this.codexComposerReceiptId = queueId;
      }
    }
    if (this.isConnected) remoteInputClient.requestCodexQueueSnapshot().catch((): boolean => false);
  }

  private async continueCodexQueueItemById(queueId: string, action: string = 'continue',
    expectedTurnId: string = ''): Promise<void> {
    if (!this.canControlQueueItem(queueId) || this.codexQueueContinueItemId.length > 0) return;
    const item = this.codexQueueItems.find((value: CodexQueueItem): boolean => value.queueId === queueId);
    if (item === undefined || item.threadId !== this.selectedCodexTaskId) return;
    const steer = action === 'steer';
    const restore = action === 'restore';
    if ((steer && (this.isSelectedCodexWaitingForAnswer() || !this.isCodexQueueItemSteerable(item) ||
      item.steerTurnId !== expectedTurnId)) ||
      (restore && !this.isCodexQueueItemRestorable(item)) ||
      (!steer && !restore && !this.isCodexQueueItemContinuable(item))) return;
    const label = steer ? '引导' : (restore ? '放回队列' : '继续执行');
    const requestId = remoteInputClient.createRequestId();
    this.codexQueueContinueItemId = queueId;
    this.codexQueueActionKind = action;
    this.codexQueueContinueRequestId = requestId;
    this.codexQueueContinueThreadId = item.threadId;
    this.setCodexComposerFeedback(item.threadId, steer ? '正在核对原指令和当前轮次…' : '正在核对原指令和电脑会话…',
      false, false, queueId);
    if (!restore && !this.islandDetails) {
      this.submitFlow?.control(item.threadId, queueId, steer ? 'steering' : 'waking');
    }
    this.codexComposerReceiptId = queueId;
    this.codexQueueContinueTimer = setTimeout((): void => {
      this.finishCodexQueueContinueRequest(requestId, label + '未收到确认，已请求刷新原队列；不会自动重发', true);
    }, 55000);
    const sent = steer ? await remoteInputClient.steerCodexQueueItem(queueId, item.threadId, expectedTurnId, requestId) :
      await remoteInputClient.continueCodexQueueItem(queueId, item.threadId, requestId, restore);
    if (!sent) {
      this.finishCodexQueueContinueRequest(requestId, label + '未确认，请检查连接和原队列', true);
    }
  }

  private pendingCodexQueueItems(): CodexQueueItem[] {
    return this.codexQueueItems.filter((item: CodexQueueItem): boolean =>
      item.threadId === this.selectedCodexTaskId &&
        (this.isCodexQueueItemCancelable(item) || item.state === 'native_submitting'));
  }

  private codexStudioQueueItems(): CodexQueueItem[] {
    // Keep the actionable head or a blocked send in view; a running item is a receipt,
    // never a candidate for the cancel-queue action. Terminal history stays in history.
    const pending = this.pendingCodexQueueItems();
    pending.sort((a: CodexQueueItem, b: CodexQueueItem): number => {
      const ax = a.state === 'waiting_user' || a.state === 'waiting_unlock' ? 0 : 1;
      const bx = b.state === 'waiting_user' || b.state === 'waiting_unlock' ? 0 : 1;
      if (ax !== bx) return ax - bx;
      const ap = a.position > 0 ? a.position : Number.MAX_SAFE_INTEGER;
      const bp = b.position > 0 ? b.position : Number.MAX_SAFE_INTEGER;
      return ap !== bp ? ap - bp : a.enqueuedAt - b.enqueuedAt;
    });
    // A running receipt already has a badge on its bubble. Don't repeat
    // its prompt above the input; keep all actionable queue cards.
    return pending.concat(this.codexQueueItems.filter((item: CodexQueueItem): boolean =>
      item.threadId === this.selectedCodexTaskId && item.state === 'running' &&
      (!this.selectedCodexMessages || this.codexQueueMessageIndex(item, this.selectedCodexMessages) < 0)));
  }

  private localSteerTargets(message: CodexMessage): CodexQueueItem[] {
    if (message.role !== 'user' || !message.id.startsWith('local-')) return [];
    // Never bind a steering action by matching text, even for a repeated prompt.
    return this.codexQueueItems.filter((item: CodexQueueItem): boolean =>
      message.id === 'local-' + item.queueId && this.isCodexQueueItemSteerable(item));
  }

  private showStudioQueuePrompt(item: CodexQueueItem): boolean {
    // Keep context for a choice of several actions, errors and history browsing.
    if (!this.codexChatPinnedToBottom || this.codexChatUserBrowsing || item.verifying ||
      !['queued', 'native_queued', 'native_submitting'].includes(item.state)) return true;
    return this.codexStudioQueueItems().length !== 1 ||
      this.codexQueueMessageIndex(item, this.selectedCodexMessages) < 0;
  }

  private visibleStudioQueueItems(): CodexQueueItem[] {
    const items = this.codexStudioQueueItems();
    if (this.codexQueuePanelExpanded || items.length < 2) return items;
    const targets = items.filter((item: CodexQueueItem): boolean => this.isCodexQueueItemSteerable(item));
    const selected = targets.find((item: CodexQueueItem): boolean => item.queueId === this.codexComposerReceiptId);
    return [selected ?? targets.sort((a: CodexQueueItem, b: CodexQueueItem): number =>
      b.enqueuedAt - a.enqueuedAt)[0] ?? items[0]];
  }

  private shouldShowStudioComposerFeedback(): boolean {
    if (this.codexNewTaskMode) return !!this.codexComposerFeedback && this.codexComposerFeedbackThreadId === '';
    if (this.codexComposerFeedback.length === 0 ||
      this.codexComposerFeedbackThreadId !== this.selectedCodexTaskId) return false;
    return this.codexComposerFeedbackError || this.codexComposerReceiptId.length === 0 ||
      !this.codexQueueItems.some((item: CodexQueueItem): boolean =>
        item.threadId === this.selectedCodexTaskId && item.queueId === this.codexComposerReceiptId &&
        (item.state === 'running' || item.state === 'native_submitting' || this.isCodexQueueItemCancelable(item)));
  }

  private async checkStudioReceipt(item: CodexQueueItem): Promise<void> {
    if (!this.receiptChannelOnline() || item.threadId !== this.selectedCodexTaskId) return;
    const generation = this.codexComputerSwitchGeneration;
    const checked = await remoteInputClient.requestCodexQueueReceipt(item.threadId, item.queueId);
    if (generation !== this.codexComputerSwitchGeneration || item.threadId !== this.selectedCodexTaskId ||
      !this.codexQueueItems.some((row: CodexQueueItem): boolean => row.queueId === item.queueId &&
        row.state === item.state && row.verifying === item.verifying)) return;
    try {
      this.getUIContext().getPromptAction().showToast({
        message: checked ? '已查询原指令，暂未发现新状态' : '暂未取得新回执，未重发'
      });
    } catch (_error) {}
  }

  private codexStudioReceiptKey(item: CodexQueueItem): string {
    return item.queueId + ':' + item.state + ':' + item.verifying + ':' + item.position + ':' + item.canContinue + ':' +
      item.steerTurnId + ':' + item.canRestoreToQueue + ':' + item.canRetryNative + ':' +
      item.canEditSettings + ':' + item.canEditText + ':' + item.textRevision + ':' + item.error;
  }

  private codexStudioQueueTitle(item: CodexQueueItem): string {
    if (item.verifying) return '正在核对';
    if (item.state === 'native_queued') return item.position > 0 ? '已入队 · 第 ' + item.position + ' 位' : '已入队';
    if (item.state === 'running') return '正在执行';
    if (item.state === 'native_submitting') return item.error ? '正在核对' : '电脑已接收 · 等待 Codex 入队';
    if (item.state === 'waiting_unlock') return '等待电脑解锁';
    if (item.state === 'waiting_user' && item.deliveryMode === 'native_queue') {
      if (this.isCodexQueueItemRestorable(item)) return '引导未完成 · 可放回队列';
      return this.isCodexQueueItemRetryable(item) ? '尚未提交 · 可安全重试' : '执行结果未知 · 不会重发';
    }
    if (item.state === 'waiting_user') return '需要处理';
    if (item.state === 'queued' && item.deliveryMode === 'native_queue') return '电脑已接收 · 尚未提交';
    return 'Starly 待发送';
  }

  private codexStudioQueueHint(item: CodexQueueItem): string {
    const action = this.pendingQueueControls.find((control: PendingQueueControl): boolean => control.queueId === item.queueId);
    if (action) return action.action === 'retry' ? '正在等待电脑确认重试…' : '正在等待电脑确认取消…';
    if (item.verifying) return '正在核对原指令的执行回执，不会重发。';
    if (item.error.length > 0) return item.error;
    if (item.state === 'native_queued') return '等待 Codex 开始，尚未收到执行回执。';
    if (item.state === 'running') return '电脑已确认这条指令开始执行。';
    if (item.state === 'native_submitting') return '正在核对原指令，请勿重复发送。';
    if (item.state === 'queued') return '电脑 Bridge 已接收，等待处理。';
    return this.pendingCodexQueueLabel(item);
  }

  private pendingCodexQueueLabel(item: CodexQueueItem): string {
    if (item.verifying) return '正在核对原指令，不会重发';
    if (item.state === 'native_submitting') return item.error || '正在提交到 Codex 原生队列';
    if (item.state === 'native_queued') return item.error || (item.position > 0 ?
      `已入队 · 等待 Codex 执行 · 第 ${item.position} 个` : '已入队 · 等待 Codex 执行');
    if (item.state === 'queued' && item.deliveryMode === 'native_queue' && item.error.length > 0) return item.error;
    if (item.state === 'waiting_unlock') return '等待电脑解锁';
    if (item.state === 'waiting_user') return item.error || '发送已暂停，等待处理';
    return `排队中 · 第 ${this.codexQueuePosition(item)} 个`;
  }

  private queueEditableFromMenu(): CodexQueueItem | undefined {
    return this.codexQueueItems.find((row: CodexQueueItem): boolean => row.queueId === this.codexQueueMenuId &&
      row.threadId === this.selectedCodexTaskId && row.canEditText && this.canControlQueueItem(row.queueId));
  }

  private openQueueEdit(item: CodexQueueItem): void {
    if (!item.canEditText || !this.canControlQueueItem(item.queueId) ||
      item.threadId !== this.selectedCodexTaskId || this.taskEngine === 'deepseek') return;
    this.resetChatMessageMenu();
    this.clearQueueRetryConfirmation();
    this.queueEditComputer = this.codexMetricsComputerKey();
    this.queueEditError = '';
    this.queueEditing = item;
  }

  private queueEditSaving(): boolean {
    return this.pendingQueueControls.some((v: PendingQueueControl): boolean =>
      v.action === 'edit' && v.queueId === this.queueEditing?.queueId);
  }

  private queueEditBlock(): string {
    const original = this.queueEditing;
    if (!original || original.threadId !== this.selectedCodexTaskId ||
        this.queueEditComputer !== this.codexMetricsComputerKey()) return '连接已切换，请重新打开原指令';
    if (!this.isConnected) return '连接已中断，请等待重新连接后再保存';
    if (this.queueEditSaving()) return '';
    const current = this.codexQueueItems.find((row: CodexQueueItem): boolean =>
      row.queueId === original.queueId && row.threadId === original.threadId);
    if (!current || !current.canEditText || !this.canControlQueueItem(original.queueId)) {
      return '原指令已开始处理或不再可编辑，未提交修改';
    }
    return current.textRevision !== original.textRevision || current.text !== original.text ?
      '原指令已更新，请复制草稿后重新打开' : '';
  }

  private saveQueueEdit(text: string): void {
    if (!this.queueEditing || this.queueEditSaving() || this.queueEditBlock() || !text.trim()) return;
    this.queueEditError = '';
    void this.submitQueueControl(this.queueEditing, 'edit', text);
  }

  private orderEntries(lane: string): IslandEntry[] {
    return this.codexStudioQueueItems().filter((item: CodexQueueItem): boolean => item.state === lane)
      .map((item: CodexQueueItem): IslandEntry => islandEntryFor(item, ''));
  }

  private queueSorting(): boolean {
    return this.pendingQueueControls.some((v: PendingQueueControl): boolean =>
      v.threadId === this.selectedCodexTaskId && v.action === 'reorder');
  }

  private async applyQueueSort(lane: string, stamp: string, from: number, to: number): Promise<void> {
    const thread = this.selectedCodexTaskId;
    if (!thread || this.codexNewTaskMode || !this.receiptChannelOnline() || this.codexQueueContinueItemId ||
      this.islandCheck || this.pendingQueueControls.some((p: PendingQueueControl): boolean => p.threadId === thread)) return;
    const rows = this.codexStudioQueueItems().filter((item: CodexQueueItem): boolean => item.state === lane);
    const after = movedIds(rows.map((item: CodexQueueItem): IslandEntry => islandEntryFor(item, '')), stamp, from, to);
    if (!after.length) {
      try { this.getUIContext().getPromptAction().showToast({ message: '队列已变化，请重新拖动' }); } catch (_e) {}
      return;
    }
    const id = remoteInputClient.createRequestId();
    const check = (): void => this.finishQueueControl(id, '正在核对电脑队列，不会重发指令', true, true);
    const pending: PendingQueueControl = { requestId: id, queueId: rows[from].queueId, threadId: thread,
      action: 'reorder', timer: setTimeout(check, 16000) };
    this.pendingQueueControls = [...this.pendingQueueControls, pending];
    const sent = await remoteInputClient.reorderCodexQueue(thread, rows, after, id).catch((): boolean => false);
    if (!sent) check();
  }

  private canControlQueueItem(queueId: string): boolean {
    return this.isConnected && !this.codexNewTaskMode && this.codexQueueContinueItemId !== queueId &&
      (this.activeConnectionTransport !== 'gateway' || this.selectedGatewayDeviceOnline()) &&
      !this.pendingQueueControls.some((action: PendingQueueControl): boolean =>
        action.queueId === queueId || (action.action === 'reorder' && action.threadId === this.selectedCodexTaskId));
  }

  private clearQueueRetryConfirmation(): void {
    if (this.codexQueueRetryConfirmTimer >= 0) clearTimeout(this.codexQueueRetryConfirmTimer);
    this.codexQueueRetryConfirmTimer = -1;
    this.codexQueueRetryConfirmId = '';
    this.codexQueueRetryReason = '';
  }

  private resetQueueControls(): void {
    this.queueEditing = undefined;
    this.clearQueueRetryConfirmation();
    this.pendingQueueControls.forEach((action: PendingQueueControl): void => {
      clearTimeout(action.timer);
      remoteInputClient.stopPendingGatewayRetry(action.requestId);
    });
    this.pendingQueueControls = [];
  }

  private finishQueueControl(requestId: string, message: string, error: boolean, reconcile: boolean = false): void {
    const pending = this.pendingQueueControls.find((action: PendingQueueControl): boolean => action.requestId === requestId);
    if (!pending) return;
    if (error && pending.queueId === this.islandCancelTarget) this.islandCancelTarget = '';
    clearTimeout(pending.timer);
    this.pendingQueueControls = this.pendingQueueControls.filter(
      (action: PendingQueueControl): boolean => action.requestId !== requestId);
    remoteInputClient.stopPendingGatewayRetry(requestId);
    if ((reconcile || pending.action === 'edit' || pending.action === 'reorder') && this.isConnected) {
      remoteInputClient.requestCodexQueueSnapshot().catch((): boolean => false);
    }
    if (pending.threadId !== this.selectedCodexTaskId || this.codexNewTaskMode || this.taskEngine === 'deepseek') return;
    if (pending.action === 'reorder') {
      if (error) {
        try { this.getUIContext().getPromptAction().showToast({ message: message }); } catch (_error) {}
      }
      return;
    }
    if (pending.action === 'edit') {
      if (this.queueEditing?.queueId !== pending.queueId) return;
      if (error) {
        this.queueEditError = message;
        return;
      }
      this.queueEditing = undefined;
      try { this.getUIContext().getPromptAction().showToast({ message: '排队指令已更新' }); } catch (_error) {}
      return;
    }
    const current = this.codexQueueItems.find((item: CodexQueueItem): boolean =>
      item.queueId === pending.queueId && item.threadId === pending.threadId);
    if (!current || (pending.action === 'retry' ? !this.isCodexQueueItemRetryable(current) :
      !this.isCodexQueueItemCancelable(current))) return;
    this.statusText = message;
    this.statusIsError = error;
    if (error && (!this.codexComposerReceiptId || this.codexComposerReceiptId === pending.queueId)) {
      this.setCodexComposerFeedback(pending.threadId, message, true);
    }
  }

  private async submitQueueControl(item: CodexQueueItem, action: string, text: string = ''): Promise<void> {
    this.clearQueueRetryConfirmation();
    const requestId = remoteInputClient.createRequestId();
    const retry = action === 'retry';
    const label = action === 'edit' ? '修改' : retry ? '重试' : '取消';
    const check = (): void => this.finishQueueControl(requestId, label + '结果未确认，正在核对队列；不会自动重发', true, true);
    const pending: PendingQueueControl = { requestId: requestId, queueId: item.queueId,
      threadId: item.threadId, action: action, timer: setTimeout(check, action === 'edit' ? 16000 : 12000) };
    // The native send callback is not a receipt. Keep the item locked until
    // its own response or timeout, without blocking actions on other items.
    this.pendingQueueControls = [...this.pendingQueueControls, pending];
    this.statusText = '正在请求电脑' + label + '这条指令…';
    this.statusIsError = false;
    const sent = await (action === 'edit' ? remoteInputClient.editCodexQueueItem(
      item.threadId, item.queueId, item.textRevision, text, requestId) :
      retry ? remoteInputClient.retryCodexQueueItem(item.queueId, requestId) :
      remoteInputClient.cancelCodexQueueItem(item.queueId, requestId)).catch((): boolean => false);
    if (!sent) check();
  }

  private async cancelCodexQueueItemById(queueId: string): Promise<void> {
    const item = this.codexQueueItems.find((value: CodexQueueItem): boolean => value.queueId === queueId);
    if (item === undefined || item.threadId !== this.selectedCodexTaskId || !this.canControlQueueItem(queueId) ||
      !this.isCodexQueueItemCancelable(item)) return;
    await this.submitQueueControl(item, 'cancel');
  }

  private async retryCodexQueueItemById(queueId: string): Promise<void> {
    const item = this.codexQueueItems.find((value: CodexQueueItem): boolean => value.queueId === queueId);
    if (item === undefined || item.threadId !== this.selectedCodexTaskId || !this.canControlQueueItem(queueId) ||
      !this.isCodexQueueItemRetryable(item)) return;
    if (item.deliveryMode === 'native_queue' && this.nativeSendBlocked()) return;
    const uncertain = item.error.includes('不确定') || item.error.includes('未确认此前') ||
      item.error.includes('可能已点击');
    if (uncertain && (this.codexQueueRetryConfirmId !== queueId || this.codexQueueRetryReason !== item.error)) {
      this.clearQueueRetryConfirmation();
      this.codexQueueRetryConfirmId = queueId;
      this.codexQueueRetryReason = item.error;
      this.codexQueueRetryConfirmTimer = setTimeout((): void => this.clearQueueRetryConfirmation(), 10000);
      this.statusText = '发送结果尚未确认，请先检查电脑任务；确认未发送后再次点击重试';
      this.statusIsError = true;
      return;
    }
    await this.submitQueueControl(item, 'retry');
  }

  private normalizedCodexQueueTimestamp(item: CodexQueueItem): number {
    const timestamp = item.enqueuedAt > 0 ? item.enqueuedAt :
      (item.startedAt > 0 ? item.startedAt : Date.now());
    return timestamp > 100000000000 ? Math.floor(timestamp / 1000) : timestamp;
  }

  private codexQueueMatchesMessage(item: CodexQueueItem, message: CodexMessage): boolean {
    if (message.role !== 'user' || item.threadId !== this.selectedCodexTaskId || !this.isCodexQueueItemVisible(item) ||
      message.id.startsWith('local-')) return false;
    if (item.receiptTurnId) {
      return message.turnId === item.receiptTurnId && codexQueueMatchesContent(item, message);
    }
    if (!(message.timestamp > 0) || !(item.enqueuedAt > 0 || item.startedAt > 0)) return false;
    // Capture and enqueue are timestamped separately. Allow second rounding and
    // a small clock skew, not a three-minute lookback into unrelated history.
    const delay = message.timestamp - this.normalizedCodexQueueTimestamp(item);
    return delay >= -2 && delay <= 180 && codexQueueMatchesContent(item, message);
  }

  private codexQueueMessageIndex(item: CodexQueueItem, messages: CodexMessage[]): number {
    const localId = 'local-' + item.queueId;
    const local = messages.findIndex((row: CodexMessage): boolean => row.id === localId);
    if (!this.isCodexQueueItemVisible(item) || (local >= 0 && (item.state !== 'running' ||
      this.pendingCodexSends?.has(item.queueId) || (!item.receiptTurnId && (item.hasImage || !item.text.trim()))))) return local;
    // Without a common ID, require a unique match in both directions. The
    // displayed badge and the long-press actions must identify the same row.
    let index = -1;
    for (let i = 0; i < messages.length; i += 1) {
      if (!this.codexQueueMatchesMessage(item, messages[i])) continue;
      if (index >= 0) return local;
      index = i;
    }
    if (index < 0 || this.codexQueueItems.some((other: CodexQueueItem): boolean =>
      other.queueId !== item.queueId && (!item.receiptTurnId || !!other.receiptTurnId) &&
      this.codexQueueMatchesMessage(other, messages[index]))) return local;
    return index;
  }

  private codexQueueItemForMessage(message: CodexMessage): CodexQueueItem | undefined {
    if (message.role !== 'user' || this.selectedCodexTaskId.length === 0) return undefined;
    if (message.id.startsWith('local-')) {
      if (!isCodexTranscriptMessage(message)) return undefined;
      const queueId = message.id.substring('local-'.length);
      // A local echo has an identity: never target a different same-text send.
      return this.codexQueueItems.find((item: CodexQueueItem): boolean =>
        item.threadId === this.selectedCodexTaskId && item.queueId === queueId && this.isCodexQueueItemVisible(item));
    }
    for (let index = 0; index < this.codexQueueItems.length; index += 1) {
      const item = this.codexQueueItems[index];
      if (!this.codexQueueMatchesMessage(item, message)) continue;
      const owner = this.codexQueueMessageIndex(item, this.selectedCodexMessages);
      if (owner >= 0 && this.selectedCodexMessages[owner].id === message.id) return item;
    }
    return undefined;
  }

  private codexTimelineRows(capture?: CodexArchiveWindow): CodexTimelineRow[] {
    const messages = codexVisibleTranscript(this.selectedCodexMessages, this.selectedCodexTaskId, this.codexQueueItems);
    const rows = buildCodexTimeline(messages, this.selectedCodexActiveTurnId,
      this.codexChatUserBrowsing, this.codexFrozenTurnGroups, this.codexFocusReading, this.codexCommandArchive?.ids(), capture);
    return decorateCodexReadingRows(applyCodexDesktopPreview(rows, this.codexNewTaskMode ? '' : this.codexDesktopStreamText), capture);
  }

  private isIslandExitRow(row: CodexTimelineRow): boolean {
    return !!this.islandExitRow && row.kind === 'message' && row.items[0]?.id === this.islandExitRow;
  }

  // Keep only the old visual slot for the exit. The canonical list, commands
  // and receipts have already been updated; the disappearing row is inert.
  private retainIslandExit(shown: CodexTimelineRow[], rows: CodexTimelineRow[]): void {
    const id = this.islandCancelTarget;
    const local = 'local-' + id;
    if (!this.readingForeground || !this.canAnimateCodexCommandArchive() || this.codexCommandFold ||
      !this.codexQueueItems.some((v: CodexQueueItem): boolean =>
        v.threadId === this.selectedCodexTaskId && v.queueId === id && v.state === 'canceled')) return;
    const slot = shown.findIndex((row: CodexTimelineRow): boolean =>
      row.kind === 'message' && row.items[0]?.id === local);
    if (slot < 0 || slot > rows.length) {
      this.islandCancelTarget = '';
      return;
    }
    if (rows.some((row: CodexTimelineRow): boolean => row.key === shown[slot].key)) return;
    if (!this.islandExitRow) {
      const measured = this.codexCommandRowHeight(slot);
      if (measured < 1) {
        this.islandCancelTarget = '';
        return;
      }
      this.islandExitHeight = measured;
      this.islandExitOpacity = 1;
      this.islandExitRow = local;
      const timer = setTimeout((): void => {
        if (this.islandExitTimer !== timer) return;
        this.islandExitTimer = -1;
        this.islandExitRow = '';
        if (this.islandCancelTarget === id) this.islandCancelTarget = '';
        if (this.codexDisplayedRows.some((row: CodexTimelineRow): boolean =>
          row.items[0]?.id === local)) this.syncCodexListRows();
      }, 530);
      this.islandExitTimer = timer;
      try {
        this.getUIContext().keyframeAnimateTo({}, [
          { duration: 280, curve: Curve.EaseOut, event: (): void => { this.islandExitOpacity = 0; } },
          { duration: 250, curve: Curve.EaseInOut, event: (): void => { this.islandExitHeight = 0.5; } }
        ]);
      } catch (_error) {
        clearTimeout(timer);
        this.islandExitTimer = -1;
        this.islandExitRow = '';
        this.islandCancelTarget = '';
        return;
      }
    }
    if (this.islandExitRow === local) rows.splice(slot, 0, shown[slot]);
  }

  private syncCodexListRows(property: string = ''): void {
    if (property === 'selectedCodexMessages' && this.codexLiveRowPatched) {
      // A validated plain-text continuation replaced the array, not its slots.
      if (this.codexArchiveWindow) this.codexArchiveWindow.source = this.selectedCodexMessages;
      return;
    }
    if (this.codexReplayTurn && this.codexReplayTurn !== this.selectedCodexActiveTurnId) this.stopCodexReplay();
    const shown = this.codexDisplayedRows;
    const edges = this.codexTimelineEdges;
    const allow = !!edges && !this.codexFocusReading && !this.codexDesktopStreamText &&
      !this.codexNewTaskMode && !this.codexReplayTurn && !this.islandCancelTarget && !this.islandExitRow &&
      !this.codexCommandFold && (!this.codexCommandArchive || this.codexCommandArchive.next() < 0);
    let edge: CodexEdgeProjection | undefined = undefined;
    if (edges) {
      // Only planning is speculative. Never repeat a list notification,
      // message arrival or queue transition if an index becomes unusable.
      try {
        if (allow) edge = edges.project(property, this.selectedCodexMessages, this.selectedCodexActiveTurnId, shown);
        if (!edge) edges.reset(this.selectedCodexMessages, this.selectedCodexActiveTurnId, allow);
      } catch (_) {
        this.codexTimelineEdges = undefined;
        console.warn('[StarlyCore] timeline index unavailable, using full projections');
      }
    }
    const resume = property === 'archiveFold' && !this.islandExitRow && !this.codexChatUserBrowsing && !this.codexDesktopStreamText ?
      this.codexArchiveWindow : undefined;
    const part = resume?.tail(this.selectedCodexMessages);
    let prefix = 0;
    let rows: CodexTimelineRow[];
    if (edge) {
      prefix = edge.prefix;
      rows = edge.rows;
      this.codexArchiveWindow = undefined;
    } else if (resume && part && resume.prefix < shown.length) {
      prefix = resume.prefix;
      rows = decorateCodexReadingRows(buildCodexTimeline(part, this.selectedCodexActiveTurnId, false,
        this.codexFrozenTurnGroups, this.codexFocusReading, this.codexCommandArchive.ids()), undefined, resume);
    } else {
      const capture = this.selectedCodexMessages?.length >= 64 && !this.codexDesktopStreamText &&
        !this.codexChatUserBrowsing && this.codexCommandArchive && this.codexCommandArchive.next() >= 0 ?
        new CodexArchiveWindow(this.selectedCodexMessages) : undefined;
      rows = this.codexTimelineRows(capture);
      this.codexArchiveWindow = capture && capture.start >= 0 ? capture : undefined;
    }
    if (this.islandCancelTarget && !prefix) this.retainIslandExit(shown, rows);
    if (!edge?.atHead) {
      const tail = new CodexTimelineRow();
      tail.kind = 'tail';
      tail.key = 'starly-chat-tail';
      tail.liveReplyVisible = codexTimelineLiveReplyVisible(rows, this.selectedCodexActiveTurnId);
      tail.thinking = !tail.liveReplyVisible && codexBetweenSteps(rows, this.selectedCodexActiveTurnId);
      rows.push(tail);
    }
    // Mutate just the changed range and notify the native virtual list; a
    // reactive array alone can leave its native item count stale.
    let head = 0;
    let previousEnd = (edge?.end ?? shown.length) - prefix;
    while (head < previousEnd && head < rows.length && shown[head + prefix].key === rows[head].key) head++;
    let nextEnd = rows.length;
    while (previousEnd > head && nextEnd > head && shown[prefix + previousEnd - 1].key === rows[nextEnd - 1].key) {
      previousEnd--;
      nextEnd--;
    }
    if (previousEnd > head || nextEnd > head) {
      shown.splice(prefix + head, previousEnd - head, ...rows.slice(head, nextEnd));
    }
    // Streaming updates keep their keys; only replace changed presentation data.
    const changed: number[] = [];
    for (let index = 0; index < rows.length; index++) {
      const old = shown[prefix + index];
      const next = rows[index];
      if (old === next || updateCodexTimelineLiveText(old, next) ||
        (old.kind === next.kind && old.dateLabel === next.dateLabel &&
        old.showByline === next.showByline && old.previewText === next.previewText &&
        old.summary === next.summary && old.hasFailure === next.hasFailure && old.failureCount === next.failureCount &&
        old.finalReply === next.finalReply && old.hasArtifactShelf === next.hasArtifactShelf &&
        old.liveReplyVisible === next.liveReplyVisible && old.thinking === next.thinking &&
        old.artifacts.length === next.artifacts.length && old.artifacts.every((item: CodexTurnArtifact, i: number): boolean =>
          item.key === next.artifacts[i].key && item.image === next.artifacts[i].image &&
          (item.resource === next.artifacts[i].resource ||
            JSON.stringify(item.resource) === JSON.stringify(next.artifacts[i].resource))) &&
        old.items.length === next.items.length &&
        old.items.every((item: CodexMessage, i: number): boolean => item === next.items[i] ||
          this.sameCodexMessage(item, next.items[i])))) continue;
      next.renderRevision = old.renderRevision + 1;
      shown[prefix + index] = next;
      changed.push(prefix + index);
    }
    this.codexTimelineDataSource.update(shown, prefix + head, previousEnd - head, nextEnd - head, changed, !!edge);
    if (this.studioReadAnchor && (previousEnd > head || nextEnd > head) && prefix + head <= this.studioReadSlot) {
      this.preserveStudioActivity();
    }
  }

  private restoreCodexPredictionPreference(): void {
    const epoch = this.predictionPreferenceEpoch;
    codexUiStateStore.loadComposerPredictions(this.getContext()).then((enabled: boolean): void => {
      if (epoch !== this.predictionPreferenceEpoch) return;
      this.codexPredictionEnabled = enabled;
      // A notification can open the conversation before preferences finish loading.
      if (enabled) this.armCodexPredictionCheck(true);
    }).catch((): void => {});
  }

  private setCodexPredictionPreference(enabled: boolean): void {
    const epoch = ++this.predictionPreferenceEpoch;
    this.codexPredictionEnabled = enabled;
    this.clearCodexPrediction();
    if (enabled) this.armCodexPredictionCheck(true);
    codexUiStateStore.saveComposerPredictions(this.getContext(), enabled).catch((): void => {
      if (epoch !== this.predictionPreferenceEpoch) return;
      this.codexPredictionEnabled = false;
      this.clearCodexPrediction();
      this.statusText = '智能预测设置未保存，本次已关闭';
      this.statusIsError = true;
    });
  }

  private armCodexPredictionCheck(refresh: boolean): void {
    if (!this.codexPredictionEnabled || this.codexDeliveryMode !== 'native_queue' ||
      this.mainSection !== 'codex' || this.taskEngine !== 'codex' || !this.selectedCodexTaskId ||
      this.codexNewTaskMode || (!this.isCodexConversationOpen && !this.showInlineStudio()) ||
      this.codexCommand || this.predictionPending || this.predictionTimer >= 0 ||
      (this.requestedQuestionId && this.requestedQuestionThread === this.selectedCodexTaskId)) return;
    this.predictionRecoverThread = this.selectedCodexTaskId;
    if (refresh && this.isConnected && this.readingForeground) this.requestSelectedCodexThread(true);
  }

  private clearCodexPrediction(recover: boolean = false): void {
    this.predictionGeneration++;
    this.predictionRecoverThread = '';
    this.predictionPending = '';
    this.predictionKey = '';
    this.predictionTurn = '';
    if (this.predictionTimer >= 0) clearTimeout(this.predictionTimer);
    this.predictionTimer = -1;
    this.codexPredictionText = '';
    remoteInputClient.cancelCodexPrediction();
    if (recover) this.armCodexPredictionCheck(false);
  }

  // Only a fresh response for the open task can recover a missed completion.
  // A cold history restore, pagination, a stale reply or a different task must not spend quota.
  private observeCodexPredictionDetail(detail: CodexThreadDetail): void {
    if (!this.codexPredictionEnabled || !this.isConnected || !this.readingForeground ||
      detail.id !== this.selectedCodexTaskId || detail.revision < 0 ||
      this.codexNewTaskMode || this.codexDeliveryMode !== 'native_queue') return;
    if (this.selectedCodexActiveTurnId) {
      this.observeCodexPredictionTurn(this.selectedCodexActiveTurnId);
      return;
    }
    if (this.selectedCodexStatus !== 'idle') return;
    const recovering = this.predictionRecoverThread === detail.id;
    if (recovering && ['latest', 'delta', 'caught_up'].includes(detail.updateMode)) {
      // A verified replay head can acknowledge changes already merged while the app was backgrounded.
      const messages = detail.updateMode === 'caught_up' ? this.selectedCodexMessages : detail.messages;
      for (let i = messages.length - 1; i >= 0; i--) {
        const msg = messages[i];
        if (msg.role !== 'assistant' && msg.role !== 'user') continue;
        const age = Date.now() - msg.timestamp * 1000;
        if (msg.role !== 'assistant' || msg.phase === 'commentary' || !msg.turnId || !msg.text.trim() ||
          (msg.turnState ? msg.turnState !== 'completed' : msg.phase !== 'final_answer') ||
          (detail.completedTurnId && detail.completedTurnId !== msg.turnId) ||
          !msg.timestamp || age < -60000 || age > 30 * 60 * 1000) return;
        this.predictionRecoverThread = '';
        this.observeCodexPredictionTurn(msg.turnId);
        return;
      }
    }
    if (this.predictionTurn) this.observeCodexPredictionTurn('');
  }

  private observeCodexPredictionTurn(turnId: string): void {
    if (!this.codexPredictionEnabled || this.codexDeliveryMode !== 'native_queue' ||
      !this.readingForeground || this.taskEngine !== 'codex' || this.mainSection !== 'codex' ||
      (!this.isCodexConversationOpen && !this.showInlineStudio())) return;
    if (turnId && turnId !== this.predictionTurn) {
      this.clearCodexPrediction();
      this.predictionTurn = turnId;
    }
    const key = this.codexPredictionSource();
    if (!key || this.predictionKey === key || this.predictionPending || this.predictionTimer >= 0) return;
    const attempts = this.predictionAttempts.get(key) ?? 0;
    if (attempts >= 2) return;
    const generation = this.predictionGeneration;
    const thread = this.selectedCodexTaskId;
    const turn = this.predictionTurn;
    this.predictionTimer = setTimeout((): void => {
      this.predictionTimer = -1;
      if (generation !== this.predictionGeneration || key !== this.codexPredictionSource()) return;
      this.predictionPending = key;
      this.predictionAttempts.set(key, attempts + 1);
      if (this.predictionAttempts.size > 40) {
        this.predictionAttempts.delete(Array.from(this.predictionAttempts.keys())[0]);
      }
      const finish = (text?: string): void => {
        if (generation !== this.predictionGeneration || this.predictionPending !== key) return;
        this.predictionPending = '';
        if (key !== this.codexPredictionSource()) return;
        if (text === undefined) {
          this.observeCodexPredictionTurn('');
          return;
        }
        // A normal empty result or a dismissed suggestion is final, unlike a transient failure.
        this.predictionAttempts.set(key, 2);
        if (!text) return;
        this.predictionKey = key;
        this.codexPredictionText = text;
      };
      remoteInputClient.requestCodexPrediction(thread, turn, attempts > 0)
        .then(finish).catch((): void => finish());
    }, attempts === 0 ? 650 : 8500);
  }

  private codexPredictionSource(): string {
    if (!this.codexPredictionEnabled || !this.predictionTurn || !this.selectedCodexTaskId ||
      this.codexDeliveryMode !== 'native_queue' || this.taskEngine !== 'codex' || this.mainSection !== 'codex' ||
      !this.isConnected || !this.readingForeground || (!this.isCodexConversationOpen && !this.showInlineStudio()) ||
      this.codexNewTaskMode || this.selectedCodexArchived || this.selectedCodexStatus !== 'idle' ||
      this.selectedCodexActiveTurnId || this.pendingCodexThreadId === this.selectedCodexTaskId ||
      this.codexCommand || this.codexVoiceListening || this.codexVoiceTarget || this.codexImagePicking ||
      this.codexImages.length > 0 || this.isSelectedCodexWaitingForAnswer() ||
      (this.requestedQuestionId && this.requestedQuestionThread === this.selectedCodexTaskId) ||
      this.studioPendingApprovals().length || this.hasRunningCodexQueueItem(this.selectedCodexTaskId) ||
      this.codexStudioQueueItems().length ||
      Array.from(this.pendingCodexSends.values()).some((item: PendingCodexSend): boolean =>
        item.threadId === this.selectedCodexTaskId)) return '';
    for (let i = this.selectedCodexMessages.length - 1; i >= 0; i--) {
      const msg = this.selectedCodexMessages[i];
      if (msg.turnId && msg.turnId !== this.predictionTurn) return '';
      if (msg.role !== 'assistant' && msg.role !== 'user') continue;
      if (msg.role !== 'assistant' || msg.turnId !== this.predictionTurn || msg.phase === 'commentary' ||
        !msg.text.trim() || (msg.turnState && msg.turnState !== 'completed')) return '';
      // Late duplicate completion notifications must not revive an old conversation.
      if (msg.timestamp && Date.now() - msg.timestamp * 1000 > 30 * 60 * 1000) return '';
      return this.selectedCodexTaskId + ':' + this.predictionTurn;
    }
    return '';
  }

  private visibleCodexPrediction(): string {
    return this.codexPredictionText && this.predictionKey && this.predictionKey === this.codexPredictionSource() ?
      this.codexPredictionText : '';
  }

  private acceptCodexPrediction(): void {
    const text = this.visibleCodexPrediction();
    this.clearCodexPrediction();
    if (text && !this.codexCommand) this.codexCommand = text;
  }

  private restoreCodexFocusReading(): void {
    const epoch = this.codexFocusPreferenceEpoch;
    codexUiStateStore.loadFocusReading(this.getContext()).then((value: boolean): void => {
      if (epoch === this.codexFocusPreferenceEpoch) this.codexFocusReading = value;
    }).catch((): void => {});
  }

  private onCodexForegroundChange(): void {
    if (!this.readingForeground) this.submitFlow?.reset();
    this.syncCodexReadingBars();
    this.syncCodexReceiptClocks?.(this.receiptChannelOnline());
    if (this.readingForeground && remoteInputClient.deferGatewayRefresh?.((): void => {
      if (this.readingForeground) this.onCodexForegroundChange();
    })) return;
    if (!this.readingForeground && this.codexPredictionEnabled) this.clearCodexPrediction(true);
    if (this.readingForeground && this.isConnected && this.codexPredictionEnabled &&
      this.predictionRecoverThread && this.predictionRecoverThread === this.selectedCodexTaskId) {
      this.requestSelectedCodexThread(true, true);
    } else if (this.readingForeground && this.isConnected && this.mainSection === 'codex' &&
      this.taskEngine === 'codex' && this.codexAutoRefreshTimer >= 0) {
      void this.refreshCodexMetrics?.();
      this.refreshCodexAutomatically(remoteInputClient.canResumeCodexThread?.(this.selectedCodexTaskId) === true &&
        !this.selectedCodexGoal.goalId);
    }
  }

  private syncCodexReadingBars(): void {
    const active = this.codexImmersive && this.readingForeground &&
      (this.isCodexConversationOpen || this.showInlineStudio());
    this.codexReadingBars.showContentOnly(active ? this.getUIContext().getWindowName() : undefined);
  }

  private resetCodexImmersion(): void {
    this.reviewTab = 'chat';
    this.reviewExpanded = '';
    if (this.codexPredictionEnabled) this.clearCodexPrediction();
    this.codexRevealActivityId = '';
    this.studioJumpGeneration++;
    this.studioReadAnchor = '';
    this.studioHighlight = '';
    this.studioContextId = '';
    this.reorderLane = '';
    this.stopCodexReplay?.();
    this.codexImmersive = false;
    this.codexReadingDownAt = 0;
    this.codexReadingResizePending = false;
    this.codexReadingAnchor = '';
    this.codexReadingAnchorY = undefined;
  }

  private handleCodexReadingTap(event: ClickEvent): void {
    const touch = event.source !== SourceType.Mouse;
    const started = this.codexReadingDownAt;
    this.codexReadingDownAt = 0;
    if (touch && (!started || Date.now() - started >= 400)) return;
    if (this.codexNewTaskMode || !this.selectedCodexTaskId || this.codexSettingsMenu ||
      this.codexStatusDetailsVisible || this.chatMenuText || this.chatSelectionOpen || this.codexQueueMenuId ||
      this.codexChatViewerKind || this.codexStudioDrawer || this.codexFilePanelOpen ||
      this.codexFullAccessConfirm || this.codexGoalEditing || this.codexVoiceListening ||
      this.codexImagePicking || this.codexHistoryRestoring || this.codexChatJumping) return;
    if (touch && this.codexReadingWasFollowing) {
      this.codexChatPinnedToBottom = true;
      this.codexChatUserBrowsing = false;
      this.armCodexCommandArchive();
    }
    if (this.keyboardInset > 0 || (touch && this.codexReadingHadKeyboard)) {
      this.dismissKeyboardForBack();
      return;
    }
    this.setCodexImmersion(!this.codexImmersive);
  }

  private setCodexImmersion(hidden: boolean): void {
    if (hidden === this.codexImmersive) return;
    if (hidden) this.submitFlow?.reset();
    this.codexReadingAnchor = this.codexChatPinnedToBottom || this.isCodexHistoryAtStart() ?
      '' : this.visibleCodexReadingId();
    this.codexReadingAnchorY = this.codexHistoryAnchorY(this.codexReadingAnchor);
    this.codexReadingResizePending = true;
    this.getUIContext().animateTo(codexReadingTiming(hidden), (): void => {
      this.codexImmersive = hidden;
    });
  }

  private restoreCodexReadingPosition(previous: Area, next: Area): void {
    this.codexReadingResizePending = false;
    if (this.codexChatJumping || this.codexHistoryRestoring) return;
    if (this.codexChatPinnedToBottom && !this.codexChatUserBrowsing) {
      this.performCodexChatBottomScroll(false);
      return;
    }
    // Account for the change in the list's origin and any correction ArkUI already applied.
    const before = this.codexReadingAnchorY;
    const after = this.codexHistoryAnchorY(this.codexReadingAnchor);
    if (before === undefined || after === undefined) return;
    const delta = codexHistoryAnchorCorrection(after + Number(next.globalPosition.y),
      before + Number(previous.globalPosition.y));
    if (delta === 0) return;
    try { this.codexChatScroller.scrollBy(0, delta); } catch (_error) {}
  }

  private toggleCodexFocusReading(): void {
    this.reviewTab = 'chat';
    this.stopCodexReplay?.();
    this.pauseCodexChatFollowing();
    this.resetCodexCommandArchive?.();
    this.codexFocusPreferenceEpoch += 1;
    this.codexFocusReading = !this.codexFocusReading;
    this.codexFrozenTurnGroups = codexTimelineGroupMembership(
      this.selectedCodexMessages, this.selectedCodexActiveTurnId, this.codexFocusReading);
    this.syncCodexListRows();
    codexUiStateStore.saveFocusReading(this.getContext(), this.codexFocusReading).catch((): void => {
      try {
        this.getUIContext().getPromptAction().showToast({ message: '本次阅读设置已生效，未能保存到设备' });
      } catch (_error) {}
    });
  }

  private codexTimelineRenderKey(row: CodexTimelineRow): string {
    return row.key;
  }

  private codexTimelineNativeKey(row: CodexTimelineRow): string {
    return `${this.codexTimelineRenderKey(row)}:${row.renderRevision}`;
  }

  private isCodexTurnProcessExpanded(row: CodexTimelineRow): boolean {
    const ids = this.codexFocusReading ? this.codexFocusExpandedTurnItemIds : this.codexExpandedTurnItemIds;
    return row.items.some((item: CodexMessage): boolean =>
      ids.includes(item.id) || item.aliases.some((id: string): boolean => ids.includes(id)));
  }

  private activateCodexTurnProcess(visible: CodexTimelineRow): void {
    if (visible.items.length === 0) return;
    const current = resolveCodexTimelineProcess(this.codexTimelineRows(), visible);
    if (current !== undefined) {
      if (this.studioContextId && this.studioContextStart(current) >= 0) this.studioContextId = '';
      this.toggleCodexTurnProcess(current, true);
    } else if (visible.items.some((anchor: CodexMessage): boolean =>
      this.selectedCodexMessages.some((item: CodexMessage): boolean =>
        item.turnId === anchor.turnId && (item.id === anchor.id || item.aliases.includes(anchor.id))))) {
      // A browse freeze can temporarily show the same records as individual rows.
      this.toggleCodexTurnProcess(visible, true);
    }
  }

  private canExpandCodexInlineActivity(message: CodexMessage): boolean {
    return message.activityKind !== 'image' && (!this.codexFocusReading ||
      message.activityDetail.length > 0 || message.activityDetailVersion === 1);
  }

  private isCodexActivityOpen(message: CodexMessage): boolean {
    return this.codexExpandedActivityIds.includes(message.id) ||
      message.aliases.some((alias: string): boolean => this.codexExpandedActivityIds.includes(alias));
  }

  private animateCodexFold(change: () => void): void {
    this.pauseCodexChatFollowing();
    this.getUIContext().animateTo(codexFoldTiming(), change);
  }

  private activateCodexInlineActivity(id: string, event?: ClickEvent): void {
    // A live sync can replace a row in place. Resolve the current item so
    // opening the picture still uses the newest resources for this activity.
    const message = this.selectedCodexMessages.find((item: CodexMessage): boolean =>
      item.role === 'activity' && (item.id === id || item.aliases.includes(id)));
    if (message === undefined) return;
    if (message.activityKind === 'image') {
      if (message.images?.length && !this.availableCodexActivityImages(message).length && transcriptThumbnail(message)) {
        this.openChatImage(transcriptThumbnail(message), event);
        return;
      }
      this.openCodexActivityImages(message, event);
      return;
    }
    if (!this.canExpandCodexInlineActivity(message)) return;
    this.animateCodexFold(() => {
      const closing = this.isCodexActivityOpen(message);
      this.codexRevealActivityId = closing || this.codexFocusReading ? '' : message.id;
      this.codexRevealActivityUntil = Date.now() + 1400;
      this.codexExpandedActivityIds = closing ?
        this.codexExpandedActivityIds.filter((itemId: string): boolean =>
          itemId !== message.id && !message.aliases.includes(itemId)) :
        [...this.codexExpandedActivityIds, message.id];
    });
  }

  private revealCodexActivity(message: CodexMessage): void {
    if (this.codexRevealActivityId !== message.id || Date.now() > this.codexRevealActivityUntil ||
      !this.isCodexActivityOpen(message) || this.codexHistoryRestoring) return;
    const replay = this.codexReplayRows.length > 0;
    const index = replay ? codexTimelineItemIndex(this.codexReplayRows, message.id) :
      codexTimelineIndexOf(this.codexDisplayedRows, message.id);
    if (index < 0) return;
    const scroller = replay ? this.codexReplayScroller : this.codexChatScroller;
    try {
      const rect = scroller.getItemRect(index);
      const excess = rect.y + rect.height + 18 - this.codexCommandViewportHeight;
      if (excess > 0 && rect.y > 8 && rect.height > 0 && this.codexCommandViewportHeight > 0) {
        scroller.scrollTo({ xOffset: 0, yOffset: scroller.currentOffset().yOffset + Math.min(excess, rect.y - 8),
          animation: { duration: 210, curve: Curve.EaseOut } });
      }
    } catch (_error) {}
  }

  private toggleCodexTurnProcess(row: CodexTimelineRow, revealFailure: boolean = false): void {
    if (row.items.length === 0) return;
    const ids: string[] = [];
    row.items.forEach((item: CodexMessage): void => { ids.push(item.id, ...item.aliases); });
    this.animateCodexFold(() => {
      const previous = this.codexFocusReading ? this.codexFocusExpandedTurnItemIds : this.codexExpandedTurnItemIds;
      const wasExpanded = this.isCodexTurnProcessExpanded(row);
      const next = wasExpanded ?
        previous.filter((id: string): boolean => !ids.includes(id)) : [...previous, row.items[row.items.length - 1].id];
      if (this.codexFocusReading) this.codexFocusExpandedTurnItemIds = next;
      else this.codexExpandedTurnItemIds = next;
      // On an explicit tap, show one available failure detail immediately.
      // Other failures still load on demand so long rounds stay responsive.
      if (revealFailure && !wasExpanded && row.failureCount > 0) {
        const failure = row.items.find((item: CodexMessage): boolean =>
          isCodexArchivableCommand(item) && item.activityStatus === 'failed' && this.canExpandCodexInlineActivity(item));
        if (failure !== undefined && !this.codexExpandedActivityIds.includes(failure.id)) {
          this.codexExpandedActivityIds = [...this.codexExpandedActivityIds, failure.id];
        }
      }
    });
  }

  private codexQueueMenuNeedsRetry(): boolean {
    return this.codexQueueItems.some((item: CodexQueueItem): boolean =>
      item.queueId === this.codexQueueMenuId && this.isCodexQueueItemRetryable(item));
  }

  private async retryCodexQueueFromMenu(): Promise<void> {
    const queueId = this.codexQueueMenuId;
    if (queueId.length === 0 || !this.codexQueueMenuNeedsRetry()) {
      return;
    }
    await this.retryCodexQueueItemById(queueId);
    if (this.codexQueueMenuId === queueId && this.codexQueueRetryConfirmId !== queueId) this.closeCodexQueueMenu();
  }

  private cloneCodexMessage(source: CodexMessage, media: CodexMessage = source): CodexMessage {
    const message = new CodexMessage();
    message.renderKey = source.renderKey;
    if (source.retainedMedia) message.retainedMedia = true;
    message.id = source.id;
    message.aliases = [...source.aliases];
    message.role = source.role;
    message.phase = source.phase;
    message.text = source.text;
    message.activityKind = source.activityKind;
    message.activityStatus = source.activityStatus;
    message.activityDetail = source.activityDetail;
    message.activityDetailVersion = source.activityDetailVersion;
    message.imageCount = media.imageCount;
    message.images = [...media.images];
    message.resources = media.resources.map((sourceResource: CodexResource): CodexResource => {
      const resource = new CodexResource();
      resource.kind = sourceResource.kind;
      resource.title = sourceResource.title;
      resource.url = sourceResource.url;
      resource.resourceId = sourceResource.resourceId;
      resource.name = sourceResource.name;
      resource.mimeType = sourceResource.mimeType;
      resource.size = sourceResource.size;
      resource.downloadable = sourceResource.downloadable;
      resource.unavailableReason = sourceResource.unavailableReason;
      resource.previewUnavailableReason = sourceResource.previewUnavailableReason;
      resource.previewProtocol = sourceResource.previewProtocol;
      resource.previewKind = sourceResource.previewKind;
      resource.hasThumbnail = sourceResource.hasThumbnail;
      resource.version = sourceResource.version;
      resource.line = sourceResource.line;
      resource.inlineRanges = sourceResource.inlineRanges.map((sourceRange: CodexInlineRange): CodexInlineRange => {
        const range = new CodexInlineRange();
        range.start = sourceRange.start;
        range.length = sourceRange.length;
        range.kind = sourceRange.kind;
        range.imageIndex = sourceRange.imageIndex;
        return range;
      });
      return resource;
    });
    message.timestamp = source.timestamp;
    message.turnId = source.turnId;
    message.turnState = source.turnState;
    message.deliveryState = source.deliveryState;
    return message;
  }

  private queueMessageFromItem(item: CodexQueueItem): CodexMessage {
    const message = new CodexMessage();
    message.id = `local-${item.queueId}`;
    message.role = 'user';
    message.text = item.text.trim().length > 0 ? item.text : (item.hasImage ? item.imageCount + ' 张图片' : '排队指令');
    message.imageCount = item.hasImage ? Math.max(1, item.imageCount ?? 0) : 0;
    message.timestamp = this.normalizedCodexQueueTimestamp(item);
    message.turnId = message.id;
    message.deliveryState = item.state;
    return message;
  }

  private reconcileSelectedCodexQueueMessages(previousItems: CodexQueueItem[] = []): void {
    const threadId = this.selectedCodexTaskId;
    if (threadId.length === 0) {
      return;
    }
    const currentItems = this.codexQueueItems.filter(
      (item: CodexQueueItem): boolean => item.threadId === threadId);
    if (!currentItems.length && !previousItems.length && this.codexTimelineEdges?.matches(this.selectedCodexMessages)) return;
    const isQueueOverlay = (state: string): boolean => state === 'queued' || state === 'running' ||
      state === 'native_submitting' || state === 'native_queued' || state === 'waiting_unlock' ||
      state === 'waiting_user' || state === 'failed' || isClosedCodexQueueReceipt(state);
    const hasQueueDeliveryState = this.selectedCodexMessages.some((message: CodexMessage): boolean =>
      isQueueOverlay(message.deliveryState));
    if (currentItems.length === 0 && previousItems.length === 0 && !hasQueueDeliveryState) {
      return;
    }
    const currentIds = new Set<string>();
    const closedIds = new Set<string>();
    currentItems.forEach((item: CodexQueueItem): void => {
      currentIds.add(item.queueId);
      if (isClosedCodexQueueReceipt(item.state) || item.state === 'completed') closedIds.add(item.queueId);
    });
    const previousIds = new Set<string>();
    previousItems.forEach((item: CodexQueueItem): void => {
      if (item.threadId === threadId) previousIds.add(item.queueId);
    });
    const messages: CodexMessage[] = [];
    for (let index = 0; index < this.selectedCodexMessages.length; index += 1) {
      const source = this.selectedCodexMessages[index];
      const localQueueId = source.id.startsWith('local-') ?
        source.id.substring('local-'.length) : '';
      // A cached projection may predate the first snapshot we receive. Only
      // a full queue for this connection can prove a missing entry is stale.
      // Sending and uncertain local drafts are not queue projections.
      if (localQueueId.length > 0) {
        if (!isCodexTranscriptMessage(source) || closedIds.has(localQueueId)) continue;
        const cachedQueueRow = this.codexQueueSnapshotKnown && isQueueOverlay(source.deliveryState);
        if (!currentIds.has(localQueueId) && (previousIds.has(localQueueId) || cachedQueueRow) &&
          !this.pendingCodexSends.has(localQueueId)) continue;
      }
      if (localQueueId.length === 0 && isQueueOverlay(source.deliveryState)) {
        const copy = this.cloneCodexMessage(source);
        copy.deliveryState = '';
        messages.push(copy);
      } else {
        messages.push(source);
      }
    }
    const freshLocalIds: string[] = [];
    const replacedEchoes = new Set<string>();
    for (let itemIndex = 0; itemIndex < currentItems.length; itemIndex += 1) {
      const item = currentItems[itemIndex];
      // Historical receipts must not reserve a real same-text message or create a new echo.
      if (!this.isCodexQueueItemVisible(item)) {
        continue;
      }
      const messageIndex = this.codexQueueMessageIndex(item, messages);
      if (messageIndex >= 0) {
        if (item.state === 'running' && !messages[messageIndex].id.startsWith('local-')) {
          replacedEchoes.add('local-' + item.queueId);
        }
        const edited = item.textRevision > 0 && messages[messageIndex].id === 'local-' + item.queueId &&
          messages[messageIndex].text !== item.text;
        if (messages[messageIndex].deliveryState !== item.state || edited) {
          messages[messageIndex] = this.cloneCodexMessage(messages[messageIndex]);
          messages[messageIndex].deliveryState = item.state;
          if (edited) messages[messageIndex].text = item.text;
        }
      } else {
        const fresh = this.queueMessageFromItem(item);
        messages.push(fresh);
        const age = Date.now() - fresh.timestamp * 1000;
        if (this.codexComposerReceiptId === item.queueId && this.codexComposerFeedbackThreadId === threadId &&
          age >= -5000 && age <= 15000) {
          freshLocalIds.push(fresh.id);
        }
      }
    }
    // Keep the authoritative message at its actual place, with its aliases and images.
    if (replacedEchoes.size > 0) {
      for (let i = messages.length - 1; i >= 0; i--) {
        if (replacedEchoes.has(messages[i].id)) messages.splice(i, 1);
      }
    }
    // Queue reconciliation also updates edited local text. A replay with no
    // visible change must not rerender the conversation or scroll it to the end.
    if (messages.length === this.selectedCodexMessages.length && messages.every((message: CodexMessage, i: number): boolean =>
      message.id === this.selectedCodexMessages[i].id && message.text === this.selectedCodexMessages[i].text &&
        message.deliveryState === this.selectedCodexMessages[i].deliveryState)) return;
    if (freshLocalIds.length > 0) this.prepareCodexMessageArrival(freshLocalIds);
    this.selectedCodexMessages = messages;
    this.codexDetailVersion += 1;
    if (this.codexChatPinnedToBottom) {
      this.scrollCodexChatToBottom(true, true);
    }
  }

  // On a failed read the Bridge sends an empty frame and backs off for
  // two seconds. A turn completion only needs the short snapshot handoff.
  private holdCodexDesktopPreview(completed: boolean = false): void {
    if (!this.codexDesktopStreamText) return;
    if (this.codexDesktopPreviewExpiry >= 0) {
      if (!completed) return;
      clearTimeout(this.codexDesktopPreviewExpiry);
    }
    const thread = this.selectedCodexTaskId;
    const expiry: number = setTimeout((): void => {
      if (this.codexDesktopPreviewExpiry !== expiry) return;
      this.codexDesktopPreviewExpiry = -1;
      if (thread === this.selectedCodexTaskId) this.codexDesktopStreamText = '';
    }, completed ? 1200 : 2800);
    this.codexDesktopPreviewExpiry = expiry;
  }

  private applyCodexThreadDetail(detail: CodexThreadDetail, requestId: string = '', fromCache: boolean = false): void {
    if (detail.updateMode === 'local_preview') {
      if (!requestId || requestId !== this.codexDetailPendingRequestId || !this.codexOpeningRecentWindow ||
        !this.codexDetailLoading || this.selectedCodexTaskId !== detail.id || this.codexNewTaskMode ||
        this.selectedCodexMessages.length > 0 || !detail.messages.length) return;
      this.codexLocalPreviewId = requestId;
      this.codexFirstPreview = '';
      detail.updateMode = 'latest';
      this.applyCodexThreadDetail(detail, '', true);
      this.codexDetailSyncNotice = '已显示电脑本地记录，正在同步…';
      return;
    }
    if (detail.updateMode === 'preview') {
      if (requestId && this.codexDetailPendingRequestId === requestId && this.codexOpeningRecentWindow &&
        this.codexDetailLoading && this.selectedCodexTaskId === detail.id && !this.codexNewTaskMode &&
        this.selectedCodexMessages.length === 0) this.codexFirstPreview = detail.preview;
      return;
    }
    if (detail.id === this.selectedCodexTaskId && detail.messages?.some((row: CodexMessage): boolean =>
      row.images?.length > 0) &&
      (detail.updateMode === 'latest' || detail.updateMode === 'delta' ||
        (detail.updateMode === 'older' && requestId && requestId === this.codexHistoryRequestId))) {
      codexThumbnails.remember(detail.id, detail.messages);
    }
    if (detail.updateMode === 'desktop_stream') {
      if (this.codexDeliveryMode !== 'cdp' ||
        (!this.isCodexConversationOpen && !this.useTwoPaneCodexLayout()) ||
        detail.id !== this.selectedCodexTaskId) return;
      const next = detail.messages.length > 0 ? detail.messages[0].text : '';
      if (!next.trim()) {
        this.holdCodexDesktopPreview();
        return;
      }
      if (this.codexDesktopPreviewExpiry >= 0) clearTimeout(this.codexDesktopPreviewExpiry);
      this.codexDesktopPreviewExpiry = -1;
      if (next === this.codexDesktopStreamText) return;
      const firstPreview = this.codexDesktopStreamText.trim().length === 0 && next.trim().length > 0;
      if (firstPreview && this.codexHistoryReady) this.prepareCodexMessageArrival([CODEX_DESKTOP_PREVIEW_KEY]);
      this.codexDesktopStreamText = next;
      if (next.length > 0 && this.codexChatPinnedToBottom && !this.codexChatUserBrowsing) {
        this.scrollCodexChatToBottom(false, true);
      }
      return;
    }
    if (detail.updateMode === 'older') {
      if (!requestId || requestId !== this.codexHistoryRequestId || detail.id !== this.selectedCodexTaskId) return;
      this.acceptOlderCodexHistory(detail);
      return;
    }
    if (detail.updateMode === 'goal') {
      if (detail.id === this.selectedCodexTaskId) this.applySyncedCodexGoal(detail.goal);
      else if (this.codexThreadCaches[detail.id] !== undefined) {
        try {
          const cached = parseCodexThread(JSON.parse(this.codexThreadCaches[detail.id]) as Object);
          if (detail.goal.updatedAt >= cached.goal.updatedAt) {
            cached.goal = this.cloneCodexGoal(detail.goal);
            this.codexThreadCaches[detail.id] = JSON.stringify(cached);
          }
        } catch (_error) {}
      }
      if (requestId.length > 0 && requestId === this.codexGoalPendingRequestId) {
        const action = this.codexGoalPendingAction;
        this.finishCodexGoalRequest();
        if (detail.id === this.selectedCodexTaskId) {
          this.codexGoalFeedback = action === 'pause' ? '目标已暂停' :
            (action === 'resume' ? '目标已继续' : '目标已修改');
          if (action === 'edit') this.codexGoalEditing = false;
        }
      }
      this.scheduleCodexUiStateSave();
      return;
    }
    if (detail.updateMode === 'stale') {
      const currentRead = requestId.length > 0 && requestId === this.codexDetailPendingRequestId;
      if (!this.codexNewTaskMode && detail.id === this.selectedCodexTaskId &&
        (currentRead || !this.codexDetailRequestPending)) {
        if (currentRead) this.clearCodexDetailTimers();
        this.codexDetailLoading = false;
        this.codexLoading = false;
        this.codexDetailSyncNotice = '正在补读对话…';
        this.scheduleCodexDetailRetry(detail.id, 200, true);
      }
      return;
    }
    if (detail.updateMode === 'caught_up') {
      if (detail.id === this.selectedCodexTaskId) {
        if ((requestId && requestId === this.codexDetailPendingRequestId) ||
          (!this.codexDetailRequestPending && !this.codexOpeningRecentWindow && this.codexDetailRetryTimer >= 0)) {
          this.clearCodexDetailTimers();
        }
        if (!this.codexDetailRequestPending && !this.codexOpeningRecentWindow) {
          this.codexDetailSyncNotice = '';
          this.codexDetailRetryCount = 0;
          this.codexDetailLoading = false;
          this.codexLoading = false;
        }
      }
      return;
    }
    // Restoring a conversation is a local preview, not a status update,
    // permission change or confirmation of an outstanding send.
    const freshStatus = !fromCache && this.acceptCodexRevision(detail);
    const selected = !this.codexNewTaskMode && detail.id === this.selectedCodexTaskId;
    if (freshStatus) {
      detail.status = normalizeCodexDetailStatus(detail.status, detail.activeTurnId);
      this.applyCodexTaskDelta(detail);
      if (detail.statusKnown !== false) this.rememberCodexTaskStatus(detail.id, detail.status, true);
      if (selected) {
        if (detail.title.length > 0) this.selectedCodexTitle = detail.title;
        if (detail.cwd.length > 0) this.selectedCodexCwd = detail.cwd;
        if (detail.archivedKnown !== false) this.selectedCodexArchived = detail.archived;
        if (detail.updatedAt > 0) this.selectedCodexUpdatedAt = detail.updatedAt;
        if (detail.statusKnown !== false) {
          this.selectedCodexStatus = detail.status;
          this.selectedCodexActiveTurnId = detail.activeTurnId;
          if (detail.activeTurnId.length > 0) this.pendingCodexThreadId = detail.id;
          else if (this.pendingCodexThreadId === detail.id) this.pendingCodexThreadId = '';
        }
        if (detail.updateMode !== 'summary') {
          if (detail.goalKnown !== false) this.applySyncedCodexGoal(detail.goal);
          if (detail.model.length > 0) this.selectedCodexModel = detail.model;
          if (detail.effort.length > 0) this.selectedCodexEffort = detail.effort;
          if (detail.permissionMode.length > 0) {
            this.codexPermissionMode = detail.permissionMode;
            this.codexFullAccessConfirm = false;
          }
          if (detail.serviceTierKnown !== false) this.selectedCodexServiceTier = detail.serviceTier;
        }
      }
    }
    if (!selected || detail.updateMode === 'summary') return;
    if (!requestId && !fromCache && detail.updateMode === 'delta') this.codexLastLiveUpdate = Date.now();
    const confirmsPendingRequest = requestId.length > 0 &&
      requestId === this.codexDetailPendingRequestId;
    const openingReply = detail.updateMode === 'latest' && confirmsPendingRequest && this.codexOpeningRecentWindow;
    const replaceOpeningCache = openingReply && !this.codexChatUserBrowsing && !this.codexHistoryLoadingOlder;
    if (openingReply) this.codexOpeningRecentWindow = false;
    this.reconcileCodexTimelineSnapshot(detail);
    this.scheduleCodexUiStateSave();
    let textOnly = false;
    if (detail.updateMode === 'older') {
      this.prependOlderCodexMessages(detail.messages, detail.hasMoreBefore);
    } else {
      if (detail.updateMode !== 'delta' && confirmsPendingRequest) {
        this.clearCodexDetailTimers();
        if (detail.contentCatchUp !== 'pending') this.codexDetailRetryCount = 0;
      }
      if (detail.updateMode === 'latest' && (fromCache || !this.codexHistoryReady || replaceOpeningCache)) {
        // History is shared by every device. Only a correlated ACK or queue
        // receipt can settle a local send, even on a fresh authoritative read.
        const pending = this.selectedCodexMessages.filter((message: CodexMessage): boolean =>
          message.id.startsWith('local-') && this.pendingCodexSends.has(message.id.substring('local-'.length)));
        this.selectedCodexMessages = this.deduplicateCodexMessages([...detail.messages, ...pending]);
        this.reconcileRestoredCodexUnread(this.selectedCodexMessages);
        this.codexHistoryHasMore = detail.hasMoreBefore;
        this.codexHistoryCursor = detail.historyCursor;
        this.codexDetailVersion += 1;
        this.scheduleInitialCodexChatScroll();
      } else {
        textOnly = this.mergeLatestCodexMessages(detail.messages, detail.updateMode === 'latest',
          openingReply || this.codexOpeningRecentWindow);
      }
    }
    if (detail.contentCatchUp === 'pending' && !this.codexDetailRequestPending) {
      this.codexDetailSyncNotice = '正在补读对话…';
      this.scheduleCodexDetailRetry(detail.id, 200, true);
    } else if ((detail.updateMode === 'latest' || detail.contentCatchUp === 'complete') &&
      !this.codexDetailRequestPending && !this.codexOpeningRecentWindow) {
      if (this.codexDetailRetryTimer >= 0) this.clearCodexDetailTimers();
      this.codexDetailSyncNotice = '';
      this.codexDetailRetryCount = 0;
    }
    if (this.codexDesktopStreamText && freshStatus && !detail.activeTurnId) {
      for (let i = detail.messages.length - 1; i >= 0; i--) {
        const message = detail.messages[i];
        if (message.role === 'activity') continue;
        if (message.role === 'assistant' && (message.phase === 'final_answer' || message.turnState === 'completed')) {
          this.codexDesktopStreamText = '';
        }
        break;
      }
    }
    if (!textOnly) this.reconcileSelectedCodexQueueMessages();
    this.codexDetailLoading = false;
    this.codexLoading = false;
  }

  private applyCodexTaskDelta(detail: CodexThreadDetail): void {
    if (detail.id.length === 0) {
      return;
    }
    const index = this.codexTasks.findIndex((task: CodexTask): boolean => task.id === detail.id);
    const current = this.codexTasks[index];
    // acceptCodexRevision already advanced the per-thread watermark. Do not
    // invalidate every project and recent task just because more text arrived.
    if (current && this.sameCodexTaskMetadata(current, detail)) return;
    const task = current ? this.cloneCodexTask(current) : new CodexTask();
    task.id = detail.id;
    if (detail.title.length > 0) {
      task.title = detail.title;
    }
    if (detail.preview.length > 0) {
      task.preview = detail.preview;
    }
    if (detail.cwd.length > 0) {
      task.cwd = detail.cwd;
    }
    if (detail.statusKnown !== false) task.status = detail.status;
    if ((detail.statusSource ?? '').length > 0) {
      task.statusSource = detail.statusSource;
      task.statusObservedAt = detail.statusObservedAt;
      task.statusEvent = detail.statusEvent;
    }
    task.revision = detail.revision;
    task.syncSession = detail.syncSession;
    if (detail.archivedKnown !== false) task.archived = detail.archived;
    if (detail.updatedAt > 0) {
      task.updatedAt = detail.updatedAt;
    }
    if (current && this.sameCodexTaskMetadata(current, task)) return;
    const tasks = [...this.codexTasks];
    if (index >= 0) tasks[index] = task;
    else tasks.push(task);
    this.codexTasks = tasks;
  }

  private cloneCodexTask(source: CodexTask): CodexTask {
    const task = new CodexTask();
    task.revision = source.revision;
    task.syncSession = source.syncSession;
    task.id = source.id;
    task.title = source.title;
    task.preview = source.preview;
    task.status = source.status;
    task.statusSource = source.statusSource;
    task.statusObservedAt = source.statusObservedAt;
    task.statusEvent = source.statusEvent;
    task.cwd = source.cwd;
    task.updatedAt = source.updatedAt;
    task.archived = source.archived;
    return task;
  }

  // A text continuation cannot change the queue, aliases or the order of the
  // transcript. Avoid two whole-history dedup passes for every token burst.
  private mergeCodexTextContinuation(next: CodexMessage): boolean {
    if (next.role !== 'assistant' || !next.id || !next.turnId || next.turnId !== this.selectedCodexActiveTurnId ||
      next.images.length || next.resources.length || !next.text.trim() ||
      next.id.startsWith('local-')) return false;
    const current = this.selectedCodexMessages;
    let index = current.length - 1;
    while (index >= 0 && current[index].id.startsWith('local-')) index--;
    if (index < 0) return false;
    const previous = current[index];
    const viaAlias = previous.id !== next.id;
    if (/^[a-f0-9]{24}$/.test(previous.id) || isSettledCodexTurn(previous.turnState) ||
      (viaAlias && (!previous.aliases.includes(next.id) || next.aliases.length > 0 ||
        previous.imageCount > 0)) ||
      previous.role !== next.role || previous.turnId !== next.turnId ||
      previous.turnState !== next.turnState || previous.phase !== next.phase ||
      previous.timestamp !== next.timestamp || previous.deliveryState !== next.deliveryState ||
      previous.imageCount !== next.imageCount || previous.activityKind !== next.activityKind ||
      previous.activityStatus !== next.activityStatus || previous.activityDetail !== next.activityDetail ||
      previous.activityDetailVersion !== next.activityDetailVersion ||
      previous.images.length || previous.resources.length ||
      (next.aliases.length > 0 && (next.aliases.length !== previous.aliases.length ||
        next.aliases.some((alias: string, i: number): boolean => alias !== previous.aliases[i]))) ||
      !previous.text.trim() || !next.text.startsWith(previous.text)) return false;
    if (previous.text === next.text) return true;
    // A compact continuation can omit a mapping already established by a
    // snapshot. Retain it without mutating the wire object or rescanning history.
    const continuation = previous.aliases.length > 0 && !next.aliases.length ?
      this.resolveCodexMessageIdentity(previous, next) : next;
    const updated = (this.codexTimelineEdges?.items(current) ?? current).slice();
    updated[index] = continuation;
    // Only the last plain text row may bypass the full @Watch projection.
    // A queued local prompt can follow it. Preview overlays, hidden rows,
    // replay and structural changes still go through the normal rebuild.
    const shown = this.codexDisplayedRows;
    if (!this.codexDesktopStreamText && !this.codexReplayTurn && shown?.length > 1 &&
      shown[shown.length - 1].kind === 'tail') {
      let slot = shown.length - 2;
      while (slot >= 0 && shown[slot].items[0]?.id.startsWith('local-')) slot--;
      const row = shown[slot];
      if (row?.kind === 'message' && row.items[0] === previous && !row.previewText &&
        row.liveText !== undefined && row.liveText.text === previous.text) {
        row.items = [continuation];
        row.liveText.text = continuation.text;
        this.codexLiveRowPatched = true;
      }
    }
    try {
      this.selectedCodexMessages = updated;
      if (this.codexLiveRowPatched) this.codexTimelineEdges?.continued(current, updated, this.selectedCodexMessages);
    } finally {
      this.codexLiveRowPatched = false;
    }
    this.codexDetailVersion++;
    if ((!this.reviewTab || this.reviewTab === 'chat') &&
      this.codexChatPinnedToBottom && !this.codexChatUserBrowsing && this.mainSection === 'codex' &&
      (this.isCodexConversationOpen || this.useTwoPaneCodexLayout())) this.scrollCodexChatToBottom(false, true);
    return true;
  }

  private mergeLatestCodexMessages(incoming: CodexMessage[], authoritative: boolean = false,
    openingWindow: boolean = false): boolean {
    // Status and queue state are applied separately by applyCodexThreadDetail.
    if (!incoming.length) return false;
    if (!authoritative && incoming.length === 1 && this.mergeCodexTextContinuation(incoming[0])) return true;
    const edgePlan = !authoritative && this.transcriptKernel ?
      this.codexTimelineEdges?.latest(this.selectedCodexMessages, incoming, this.transcriptKernel) : undefined;
    const nativePlan = edgePlan ?? this.transcriptKernel?.latest(this.selectedCodexMessages, incoming, authoritative);
    const merged: CodexMessage[] = nativePlan ? nativePlan.rows : this.deduplicateCodexMessages(this.selectedCodexMessages);
    let changed = nativePlan ? nativePlan.changed : merged.length !== this.selectedCodexMessages.length;
    const tailIds = new Set<string>(nativePlan?.tail ?? []);
    if (nativePlan) {
      for (const rename of nativePlan.renamed) this.rekeyCodexMessageArrival(rename[0], rename[1]);
    }
    // Index multi-row gaps once instead of rescanning the full conversation.
    const hints = !nativePlan && incoming.length >= 4 ? new Map<string, number>() : undefined;
    // A splice can move slots, so an indexed position is only a hint: verify
    // it first and use the full matcher for aliases and legacy event IDs.
    const legacySeconds = new Set<number>();
    const indexRow = (item: CodexMessage, slot: number): void => {
      if (!hints) return;
      hints.set(item.id, slot);
      for (const alias of item.aliases) {
        if (!hints.has(alias)) hints.set(alias, -1);
      }
      if (item.role !== 'activity' && /^[a-f0-9]{24}$/.test(item.id)) legacySeconds.add(item.timestamp);
    };
    if (hints) merged.forEach(indexRow);
    const match = (item: CodexMessage): number => {
      if (hints) {
        const slot = hints.get(item.id);
        if (slot !== undefined && slot >= 0 && merged[slot]?.id === item.id) return slot;
        if (slot === undefined && !item.aliases.some((alias: string): boolean => hints.has(alias)) &&
          (item.role === 'activity' || (!legacySeconds.has(item.timestamp) && !/^[a-f0-9]{24}$/.test(item.id)))) return -1;
      }
      const exact = this.codexMessageIndexById(merged, item.id);
      return exact >= 0 ? exact : this.equivalentCodexMessageIndex(merged, item);
    };
    let rightIndex = -1;
    let rightSlot = -1;
    for (let incomingIndex = 0; !nativePlan && incomingIndex < incoming.length; incomingIndex += 1) {
      const next = incoming[incomingIndex];
      let existingIndex = match(next);
      if (existingIndex >= 0 && !next.id.startsWith('local-') &&
        merged[existingIndex].id.startsWith('local-')) existingIndex = -1;
      if (existingIndex < 0 && next.role === 'user') {
        existingIndex = this.matchPendingCodexMessage(merged, next);
      }
      if (existingIndex >= 0) {
        const matchedLocalId = merged[existingIndex].id;
        const resolved = this.resolveCodexMessageIdentity(merged[existingIndex], next, merged, hints);
        if (!this.sameCodexMessage(merged[existingIndex], resolved)) {
          if (matchedLocalId !== resolved.id) {
            if (tailIds.delete(matchedLocalId)) tailIds.add(resolved.id);
            this.rekeyCodexMessageArrival(matchedLocalId, resolved.id);
          }
          merged[existingIndex] = resolved;
          indexRow(resolved, existingIndex);
          changed = true;
        }
      } else {
        // A late page may introduce the alias of a row already on screen.
        // Use the same match as the actual merge, not just the incoming ID.
        // Each gap shares one right anchor; its slot advances with each insert.
        if (incomingIndex >= rightIndex) {
          rightSlot = -1;
          for (rightIndex = incomingIndex + 1; rightIndex < incoming.length; rightIndex++) {
            rightSlot = match(incoming[rightIndex]);
            if (rightSlot >= 0) break;
          }
        }
        let insertion = rightSlot < 0 ? merged.length : rightSlot;
        if (rightSlot >= 0) rightSlot++;
        if (insertion === merged.length) {
          for (let index = incomingIndex - 1; index >= 0; index -= 1) {
            const anchorId = incoming[index].id;
            const hint = hints?.get(anchorId);
            const anchor = hint !== undefined && hint >= 0 && merged[hint]?.id === anchorId ?
              hint : codexTimelineItemIndex(merged, anchorId);
            if (anchor >= 0) {
              insertion = anchor + 1;
              break;
            }
          }
          if (next.role === 'user' && next.turnId.length > 0) {
            const firstInTurn = merged.findIndex((message: CodexMessage): boolean => message.turnId === next.turnId);
            if (firstInTurn >= 0) insertion = Math.min(insertion, firstInTurn);
          }
          if (insertion === merged.length && (authoritative || (next.role !== 'user' && next.turnId))) {
            // A complete page precedes outstanding local queue entries even
            // across a reconnect gap. A lone delta needs a same-turn anchor.
            let slot = insertion;
            while (slot > 0 && isQueuedCodexPrompt(merged[slot - 1])) slot--;
            if (authoritative || (slot > 0 && merged[slot - 1].turnId === next.turnId)) insertion = slot;
          }
        }
        // Queued local prompts are not part of the server's timeline. A
        // reply inserted just before them is still a live arrival.
        let following = insertion;
        while (following < merged.length && merged[following].id.startsWith('local-')) following++;
        if (following === merged.length && next.id && !next.id.startsWith('local-')) tailIds.add(next.id);
        merged.splice(insertion, 0, next);
        indexRow(next, insertion);
        changed = true;
      }
    }
    const ordered = !nativePlan && authoritative ? reconcileCodexSnapshotOrder(merged, incoming) : merged;
    const restoreUnread = authoritative && openingWindow && !this.codexChatPinnedToBottom;
    if (restoreUnread) {
      // The reader may have scrolled on a cached page. Refresh the count
      // even when the server confirms exactly the same window.
      this.reconcileRestoredCodexUnread(this.deduplicateCodexMessages(incoming));
    }
    if (!changed && ordered === merged) {
      return false;
    }
    const keepPinned = this.codexChatPinnedToBottom;
    const nextMessages = edgePlan ? edgePlan.rows : nativePlan ? CodexMessageIndex.joinUserSources(nativePlan.rows,
      (live: CodexMessage, saved: CodexMessage): CodexMessage =>
        this.resolveCodexMessageIdentity(live, saved, nativePlan.rows)) : this.deduplicateCodexMessages(ordered);
    const arrivals: CodexMessage[] = tailIds.size === 0 ? [] : (edgePlan ? nextMessages.slice(-1) : nextMessages)
      .filter((message: CodexMessage): boolean =>
      tailIds.has(message.id) && message.role !== 'activity' && isCodexTranscriptMessage(message));
    const appended = arrivals.filter((message: CodexMessage): boolean => message.role !== 'user').length;
    if (arrivals.length > 0 && this.codexHistoryReady && keepPinned &&
      !this.codexChatUserBrowsing && this.mainSection === 'codex' &&
      (this.isCodexConversationOpen || this.useTwoPaneCodexLayout())) {
      // The local prompt already animated. Its server counterpart is a handoff,
      // even if the queue receipt arrives in a later frame.
      const replacements = new Set<string>();
      if (arrivals.some((message: CodexMessage): boolean => message.role === 'user') &&
        nextMessages.some((message: CodexMessage): boolean => message.id.startsWith('local-'))) {
        codexVisibleTranscript(nextMessages, this.selectedCodexTaskId, this.codexQueueItems, replacements);
      }
      const arrivalIds = arrivals.filter((message: CodexMessage): boolean =>
        !replacements.has(message.id) &&
        // The desktop stream was already visible; don't replay its persisted copy.
        !(message.role === 'assistant' && message.text.trim().length > 0 &&
          this.codexDesktopStreamText.length > 0 &&
          this.codexDesktopStreamText.trim().startsWith(message.text.trim())))
        .map((message: CodexMessage): string => message.id);
      if (arrivalIds.length > 0 && arrivalIds.length <= 3) this.prepareCodexMessageArrival(arrivalIds);
    }
    this.trackCodexCommandArrivals?.(incoming, nextMessages, !authoritative);
    this.selectedCodexMessages = nextMessages;
    this.codexDetailVersion += 1;
    if (keepPinned) {
      if ((!this.reviewTab || this.reviewTab === 'chat') &&
        this.mainSection === 'codex' && (this.isCodexConversationOpen || this.useTwoPaneCodexLayout())) {
        this.scrollCodexChatToBottom(tailIds.size > 0, true);
      } else if (appended > 0) {
        this.setSelectedCodexUnread(this.codexUnreadMessages + appended);
      }
    } else if (!restoreUnread && appended > 0) {
      this.setSelectedCodexUnread(this.codexUnreadMessages + appended);
    }
    return false;
  }

  private reconcileCodexTimelineSnapshot(detail: CodexThreadDetail): void {
    if (detail.updateMode !== 'latest' || detail.timelineVersion < 1) return;
    const needsRefresh = this.codexTimelineCacheLegacy ||
      (this.selectedCodexTimelineVersion > 0 && detail.timelineVersion >= 3 &&
        this.selectedCodexTimelineVersion < detail.timelineVersion);
    if (needsRefresh && !this.codexChatUserBrowsing) {
      // Replace the old timeline and cursor, not just overlapping messages.
      // Otherwise old aliases and inferred turn IDs can remain in paged history.
      this.codexHistoryReady = false;
      this.codexTimelineCacheLegacy = false;
      this.clearCodexHistoryRequest();
      this.codexHistoryCursor = detail.historyCursor;
      this.codexHistoryExhausted = false;
    }
    if (this.codexHistoryCursor.length === 0 && !this.codexHistoryExhausted && detail.historyCursor.length > 0) {
      this.codexHistoryCursor = detail.historyCursor;
    }
    if (!needsRefresh || !this.codexChatUserBrowsing) this.selectedCodexTimelineVersion = detail.timelineVersion;
    if (detail.hasMoreBefore && !this.codexHistoryExhausted) this.codexHistoryHasMore = true;
  }

  private rememberCodexHistoryReadTarget(id: string): void {
    if (this.codexHistoryLoadingOlder && id) this.codexHistoryReadTarget = id;
  }

  private canAnimateCodexMessageArrival(): boolean {
    if (this.reviewTab && this.reviewTab !== 'chat') return false;
    return this.selectedCodexTaskId.length > 0 && this.codexChatPinnedToBottom && !this.codexChatUserBrowsing &&
      !this.codexHistoryLoadingOlder && !this.codexHistoryRestoring && !this.codexChatJumping &&
      this.mainSection === 'codex' && !this.codexNewTaskMode &&
      (this.isCodexConversationOpen || this.showInlineStudio());
  }

  private prepareCodexMessageArrival(ids: string[]): void {
    if (!this.canAnimateCodexMessageArrival() || ids.length === 0) return;
    const threadId = this.selectedCodexTaskId;
    if (this.codexMessageArrivalThreadId !== threadId) {
      this.resetCodexMessageArrival();
      this.codexMessageArrivalThreadId = threadId;
    }
    this.codexArrivingMessageIds = Array.from(new Set<string>([...this.codexArrivingMessageIds, ...ids])).slice(-3);
    if (this.codexMessageArrivalExpiry >= 0) clearTimeout(this.codexMessageArrivalExpiry);
    const epoch = this.codexMessageArrivalEpoch;
    this.codexMessageArrivalExpiry = setTimeout((): void => {
      if (this.codexMessageArrivalEpoch === epoch) this.resetCodexMessageArrival();
    }, CODEX_MESSAGE_ARRIVAL_MAX_WAIT_MS);
  }

  private rekeyCodexMessageArrival(before: string, after: string): void {
    if (this.codexMessageArrivalThreadId !== this.selectedCodexTaskId || after.length === 0 ||
      !this.codexArrivingMessageIds.includes(before)) return;
    this.codexMessageArrivalVisible.delete(before);
    this.codexArrivingMessageIds = this.codexArrivingMessageIds.map((id: string): string => id === before ? after : id);
  }

  private codexMessageArrivalKey(row: CodexTimelineRow): string {
    if (row.kind === 'preview') return row.key;
    const item = row.items[0];
    return row.kind === 'message' && item !== undefined && item.role !== 'activity' ? item.id : '';
  }

  private onCodexMessageArrivalVisibility(row: CodexTimelineRow, visible: boolean): void {
    if (!this.isCodexMessageArriving(row)) return;
    const id = this.codexMessageArrivalKey(row);
    if (!visible) {
      this.codexMessageArrivalVisible.delete(id);
      return;
    }
    this.codexMessageArrivalVisible.add(id);
    if (this.codexMessageArrivalTimer >= 0) return;
    const epoch = this.codexMessageArrivalEpoch;
    this.codexMessageArrivalTimer = setTimeout((): void => {
      if (this.codexMessageArrivalEpoch !== epoch) return;
      this.codexMessageArrivalTimer = -1;
      if (this.codexMessageArrivalThreadId !== this.selectedCodexTaskId || !this.canAnimateCodexMessageArrival()) {
        this.resetCodexMessageArrival();
        return;
      }
      const offscreen = this.codexArrivingMessageIds.filter((key: string): boolean =>
        !this.codexMessageArrivalVisible.has(key));
      this.codexMessageArrivalVisible.clear();
      if (offscreen.length === this.codexArrivingMessageIds.length) return;
      // Layout and follow-to-bottom happen before this; only paint properties move.
      this.getUIContext().animateTo(codexMessageArrivalTiming(), (): void => {
        this.codexArrivingMessageIds = offscreen;
      });
      if (offscreen.length === 0 && this.codexMessageArrivalExpiry >= 0) {
        clearTimeout(this.codexMessageArrivalExpiry);
        this.codexMessageArrivalExpiry = -1;
      }
    }, CODEX_MESSAGE_ARRIVAL_PAINT_MS);
  }

  private resetCodexMessageArrival(): void {
    if (this.codexMessageArrivalTimer >= 0) clearTimeout(this.codexMessageArrivalTimer);
    if (this.codexMessageArrivalExpiry >= 0) clearTimeout(this.codexMessageArrivalExpiry);
    this.codexMessageArrivalEpoch += 1;
    this.codexMessageArrivalTimer = -1;
    this.codexMessageArrivalExpiry = -1;
    this.codexMessageArrivalThreadId = '';
    this.codexMessageArrivalVisible.clear();
    if (this.codexArrivingMessageIds.length > 0) this.codexArrivingMessageIds = [];
  }

  private isCodexMessageArriving(row: CodexTimelineRow): boolean {
    const id = this.codexMessageArrivalKey(row);
    return id.length > 0 && this.codexMessageArrivalThreadId === this.selectedCodexTaskId &&
      this.codexArrivingMessageIds.includes(id);
  }

  private canAnimateCodexCommandArchive(): boolean {
    if (this.reviewTab && this.reviewTab !== 'chat') return false;
    return this.codexHistoryReady && this.codexChatPinnedToBottom && !this.codexChatUserBrowsing &&
      !this.codexHistoryLoadingOlder && !this.codexHistoryRestoring && !this.codexChatJumping &&
      this.mainSection === 'codex' && !this.codexNewTaskMode &&
      (this.isCodexConversationOpen || this.showInlineStudio());
  }

  private trackCodexCommandArrivals(incoming: CodexMessage[], merged: CodexMessage[], delta: boolean): void {
    const animate = this.canAnimateCodexCommandArchive();
    if (!animate && !this.codexChatUserBrowsing) return;
    const commands = incoming.filter(isCodexArchivableCommand);
    if (!commands.length) {
      this.armCodexCommandArchive();
      return;
    }
    const batch = commands.length >= 4;
    const prior = new CodexCommandLookup(this.selectedCodexMessages, batch);
    const after = new CodexCommandLookup(merged, batch);
    const now = Date.now();
    commands.forEach((message: CodexMessage): void => {
      const previous = prior.previous(message);
      const canonical = after.slot(message.id);
      const freshTail = !delta && this.selectedCodexActiveTurnId === message.turnId &&
        this.selectedCodexMessages.length > 0 && canonical >= this.selectedCodexMessages.length &&
        merged[canonical] === message;
      if (!canPreviewCodexCommand(message, previous, delta || freshTail, now)) return;
      if (!animate) {
        // Do not move a command out from under someone reading it as it fails.
        if (message.activityStatus !== 'failed' || previous === undefined) return;
        const slot = codexTimelineIndexOf(this.codexDisplayedRows, previous.id);
        if (slot < 0 || slot < this.codexFirstVisibleSlot || slot > this.codexLastVisibleSlot) return;
      }
      if (canonical >= 0 && isCodexArchivableCommand(merged[canonical])) {
        this.codexCommandArchive.hold(merged[canonical].id, now);
      }
    });
    this.armCodexCommandArchive();
  }

  private armCodexCommandArchive(): void {
    if (this.codexCommandArchiveTimer >= 0 ||
      this.codexCommandFold !== undefined || !this.canAnimateCodexCommandArchive()) return;
    const at = this.codexCommandArchive.next();
    if (at < 0) return;
    const thread = this.selectedCodexTaskId;
    this.codexCommandArchiveTimer = setTimeout((): void => {
      this.codexCommandArchiveTimer = -1;
      if (thread !== this.selectedCodexTaskId || this.mainSection !== 'codex' || this.codexNewTaskMode) {
        this.resetCodexCommandArchive();
        this.syncCodexListRows();
      } else if (this.canAnimateCodexCommandArchive()) {
        this.startCodexCommandArchiveFold(thread);
      }
    }, Math.max(20, at - Date.now()));
  }

  private isCodexCommandFoldSource(row: CodexTimelineRow): boolean {
    const item = row.items[0];
    const pose = this.codexCommandFold;
    return pose !== undefined && row.kind === 'message' && item !== undefined &&
      isCodexArchivableCommand(item) &&
      (pose.id === item.id || item.aliases.includes(pose.id));
  }

  private codexCommandRowHeight(index: number): number {
    const indexedVisible = index >= this.codexFirstVisibleSlot && index <= this.codexLastVisibleSlot;
    try {
      const rect = this.codexChatScroller.getItemRect(index);
      // The list's visible-index callback can still describe the preceding
      // projection while the completed command is already on screen.
      if (indexedVisible || (rect.height > 0 && rect.y < this.codexCommandViewportHeight &&
        rect.y + rect.height > 0)) return rect.height;
    } catch (_error) {
    }
    return indexedVisible ? 0 : -1;
  }

  private startCodexCommandArchiveFold(thread: string): void {
    const due = this.codexCommandArchive.due(Date.now());
    if (due.length === 0) {
      this.armCodexCommandArchive();
      return;
    }
    const nextHeld = this.codexCommandArchive.ids();
    due.forEach((id: string): void => { nextHeld.delete(id); });
    const part = this.codexArchiveWindow?.tail(this.selectedCodexMessages);
    const destinations = codexTimelineGroupMembership(part ?? this.selectedCodexMessages, this.selectedCodexActiveTurnId,
      this.codexFocusReading, nextHeld);
    let pose: CodexCommandFoldPose | undefined;
    // Each visible row owns its space until its own fold completes.
    for (const id of due) {
      const index = codexTimelineIndexOf(this.codexDisplayedRows, id, part ? this.codexArchiveWindow?.prefix : 0);
      if (index < 0) continue;
      const row = this.codexDisplayedRows[index];
      if (row.kind !== 'message' || row.dateLabel.length > 0) continue;
      const item = row.items[0];
      if (item === undefined || !isCodexArchivableCommand(item) ||
        this.codexExpandedActivityIds.includes(item.id)) continue;
      const groupKey = destinations.get(item.id) ?? '';
      if (groupKey.length === 0) continue;
      // The first row becomes the stage header in place. Only the following
      // rows shrink, or a brand new header would jump back into the gap.
      if (groupKey === 'stage-' + item.id) {
        this.codexCommandArchive.release([id]);
        continue;
      }
      const height = this.codexCommandRowHeight(index);
      if (height < 0) continue;
      pose = planCodexCommandFold(id, height);
      break;
    }
    if (pose === undefined) {
      this.codexCommandArchive.release(due);
      this.syncCodexListRows('archiveFold');
      this.armCodexCommandArchive();
      return;
    }
    this.interruptCodexCommandFold();
    const next: CodexCommandFoldPose = pose;
    next.sequence = ++this.codexCommandFoldSequence;
    this.codexCommandFoldHeight = next.slotHeight;
    this.codexCommandFold = next;
    // Give the native list a frame to apply the locked height before shrinking it.
    this.codexCommandFoldTimer = setTimeout((): void => {
      this.playCodexCommandFold(next, thread);
    }, CODEX_COMMAND_FOLD_FRAME_MS);
  }

  private playCodexCommandFold(pose: CodexCommandFoldPose, thread: string): void {
    if (this.codexCommandFold?.sequence !== pose.sequence) return;
    this.codexCommandFoldTimer = -1;
    if (thread !== this.selectedCodexTaskId || !this.canAnimateCodexCommandArchive()) {
      this.interruptCodexCommandFold();
      return;
    }
    // A lazy List can apply an implicit height target as a single relayout.
    // Feed real intermediate heights to the same native item instead.
    try {
      const driver = this.getUIContext().createAnimator({
        duration: CODEX_COMMAND_FOLD_MS, easing: 'cubic-bezier(0.35,0.02,0.2,1)', delay: 0,
        fill: 'forwards', direction: 'normal', iterations: 1, begin: 0, end: 1
      });
      this.codexCommandFoldAnimator = driver;
      driver.onFrame = (progress: number): void => {
        if (this.codexCommandFoldAnimator !== driver || this.codexCommandFold?.sequence !== pose.sequence ||
          this.selectedCodexTaskId !== thread) return;
        // A final-only callback is not proof that the collapse was shown.
        if (this.codexCommandFoldProgress === 0 && progress >= 0.92) return;
        this.applyCodexCommandFoldFrame(pose, progress);
      };
      const finish = (): void => {
        if (this.codexCommandFoldAnimator === driver) this.endCodexCommandFoldDriver(pose, thread);
      };
      driver.onFinish = finish;
      this.codexCommandFoldTimer = setTimeout(finish, CODEX_COMMAND_FOLD_MS + 80);
      driver.play();
    } catch (_error) {
      this.endCodexCommandFoldDriver(pose, thread);
    }
  }

  private applyCodexCommandFoldFrame(pose: CodexCommandFoldPose, progress: number): void {
    if (!Number.isFinite(progress)) return;
    this.codexCommandFoldProgress = Math.min(1, Math.max(this.codexCommandFoldProgress, progress));
    // Retain a small layout slot until the final clipped frame has painted;
    // zero-height lazy items may be recycled before that frame.
    this.codexCommandFoldHeight = Math.max(0.5, pose.slotHeight * (1 - this.codexCommandFoldProgress));
    this.codexCommandFoldOpacity = 1 - 0.73 * this.codexCommandFoldProgress;
  }

  private endCodexCommandFoldDriver(pose: CodexCommandFoldPose, thread: string): void {
    if (this.codexCommandFold?.sequence !== pose.sequence) return;
    if (this.codexCommandFoldTimer >= 0) clearTimeout(this.codexCommandFoldTimer);
    this.codexCommandFoldTimer = -1;
    this.stopCodexCommandFoldAnimator();
    if (thread !== this.selectedCodexTaskId || !this.canAnimateCodexCommandArchive()) {
      this.interruptCodexCommandFold();
      return;
    }
    if (this.codexCommandFoldProgress >= 0.92) {
      this.finishCodexCommandFoldFrames(pose, thread);
      return;
    }
    // Missing or stalled native frames still get an in-place fold, never a
    // direct jump to the archived projection.
    const from = this.codexCommandFoldProgress;
    const duration = Math.max(140, (1 - from) * CODEX_COMMAND_FOLD_MS);
    const start = Date.now();
    const tick = (): void => {
      this.codexCommandFoldTimer = -1;
      if (this.codexCommandFold?.sequence !== pose.sequence) return;
      if (this.selectedCodexTaskId !== thread || !this.canAnimateCodexCommandArchive()) {
        this.interruptCodexCommandFold();
        return;
      }
      const fraction = Math.min(1, Math.max(0, (Date.now() - start) / duration));
      this.applyCodexCommandFoldFrame(pose, from + (1 - from) * fraction * fraction * (3 - 2 * fraction));
      if (fraction < 1) this.codexCommandFoldTimer = setTimeout(tick, 16);
      else this.finishCodexCommandFoldFrames(pose, thread);
    };
    this.codexCommandFoldTimer = setTimeout(tick, 16);
  }

  private finishCodexCommandFoldFrames(pose: CodexCommandFoldPose, thread: string): void {
    this.applyCodexCommandFoldFrame(pose, 1);
    this.codexCommandFoldTimer = setTimeout((): void => this.commitCodexCommandFold(pose, thread),
      CODEX_COMMAND_FOLD_FRAME_MS);
  }

  private stopCodexCommandFoldAnimator(): void {
    const driver = this.codexCommandFoldAnimator;
    this.codexCommandFoldAnimator = undefined;
    if (driver === undefined) return;
    driver.onFrame = (_progress: number): void => {};
    driver.onFinish = (): void => {};
    try { driver.cancel(); } catch (_error) {}
  }

  private commitCodexCommandFold(pose: CodexCommandFoldPose, thread: string): void {
    if (this.codexCommandFold?.sequence !== pose.sequence) return;
    if (thread !== this.selectedCodexTaskId || !this.canAnimateCodexCommandArchive()) {
      this.interruptCodexCommandFold();
      return;
    }
    const follow = this.codexCommandFoldNeedsFollow;
    this.codexCommandArchive.release([pose.id]);
    this.syncCodexListRows('archiveFold');
    this.interruptCodexCommandFold();
    this.armCodexCommandArchive();
    if (follow) this.scrollCodexChatToBottom(true, true);
  }

  private interruptCodexCommandFold(): void {
    if (this.codexCommandFoldTimer >= 0) clearTimeout(this.codexCommandFoldTimer);
    this.codexCommandFoldTimer = -1;
    this.stopCodexCommandFoldAnimator();
    this.codexCommandFoldProgress = 0;
    this.codexCommandFoldNeedsFollow = false;
    if (this.codexCommandFold !== undefined) this.codexCommandFold = undefined;
    this.codexCommandFoldOpacity = 1;
  }

  private resetCodexCommandArchive(): void {
    this.interruptCodexCommandFold();
    if (this.codexCommandArchiveTimer >= 0) clearTimeout(this.codexCommandArchiveTimer);
    this.codexCommandArchiveTimer = -1;
    this.codexCommandArchive.clear();
  }

  private visibleCodexReadingId(): string {
    const row = this.codexDisplayedRows[Math.max(0, this.codexFirstVisibleSlot)];
    // A prepended command changes the group's stage key. The command
    // itself still identifies its row after regrouping (also via aliases).
    if (row?.kind === 'artifacts' || row?.kind === 'turn-status') return row.key;
    return row !== undefined && row.items.length > 0 ? row.items[0].id : '';
  }

  private preserveCodexHistoryReadingPosition(): void {
    if (this.codexHistoryLoadingOlder && !this.codexHistoryReadTarget) {
      this.codexHistoryReadTarget = this.visibleCodexReadingId();
    }
  }

  private codexHistoryAnchorY(readingId: string): number | undefined {
    if (!readingId) return undefined;
    const index = codexTimelineIndexOf(this.codexDisplayedRows, readingId);
    if (index < 0) return undefined;
    try {
      const rect = this.codexChatScroller.getItemRect(index);
      if (rect.height > 0 && Number.isFinite(rect.y)) return rect.y;
    } catch (_error) {}
    return undefined;
  }

  private showCodexHistoryFeedback(older: CodexMessage[], previousFirst: number): void {
    const texts = older.filter(isCodexHistoryTextMessage);
    if (texts.length === 0) return;
    const threadId = this.selectedCodexTaskId;
    const boundary = [...texts].reverse().find((message: CodexMessage): boolean => message.timestamp > 0);
    const day = codexHistorySeam(boundary?.timestamp ?? 0, previousFirst);
    this.codexHistoryFeedbackTarget = texts[texts.length - 1].id;
    if (this.codexHistoryFeedbackTimer >= 0) clearTimeout(this.codexHistoryFeedbackTimer);
    // Only the floating notice can animate, never the inserted history rows.
    this.codexHistoryFeedbackDay = day;
    this.codexHistoryFeedbackCount = texts.length;
    const expiry: number = setTimeout((): void => {
      if (this.codexHistoryFeedbackTimer !== expiry) return;
      this.codexHistoryFeedbackTimer = -1;
      if (this.selectedCodexTaskId === threadId) this.dismissCodexHistoryFeedback();
    }, day.length > 0 ? 7200 : 4500);
    this.codexHistoryFeedbackTimer = expiry;
  }

  private dismissCodexHistoryFeedback(): void {
    if (this.codexHistoryFeedbackTimer >= 0) clearTimeout(this.codexHistoryFeedbackTimer);
    this.codexHistoryFeedbackTimer = -1;
    this.getUIContext().animateTo({ duration: 130, curve: Curve.EaseOut }, (): void => {
      this.codexHistoryFeedbackCount = 0;
    });
    this.codexHistoryFeedbackTarget = '';
  }

  private openCodexHistorySeam(): void {
    if (!this.codexHistoryFeedbackTarget || !this.selectedCodexTaskId) return;
    const index = codexTimelineIndexOf(this.codexDisplayedRows, this.codexHistoryFeedbackTarget);
    if (index < 0) return;
    this.pauseCodexChatFollowing();
    this.codexHistoryGestureAt = 0;
    this.codexHistoryTopVisible = false;
    const row = this.codexDisplayedRows[index];
    if (row.kind === 'process' && !this.isCodexTurnProcessExpanded(row)) this.toggleCodexTurnProcess(row);
    const slot = index;
    try {
      // Do not lay out every row of a long conversation merely to animate a jump.
      this.codexChatScroller.scrollToIndex(slot, Math.abs(slot - this.codexFirstVisibleSlot) <= 8, ScrollAlign.START);
      this.dismissCodexHistoryFeedback();
    } catch (_error) {}
  }

  private codexContextBoundary(detail: CodexThreadDetail): string[] {
    // A reconnect can skip more than the latest 15 bodies even when pinned.
    // Never bridge across the cache that a cold open is about to replace.
    if (!detail.hasMoreBefore || !detail.messages.length || !this.codexHistoryReady ||
      (this.codexOpeningRecentWindow && !this.codexChatUserBrowsing)) return [];
    const ids = new Set<string>();
    for (const row of detail.messages) {
      ids.add(row.id);
      for (const alias of row.aliases) ids.add(alias);
    }
    let tail: CodexMessage | undefined = undefined;
    const current = this.selectedCodexMessages;
    for (let i = current.length - 1; i >= 0; i--) {
      const row = current[i];
      if (row.id.startsWith('local-')) continue;
      if (ids.has(row.id) || row.aliases.some((id: string): boolean => ids.has(id))) return [];
      if (tail === undefined && row.role !== 'activity') tail = row;
    }
    return tail === undefined ? [] : [tail.id, ...tail.aliases];
  }

  private planOlderCodexMessages(older: CodexMessage[]): CodexHistoryWindow {
    const edge = this.codexTimelineEdges?.older(this.selectedCodexMessages, older);
    if (edge) return edge;
    const nativePlan = this.transcriptKernel?.older(this.selectedCodexMessages, older);
    if (nativePlan) return nativePlan;
    const plan = new CodexHistoryWindow();
    // Deduplicate within the buffered pages before matching the live timeline.
    // A shared alias alone does not prove that two new items are the same.
    // Keep the resolved objects for insertion, including images and cursor IDs.
    plan.page = this.deduplicateCodexMessages(older);
    const known = plan.positions;
    const identities = new CodexMessageIndex(known);
    const same = (left: CodexMessage, right: CodexMessage): boolean => this.equivalentCodexMessage(left, right);
    const buckets = new Map<string, CodexMessage[]>();
    const legacyKeys = new Set<string>();
    const key = (item: CodexMessage): string => item.turnId + ':' + item.role + ':' + item.timestamp;
    // Only compare by turn, role and second if at least one side uses
    // a legacy event hash. Native rows may share a timestamp for a whole turn.
    for (const item of plan.page) {
      if (item.role === 'activity' || item.timestamp <= 0) continue;
      const group = key(item);
      buckets.set(group, []);
      if (/^[a-f0-9]{24}$/.test(item.id)) legacyKeys.add(group);
    }
    this.selectedCodexMessages.forEach((item: CodexMessage, index: number): void => {
      identities.remember(item, index);
      if (!buckets.size || item.role === 'activity') return;
      const legacy = /^[a-f0-9]{24}$/.test(item.id);
      if (!legacy && !legacyKeys.size) return;
      const group = key(item);
      if (legacy || legacyKeys.has(group)) buckets.get(group)?.push(item);
    });
    for (const item of plan.page) {
      let slot = identities.find(this.selectedCodexMessages, item, same);
      const bucket = item.role === 'activity' ? undefined : buckets.get(key(item));
      if (slot === undefined && bucket !== undefined && bucket.length > 0) {
        const match = this.equivalentCodexMessageIndex(bucket, item);
        if (match >= 0) slot = known.get(bucket[match].id);
      }
      if (slot === undefined) {
        plan.additions.push(item);
      } else {
        // Bridge may use the overlapping item's OTHER identifier as the
        // next cursor. Remember it without overwriting newer live content.
        const saved = plan.linked.get(slot) ?? this.selectedCodexMessages[slot];
        // A missed terminal delta can leave only the opening of a reply on
        // screen. Accept a proven extension, never a rewrite or an old draft.
        if (saved.role === 'activity' && item.role === 'activity' && saved.id === item.id &&
          saved.turnId && saved.turnId === item.turnId && saved.activityKind &&
          saved.activityKind === item.activityKind && saved.activityStatus === 'running' &&
          ['completed', 'failed', 'incomplete'].includes(item.activityStatus)) {
          const changedCount = item.imageCount > 0 && item.imageCount !== codexMessageImageCount(saved);
          const filled = this.cloneCodexMessage(saved, item.images.length || item.resources.length || changedCount ? item : saved);
          filled.activityStatus = item.activityStatus;
          filled.text = item.text || saved.text;
          filled.activityDetail = item.activityDetail || saved.activityDetail;
          filled.activityDetailVersion = Math.max(saved.activityDetailVersion, item.activityDetailVersion);
          filled.renderKey = item.renderKey || saved.renderKey;
          if ((!saved.turnState || saved.turnState === 'active') && item.turnState) filled.turnState = item.turnState;
          plan.linked.set(slot, filled);
          plan.repairedBody = true;
        } else if (saved.role === 'assistant' && item.role === 'assistant' && saved.turnId &&
          saved.turnId === item.turnId && (!saved.phase || !item.phase || saved.phase === item.phase) &&
          saved.turnState === 'active' && item.turnState === 'completed' &&
          saved.text.trim().length > 0 && item.text.startsWith(saved.text)) {
          const changedCount = item.imageCount > 0 && item.imageCount !== codexMessageImageCount(saved);
          const media = item.images.length || item.resources.length || changedCount ? item : saved;
          const filled = this.cloneCodexMessage(saved, media);
          filled.retainedMedia = media === saved &&
            (saved.imageCount > 0 || saved.images.length > 0 || saved.resources.length > 0);
          filled.text = item.text;
          filled.renderKey = item.renderKey;
          filled.phase = item.phase || saved.phase;
          filled.turnState = item.turnState;
          plan.linked.set(slot, filled);
          plan.repairedBody = true;
        }
        if (saved.id !== item.id || item.aliases.length > 0) {
          for (const id of [item.id, ...item.aliases]) {
            if (!id || known.has(id) || id.startsWith('local-')) continue;
            const copy = plan.linked.get(slot) ?? this.cloneCodexMessage(saved);
            copy.aliases.push(id);
            plan.linked.set(slot, copy);
            known.set(id, slot);
          }
        }
      }
    }
    return plan;
  }

  private restoreCodexContext(rows: CodexMessage[], before: string): boolean {
    const right = before.replace(/^(native|rollout):/, '');
    if (codexTimelineItemIndex(this.selectedCodexMessages, right) < 0) return false;
    codexThumbnails.remember(this.selectedCodexTaskId, rows);
    const plan = this.planOlderCodexMessages(rows);
    if (!plan.additions.length && !plan.repairedBody) {
      if (plan.linked.size) this.insertCodexHistoryWindow(plan, before);
      return true;
    }
    const pinned = this.codexChatPinnedToBottom && !this.codexChatUserBrowsing;
    const reading = pinned ? '' : this.visibleCodexReadingId();
    const previousY = reading ? this.codexHistoryAnchorY(reading) : undefined;
    this.codexHistoryRestoring = !!reading;
    this.insertCodexHistoryWindow(plan, before);
    if (reading) this.scheduleCodexChatAnchorRestore(reading, previousY);
    else if (pinned) this.scrollCodexChatToBottom(false, true);
    return true;
  }

  private insertCodexHistoryWindow(plan: CodexHistoryWindow, before: string): void {
    const resolve = (live: CodexMessage, saved: CodexMessage): CodexMessage =>
      this.resolveCodexMessageIdentity(live, saved, plan.page);
    if (this.codexTimelineEdges) before = this.codexTimelineEdges.cursor(this.selectedCodexMessages, plan, before);
    const currentRows = this.codexTimelineEdges?.items(this.selectedCodexMessages) ?? this.selectedCodexMessages;
    const nativeRows = this.transcriptKernel?.insert(currentRows, plan, before);
    if (nativeRows) {
      this.selectedCodexMessages = this.codexTimelineEdges?.prepend(this.selectedCodexMessages, plan, nativeRows) ?
        nativeRows : CodexMessageIndex.joinUserSources(nativeRows, resolve);
      this.codexDetailVersion += 1;
      return;
    }
    // Keep overlap as ordering evidence. Cached history can sit on BOTH
    // sides of this interval. Timestamps can tie; only use source order.
    const current = this.selectedCodexMessages;
    const page = plan.page;
    const known = plan.positions;
    const buckets = new Map<number, CodexMessage[]>();
    const missing = new Set<CodexMessage>(plan.additions);
    const anchors = page.map((item: CodexMessage): number => known.get(item.id) ?? -1);
    // Sparse plans only map overlaps. Match native ordering even when the
    // cursor is an existing interior ID/alias outside the incoming page.
    const cursor = before.replace(/^(native|rollout):/, '');
    let slot = Math.max(0, known.get(cursor) ?? (cursor ? codexTimelineItemIndex(current, cursor) : 0));
    anchors.forEach((match: number): void => { slot = Math.max(slot, match + 1); });
    for (let i = page.length - 1; i >= 0; i--) {
      const item = page[i];
      const match = anchors[i];
      if (match >= 0) {
        slot = match;
      } else if (missing.delete(item)) {
        const block = buckets.get(slot) ?? [];
        block.push(item);
        buckets.set(slot, block);
      }
    }
    const result: CodexMessage[] = [];
    for (let i = 0; i <= current.length; i++) {
      const block = buckets.get(i);
      if (block) block.reverse().forEach((row: CodexMessage): void => { result.push(row); });
      if (i < current.length) result.push(plan.linked.get(i) ?? current[i]);
    }
    this.selectedCodexMessages = CodexMessageIndex.joinUserSources(result, resolve);
    this.codexDetailVersion += 1;
  }

  private prependOlderCodexMessages(older: CodexMessage[], hasMoreBefore: boolean, prepared?: CodexHistoryWindow): void {
    // Read against the old native row set, before inserting. Prefer a later
    // explicit jump over the request's original head.
    const readingId = this.codexHistoryReadTarget || this.visibleCodexReadingId();
    const previousY = this.codexHistoryAnchorY(readingId);
    const previousFirst = this.selectedCodexMessages.find((message: CodexMessage): boolean =>
      !message.id.startsWith('local-') && message.timestamp > 0)?.timestamp ?? 0;
    const plan = prepared ?? this.planOlderCodexMessages(older);
    const uniqueOlder = plan.additions;
    const before = this.codexHistoryRequestedCursors?.[0] ?? '';
    this.codexHistoryRestoring = (uniqueOlder.length > 0 || plan.repairedBody) &&
      !!readingId && !this.codexChatPinnedToBottom;
    this.clearCodexHistoryRequest(true);
    this.codexHistoryHasMore = hasMoreBefore;
    this.codexHistoryExhausted = !hasMoreBefore;
    if (uniqueOlder.length === 0 && !plan.repairedBody) {
      if (plan.linked.size) this.insertCodexHistoryWindow(plan, before);
      return;
    }
    this.insertCodexHistoryWindow(plan, before);
    this.showCodexHistoryFeedback(uniqueOlder, previousFirst);
    if (this.codexHistoryRestoring) this.scheduleCodexChatAnchorRestore(readingId, previousY);
  }

  private isCodexHistoryAtStart(): boolean {
    try {
      const offset = this.codexChatScroller.currentOffset().yOffset;
      return Number.isFinite(offset) && offset <= 1;
    } catch (_error) {
      return false;
    }
  }

  private canPullOlderCodexHistory(): boolean {
    return this.codexHistoryTopVisible && this.codexHistoryReady && this.codexHistoryHasMore &&
      !this.codexHistoryExhausted && !this.codexHistoryLoadingOlder && !this.codexHistoryRestoring &&
      !this.codexChatJumping && !this.codexNewTaskMode && this.isConnected &&
      this.selectedCodexTaskId.length > 0 && this.selectedCodexMessages.length > 0 &&
      this.isCodexHistoryAtStart();
  }

  private resetCodexHistoryPull(): void {
    this.codexHistoryTouchId = -1;
    this.codexHistoryPullEligible = false;
    this.codexHistoryPullArmed = false;
  }

  private handleCodexHistoryTouch(event: TouchEvent): void {
    if (this.reviewTab && this.reviewTab !== 'chat') return;
    if (event.type === TouchType.Down) {
      this.codexProgressOpen = false;
      this.codexRevealActivityId = '';
      this.studioJumpGeneration++;
      this.studioReadAnchor = '';
      this.studioHighlight = '';
    }
    if (this.codexReplayRows?.length > 0) return;
    if (event.type === TouchType.Cancel || event.touches.length > 1) {
      this.codexReadingDownAt = 0;
      this.resetCodexHistoryPull();
      this.codexHistoryGestureAt = 0;
      return;
    }
    if (event.type === TouchType.Down) {
      // Only an actual List drag should detach from the latest message. A
      // tap while the first page is in flight must not turn it into unread.
      this.codexReadingWasFollowing = this.codexChatPinnedToBottom && !this.codexChatUserBrowsing;
      this.codexReadingHadKeyboard = this.keyboardInset > 0;
      this.codexReadingDownAt = this.codexSettingsMenu || this.codexStatusDetailsVisible ||
        this.codexChatJumping || this.codexHistoryRestoring ? 0 : Date.now();
      this.codexReadingResizePending = false;
      this.resetCodexHistoryPull();
      this.codexHistoryReadTarget = '';
      this.codexHistoryGestureAt = 0;
      const point = event.changedTouches[0] ?? event.touches[0];
      if (point !== undefined) {
        this.codexHistoryTouchId = point.id;
        this.codexHistoryTouchStartX = point.windowX;
        this.codexHistoryTouchStartY = point.windowY;
        // The prompt must already be visible when this separate drag begins.
        // An arbitrarily long first drag may reveal it, but cannot load a page.
        this.codexHistoryPullEligible = this.canPullOlderCodexHistory();
      }
      if (this.codexChatJumping || this.codexHistoryRestoring) this.pauseCodexChatFollowing();
      return;
    }
    if ((event.type !== TouchType.Move && event.type !== TouchType.Up) || this.codexHistoryTouchId < 0) return;
    const ending = event.type === TouchType.Up;
    const points = ending && event.changedTouches.length > 0 ? event.changedTouches : event.touches;
    const point = points.find((item: TouchObject): boolean => item.id === this.codexHistoryTouchId);
    if (point !== undefined) {
      const down = point.windowY - this.codexHistoryTouchStartY;
      if (Math.abs(down) > 8 || Math.abs(point.windowX - this.codexHistoryTouchStartX) > 8) {
        this.codexReadingDownAt = 0;
      }
      const vertical = down > Math.abs(point.windowX - this.codexHistoryTouchStartX);
      if (this.codexHistoryPullEligible) {
        this.codexHistoryPullArmed = vertical && down >= 36 && this.canPullOlderCodexHistory();
      } else if (vertical && down >= 18) {
        // A short conversation is already at the edge; initial layout does
        // not count as the user's first pull.
        this.codexHistoryGestureAt = Date.now();
        this.maybeRevealCodexHistoryShelf();
      }
    }
    if (ending) {
      const load = point !== undefined && this.codexHistoryPullArmed;
      this.resetCodexHistoryPull();
      // Do not insert a history page under a finger still dragging the List.
      if (load) this.loadOlderCodexMessages();
    }
  }

  private updateCodexHistoryShelfVisibility(): void {
    if (!this.codexHistoryTopVisible && this.codexHistoryGestureAt === 0) return;
    if (!this.isCodexHistoryAtStart()) {
      this.codexHistoryTopVisible = false;
      this.codexHistoryPullEligible = false;
      this.codexHistoryPullArmed = false;
    } else {
      this.maybeRevealCodexHistoryShelf();
    }
  }

  private maybeRevealCodexHistoryShelf(): void {
    const gestureAt = this.codexHistoryGestureAt;
    if (gestureAt <= 0) return;
    if (Date.now() - gestureAt > 900) {
      this.codexHistoryGestureAt = 0;
      return;
    }
    // Programmatic jumps, layout and history anchor restoration must not
    // expose an idle history action by themselves.
    if (!this.codexHistoryReady || this.codexChatJumping || this.codexHistoryRestoring ||
      this.codexNewTaskMode || (!this.codexHistoryHasMore && !this.codexHistoryExhausted) ||
      !this.isCodexHistoryAtStart()) return;
    this.codexHistoryTopVisible = true;
    this.codexHistoryGestureAt = 0;
  }

  private acceptOlderCodexHistory(detail: CodexThreadDetail): void {
    const visited = this.codexHistoryRequestedCursors;
    const firstId = detail.messages.find((item: CodexMessage): boolean => !item.id.startsWith('local-'))?.id ?? '';
    const next = detail.historyCursor || (detail.hasMoreBefore ? firstId : '');
    if (detail.historyCursorStale) {
      const pending = this.codexHistoryBufferedMessages;
      const fallback = pending[0]?.id || (this.selectedCodexMessages.find((message: CodexMessage): boolean =>
        !message.id.startsWith('local-'))?.id ?? '');
      // Once a partial page has arrived, recover from its oldest item, not
      // from the latest snapshot (which may jump back across loaded pages).
      const recovery = pending.length === 0 && next && !visited.includes(next) ? next : fallback;
      if (!this.continueOlderCodexHistory(recovery)) {
        if (pending.length === 0) this.codexHistoryCursor = '';
        this.reportCodexHistoryReadFailure('没有读到新的历史记录，请刷新任务后重试', true);
      }
      return;
    }
    if (detail.hasMoreBefore && (!next || visited.includes(next))) {
      this.codexHistoryCursor = '';
      this.reportCodexHistoryReadFailure('历史分页位置没有前进，请刷新任务后重试', true);
      return;
    }
    // A legacy Bridge may return 15 raw rows; even a newer one can hit its
    // transfer budget or overlap with the current timeline. Collect the
    // missing bodies before doing a single anchor-preserving list update.
    const batch = [...detail.messages, ...this.codexHistoryBufferedMessages];
    const plan = this.planOlderCodexMessages(batch);
    const unique = plan.additions;
    this.codexHistoryBufferedMessages = batch;
    const remaining = 15 - unique.filter(isCodexHistoryTextMessage).length;
    if (detail.hasMoreBefore && remaining > 0 && this.continueOlderCodexHistory(next, remaining)) return;
    this.codexHistoryCursor = next;
    this.prependOlderCodexMessages(batch, detail.hasMoreBefore, plan);
    if (unique.length === 0 && !plan.repairedBody && detail.hasMoreBefore) {
      this.reportCodexHistoryReadFailure('这几页没有新的对话，可继续读取');
    }
  }

  private continueOlderCodexHistory(cursor: string, remaining?: number): boolean {
    const visited = this.codexHistoryRequestedCursors;
    if (!cursor || visited.includes(cursor) || visited.length >= 8 ||
      Date.now() >= this.codexHistoryDeadline || !this.isConnected) return false;
    this.requestOlderCodexHistoryPage(cursor, remaining);
    return true;
  }

  private commitPartialCodexHistory(invalidCursor: boolean = false): boolean {
    // A slow second read should not throw away a valid first page. Re-check
    // against live rows because another path may have filled the gap meanwhile.
    const pending = this.codexHistoryBufferedMessages;
    const visited = this.codexHistoryRequestedCursors;
    if (!this.codexHistoryLoadingOlder || this.codexComputerSwitching || this.codexNewTaskMode ||
      !this.selectedCodexTaskId || !pending.length || visited.length < 2) return false;
    const plan = this.planOlderCodexMessages(pending);
    if (!plan.repairedBody && !plan.additions.some(isCodexHistoryTextMessage)) return false;
    this.codexHistoryCursor = invalidCursor ? pending[0].id : visited[visited.length - 1];
    this.prependOlderCodexMessages(pending, true, plan);
    return true;
  }

  private reportCodexHistoryReadFailure(message: string, invalidCursor: boolean = false): void {
    if (this.commitPartialCodexHistory(invalidCursor)) return;
    this.clearCodexHistoryRequest();
    this.codexHistoryReadError = message;
    this.statusText = message;
    this.statusIsError = true;
    try { this.getUIContext().getPromptAction().showToast({ message: message }); } catch (_toastError) {}
  }

  private async loadOlderCodexMessages(): Promise<void> {
    if (!this.codexHistoryReady || !this.codexHistoryHasMore || this.codexHistoryLoadingOlder ||
      this.selectedCodexMessages.length === 0 || !this.isConnected) {
      return;
    }
    let firstMessageId = '';
    for (let index = 0; index < this.selectedCodexMessages.length; index += 1) {
      const message = this.selectedCodexMessages[index];
      if (!message.id.startsWith('local-')) {
        firstMessageId = message.id;
        break;
      }
    }
    const cursor = this.codexHistoryCursor || firstMessageId;
    if (!cursor) return;
    this.pauseCodexChatFollowing();
    this.codexHistoryReadError = '';
    this.codexHistoryDeadline = Date.now() + 12000;
    this.codexHistoryLoadingOlder = true;
    await this.requestOlderCodexHistoryPage(cursor);
  }

  private async requestOlderCodexHistoryPage(cursor: string, quota?: number): Promise<void> {
    if (this.codexHistoryRequestTimer >= 0) clearTimeout(this.codexHistoryRequestTimer);
    this.codexHistoryRequestedCursors = [...this.codexHistoryRequestedCursors, cursor];
    const requestId = remoteInputClient.createRequestId();
    this.codexHistoryRequestId = requestId;
    this.codexHistoryRequestTimer = setTimeout((): void => {
      if (this.codexHistoryRequestId !== requestId) return;
      this.reportCodexHistoryReadFailure('历史记录读取超时，请重试');
    }, Math.max(1, this.codexHistoryDeadline - Date.now()));
    try {
      const remaining = quota ?? (this.codexHistoryBufferedMessages.length === 0 ? 15 :
        15 - this.planOlderCodexMessages(this.codexHistoryBufferedMessages).additions.filter(isCodexHistoryTextMessage).length);
      const requested = await remoteInputClient.requestCodexThread(
        this.selectedCodexTaskId, cursor, Math.max(1, remaining), requestId);
      if (!requested && this.codexHistoryRequestId === requestId) {
        this.reportCodexHistoryReadFailure('历史记录请求未发送，请重试');
      }
    } catch (_error) {
      if (this.codexHistoryRequestId === requestId) this.reportCodexHistoryReadFailure('历史记录读取失败，请重试');
    }
  }

  private clearCodexHistoryRequest(keepFeedback: boolean = false): void {
    if (this.codexHistoryRequestId) remoteInputClient.cancelCodexThreadRead(this.codexHistoryRequestId);
    if (this.codexHistoryRequestTimer >= 0) clearTimeout(this.codexHistoryRequestTimer);
    this.codexHistoryRequestTimer = -1;
    if (!keepFeedback) {
      this.codexHistoryRestoring = false;
      this.codexHistoryReadError = '';
      this.cancelCodexChatJump();
      if (this.codexHistoryFeedbackTimer >= 0) clearTimeout(this.codexHistoryFeedbackTimer);
      this.codexHistoryFeedbackTimer = -1;
      this.codexHistoryFeedbackCount = 0;
      this.codexHistoryFeedbackDay = '';
      this.codexHistoryFeedbackTarget = '';
    }
    this.codexHistoryGestureAt = 0;
    this.resetCodexHistoryPull();
    this.codexHistoryRequestId = '';
    this.codexHistoryRequestedCursors = [];
    this.codexHistoryBufferedMessages = [];
    this.codexHistoryDeadline = 0;
    this.codexHistoryReadTarget = '';
    this.codexHistoryLoadingOlder = false;
  }

  private appendPendingCodexMessage(text: string, previewImage: string | string[],
    requestId: string = ''): void {
    const pending = new CodexMessage();
    pending.id = requestId.length > 0 ? `local-${requestId}` : `local-${Date.now()}`;
    pending.role = 'user';
    pending.text = text.length > 0 ? text : '图片';
    pending.images = typeof previewImage === 'string' ? (previewImage ? [previewImage] : []) : previewImage;
    pending.imageCount = pending.images.length;
    pending.timestamp = Math.floor(Date.now() / 1000);
    pending.turnId = pending.id;
    pending.deliveryState = 'sending';
    this.prepareCodexMessageArrival([pending.id]);
    this.selectedCodexMessages = [...this.selectedCodexMessages, pending];
    this.codexDetailVersion += 1;
    this.scrollCodexChatToBottom(true, true);
  }

  private updatePendingCodexMessage(requestId: string, deliveryState: string): void {
    if (requestId.length === 0) {
      return;
    }
    const localId = `local-${requestId}`;
    const messages = [...this.selectedCodexMessages];
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].id === localId) {
        messages[index].deliveryState = deliveryState;
        this.selectedCodexMessages = messages;
        this.codexDetailVersion += 1;
        return;
      }
    }
  }

  private matchPendingCodexMessage(messages: CodexMessage[], incoming: CodexMessage): number {
    if (incoming.id.startsWith('local-') || incoming.role !== 'user') return -1;
    let candidate = -1;
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const pending = messages[index];
      if (pending.role !== 'user') continue;
      if (!pending.id.startsWith('local-')) {
        // A latest window can repeat messages already painted from the cache.
        // Previously seen user rows cannot acknowledge a newer copy of the prompt.
        if (pending.id === incoming.id || pending.aliases?.includes(incoming.id) ||
          incoming.aliases?.includes(pending.id) || (pending.turnId && pending.turnId === incoming.turnId &&
            pending.aliases?.some((id: string): boolean => incoming.aliases.includes(id)))) return -1;
        continue;
      }
      const requestId = pending.id.substring('local-'.length);
      // Only repair a settled, legacy local echo. Same wording is not proof
      // of delivery and must never replace a live or uncertain request ID.
      if (this.pendingCodexSends?.has(requestId) || (pending.deliveryState && pending.deliveryState !== 'sent') ||
        this.codexQueueItems?.some((item: CodexQueueItem): boolean =>
          item.threadId === this.selectedCodexTaskId && item.queueId === requestId)) continue;
      if (incoming.timestamp < pending.timestamp - 2) continue;
      const pendingText = pending.text.trim();
      const incomingText = incoming.text.trim();
      const textMatches = pendingText.length > 0 && pendingText !== '图片' &&
        pendingText === incomingText;
      if (textMatches && codexMessageImageCount(pending) === 0 && codexMessageImageCount(incoming) === 0 &&
        pending.timestamp > 0 && incoming.timestamp > 0 &&
        Math.abs(incoming.timestamp - pending.timestamp) <= 180) {
        if (candidate >= 0) return -1; // Two identical pending sends are ambiguous.
        candidate = index;
      }
    }
    return candidate;
  }

  private codexMessageIndexById(messages: CodexMessage[], messageId: string): number {
    for (let index = 0; index < messages.length; index += 1) {
      if (messages[index].id === messageId) {
        return index;
      }
    }
    return -1;
  }

  private equivalentCodexMessageIndex(messages: CodexMessage[], incoming: CodexMessage): number {
    if (incoming.id.startsWith('local-')) {
      return -1;
    }
    // Direct aliases name a specific row even if an earlier row happens
    // to share an event and the beginning of the same text.
    for (const alias of incoming.aliases) {
      const direct = this.codexMessageIndexById(messages, alias);
      if (direct >= 0) return direct;
    }
    for (let index = 0; index < messages.length; index += 1) {
      if (this.equivalentCodexMessage(messages[index], incoming)) {
        return index;
      }
    }
    return -1;
  }

  private equivalentCodexMessage(left: CodexMessage, right: CodexMessage): boolean {
    if (left.aliases.includes(right.id) || right.aliases.includes(left.id)) {
      return true;
    }
    if (left.role === 'activity' || right.role === 'activity') return false;
    // A refreshed native ID and a persisted ID may only share the original
    // event. Require the same reply, not just a reused or empty alias.
    if (left.aliases.length && right.aliases.length && left.role === 'assistant' && right.role === 'assistant' &&
      left.turnId && left.turnId === right.turnId && (!left.phase || !right.phase || left.phase === right.phase) &&
      left.aliases.some((id: string): boolean => id.length > 0 && right.aliases.includes(id)) &&
      left.text.trim() && right.text.trim() &&
      (left.text.startsWith(right.text) || right.text.startsWith(left.text))) return true;
    // Distinct canonical items/turns may legitimately contain identical text.
    if (left.turnId !== right.turnId || (left.phase && right.phase && left.phase !== right.phase) ||
      (!/^[a-f0-9]{24}$/.test(left.id) && !/^[a-f0-9]{24}$/.test(right.id))) {
      return false;
    }
    if (left.id.startsWith('local-') || right.id.startsWith('local-') ||
      left.role !== right.role || left.text !== right.text ||
      left.timestamp <= 0 || left.timestamp !== right.timestamp ||
      left.images.length !== right.images.length || codexMessageImageCount(left) !== codexMessageImageCount(right) ||
      JSON.stringify(left.resources) !== JSON.stringify(right.resources)) {
      return false;
    }
    for (let index = 0; index < left.images.length; index += 1) {
      if (left.images[index] !== right.images[index]) {
        return false;
      }
    }
    return true;
  }

  private resolveCodexMessageIdentity(previous: CodexMessage, incoming: CodexMessage,
    peers?: CodexMessage[], indexed?: Map<string, number>): CodexMessage {
    if (!peers) {
      const resolved = this.transcriptKernel?.resolve(previous, incoming);
      if (resolved) return resolved;
    }
    if (previous.id.startsWith('local-')) return incoming;
    if (incoming.id.startsWith('local-')) return previous;
    if (previous === incoming) return previous;
    const sameTurn = previous.turnId.length > 0 && previous.turnId === incoming.turnId;
    const reply = sameTurn && previous.role === 'assistant' && incoming.role === 'assistant' &&
      (!previous.phase || !incoming.phase || previous.phase === incoming.phase);
    const command = sameTurn && previous.role === 'activity' && incoming.role === 'activity' &&
      previous.activityKind === 'command' && incoming.activityKind === 'command';
    // Even the original ID can replay the last active frame after its event ID
    // has supplied the outcome. Do not undo a terminal state on that echo.
    const staleReply = reply && isSettledCodexTurn(previous.turnState) &&
      (incoming.turnState === 'active' || (!incoming.turnState && incoming.text.length > 0 &&
        incoming.text.length < previous.text.length && previous.text.startsWith(incoming.text)));
    const activity = sameTurn && previous.role === 'activity' && incoming.role === 'activity' &&
      !!previous.activityKind && previous.activityKind === incoming.activityKind && previous.id === incoming.id;
    const stale = staleReply ||
      ((command || activity) && incoming.activityStatus === 'running' &&
        ['completed', 'failed', 'incomplete'].includes(previous.activityStatus));
    // Only carry the original ranges across a literal text continuation.
    // Rewrites, replacement media and settled snapshots may remove old links.
    const repeatedBody = previous.retainedMedia === true && previous.text === incoming.text &&
      (!previous.renderKey || !incoming.renderKey || previous.renderKey === incoming.renderKey);
    const changedCount = reply && incoming.imageCount > 0 && incoming.imageCount !== codexMessageImageCount(previous);
    const extendsMedia = reply && !changedCount && (!isSettledCodexTurn(previous.turnState) || repeatedBody) &&
      (previous.images.length > 0 || previous.resources.length > 0 || (previous.imageCount > 0 && !incoming.imageCount)) &&
      !incoming.images.length && !incoming.resources.length &&
      previous.text.trim().length > 0 && incoming.text.startsWith(previous.text);
    if (previous.id === incoming.id && !previous.aliases.length && !stale && !extendsMedia &&
      (!reply || !peers || !incoming.aliases.length)) return incoming;
    // An explicit Bridge mapping wins. Otherwise do not let a late rollout
    // fallback replace the stable item ID needed by the next delta.
    const keep = previous.id === incoming.id ? stale : previous.aliases.includes(incoming.id) ||
      (!incoming.aliases.includes(previous.id) && /^[a-f0-9]{24}$/.test(incoming.id) &&
        !/^[a-f0-9]{24}$/.test(previous.id));
    const primary = keep ? previous : incoming;
    const other = keep ? incoming : previous;
    const aliases = new Set<string>(primary.aliases);
    other.aliases.forEach((alias: string): void => { aliases.add(alias); });
    if (other.id) aliases.add(other.id);
    aliases.delete(primary.id);
    // A confirmed rename must not inherit another row's weak link. Otherwise
    // normalizing the merged page again can collapse two separate replies.
    if (reply && peers && (previous.id === incoming.id || incoming.aliases.includes(previous.id))) {
      for (const alias of incoming.aliases) {
        if (alias === previous.id || previous.aliases.includes(alias) || (indexed && !indexed.has(alias))) continue;
        if (peers.some((peer: CodexMessage): boolean => peer !== previous && peer.aliases.includes(alias) &&
          this.equivalentCodexMessage(peer, incoming))) aliases.delete(alias);
      }
    }
    // Identity and content have separate lifetimes. A stable ID may already
    // be on screen while the longer text still arrives under its event ID.
    // Never replace a completed answer or drop attachments for a partial echo.
    const linked = primary.id !== other.id &&
      (primary.aliases.includes(other.id) || other.aliases.includes(primary.id));
    const primaryMedia = primary.images.length > 0 || primary.resources.length > 0;
    const otherMedia = other.images.length > 0 || other.resources.length > 0;
    const outcome = linked && isSettledCodexTurn(other.turnState) && (otherMedia || other.text.trim().length > 0);
    // A Bridge can continue using its event ID after this row was re-keyed.
    // Accept a same-state image swap or correction, never a shorter replay.
    const mappedEdit = linked && keep && !!other.turnState && other.turnState === primary.turnState &&
      ((otherMedia && other.text === primary.text) ||
        (other.text.length > 0 && !primary.text.startsWith(other.text)));
    const extendsPrimary = (linked || (!primaryMedia && !primary.imageCount)) &&
      other.text.startsWith(primary.text) && (other.text.length > primary.text.length ||
        other.turnState === 'completed' || (!primaryMedia && otherMedia));
    // A count-only update can precede the new thumbnails. Retain the stable
    // identifier, but never prefer the old pictures just because they arrived.
    const countOnly = changedCount && !staleReply && previous.text === incoming.text;
    const carry = reply && primary.id !== other.id && (countOnly ? keep :
      (mappedEdit || (staleReply && !keep) || (!isSettledCodexTurn(primary.turnState) && (outcome || extendsPrimary))));
    const body = carry ? other : primary;
    const twin = carry ? primary : other;
    // Images and their inline ranges are a unit. A matching prefix can keep
    // its attachments across a text-only append; rewritten text cannot.
    const attach = (body === incoming && extendsMedia) ||
      (reply && linked && (carry ? primaryMedia && !otherMedia : otherMedia && !primaryMedia) &&
      (!body.imageCount || body.imageCount === codexMessageImageCount(twin)) &&
      (body.text === twin.text || (twin.text.length > 0 && body.text.startsWith(twin.text))) &&
      (body === incoming || !isSettledCodexTurn(body.turnState) || isSettledCodexTurn(twin.turnState)));
    const finishCommand = command && linked && primary.activityStatus === 'running' &&
      ['completed', 'failed', 'incomplete'].includes(other.activityStatus);
    if (!carry && !attach && !finishCommand && aliases.size === primary.aliases.length &&
      primary.aliases.every((alias: string): boolean => aliases.has(alias))) return primary;
    const result = this.cloneCodexMessage(body, attach ? twin : body);
    if (attach) result.retainedMedia = true;
    result.id = primary.id;
    if (carry && !result.phase) result.phase = primary.phase;
    if (finishCommand) {
      // Details are requested by the structured ID, not by the wrapper ID.
      result.activityStatus = other.activityStatus;
      result.text = other.text;
      if (other.activityDetail) result.activityDetail = other.activityDetail;
      if (isSettledCodexTurn(other.turnState)) result.turnState = other.turnState;
    }
    result.aliases = Array.from(aliases);
    return result;
  }

  private deduplicateCodexMessages(messages: CodexMessage[]): CodexMessage[] {
    const resolve = (live: CodexMessage, saved: CodexMessage): CodexMessage =>
      this.resolveCodexMessageIdentity(live, saved, messages);
    const nativeRows = this.transcriptKernel?.dedup(messages);
    if (nativeRows) return CodexMessageIndex.joinUserSources(nativeRows, resolve);
    const visible = removeShadowedCodexCommands(messages,
      (structured: CodexMessage, wrapper: CodexMessage): CodexMessage =>
        this.resolveCodexMessageIdentity(structured, wrapper));
    const unique: CodexMessage[] = [];
    // Index only this pass. Aliases resolve directly; fallback hashes can
    // match only a message from the same turn, role and second.
    const identities = new CodexMessageIndex();
    const same = (left: CodexMessage, right: CodexMessage): boolean => this.equivalentCodexMessage(left, right);
    const candidates = new Map<string, number[]>();
    const fallbackKey = (item: CodexMessage): string => item.turnId + ':' + item.role + ':' + item.timestamp;
    const localByText = new Map<string, CodexMessage[]>();
    const legacyIds = new Set<string>();
    visible.forEach((item: CodexMessage): void => {
      if (item.id.startsWith('local-') && item.role === 'user' && item.timestamp > 0 && !codexMessageImageCount(item)) {
        const text = item.text.trim();
        if (!text || text === '图片') return;
        const group = localByText.get(text);
        if (group) group.push(item);
        else localByText.set(text, [item]);
        // Protect the ID, not just the text: a different, stale local row
        // can carry exactly the same prompt as an active or uncertain send.
        const requestId = item.id.substring('local-'.length);
        if ((item.deliveryState && item.deliveryState !== 'sent') || this.pendingCodexSends?.has(requestId) ||
          this.codexQueueItems?.some((queue: CodexQueueItem): boolean =>
          queue.threadId === this.selectedCodexTaskId && queue.queueId === requestId)) return;
        legacyIds.add(item.id);
      } else if (item.role !== 'activity' && item.timestamp > 0 && /^[a-f0-9]{24}$/.test(item.id)) {
        candidates.set(fallbackKey(item), []);
      }
    });
    // Resolve legacy pairs once, independently of arrival order. Both ends
    // must be unique. Keep the canonical message at its original position.
    const repaired = new Map<string, boolean>();
    if (legacyIds.size > 0) {
      for (const row of visible) {
        if (row.role !== 'user' || row.id.startsWith('local-') || !(row.timestamp > 0)) continue;
        const group = localByText.get(row.text.trim());
        if (!group || codexMessageImageCount(row)) continue;
        const matches = group.filter((local: CodexMessage): boolean =>
          row.timestamp >= local.timestamp - 2 && row.timestamp <= local.timestamp + 180);
        for (const local of matches) {
          if (legacyIds.has(local.id)) repaired.set(local.id, matches.length === 1 && !repaired.has(local.id));
        }
      }
    }
    for (let index = 0; index < visible.length; index += 1) {
      const message = visible[index];
      if (repaired.get(message.id)) continue;
      if (message.role === 'user' && message.text.trim().startsWith('<external_codex_apps_open_page>')) {
        continue;
      }
      let equivalent = identities.find(unique, message, same) ?? -1;
      const bucket = candidates.size > 0 ? candidates.get(fallbackKey(message)) : undefined;
      if (equivalent < 0 && bucket !== undefined) {
        for (const slot of bucket) {
          if (this.equivalentCodexMessage(unique[slot], message)) {
            equivalent = slot;
            break;
          }
        }
      }
      if (equivalent >= 0) {
        const oldId = unique[equivalent].id;
        unique[equivalent] = this.resolveCodexMessageIdentity(unique[equivalent], message, unique, identities.positions);
        if (oldId.startsWith('local-') && oldId !== unique[equivalent].id) identities.positions.delete(oldId);
      } else {
        equivalent = unique.length;
        unique.push(message);
      }
      identities.remember(unique[equivalent], equivalent);
      if (bucket !== undefined && !bucket.includes(equivalent)) bucket.push(equivalent);
    }
    // Preserve source order: display timestamps can describe a whole turn,
    // not when each commentary/tool actually occurred.
    return CodexMessageIndex.joinUserSources(unique, resolve);
  }

  private latestPersistedCodexMessageId(messages: CodexMessage[]): string {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (!messages[index].id.startsWith('local-') && messages[index].role !== 'activity') {
        return messages[index].id;
      }
    }
    return '';
  }

  private reconcileRestoredCodexUnread(messages: CodexMessage[]): void {
    const threadId = this.selectedCodexTaskId;
    const latestId = this.latestPersistedCodexMessageId(messages);
    if (threadId.length === 0 || latestId.length === 0) {
      return;
    }
    const lastSeenId = this.codexLastSeenMessageIds[threadId] ?? '';
    if (lastSeenId.length === 0) {
      this.setSelectedCodexUnread(this.codexUnreadCounts[threadId] ?? 0);
      return;
    }
    const lastSeenIndex = codexTimelineItemIndex(messages, lastSeenId);
    // A missing anchor says nothing about how many items on this page are
    // new. In particular, don't turn all 15 restored messages into a badge.
    if (lastSeenIndex < 0) {
      this.setSelectedCodexUnread(this.codexUnreadCounts[threadId] ?? 0);
      return;
    }
    // A provisional ID may only survive as an alias for one refresh.
    const resolvedId = messages[lastSeenIndex].id;
    if (resolvedId && !resolvedId.startsWith('local-')) this.codexLastSeenMessageIds[threadId] = resolvedId;
    const firstUnreadIndex = lastSeenIndex + 1;
    let newCount = 0;
    for (let index = firstUnreadIndex; index < messages.length; index += 1) {
      if (messages[index].role !== 'user' && messages[index].role !== 'activity') {
        newCount += 1;
      }
    }
    this.setSelectedCodexUnread(newCount);
  }

  private setSelectedCodexUnread(count: number): void {
    if (this.selectedCodexTaskId.length === 0) {
      return;
    }
    this.codexUnreadMessages = Math.max(0, Math.floor(count));
    if (this.codexUnreadMessages > 0) {
      this.codexUnreadCounts[this.selectedCodexTaskId] = this.codexUnreadMessages;
    } else {
      this.codexUnreadCounts[this.selectedCodexTaskId] = 0;
    }
    this.scheduleCodexUiStateSave();
  }

  private markSelectedCodexRead(recheck: boolean = true): void {
    if (this.reviewTab && this.reviewTab !== 'chat') return;
    if (this.codexChatViewerKind || this.codexFilePanelOpen) return;
    if (!this.isCodexChatAtLatest()) {
      if (!this.codexChatPinnedToBottom || this.codexChatUserBrowsing || this.codexFollowVerifyTimer >= 0) return;
      const thread = this.selectedCodexTaskId;
      const check: number = setTimeout((): void => {
        if (this.codexFollowVerifyTimer !== check) return;
        this.codexFollowVerifyTimer = -1;
        if (thread !== this.selectedCodexTaskId || !this.codexChatPinnedToBottom ||
          this.codexChatUserBrowsing || this.codexChatJumping || this.codexChatViewerKind || this.codexFilePanelOpen ||
          (this.reviewTab && this.reviewTab !== 'chat') ||
          this.codexDisplayedRows.length <= 1) return;
        if (this.isCodexChatAtLatest()) {
          this.markSelectedCodexRead();
          return;
        }
        if (this.codexChatScrollTimer >= 0 || this.codexHistoryRestoring || this.codexHistoryLoadingOlder ||
          this.codexCommandFold !== undefined || this.codexHistoryTouchId >= 0) return;
        // A stale item rect or interrupted smooth scroll is not a user drag.
        // Re-anchor against the new tail once after layout. Never consume
        // unread messages until the sentinel is actually on screen.
        if (!recheck) return;
        let accepted = false;
        try {
          this.codexChatScroller.scrollToIndex(this.codexChatLastSlot(), false, ScrollAlign.END);
          accepted = true;
        } catch (_error) {}
        try {
          this.codexChatScroller.scrollEdge(Edge.Bottom);
          accepted = true;
        } catch (_error) {}
        if (accepted) {
          this.markSelectedCodexRead(false);
        } else {
          this.pauseCodexChatFollowing();
          this.codexChatAwayFromEnd = true;
          this.reconcileRestoredCodexUnread(this.selectedCodexMessages);
        }
      }, recheck ? 360 : 220);
      this.codexFollowVerifyTimer = check;
      return;
    }
    if (this.codexFollowVerifyTimer >= 0) clearTimeout(this.codexFollowVerifyTimer);
    this.codexFollowVerifyTimer = -1;
    this.codexChatAwayFromEnd = false;
    if (this.selectedCodexTaskId.length === 0) {
      return;
    }
    const latestId = this.latestPersistedCodexMessageId(this.selectedCodexMessages);
    if (latestId.length > 0) {
      this.codexLastSeenMessageIds[this.selectedCodexTaskId] = latestId;
    }
    this.setSelectedCodexUnread(0);
  }

  // A queued UI callback can outlive clearTimeout and even a close/reopen
  // of the same thread. Only the current frame may move or clear the list.
  private scheduleCodexScrollFrame(delay: number, apply: () => void): void {
    if (this.codexChatScrollTimer >= 0) clearTimeout(this.codexChatScrollTimer);
    const frame: number = setTimeout((): void => {
      if (this.codexChatScrollTimer !== frame) return;
      this.codexChatScrollTimer = -1;
      apply();
    }, delay);
    this.codexChatScrollTimer = frame;
  }

  private scheduleInitialCodexChatScroll(): void {
    if (this.codexChatUserBrowsing) {
      this.codexHistoryReady = true;
      return;
    }
    this.codexHistoryReady = false;
    this.codexChatPinnedToBottom = true;
    const threadId = this.selectedCodexTaskId;
    this.scheduleCodexScrollFrame(16, (): void => {
      if (this.selectedCodexTaskId !== threadId || this.codexChatUserBrowsing) return;
      this.performCodexChatBottomScroll(false);
      // A second pass runs after the content-cover transition and message
      // bubble measurement, which prevents opening halfway through a thread.
      this.scheduleCodexScrollFrame(260, (): void => {
        if (this.selectedCodexTaskId !== threadId || this.codexChatUserBrowsing) return;
        this.performCodexChatBottomScroll(false);
        this.codexHistoryReady = true;
        this.markSelectedCodexRead();
      });
    });
  }

  private pauseCodexChatFollowing(): void {
    this.submitFlow?.reset();
    this.interruptCodexCommandFold?.();
    if (this.codexFollowVerifyTimer >= 0) clearTimeout(this.codexFollowVerifyTimer);
    this.codexFollowVerifyTimer = -1;
    this.resetCodexMessageArrival();
    this.codexLiveFollowSmooth = false;
    if (this.codexChatJumping) this.cancelCodexChatJump();
    this.codexHistoryRestoring = false;
    this.codexChatPinnedToBottom = false;
    if (!this.codexChatUserBrowsing) {
      this.codexFrozenTurnGroups = codexTimelineGroupMembership(
        this.selectedCodexMessages, this.selectedCodexActiveTurnId, this.codexFocusReading);
    }
    this.codexChatUserBrowsing = true;
    // A deliberate scroll takes precedence even during the initial layout.
    this.codexHistoryReady = true;
    if (this.codexChatScrollTimer >= 0) {
      clearTimeout(this.codexChatScrollTimer);
      this.codexChatScrollTimer = -1;
    }
    if (this.keyboardChatScrollTimer >= 0) {
      clearTimeout(this.keyboardChatScrollTimer);
      this.keyboardChatScrollTimer = -1;
    }
  }

  private updateCodexChatEdge(): void {
    if (this.codexChatJumping) {
      this.finishCodexChatJumpIfLanded();
      return;
    }
    if (!this.codexChatUserBrowsing || this.codexDisplayedRows.length <= 1) return;
    const away = !this.isCodexChatAtLatest();
    if (away !== this.codexChatAwayFromEnd) this.codexChatAwayFromEnd = away;
    // A late image measure or the final index callback can come after scroll stop.
    if (!away && this.codexHistoryTouchId < 0) this.finishCodexChatUserScroll();
  }

  private finishCodexChatUserScroll(): void {
    if (this.codexChatViewerKind || this.codexFilePanelOpen) return;
    if (this.codexChatJumping) {
      this.finishCodexChatJumpIfLanded();
      return;
    }
    if (!this.codexChatUserBrowsing || this.codexHistoryRestoring) return;
    if (this.isCodexChatAtLatest()) {
      if (this.codexHistoryLoadingOlder) {
        // A short page can reach both edges during the pull itself.
        if (this.codexHistoryTouchId >= 0 || this.isCodexHistoryAtStart()) return;
        this.clearCodexHistoryRequest();
      }
      this.codexChatAwayFromEnd = false;
      this.codexChatPinnedToBottom = true;
      this.codexChatUserBrowsing = false;
      this.armCodexCommandArchive?.();
      this.markSelectedCodexRead();
    } else if (this.codexDisplayedRows.length > 1) this.codexChatAwayFromEnd = true;
  }

  private scheduleCodexChatAnchorRestore(readingId: string, previousY?: number): void {
    const threadId = this.selectedCodexTaskId;
    this.scheduleCodexScrollFrame(32, (): void => {
      if (!this.codexHistoryRestoring) return;
      if (this.selectedCodexTaskId !== threadId || this.codexChatPinnedToBottom || this.codexChatJumping) {
        this.codexHistoryRestoring = false;
        return;
      }
      const index = codexTimelineIndexOf(this.codexDisplayedRows, readingId);
      if (index < 0) {
        this.codexHistoryRestoring = false;
        return;
      }
      try {
        const slot = index;
        if (previousY !== undefined) {
          const currentY = this.codexHistoryAnchorY(readingId);
          if (currentY !== undefined) {
            const delta = codexHistoryAnchorCorrection(currentY, previousY);
            if (delta !== 0) this.codexChatScroller.scrollBy(0, delta);
          } else {
            this.codexChatScroller.scrollToIndex(slot, false, ScrollAlign.START,
              { extraOffset: LengthMetrics.vp(-previousY) });
          }
          // The first frame may still have the old measurement, or a native
          // correction can land after ours. Verify once more after layout.
          this.scheduleCodexScrollFrame(72, (): void => {
            if (!this.codexHistoryRestoring) return;
            this.codexHistoryRestoring = false;
            if (this.selectedCodexTaskId !== threadId || this.codexChatPinnedToBottom ||
              this.codexChatJumping) return;
            const landedY = this.codexHistoryAnchorY(readingId);
            if (landedY === undefined) return;
            const delta = codexHistoryAnchorCorrection(landedY, previousY);
            try { if (delta !== 0) this.codexChatScroller.scrollBy(0, delta); } catch (_error) {}
          });
        } else {
          this.codexChatScroller.scrollToIndex(slot, false, ScrollAlign.START);
          this.codexHistoryRestoring = false;
        }
      } catch (_error) {
        this.codexHistoryRestoring = false;
      }
    });
  }

  private scrollCodexChatToBottom(smooth: boolean, coalesceStream: boolean = false): void {
    // The initial layout already follows the viewport and its last frame
    // unlocks paging and gap repair. An IME resize must not replace it.
    if (!coalesceStream && !this.codexHistoryReady) return;
    if (coalesceStream) {
      // A burst of deltas should not keep cancelling the previous layout
      // follow, nor repeatedly mark the entire conversation read.
      if (!this.codexChatPinnedToBottom || this.codexChatUserBrowsing || this.codexChatJumping) return;
      if (this.codexCommandFold !== undefined) {
        this.codexCommandFoldNeedsFollow = true;
        return;
      }
      if (smooth) this.codexLiveFollowSmooth = true;
      if (this.codexChatScrollTimer >= 0) return;
      const thread = this.selectedCodexTaskId;
      this.scheduleCodexScrollFrame(40, (): void => {
        const animate = this.codexLiveFollowSmooth;
        this.codexLiveFollowSmooth = false;
        if (thread !== this.selectedCodexTaskId || !this.codexChatPinnedToBottom ||
          this.codexChatUserBrowsing || this.codexChatJumping) return;
        if (this.codexCommandFold !== undefined) {
          this.codexCommandFoldNeedsFollow = true;
          return;
        }
        this.performCodexChatBottomScroll(animate);
        this.markSelectedCodexRead();
      });
      return;
    }
    this.codexLiveFollowSmooth = false;
    this.codexHistoryRestoring = false;
    this.codexChatUserBrowsing = false;
    this.codexChatPinnedToBottom = true;
    const followThread = this.selectedCodexTaskId;
    this.scheduleCodexScrollFrame(24, (): void => {
      if (followThread !== this.selectedCodexTaskId || this.codexChatUserBrowsing) return;
      this.performCodexChatBottomScroll(smooth);
      // Keyboard and content-cover animations can resize the List after the
      // first pass. Re-anchor once more after their final layout frame.
      this.scheduleCodexScrollFrame(240, (): void => {
        if (followThread !== this.selectedCodexTaskId || this.codexChatUserBrowsing) return;
        this.performCodexChatBottomScroll(false);
        this.markSelectedCodexRead();
      });
    });
  }

  private performCodexChatBottomScroll(smooth: boolean): void {
    if (this.codexChatUserBrowsing || this.codexDisplayedRows.length <= 1 || this.isCodexChatAtLatest()) return;
    const end = this.codexChatLastSlot();
    if (smooth && this.codexHistoryReady && end - this.codexLastVisibleSlot <= 4) {
      try {
        this.codexChatScroller.scrollToIndex(end, true, ScrollAlign.END);
        return;
      } catch (_error) {
      }
    }
    try {
      this.codexChatScroller.scrollEdge(Edge.Bottom);
      return;
    } catch (_error) {
    }
    try {
      this.codexChatScroller.scrollToIndex(end, false, ScrollAlign.END);
    } catch (_error) {
    }
  }

  private jumpToLatestCodexMessage(): void {
    if (this.codexChatJumping || this.codexDisplayedRows.length <= 1) return;
    this.studioReadAnchor = '';
    this.studioJumpGeneration++;
    this.studioHighlight = '';
    if (this.studioContextId) this.studioContextLatest = true;
    // Invalidate the request ID as well as the timeout: the response may
    // already be in flight and must not restore an abandoned history anchor.
    if (this.codexHistoryLoadingOlder) this.clearCodexHistoryRequest();
    if (this.codexChatScrollTimer >= 0) clearTimeout(this.codexChatScrollTimer);
    this.codexChatScrollTimer = -1;
    this.codexHistoryGestureAt = 0;
    this.codexHistoryReadTarget = '';
    if (this.codexHistoryFeedbackCount > 0) this.dismissCodexHistoryFeedback();
    this.codexHistoryTopVisible = false;
    this.codexHistoryRestoring = false;
    this.codexChatJumping = true;
    if (this.finishCodexChatJumpIfLanded()) return;
    const threadId = this.selectedCodexTaskId;
    // Start the control's feedback before asking the lazy list to build a
    // distant screenful. A drag or thread change invalidates this stage too.
    if (this.codexCommandViewportHeight > 0 && this.codexChatLastSlot() - this.codexLastVisibleSlot > 2) {
      const prepare: number = setTimeout((): void => {
        if (this.codexChatJumpTimer !== prepare || !this.codexChatJumping ||
          threadId !== this.selectedCodexTaskId) return;
        this.codexChatJumpTimer = -1;
        if (!this.finishCodexChatJumpIfLanded()) this.startCodexChatLanding(threadId);
      }, 34);
      this.codexChatJumpTimer = prepare;
      return;
    }
    this.startCodexChatLanding(threadId);
  }

  private startCodexChatLanding(threadId: string): void {
    const end = this.codexChatLastSlot();
    // The sentinel is part of the same data source as the actual native list.
    const distance = Math.max(0, end - this.codexLastVisibleSlot);
    const runway = distance > 8 && this.codexCommandViewportHeight > 0 ?
      Math.min(520, this.codexCommandViewportHeight * 0.86) : 0;
    try {
      if (runway) {
        // Skip unmounted history. Only animate the last viewport, including
        // the inset, and let a new drag invalidate this particular landing.
        this.codexChatScroller.scrollToIndex(end, false, ScrollAlign.END,
          { extraOffset: LengthMetrics.vp(-runway) });
      } else {
        this.codexChatScroller.scrollToIndex(end, distance <= 8, ScrollAlign.END);
      }
    } catch (_error) {}
    if (!this.codexChatJumping || threadId !== this.selectedCodexTaskId) return;
    const retry: number = setTimeout((): void => {
      if (this.codexChatJumpTimer !== retry) return;
      this.codexChatJumpTimer = -1;
      if (!this.codexChatJumping || threadId !== this.selectedCodexTaskId) return;
      if (this.finishCodexChatJumpIfLanded()) return;
      // Retry against the real edge after the latest data has completed layout.
      try {
        this.codexChatScroller.scrollToIndex(this.codexChatLastSlot(), false, ScrollAlign.END);
      } catch (_error) {}
      // A regrouped lazy list may reject an index while the native edge is still valid.
      try { this.codexChatScroller.scrollEdge(Edge.Bottom); } catch (_error) {}
      if (!this.codexChatJumping || threadId !== this.selectedCodexTaskId) return;
      const expiry: number = setTimeout((): void => {
        if (this.codexChatJumpTimer !== expiry) return;
        this.codexChatJumpTimer = -1;
        if (threadId === this.selectedCodexTaskId && this.codexChatJumping &&
          !this.finishCodexChatJumpIfLanded()) this.cancelCodexChatJump();
      }, 180);
      this.codexChatJumpTimer = expiry;
    }, Math.min(920, 630 + distance * 13));
    this.codexChatJumpTimer = retry;
    if (runway) {
      setTimeout((): void => {
        if (!this.codexChatJumping || this.codexChatJumpTimer !== retry ||
          threadId !== this.selectedCodexTaskId || this.finishCodexChatJumpIfLanded()) return;
        try {
          this.codexChatScroller.scrollToIndex(this.codexChatLastSlot(), true, ScrollAlign.END);
        } catch (_error) { /* the verified edge retry still owns this jump */ }
      }, 32);
    }
  }

  private isCodexChatAtLatest(): boolean {
    const end = this.codexChatLastSlot();
    if (this.codexDisplayedRows.length <= 1) return false;
    try {
      const rect = this.codexChatScroller.getItemRect(end);
      // Layout, index and edge notifications aren't atomic on a lazy List.
      // The actual tail fully in view is sufficient even if the index is a
      // frame behind or the last 18vp of content inset aren't scrolled away.
      if (rect.height > 0 && Number.isFinite(rect.y) && this.codexCommandViewportHeight > 0) {
        const bottom = rect.y + rect.height;
        if (rect.y < -1 || bottom > this.codexCommandViewportHeight + 1) return false;
        if (bottom <= this.codexCommandViewportHeight - (this.codexImmersive ? 0 : 18) + 1) return true;
      }
    } catch (_error) {
      // LazyForEach may not have made the tail rectangle available this frame.
    }
    try {
      return this.codexLastVisibleSlot >= end && this.codexChatScroller.isAtEnd();
    } catch (_error) {
      return false;
    }
  }

  private cancelCodexChatJump(): void {
    if (this.codexChatJumpTimer >= 0) clearTimeout(this.codexChatJumpTimer);
    this.codexChatJumpTimer = -1;
    this.codexChatJumping = false;
  }

  private finishCodexChatJumpIfLanded(): boolean {
    if (!this.codexChatJumping || !this.isCodexChatAtLatest()) return false;
    this.cancelCodexChatJump();
    this.codexChatAwayFromEnd = false;
    this.codexChatPinnedToBottom = true;
    this.codexChatUserBrowsing = false;
    this.armCodexCommandArchive?.();
    this.markSelectedCodexRead();
    return true;
  }

  private codexChatLastSlot(): number {
    return Math.max(0, this.codexDisplayedRows.length - 1);
  }

  private sameCodexMessage(left: CodexMessage, right: CodexMessage): boolean {
    if (left === right) return true;
    if (!!left.retainedMedia !== !!right.retainedMedia) return false;
    if (JSON.stringify(left.aliases) !== JSON.stringify(right.aliases)) return false;
    if (left.id !== right.id || left.role !== right.role || left.phase !== right.phase || left.text !== right.text ||
      left.timestamp !== right.timestamp || left.turnId !== right.turnId || left.turnState !== right.turnState ||
      left.activityKind !== right.activityKind || left.activityStatus !== right.activityStatus ||
      left.activityDetail !== right.activityDetail ||
      left.activityDetailVersion !== right.activityDetailVersion ||
      left.imageCount !== right.imageCount ||
      left.images.length !== right.images.length || left.deliveryState !== right.deliveryState ||
      JSON.stringify(left.resources) !== JSON.stringify(right.resources)) {
      return false;
    }
    for (let imageIndex = 0; imageIndex < left.images.length; imageIndex += 1) {
      if (left.images[imageIndex] !== right.images[imageIndex]) {
        return false;
      }
    }
    return true;
  }

  private sameCodexTaskMetadata(left: CodexTask, right: CodexTask): boolean {
    return left.id === right.id && left.title === right.title &&
      left.preview === right.preview && left.status === right.status &&
      left.cwd === right.cwd && left.updatedAt === right.updatedAt &&
      left.archived === right.archived && left.statusSource === right.statusSource &&
      left.statusObservedAt === right.statusObservedAt && left.statusEvent === right.statusEvent;
  }

  private sameCodexTasks(current: CodexTask[], next: CodexTask[]): boolean {
    if (current.length !== next.length) {
      return false;
    }
    for (let index = 0; index < current.length; index += 1) {
      if (!this.sameCodexTaskMetadata(current[index], next[index])) {
        return false;
      }
    }
    return true;
  }

  private sameCodexQuota(current: CodexQuota, next: CodexQuota): boolean {
    return current.remainingPercent === next.remainingPercent &&
      current.usedPercent === next.usedPercent && current.resetAt === next.resetAt &&
      current.windowMinutes === next.windowMinutes &&
      current.secondaryRemainingPercent === next.secondaryRemainingPercent &&
      current.secondaryResetAt === next.secondaryResetAt && current.plan === next.plan &&
      current.credits === next.credits && current.resetCredits === next.resetCredits &&
      current.lifetimeTokens === next.lifetimeTokens;
  }

  private sameCodexMessages(current: CodexMessage[], next: CodexMessage[]): boolean {
    if (current.length !== next.length) {
      return false;
    }
    for (let index = 0; index < current.length; index += 1) {
      const left = current[index];
      const right = next[index];
      if (left.id !== right.id || left.role !== right.role || left.text !== right.text ||
        left.timestamp !== right.timestamp || left.turnId !== right.turnId ||
        left.images.length !== right.images.length || left.deliveryState !== right.deliveryState ||
        JSON.stringify(left.resources) !== JSON.stringify(right.resources)) {
        return false;
      }
      for (let imageIndex = 0; imageIndex < left.images.length; imageIndex += 1) {
        if (left.images[imageIndex] !== right.images[imageIndex]) {
          return false;
        }
      }
    }
    return true;
  }

  private mergeCodexTaskStatuses(tasks: CodexTask[]): CodexTask[] {
    let byId: Map<string, CodexTask> | undefined = undefined;
    for (let index = 0; index < tasks.length; index += 1) {
      const task = tasks[index];
      if (!this.acceptCodexRevision(task)) {
        // A stale page may contain thousands of rows. Build this only on
        // conflict so a normal refresh never pays for a second list index.
        if (byId === undefined) {
          byId = new Map<string, CodexTask>();
          for (const item of this.codexTasks) byId.set(item.id, item);
        }
        const current = byId.get(task.id);
        if (current !== undefined) tasks[index] = current;
        else task.status = this.codexResolvedStatuses.get(task.id) ?? 'notLoaded';
        continue;
      }
      const cachedStatus = this.codexResolvedStatuses.get(task.id);
      if (task.status === 'notLoaded' && cachedStatus !== undefined) {
        task.status = cachedStatus;
      } else if (task.status !== 'notLoaded') {
        this.codexResolvedStatuses.set(task.id, task.status);
      }
    }
    return tasks;
  }

  private acceptCodexRevision(task: CodexTask): boolean {
    if (!Number.isSafeInteger(task.revision) || task.revision < 0) return false;
    if (task.syncSession.length === 0) return true;
    if (task.syncSession !== this.codexSyncSession) {
      this.codexSyncSession = task.syncSession;
      this.codexSyncRevisions.clear();
    }
    const known = this.codexSyncRevisions.get(task.id) ?? -1;
    if (task.revision < known) return false;
    this.codexSyncRevisions.set(task.id, task.revision);
    return true;
  }

  private rememberCodexTaskStatus(threadId: string, status: string, listUpdated: boolean = false): void {
    if (threadId.length === 0 || status.length === 0) {
      return;
    }
    this.clearFinishedCodexActivity(threadId, status);
    const cachedStatus = this.codexResolvedStatuses.get(threadId);
    if (status === 'notLoaded' && cachedStatus !== undefined && cachedStatus !== 'notLoaded') {
      return;
    }
    this.codexResolvedStatuses.set(threadId, status);
    if (listUpdated) return;
    const taskIndex = this.codexTasks.findIndex((task: CodexTask): boolean => task.id === threadId);
    if (taskIndex >= 0 && this.codexTasks[taskIndex].status !== status) {
      const tasks = [...this.codexTasks];
      const task = this.cloneCodexTask(tasks[taskIndex]);
      task.status = status;
      tasks[taskIndex] = task;
      this.codexTasks = tasks;
    }
  }

  private clearFinishedCodexActivity(threadId: string, status: string): void {
    if (threadId.length === 0 || !isCodexTerminalStatus(status)) {
      return;
    }
    if (this.pendingCodexThreadId === threadId) {
      this.pendingCodexThreadId = '';
    }
    if (this.selectedCodexTaskId === threadId) {
      this.selectedCodexActiveTurnId = '';
    }
  }

  private codexStatusLabel(status: string): string {
    if (status === 'interrupted') return '已中断';
    if (status === 'active') {
      return '正在执行';
    }
    if (status === 'idle') {
      return '已完成';
    }
    if (status === 'systemError') {
      return '异常';
    }
    return '未载入';
  }

  private codexQueuePosition(item: CodexQueueItem): number {
    if (item.position > 0) {
      return item.position;
    }
    const queued = this.codexQueueItems.filter(
      (candidate: CodexQueueItem): boolean => candidate.threadId === item.threadId &&
        (candidate.state === 'queued' || candidate.state === 'native_queued'));
    queued.sort((left: CodexQueueItem, right: CodexQueueItem): number =>
      this.normalizedCodexQueueTimestamp(left) - this.normalizedCodexQueueTimestamp(right));
    const index = queued.findIndex(
      (candidate: CodexQueueItem): boolean => candidate.queueId === item.queueId);
    return index >= 0 ? index + 1 : 1;
  }

  private codexMessageDeliveryLabel(message: CodexMessage,
    item: CodexQueueItem | undefined = this.codexQueueItemForMessage(message)): string {
    const state = item?.state ?? message.deliveryState;
    if (item?.verifying || state === 'checking_receipt') return '正在核对 · 不会重发';
    if (item && !item.error && message.id === 'local-' + item.queueId && this.isCodexQueueItemSteerable(item))
      return item.position > 0 ? '已入队 · 第 ' + item.position + ' 位' : '已入队';
    if (state === 'queued') return item?.deliveryMode === 'native_queue' ?
      (item.error || '电脑已接收 · 尚未提交') : `排队中 · 第 ${item === undefined ? 1 : this.codexQueuePosition(item)} 个`;
    if (state === 'native_submitting') return item?.error || '电脑已接收 · 等待 Codex 入队';
    if (state === 'native_queued') return item !== undefined && item.error.length > 0 ? item.error :
      (item !== undefined && item.position > 0 ?
        `已入队 · 等待 Codex 执行 · 第 ${item.position} 个` : '已入队 · 等待 Codex 执行');
    if (state === 'running') return item?.error === '已引导当前轮，等待同步执行记录' ? '已引导本轮' : '正在执行';
    if (state === 'waiting_unlock') return '等待电脑解锁';
    if (state === 'waiting_user' && item?.deliveryMode === 'native_queue' && this.isCodexQueueItemRetryable(item))
      return '尚未提交 · 可重试或取消';
    if (state === 'waiting_user' && item?.canRestoreToQueue) return '引导未完成 · 可放回队列';
    if (state === 'waiting_user') return item?.deliveryMode === 'native_queue' ?
      '执行结果未知 · 不会重发' : '发送已暂停 · 长按重试或取消';
    if (state === 'failed') return '失败';
    if (state === 'canceled') return '已取消';
    if (state === 'delivered') return '已送达 · 未确认完成';
    if (state === 'unconfirmed') return '已关闭待确认 · 是否执行未知';
    if (state === 'sent') return '电脑已接收';
    if (state === 'receipt_unknown') return '未收到电脑回执 · 请核对';
    return '发送中…';
  }

  private codexMessageDeliveryColor(message: CodexMessage, darkSurface: boolean,
    item: CodexQueueItem | undefined = this.codexQueueItemForMessage(message)): ResourceColor {
    const state = item?.state ?? message.deliveryState;
    if (darkSurface) {
      if (state === 'failed') return '#FFFFD7D3';
      if (state === 'canceled') return '#FFD0D5DD';
      return '#E6FFFFFF';
    }
    if (state === 'failed') return '#FFD92D20';
    if (state === 'waiting_unlock') return '#FFB54708';
    if (state === 'waiting_user') return '#FFB54708';
    if (state === 'running') return '#FF067647';
    if (state === 'queued') return '#FF175CD3';
    return '#FF98A2B3';
  }

  private canShowCodexTaskStatus(): boolean {
    return this.isConnected && this.codexAvailable && !this.codexInitialSyncPending &&
      (this.activeConnectionTransport !== 'gateway' || this.selectedGatewayDeviceOnline());
  }

  private effectiveCodexStatus(task: CodexTask): string {
    if (this.hasRunningCodexQueueItem(task.id)) {
      return 'active';
    }
    const currentStatus = task.id === this.selectedCodexTaskId ? this.selectedCodexStatus : task.status;
    const resolvedStatus = this.resolvedCodexStatus(task.id, currentStatus);
    return resolveCodexDisplayStatus(resolvedStatus, task.id === this.pendingCodexThreadId);
  }

  private collapsedSelectedCodexStatus(): string {
    if (this.hasRunningCodexQueueItem(this.selectedCodexTaskId)) {
      return 'active';
    }
    const resolvedStatus = this.resolvedCodexStatus(
      this.selectedCodexTaskId, this.selectedCodexStatus);
    return resolveCodexDisplayStatus(
      resolvedStatus, this.selectedCodexTaskId === this.pendingCodexThreadId);
  }

  private selectedCodexTaskSubtitle(): string {
    for (let index = 0; index < this.codexTasks.length; index++) {
      const task = this.codexTasks[index];
      if (task.id === this.selectedCodexTaskId) {
        return task.preview.length > 0 ? task.preview : this.shortPath(task.cwd);
      }
    }
    const cwd = this.shortPath(this.selectedCodexCwd);
    return cwd.length > 0 ? cwd : '点击展开查看任务';
  }

  private resolvedCodexStatus(threadId: string, status: string): string {
    if (status !== 'notLoaded') {
      return status;
    }
    const cachedStatus = this.codexResolvedStatuses.get(threadId);
    return cachedStatus !== undefined ? cachedStatus : status;
  }

  private isSelectedCodexRunning(): boolean {
    if (this.hasRunningCodexQueueItem(this.selectedCodexTaskId)) {
      return true;
    }
    const resolvedStatus = this.resolvedCodexStatus(
      this.selectedCodexTaskId, this.selectedCodexStatus);
    if (isCodexTerminalStatus(resolvedStatus)) {
      return false;
    }
    return this.selectedCodexActiveTurnId.length > 0 ||
      this.pendingCodexThreadId === this.selectedCodexTaskId;
  }

  private codexStatusColor(status: string): ResourceColor {
    if (status === 'active') {
      return '#12B76A';
    }
    if (status === 'systemError') {
      return '#F04438';
    }
    if (status === 'idle') {
      return '#175CD3';
    }
    return '#98A2B3';
  }

  private codexSyncWarningText(): string {
    // Older bridges may send raw token-expired errors. Keep the home warning
    // short and distinguish transport availability from Codex data readiness.
    const error = this.codexError.toLowerCase();
    const message = error.includes('token_expired') || error.includes('authentication token is expired') ?
      'Codex 登录凭据已过期，请在电脑端检查登录状态' : this.codexError;
    if (this.codexAvailable) {
      return `${message}。任务列表已同步，点此重试`;
    }
    return `${message}。${this.codexTasks.length > 0 ? '当前显示上次同步数据，' : ''}点此重试`;
  }

  private codexQuotaSubtitle(): string {
    const plan = this.codexQuota.plan.trim();
    if (plan.length === 0) {
      return '当前使用窗口';
    }
    const minutes = this.codexQuota.windowMinutes;
    if (minutes >= 1440 && minutes % 1440 === 0) {
      return `${plan} · ${minutes / 1440} 天窗口`;
    }
    if (minutes >= 60 && minutes % 60 === 0) {
      return `${plan} · ${minutes / 60} 小时窗口`;
    }
    return `${plan} · ${minutes} 分钟窗口`;
  }

  private codexResetText(): string {
    if (this.codexQuota.resetAt <= 0) {
      return '重置时间暂不可用';
    }
    return `预计 ${this.formatTimestamp(this.codexQuota.resetAt)} 重置`;
  }

  private codexUsageText(): string {
    const tokens = this.codexQuota.lifetimeTokens;
    if (tokens >= 1000000000) {
      return `累计 ${(tokens / 1000000000).toFixed(1)}B tokens`;
    }
    if (tokens >= 1000000) {
      return `累计 ${(tokens / 1000000).toFixed(1)}M tokens`;
    }
    return tokens > 0 ? `累计 ${tokens} tokens` : '';
  }

  private formatTimestamp(timestamp: number): string {
    const date = new Date(timestamp * 1000);
    const month = (date.getMonth() + 1).toString().padStart(2, '0');
    const day = date.getDate().toString().padStart(2, '0');
    const hour = date.getHours().toString().padStart(2, '0');
    const minute = date.getMinutes().toString().padStart(2, '0');
    return `${month}-${day} ${hour}:${minute}`;
  }

  private formatMessageTimestamp(timestamp: number): string {
    if (timestamp <= 0) {
      return '时间未知';
    }
    const milliseconds = timestamp > 100000000000 ? timestamp : timestamp * 1000;
    const date = new Date(milliseconds);
    const now = new Date();
    const year = date.getFullYear().toString();
    const month = (date.getMonth() + 1).toString().padStart(2, '0');
    const day = date.getDate().toString().padStart(2, '0');
    const hour = date.getHours().toString().padStart(2, '0');
    const minute = date.getMinutes().toString().padStart(2, '0');
    const second = date.getSeconds().toString().padStart(2, '0');
    const time = `${hour}:${minute}:${second}`;
    if (date.getFullYear() === now.getFullYear() &&
      date.getMonth() === now.getMonth() && date.getDate() === now.getDate()) {
      return time;
    }
    if (date.getFullYear() === now.getFullYear()) {
      return `${month}-${day} ${time}`;
    }
    return `${year}-${month}-${day} ${time}`;
  }

  private visibleCodexMessages(): CodexMessage[] {
    return this.selectedCodexMessages.slice(-this.codexConversationLimit);
  }

  private visibleCodexMessageCount(): number {
    return Math.min(this.codexConversationLimit, this.selectedCodexMessages.length);
  }

  private shortPath(path: string): string {
    if (path.length <= 44) {
      return path;
    }
    return `…${path.slice(path.length - 43)}`;
  }

  private codexTaskUnreadCount(threadId: string): number {
    if (threadId === this.selectedCodexTaskId) {
      return this.codexUnreadMessages;
    }
    return this.codexUnreadCounts[threadId] ?? 0;
  }

  private codexUiKey(config: PairingConfig): string {
    if (config.hasGateway() && config.targetDeviceId.length > 0) {
      return this.gatewayCodexUiComputerKey(config.targetDeviceId);
    }
    return `lan:${config.host.trim()}:${config.port}`;
  }

  private gatewayCodexUiComputerKey(deviceId: string): string {
    return deviceId.length > 0 ? `gateway:${deviceId}` : 'gateway:unselected';
  }

  private async activateCodexComputer(nextComputerKey: string): Promise<void> {
    if (nextComputerKey === this.codexUiComputerKey) {
      return;
    }
    const generation = this.codexComputerSwitchGeneration + 1;
    this.codexComputerSwitchGeneration = generation;
    const previousKey = this.codexUiComputerKey;
    // Publish the new identity before yielding: a quick A -> B -> A must
    // supersede B even while A's save is still on the file queue.
    const previousState = this.codexComputerSwitching ? undefined : this.currentCodexUiState();
    if (this.codexUiStateSaveTimer >= 0) {
      clearTimeout(this.codexUiStateSaveTimer);
      this.codexUiStateSaveTimer = -1;
    }
    this.codexComputerSwitching = true;
    this.codexUiComputerKey = nextComputerKey;
    this.resetCodexComputerView();
    if (previousState !== undefined) {
      await codexUiStateStore.save(this.getContext(), previousKey, previousState).catch((): void => {});
    }
    if (generation !== this.codexComputerSwitchGeneration) return;
    const state = await codexUiStateStore.load(this.getContext(), nextComputerKey);
    if (generation !== this.codexComputerSwitchGeneration) {
      return;
    }
    this.codexComputerSwitching = false;
    this.applyCodexUiState(state);
    if (this.activeConnectionTransport === 'gateway' && !this.selectedGatewayDeviceOnline()) {
      this.codexContextRepair.setConnected(false);
      this.codexInitialSyncPending = false;
      this.codexLoading = false;
      return;
    }
    if (this.isConnected && (nextComputerKey.startsWith('lan:') || this.selectedGatewayBridgeId.length > 0)) {
      this.codexContextRepair.setConnected(true);
      if (this.mainSection === 'codex') this.startCodexAutoRefresh();
      this.codexLoading = true;
      const sent = await remoteInputClient.requestCodexSnapshot(this.showArchivedCodexTasks);
      if (!sent && generation === this.codexComputerSwitchGeneration) {
        this.codexInitialSyncPending = false;
        if (!this.codexDetailRequestPending) this.codexLoading = false;
      }
    }
  }

  private resetCodexComputerView(): void {
    this.submitFlow?.reset();
    this.transcriptKernel?.reset();
    this.resetQueueControls();
    this.clearCodexQueueContinueRequest();
    if (this.pendingDraftSendId) this.finishDraftSend();
    if (this.codexVoiceTarget) this.cancelCodexVoiceInput();
    if (this.codexFollowVerifyTimer >= 0) clearTimeout(this.codexFollowVerifyTimer);
    this.codexFollowVerifyTimer = -1;
    this.codexContextRepair?.reset();
    codexThumbnails.reset();
    this.codexViewerFollowThread = '';
    this.codexThreadCaches = {};
    this.codexSyncSession = '';
    this.codexSyncRevisions.clear();
    this.codexHistoryCursor = '';
    this.codexHistoryHasMore = false;
    this.codexHistoryExhausted = false;
    this.codexHistoryReady = false;
    this.codexDesktopStreamText = '';
    this.codexOpeningRecentWindow = false;
    this.codexDetailLoading = false;
    if (this.codexChatScrollTimer >= 0) clearTimeout(this.codexChatScrollTimer);
    this.codexChatScrollTimer = -1;
    this.resetChatMessageMenu();
    this.closeCodexFilePanel();
    this.closeCodexChatViewer();
    this.clearCodexResourceRequest();
    this.stopCodexAutoRefresh();
    this.clearAllPendingCodexAcknowledgements();
    this.imageUploads.clear();
    this.codexDrafts = new CodexComposerDrafts((images: CodexComposerImage[]): void => this.imageUploads.remove(images));
    this.codexDraftKey = '';
    this.finishCodexCreate();
    this.codexNewTaskMode = false;
    this.codexImageGeneration += 1;
    this.codexImagePicking = false;
    this.codexComposerFeedback = '';
    this.clearCodexDetailTimers();
    this.clearCodexHistoryRequest();
    this.codexAvailable = false;
    this.codexError = '';
    this.codexQuota = new CodexQuota();
    this.codexTasks = [];
    this.codexModels = [];
    this.workspaceProjects = [];
    this.workspaceFilter = 'all';
    this.workspaceSearchOpen = false;
    this.selectedCodexProject = '';
    this.codexSearchText = '';
    this.codexArchivedTasksLoaded = false;
    this.codexCacheRestored = false;
    this.selectedCodexTaskId = '';
    this.selectedCodexTitle = '';
    this.selectedCodexCwd = '';
    this.selectedCodexArchived = false;
    this.selectedCodexStatus = 'notLoaded';
    this.selectedCodexActiveTurnId = '';
    this.selectedCodexGoal = new CodexGoal();
    this.codexGoalExpanded = false;
    this.selectedCodexMessages = [];
    this.codexQueueItems = [];
    this.codexQueueSnapshotKnown = false;
    this.pendingCodexThreadId = '';
    this.isCodexConversationOpen = false;
    this.codexUnreadMessages = 0;
    this.codexCommand = '';
    this.codexImages = [];
    this.codexLoading = false;
    this.restoredCodexTaskId = '';
    this.codexLastSeenMessageIds = {};
    this.codexUnreadCounts = {};
    this.pinnedCodexThreadIds = [];
    this.closeCodexTaskMenu();
    this.codexResolvedStatuses.clear();
    this.clearApprovalSecondConfirmTimer();
    if (this.approvalDecisionTimer >= 0) clearTimeout(this.approvalDecisionTimer);
    this.approvalDecisionTimer = -1;
    this.approvalPendingRequestId = '';
    this.approvalPendingApprovalId = '';
    this.approvalSubmitting = false;
    this.approvalAvailable = false;
    this.approvalUncertain = false;
    this.approvalOverlayVisible = false;
    this.approvalAnswers = [];
    this.approvalUncertainIds.clear();
    this.dismissedApprovalIds.clear();
    this.approvalQueue = [];
    this.resetCodexQuestionCards();
    this.approvalId = '';
    this.approvalSecondConfirm = false;
  }

  private handleGatewayDeviceTap(device: GatewayPeerDevice): void {
    if (this.gatewayChangeBusy || !this.isConnected || this.activeConnectionTransport !== 'gateway') return;
    this.gatewayRevokeConfirm = false;
    if (device.deviceId === this.selectedGatewayBridgeId) {
      this.gatewayDeviceName = device.displayName;
      this.clearGatewaySwitchConfirmTimer();
      this.gatewaySwitchConfirmId = '';
      return;
    }
    if (this.gatewaySwitchConfirmId !== device.deviceId) {
      this.clearGatewaySwitchConfirmTimer();
      this.gatewaySwitchConfirmId = device.deviceId;
      this.statusText = device.online ? '再次点击这台电脑确认切换' :
        '这台电脑当前离线；再次点击后切换，消息会等待它上线';
      this.statusIsError = !device.online;
      this.gatewaySwitchConfirmTimer = setTimeout(() => {
        this.gatewaySwitchConfirmTimer = -1;
        this.gatewaySwitchConfirmId = '';
      }, 8000);
      return;
    }
    this.clearGatewaySwitchConfirmTimer();
    this.gatewaySwitchConfirmId = '';
    remoteInputClient.selectGatewayDevice(device.deviceId);
    this.statusText = device.online ? '已切换电脑，正在同步任务…' :
      '已切换到离线电脑，消息将在它上线后发送';
    this.statusIsError = false;
  }

  private clearGatewaySwitchConfirmTimer(): void {
    if (this.gatewaySwitchConfirmTimer >= 0) {
      clearTimeout(this.gatewaySwitchConfirmTimer);
      this.gatewaySwitchConfirmTimer = -1;
    }
  }

  private selectedGatewayDevice(): GatewayPeerDevice | undefined {
    return this.visibleGatewayDevices().find(
      (device: GatewayPeerDevice): boolean => device.deviceId === this.selectedGatewayBridgeId);
  }

  private visibleGatewayDevices(): GatewayPeerDevice[] {
    if (this.gatewayBridgeDevices.length > 0 || this.selectedGatewayBridgeId.length === 0) {
      return this.gatewayBridgeDevices;
    }
    const selected = new GatewayPeerDevice();
    selected.deviceId = this.selectedGatewayBridgeId;
    selected.online = this.isConnected;
    return [selected];
  }

  private selectedGatewayDeviceOnline(): boolean {
    return this.selectedGatewayDevice()?.online ?? false;
  }

  private selectedGatewayDeviceStatusText(): string {
    const device = this.selectedGatewayDevice();
    if (!this.isConnected) return this.titleConnectionLabel();
    if (this.activeConnectionTransport === 'lan') {
      const lanName = device?.displayName || this.gatewayDeviceName || '当前电脑';
      return `局域网直连 · ${lanName}`;
    }
    if (device === undefined) {
      return '公网中继 · 请选择电脑或重新配对';
    }
    const name = device.displayName || device.deviceId;
    if (device.online) {
      return `公网中继 · ${name}`;
    }
    if (device.lastSeenAt <= 0) {
      return `当前电脑：${name} · 离线`;
    }
    const elapsedSeconds = Math.max(0, Math.floor(Date.now() / 1000) - device.lastSeenAt);
    if (elapsedSeconds < 60) {
      return `当前电脑：${name} · 刚刚离线`;
    }
    if (elapsedSeconds < 3600) {
      return `当前电脑：${name} · ${Math.floor(elapsedSeconds / 60)} 分钟前在线`;
    }
    return `当前电脑：${name} · ${Math.floor(elapsedSeconds / 3600)} 小时前在线`;
  }

  private gatewaySwitchConfirmationText(): string {
    const device = this.gatewayBridgeDevices.find(
      (item: GatewayPeerDevice): boolean => item.deviceId === this.gatewaySwitchConfirmId);
    if (device === undefined) {
      return '';
    }
    const name = device.displayName || device.deviceId;
    return device.online ? `再次点击“${name}”确认切换` :
      `“${name}”当前离线；再次点击仍可切换并等待上线`;
  }

  private canManageGatewayDevice(): boolean {
    return this.isConnected && this.activeConnectionTransport === 'gateway' && !this.gatewayChangeBusy &&
      this.gatewaySwitchConfirmId.length === 0 && this.selectedGatewayBridgeId.length > 0;
  }

  private async renameSelectedGatewayDevice(): Promise<void> {
    if (!this.canManageGatewayDevice()) return;
    this.gatewayRevokeConfirm = false;
    const deviceId = this.selectedGatewayBridgeId;
    this.gatewayChangeBusy = true;
    this.statusText = '等待网关确认电脑名称…';
    this.statusIsError = false;
    const ok = await remoteInputClient.renameGatewayDevice(deviceId, this.gatewayDeviceName).catch((): boolean => false);
    this.gatewayChangeBusy = false;
    if (!this.isConnected || deviceId !== this.selectedGatewayBridgeId || this.activeConnectionTransport !== 'gateway') return;
    this.statusText = ok ? '电脑名称已保存' : '网关尚未确认新名称，请核对设备列表';
    this.statusIsError = !ok;
  }

  private async revokeSelectedGatewayDevice(): Promise<void> {
    if (!this.canManageGatewayDevice()) return;
    if (!this.gatewayRevokeConfirm) {
      this.gatewayRevokeConfirm = true;
      this.statusText = '再次点按“撤销设备”确认';
      return;
    }
    const deviceId = this.selectedGatewayBridgeId;
    this.gatewayRevokeConfirm = false;
    this.gatewayChangeBusy = true;
    this.statusText = '等待网关确认撤销结果…';
    this.statusIsError = false;
    const ok = await remoteInputClient.revokeGatewayDevice(deviceId).catch((): boolean => false);
    this.gatewayChangeBusy = false;
    if (!this.isConnected || (this.selectedGatewayBridgeId && deviceId !== this.selectedGatewayBridgeId) ||
      this.activeConnectionTransport !== 'gateway') return;
    this.statusText = ok ? '已撤销原电脑，请选择电脑或重新配对' : '网关尚未确认撤销，请核对设备列表';
    this.statusIsError = !ok;
  }

  private mergeLanPairing(lanConfig: PairingConfig): PairingConfig {
    const merged = this.readConfigFromForm();
    merged.host = lanConfig.host.trim();
    merged.port = lanConfig.port;
    merged.token = lanConfig.token;
    merged.mode = merged.hasGateway() ? 'auto' : 'lan';
    return merged;
  }

  private mergeGatewayPairing(gatewayConfig: PairingConfig): PairingConfig {
    const merged = this.readConfigFromForm();
    merged.gatewayUrl = gatewayConfig.gatewayUrl;
    merged.gatewayToken = gatewayConfig.gatewayToken;
    merged.pairingId = gatewayConfig.pairingId;
    merged.deviceId = gatewayConfig.deviceId;
    merged.targetDeviceId = gatewayConfig.targetDeviceId;
    merged.lastReceivedSeq = gatewayConfig.lastReceivedSeq;
    merged.gatewaySendCounter = gatewayConfig.gatewaySendCounter;
    merged.gatewayPeerCounter = gatewayConfig.gatewayPeerCounter;
    merged.gatewayPeerCounters = gatewayConfig.gatewayPeerCounters;
    merged.gatewayPrivateKey = gatewayConfig.gatewayPrivateKey;
    merged.gatewayPublicKey = gatewayConfig.gatewayPublicKey;
    merged.gatewayPeerPublicKeys = gatewayConfig.gatewayPeerPublicKeys;
    merged.gatewayVerifiedPeerKeys = gatewayConfig.gatewayVerifiedPeerKeys;
    merged.gatewaySessionToken = gatewayConfig.gatewaySessionToken;
    merged.gatewayDeviceCredential = gatewayConfig.gatewayDeviceCredential;
    merged.mode = merged.hasLan() ? 'auto' : 'gateway';
    return merged;
  }

  private readConfigFromForm(): PairingConfig {
    const config = new PairingConfig();
    config.mode = this.connectionMode;
    config.host = this.host.trim();
    config.port = Number(this.portText);
    config.token = this.token;
    config.gatewayUrl = this.gatewayUrl;
    config.gatewayToken = this.gatewayToken;
    config.pairingId = this.gatewayPairingId;
    config.deviceId = this.phoneDeviceId;
    config.targetDeviceId = this.selectedGatewayBridgeId;
    config.lastReceivedSeq = this.gatewayLastReceivedSeq;
    config.gatewaySendCounter = this.gatewaySendCounter;
    config.gatewayPeerCounter = this.gatewayPeerCounter;
    try {
      config.gatewayPeerCounters = JSON.parse(this.gatewayPeerCountersJson) as Record<string, number>;
    } catch (_error) {
      config.gatewayPeerCounters = {};
    }
    config.gatewayPrivateKey = this.gatewayPrivateKey;
    config.gatewayPublicKey = this.gatewayPublicKey;
    try {
      config.gatewayPeerPublicKeys = JSON.parse(
        this.gatewayPeerPublicKeysJson) as Record<string, string>;
    } catch (_error) {
      config.gatewayPeerPublicKeys = {};
    }
    try {
      config.gatewayVerifiedPeerKeys = JSON.parse(
        this.gatewayVerifiedPeerKeysJson) as Record<string, string>;
    } catch (_error) {
      config.gatewayVerifiedPeerKeys = {};
    }
    config.gatewaySessionToken = this.gatewaySessionToken;
    config.gatewayDeviceCredential = this.gatewayDeviceCredential;
    return config;
  }

  private applyConfig(config: PairingConfig): void {
    // Older installations allowed “auto” even with a single route. Reflect only usable routes.
    this.connectionMode = config.mode === 'auto' && (!config.hasLan() || !config.hasGateway()) ?
      (config.hasGateway() ? 'gateway' : 'lan') : config.mode;
    this.host = config.host;
    this.portText = config.port.toString();
    this.token = config.token;
    this.gatewayUrl = config.gatewayUrl;
    this.gatewayToken = config.gatewayToken;
    this.gatewayPairingId = config.pairingId;
    this.phoneDeviceId = config.deviceId;
    this.selectedGatewayBridgeId = config.targetDeviceId;
    this.gatewayLastReceivedSeq = config.lastReceivedSeq;
    this.gatewaySendCounter = config.gatewaySendCounter;
    this.gatewayPeerCounter = config.gatewayPeerCounter;
    this.gatewayPeerCountersJson = JSON.stringify(config.gatewayPeerCounters);
    this.gatewayPrivateKey = config.gatewayPrivateKey;
    this.gatewayPublicKey = config.gatewayPublicKey;
    this.gatewayPeerPublicKeysJson = JSON.stringify(config.gatewayPeerPublicKeys);
    this.gatewayVerifiedPeerKeysJson = JSON.stringify(config.gatewayVerifiedPeerKeys);
    this.gatewaySessionToken = config.gatewaySessionToken;
    this.gatewayDeviceCredential = config.gatewayDeviceCredential;
  }

  private currentGatewayIdentityVerified(): boolean {
    try {
      const verified = JSON.parse(this.gatewayVerifiedPeerKeysJson) as Record<string, string>;
      const known = JSON.parse(this.gatewayPeerPublicKeysJson) as Record<string, string>;
      const key = verified[this.selectedGatewayBridgeId] ?? '';
      return key.length > 0 && key === (known[this.selectedGatewayBridgeId] ?? '');
    } catch (_error) {
      return false;
    }
  }
}
