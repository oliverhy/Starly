import { notificationManager } from '@kit.NotificationKit';
import { preferences } from '@kit.ArkData';
import { common, wantAgent, WantAgent } from '@kit.AbilityKit';

class TaskNotificationService {
  private nextId: number = 1000;
  private recentMessageIds: Set<string> = new Set<string>();
  private turnTail: Promise<void> = Promise.resolve();
  private recentTurns: string[] = [];
  private loadedTurns: boolean = false;

  // Store only a short fingerprint of computer/thread/turn, never message
  // content, account details or titles. Shared across LAN and relay routes.
  private turnKey(computer: string, threadId: string, turnId: string): string {
    const value = JSON.stringify([computer, threadId, turnId]);
    let a = 5381;
    let b = 2166136261;
    for (let i = 0; i < value.length; i++) {
      a = Math.imul(a, 33) ^ value.charCodeAt(i);
      b = Math.imul(b ^ value.charCodeAt(i), 16777619);
    }
    return 'turn-' + (a >>> 0).toString(36) + '-' + (b >>> 0).toString(36);
  }

  publishTurn(context: common.UIAbilityContext, computer: string, threadId: string, turnId: string,
    failed: boolean, name: string, viewing: boolean): Promise<void> {
    if (!threadId || !turnId || !computer) return Promise.resolve();
    const key = this.turnKey(computer, threadId, turnId);
    this.turnTail = this.turnTail.then(async (): Promise<void> => {
      if (this.recentTurns.includes(key)) return;
      try {
        const store = await preferences.getPreferences(context, 'starly_turn_notifications');
        if (!this.loadedTurns) {
          const saved = await store.get('seen', '') as string;
          this.recentTurns = saved.split(',').filter((id: string): boolean => id.startsWith('turn-'))
            .concat(this.recentTurns).slice(-256);
          this.loadedTurns = true;
          if (this.recentTurns.includes(key)) return;
        }
        // Mark visible turns as seen too, before an eventual background replay.
        this.recentTurns = this.recentTurns.slice(-255).concat([key]);
        await store.put('seen', this.recentTurns.join(','));
        await store.flush();
      } catch (_storeError) {
        if (!this.recentTurns.includes(key)) this.recentTurns = this.recentTurns.slice(-255).concat([key]);
      }
      if (!viewing) await this.publish(failed ? 'Codex 任务失败' : 'Codex 任务已完成',
        name || '打开 Starly 查看任务', key, threadId);
    }).catch((): void => {});
    return this.turnTail;
  }

  async ensureEnabled(context: common.UIAbilityContext): Promise<boolean> {
    try {
      if (await notificationManager.isNotificationEnabled()) {
        return true;
      }
      await notificationManager.requestEnableNotification(context);
      return await notificationManager.isNotificationEnabled();
    } catch (_error) {
      // A rejected permission prompt must not prevent the app from starting.
      return false;
    }
  }

  async publish(title: string, text: string, messageId: string,
    threadId: string = '', questionId: string = ''): Promise<void> {
    if (messageId.length > 0 && this.recentMessageIds.has(messageId)) return;
    if (messageId.length > 0) {
      this.recentMessageIds.add(messageId);
      if (this.recentMessageIds.size > 256) {
        const oldest = Array.from(this.recentMessageIds)[0];
        if (oldest !== undefined) this.recentMessageIds.delete(oldest);
      }
    }
    try {
      this.nextId += 1;
      const safeTitle = title.slice(0, 40);
      const safeText = text.slice(0, 120);
      const request: notificationManager.NotificationRequest = {
        id: this.nextId,
        appMessageId: messageId,
        notificationSlotType: notificationManager.SlotType.SOCIAL_COMMUNICATION,
        content: {
          notificationContentType:
            notificationManager.ContentType.NOTIFICATION_CONTENT_BASIC_TEXT,
          normal: {
            title: safeTitle,
            text: safeText
          }
        }
      };
      if (threadId.length > 0) {
        request.wantAgent = await this.createTaskWantAgent(threadId, this.nextId, questionId);
      }
      await notificationManager.publish(request);
    } catch (_error) {
      this.recentMessageIds.delete(messageId);
      // Notification permission can be disabled by the user. In-app state is
      // still authoritative, so notification failures must not break sync.
    }
  }

  private async createTaskWantAgent(threadId: string, requestCode: number, questionId: string): Promise<WantAgent> {
    return await wantAgent.getWantAgent({
      wants: [{
        bundleName: 'com.yinhe.starly',
        moduleName: 'entry',
        abilityName: 'EntryAbility',
        action: 'com.yinhe.starly.action.OPEN_CODEX_TASK',
        parameters: {
          starlyThreadId: threadId,
          starlyQuestionId: questionId
        }
      }],
      actionType: wantAgent.OperationType.START_ABILITY,
      requestCode: requestCode,
      actionFlags: [wantAgent.WantAgentFlags.ONE_TIME_FLAG]
    });
  }
}

export default new TaskNotificationService();
