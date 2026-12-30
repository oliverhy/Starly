export const CODEX_QUESTION_METHOD: string = 'item/tool/requestUserInput';
export const CODEX_NATIVE_QUESTION_PREFIX: string = 'native-question-';

export class CodexInputAnswer {
  questionId: string = '';
  value: string = '';
}

export class CodexInputOption {
  label: string = '';
  description: string = '';
}

export class CodexInputQuestion {
  id: string = '';
  header: string = '';
  question: string = '';
  isOther: boolean = false;
  isSecret: boolean = false;
  options: CodexInputOption[] = [];
}

export class CodexQuestionCardState {
  id: string = '';
  desktopAsync: boolean = false;
  canReply: boolean = true;
  replyRoute: string = '';
  waitToken: string = '';
  waitUntil: number = 0;
  threadId: string = '';
  questions: CodexInputQuestion[] = [];
  formRevision: number = 0;
  selectionRevision: number = 0;
  answers: CodexInputAnswer[] = [];
  phase: string = 'pending';
  requestId: string = '';
  expanded: boolean = true;
  hidden: boolean = false;

  copy(): CodexQuestionCardState {
    const next = new CodexQuestionCardState();
    next.id = this.id;
    next.desktopAsync = this.desktopAsync;
    next.canReply = this.canReply;
    next.replyRoute = this.replyRoute;
    next.waitToken = this.waitToken;
    next.waitUntil = this.waitUntil;
    next.threadId = this.threadId;
    next.questions = this.questions;
    next.formRevision = this.formRevision;
    next.selectionRevision = this.selectionRevision;
    next.answers = this.answers;
    next.phase = this.phase;
    next.requestId = this.requestId;
    next.expanded = this.expanded;
    next.hidden = this.hidden;
    return next;
  }

  native(): boolean { return this.id.startsWith(CODEX_NATIVE_QUESTION_PREFIX); }

  waitExpired(now: number): boolean {
    return this.waitUntil > 0 && this.waitUntil <= now;
  }

  waitLabel(now: number): string {
    if (this.waitUntil === -1) return '始终等待手机回答';
    if (this.waitUntil === 0) return '等待电脑确认';
    const seconds = Math.max(0, Math.ceil((this.waitUntil - now) / 1000));
    if (seconds === 0) return '等待电脑同步';
    return Math.floor(seconds / 60).toString().padStart(2, '0') + ':' + (seconds % 60).toString().padStart(2, '0');
  }

  open(): boolean { return !['answered', 'closed'].includes(this.phase); }

  value(questionId: string): string {
    return this.answers.find((item: CodexInputAnswer): boolean => item.questionId === questionId)?.value ?? '';
  }

  title(): string {
    if (this.phase === 'answered') return this.answers.map((item: CodexInputAnswer): string => item.value).join('、');
    if (this.phase === 'closed') return '已在电脑端处理或已过期';
    if (this.questions.length > 1) return `${this.questions.length} 个问题待回答`;
    const first = this.questions[0];
    return first?.question || first?.header || '请在电脑端查看';
  }

  supported(): boolean {
    return this.questions.length > 0 && this.questions.length <= 10 &&
      new Set<string>(this.questions.map((item: CodexInputQuestion): string => item.id)).size === this.questions.length &&
      this.questions.every((item: CodexInputQuestion): boolean => item.id.length > 0 && !item.isSecret);
  }

  ready(): boolean {
    return !this.waitExpired(Date.now()) && this.canReply && this.phase === 'pending' && this.supported() && this.questions.every((item: CodexInputQuestion): boolean => {
      const value = this.value(item.id).trim();
      return value.length > 0 && (item.isOther || item.options.length === 0 ||
        item.options.some((choice: CodexInputOption): boolean => choice.label === value));
    });
  }
}
