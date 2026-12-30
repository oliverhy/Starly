import { CodexInputAnswer, CodexInputOption, CodexInputQuestion, CodexQuestionCardState } from '../model/CodexQuestionFlow';
import { codexFoldTransition } from './CodexChatMotion';
import { CodexDisclosureChevron } from './CodexExecutionRow';
import { codexIconTint } from './CodexIconTint';

@Component
export struct CodexQuestionCard {
  @Prop card: CodexQuestionCardState = new CodexQuestionCardState();
  @Prop available: boolean = false;
  @Prop limit: number = 150;
  onToggle: () => void = (): void => {};
  onHide: () => void = (): void => {};
  onChoose: (questionId: string, value: string) => void = (_id: string, _value: string): void => {};
  onSubmit: () => void = (): void => {};
  onWaitAction: (token: string, action: string) => Promise<boolean> =
    (_token: string, _action: string): Promise<boolean> => Promise.resolve(false);
  @State private now: number = Date.now();
  @State private waitAction: string = '';
  @State private waitError: boolean = false;
  private clock: number = -1;
  private ackTimer: number = -1;

  aboutToAppear(): void {
    this.now = Date.now();
    if (this.card.waitUntil > this.now && this.card.phase === 'pending') {
      this.clock = setInterval((): void => {
        this.now = Date.now();
        if (this.card.waitExpired(this.now)) clearInterval(this.clock);
      }, 1000);
    }
  }

  aboutToDisappear(): void {
    clearInterval(this.clock);
    clearTimeout(this.ackTimer);
    this.ackTimer = -1;
  }

  private async changeWait(action: string): Promise<void> {
    if (this.waitAction || !this.available || this.card.waitExpired(Date.now())) return;
    this.waitAction = action;
    this.waitError = false;
    const token = this.card.waitToken;
    // Only the new Bridge snapshot (new token or removed card) confirms a change.
    this.ackTimer = setTimeout((): void => {
      this.waitAction = '';
      this.waitError = true;
      this.ackTimer = -1;
    }, 10000);
    const sent = await this.onWaitAction(token, action).catch((): boolean => false);
    if (!sent && this.ackTimer !== -1 && this.card.waitToken === token) {
      clearTimeout(this.ackTimer);
      this.ackTimer = -1;
      this.waitAction = '';
      this.waitError = true;
    }
  }

  @Builder
  waitControls() {
    Row({ space: 5 }) {
      Text(!this.available ? '等待连接' : this.waitAction ? '正在同步…' :
        this.card.waitLabel(this.now)).fontSize(12).fontWeight(FontWeight.Medium)
        .fontColor(this.card.waitExpired(this.now + 15000) ? '#FF9D5116' : '#FF554F87').layoutWeight(1)
      if (this.card.waitUntil > 0) {
        Button('+5 分钟').height(32).fontSize(12).padding({ left: 8, right: 8 })
          .fontColor('#FF554F87').backgroundColor('#FFF0EFF9').borderRadius(8)
          .enabled(this.available && !this.waitAction && !this.card.waitExpired(this.now))
          .onClick((): void => { this.changeWait('extend'); })
      }
      Button('转到电脑回答').height(32).fontSize(12).padding({ left: 8, right: 8 })
        .fontColor('#FF554F87').backgroundColor('#FFF0EFF9').borderRadius(8)
        .enabled(this.available && !this.waitAction && !this.card.waitExpired(this.now))
        .onClick((): void => {
          this.getUIContext().showAlertDialog({
            title: '转到电脑回答？', message: '不会发送已选答案。转交后，这道题可能只能在电脑上回答。',
            primaryButton: { value: '取消', action: (): void => {} },
            secondaryButton: { value: '转到电脑', action: (): void => { this.changeWait('desktop'); } }
          });
        })
    }.width('100%')
    if (this.waitError) {
      Text('尚未收到电脑确认，请刷新核对。').width('100%').fontSize(11).fontColor('#FF9D5116')
    }
  }

  private title(): string {
    if (this.card.phase === 'uncertain') return '待核对';
    if (this.card.id.startsWith('native-question-async-first-')) return '手机优先';
    if (this.card.desktopAsync) return '桌面提问';
    return '待回答';
  }

  private headerInk(): string {
    return '#FF714B11';
  }

  private feedback(): string {
    if (this.card.phase === 'submitting') return '正在等待电脑确认…';
    if (this.card.phase === 'uncertain') return '提交结果待核对，请查看电脑';
    if (!this.card.canReply) return '仅保留选择，尚未发送';
    if (!this.available) return '等待与电脑同步';
    if (this.card.questions.length > 1) {
      const chosen = this.card.answers.filter((item: CodexInputAnswer): boolean => item.value.trim().length > 0);
      return `已答 ${chosen.length}/${this.card.questions.length} 题`;
    }
    return this.card.answers[0]?.value ? '已选：' + this.card.answers[0].value : '未选择答案';
  }

  @Builder
  choice(question: CodexInputQuestion, option: CodexInputOption) {
    Button({ type: ButtonType.Normal, stateEffect: false }) {
      Row({ space: 10 }) {
        Stack() {
          if (this.card.value(question.id) === option.label) {
            Row().width(9).height(9).borderRadius(5).backgroundColor('#FF554F87')
          }
        }.width(16).height(16).borderRadius(8)
          .border({ width: 1.4, color: this.card.value(question.id) === option.label ? '#FF554F87' : '#FF737C8D' })
        Column({ space: 2 }) {
          Text(option.label).fontSize(13).fontWeight(FontWeight.Medium).fontColor('#FF303750')
          if (option.description.length > 0) {
            Text(option.description).fontSize(11).fontColor('#FF626C80')
          }
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
      }.width('100%').padding({ left: 9, right: 9, top: 6, bottom: 6 })
    }.width('100%').constraintSize({ minHeight: 47 }).padding(0).borderRadius(8)
      .border({ width: 1, color: this.card.value(question.id) === option.label ? '#FFA198CB' : '#FFE0E3ED' })
      .backgroundColor(this.card.value(question.id) === option.label ? '#FFF1EFFA' : '#FFFFFFFF')
      .accessibilityDescription(this.card.value(question.id) === option.label ? '已选中' : '未选中')
      .enabled(this.card.phase === 'pending')
      .onClick((): void => this.onChoose(question.id, option.label))
  }

  @Builder
  questionFields(question: CodexInputQuestion) {
    Column({ space: 6 }) {
      Text(question.question || question.header).width('100%').fontSize(13).fontColor('#FF303750')
        .lineHeight(20)
      ForEach(question.options, (option: CodexInputOption): void => this.choice(question, option),
        (option: CodexInputOption, index: number): string => option.label + ':' + index)
      if (question.isOther || question.options.length === 0) {
        TextInput({ text: question.options.some((option: CodexInputOption): boolean =>
          option.label === this.card.value(question.id)) ? '' : this.card.value(question.id),
          placeholder: question.options.length > 0 ? '填写其他答案' : '填写回答' })
          .fontSize(13).maxLength(4000).height(38).borderRadius(8).backgroundColor('#FFF1EFFA')
          .enabled(this.card.phase === 'pending').onChange((value: string): void => this.onChoose(question.id, value))
      }
    }.width('100%')
  }

  build() {
    Column() {
      Row({ space: 2 }) {
        Button({ type: ButtonType.Normal, stateEffect: false }) {
          Row({ space: 7 }) {
            Image($r('app.media.codex_execution_warning')).width(16).height(16)
              .supportSvg2(true).colorFilter(codexIconTint(this.headerInk()))
            Text(this.title()).fontSize(13).fontWeight(FontWeight.Medium).fontColor(this.headerInk())
            Text(!this.card.expanded && this.card.waitToken && this.card.phase === 'pending' ?
              this.card.waitLabel(this.now) : this.card.expanded && this.card.phase === 'pending' && this.card.questions.length === 1 ?
              (this.card.questions[0].header || 'Codex 提问') : this.card.title()).layoutWeight(1).maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis }).fontSize(12).fontColor(this.headerInk())
            Text(this.card.expanded ? '收起' : '查看').fontSize(12).fontColor(this.headerInk())
            CodexDisclosureChevron({ expanded: this.card.expanded, compact: true })
          }.width('100%').padding({ left: 10, right: 7 })
        }.layoutWeight(1).height(42).padding(0).borderRadius(9).backgroundColor(Color.Transparent)
          .onClick((): void => this.onToggle())
        Button('隐藏').type(ButtonType.Normal).height(42).width(48).padding(0)
          .fontSize(12).fontColor(this.headerInk()).backgroundColor(Color.Transparent)
          .accessibilityText('在聊天中隐藏，可从需要处理重新打开').onClick((): void => this.onHide())
      }.width('100%').borderRadius(9).backgroundColor('#FFFFF4DF')
      if (this.card.expanded) {
        Column({ space: 8 }) {
          if (!this.card.supported()) {
            Text('此问题需在电脑端回答。').width('100%').fontSize(12).fontColor('#FF475467')
          } else {
            if (this.card.waitToken && this.card.phase === 'pending') {
              this.waitControls()
            } else {
              Text(this.card.id.startsWith('native-question-async-first-') ?
                '手机优先接收，等待结束后转到电脑。' :
                !this.card.canReply ? '这道题已在电脑弹出，暂时无法回传。可先选择，恢复后手动提交。' :
                (this.card.desktopAsync ? '选择后提交给原任务，不会新建对话。' : '选择答案后提交，Codex 会继续当前轮次。'))
                .width('100%').fontSize(12).fontColor('#FF576176')
            }
            Scroll() {
              Column({ space: 8 }) {
                ForEach(this.card.questions, (question: CodexInputQuestion): void => this.questionFields(question),
                  (question: CodexInputQuestion): string => this.card.formRevision.toString() + ':' + question.id)
              }.width('100%')
            }.width('100%').constraintSize({ maxHeight: this.limit }).scrollBar(BarState.Auto)
            Row({ space: 8 }) {
              Text(this.feedback()).layoutWeight(1).fontSize(11).fontColor('#FF626C80')
                .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
              Button(this.card.phase === 'submitting' ? '提交中…' : !this.card.canReply ? '暂不可提交' : '提交回答')
                .height(35).padding({ left: 12, right: 12 }).borderRadius(8)
                .fontSize(12).fontWeight(FontWeight.Medium)
                .fontColor(this.available && this.card.ready() ? '#FFFFFFFF' : '#FF656278')
                .backgroundColor(this.available && this.card.ready() ? '#FF3D395F' : '#FFEBEAF1')
                .enabled(this.available && !this.waitAction && !this.card.waitExpired(this.now) && this.card.ready())
                .onClick((): void => this.onSubmit())
            }.width('100%')
          }
        }.width('100%').padding(10).transition(codexFoldTransition())
      }
    }.width('100%').borderRadius(9).clip(true).border({ width: 1, color: '#FFE2E2EF' }).backgroundColor('#FFFBFAFC')
  }
}
