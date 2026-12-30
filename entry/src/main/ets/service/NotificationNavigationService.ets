type NotificationTaskListener = (threadId: string, questionId: string) => void;

class NotificationNavigationService {
  private pendingThreadId: string = '';
  private pendingQuestionId: string = '';
  private listener: NotificationTaskListener | null = null;

  setListener(listener: NotificationTaskListener | null): void {
    this.listener = listener;
    if (listener === null || this.pendingThreadId.length === 0) {
      return;
    }
    const threadId = this.pendingThreadId;
    const questionId = this.pendingQuestionId;
    this.pendingThreadId = '';
    this.pendingQuestionId = '';
    listener(threadId, questionId);
  }

  openCodexTask(threadId: string, questionId: string = ''): void {
    const normalized = threadId.trim();
    if (normalized.length === 0) {
      return;
    }
    if (this.listener !== null) {
      this.listener(normalized, questionId);
      return;
    }
    this.pendingThreadId = normalized;
    this.pendingQuestionId = questionId;
  }
}

export default new NotificationNavigationService();
