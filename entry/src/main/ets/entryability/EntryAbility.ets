import { AbilityConstant, Configuration, ConfigurationConstant, UIAbility, Want, abilityAccessCtrl,
  bundleManager } from '@kit.AbilityKit';
import { KeyboardAvoidMode, window } from '@kit.ArkUI';
import pairingStore from '../service/PairingStore';
import speechService from '../service/SpeechService';
import remoteInputClient from '../service/RemoteInputClient';
import taskNotificationService from '../service/TaskNotificationService';
import notificationNavigationService from '../service/NotificationNavigationService';
import connectionLog, { ConnectionEvent } from '../service/ConnectionLog';
import deviceDisplayName from '../service/DeviceDisplayName';
import deepSeekLabClient from '../service/DeepSeekLabClient';
import sharedImageInbox from '../service/SharedImageInbox';

type AppPermission = 'ohos.permission.MICROPHONE';

export default class EntryAbility extends UIAbility {
  private hasEnteredForeground: boolean = false;
  private isRestoringConnection: boolean = false;

  onCreate(want: Want, _launchParam: AbilityConstant.LaunchParam): void {
    const sharing = sharedImageInbox.accept(want);
    if (!sharing) this.handleDeepSeekLabWant(want);
    deviceDisplayName.refresh(this.context);
    connectionLog.initialize(this.context).then((): void => {
      connectionLog.record(ConnectionEvent.AppStart);
    });
    try {
      this.context.getApplicationContext().setColorMode(ConfigurationConstant.ColorMode.COLOR_MODE_NOT_SET);
    } catch (_error) {
    }
    this.updateConnectionTheme(this.context.config);
    if (!sharing) {
      this.handleNotificationWant(want);
      this.requestMicrophonePermission();
    }
  }

  onNewWant(want: Want, _launchParam: AbilityConstant.LaunchParam): void {
    if (sharedImageInbox.accept(want)) return;
    this.handleDeepSeekLabWant(want);
    this.handleNotificationWant(want);
  }

  onConfigurationUpdate(newConfig: Configuration): void {
    this.updateConnectionTheme(newConfig);
  }

  private updateConnectionTheme(config: Configuration): void {
    AppStorage.setOrCreate('starlyConnectionDark', config.colorMode === ConfigurationConstant.ColorMode.COLOR_MODE_DARK);
  }

  onWindowStageCreate(windowStage: window.WindowStage): void {
    windowStage.loadContent('pages/Index', () => {
      try {
        // Keep the focused Codex composer above the IME even inside a full-screen
        // content cover. RESIZE does not reliably resize overlay covers on all
        // HarmonyOS devices, while caret-aware offset follows the actual editor.
        windowStage.getMainWindowSync().getUIContext().setKeyboardAvoidMode(
          KeyboardAvoidMode.OFFSET_WITH_CARET);
      } catch (_error) {
      }
      // Notification authorization can only be requested after UI content is loaded.
      taskNotificationService.ensureEnabled(this.context);
    });
  }

  onForeground(): void {
    connectionLog.record(ConnectionEvent.Foreground);
    if (!this.hasEnteredForeground) {
      this.hasEnteredForeground = true;
      AppStorage.setOrCreate('starlyAppForeground', true);
      return;
    }
    deviceDisplayName.refresh(this.context);
    // Install the relay liveness check before the page resumes automatic reads.
    if (!remoteInputClient.resumeIfConnected()) this.restoreRemoteConnection();
    AppStorage.setOrCreate('starlyAppForeground', true);
  }

  onBackground(): void {
    AppStorage.setOrCreate('starlyAppForeground', false);
    connectionLog.record(ConnectionEvent.Background);
    connectionLog.flush();
  }

  onDestroy(): void {
    deepSeekLabClient.clear();
    speechService.release();
    remoteInputClient.disconnect();
    connectionLog.flush();
  }

  private async restoreRemoteConnection(): Promise<void> {
    if (this.isRestoringConnection) {
      return;
    }
    this.isRestoringConnection = true;
    try {
      const config = await pairingStore.load(this.context);
      if (config.isComplete() && !remoteInputClient.resumeIfConnected()) {
        await remoteInputClient.connect(config);
      }
    } catch (_error) {
    } finally {
      this.isRestoringConnection = false;
    }
  }

  private async requestMicrophonePermission(): Promise<void> {
    const permission: AppPermission = 'ohos.permission.MICROPHONE';
    try {
      await abilityAccessCtrl.createAtManager().requestPermissionsFromUser(this.context, [permission]);
    } catch (_error) {
    }
  }

  private handleNotificationWant(want: Want): void {
    const parameters = want.parameters;
    if (parameters === undefined) {
      return;
    }
    const threadId = String(parameters['starlyThreadId'] ?? '');
    const questionId = String(parameters['starlyQuestionId'] ?? '').slice(0, 220);
    notificationNavigationService.openCodexTask(threadId, questionId);
  }

  private handleDeepSeekLabWant(want: Want): void {
    const parameters = want.parameters;
    if (parameters === undefined || parameters['starlyDshLab'] === undefined) return;
    try {
      const info = bundleManager.getBundleInfoForSelfSync(bundleManager.BundleFlag.GET_BUNDLE_INFO_WITH_APPLICATION);
      if (!info.appInfo.debug) return; // No alternate transport in a release installation.
      const requested = String(parameters['starlyDshLab']);
      if (requested === 'off') {
        deepSeekLabClient.clear();
        AppStorage.setOrCreate('starlyDeepSeekLabActive', false);
        return;
      }
      const parts = requested.split(':');
      if (parts.length === 2 && deepSeekLabClient.configure(Number(parts[0]), parts[1])) {
        AppStorage.setOrCreate('starlyDeepSeekLabActive', true);
      }
    } catch (_error) {
    }
  }
}
