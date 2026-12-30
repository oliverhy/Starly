import remoteInputClient from '../service/RemoteInputClient';
import { CodexMetrics, codexQueueEffortLabel, codexQueueModelLabel, codexQueueSpeedLabel } from '../model/CodexMetrics';
import { NativeModel, NativeSelection, NativeSettingsView, NativeTurnDraft, nativeDraft, nativeChangeAllowed, nativeSelectionChanged,
  nativeSettingsError, nativeSpeedName, nativeModelDefaults, selectNativeModel } from '../model/NativeQueueSettings';
import { CodexQueueSettingsLine } from './CodexMetricsView';
import { CodexDisclosureChevron } from './CodexExecutionRow';
import { codexFoldTiming } from './CodexChatMotion';

@Component
export struct NativeQueueControl {
  @Prop @Watch('retire') threadId: string = '';
  @Prop @Watch('retire') computer: string = '';
  @Prop @Watch('retire') queueId: string = '';
  @Prop activeTurnId: string = '';
  @Prop metrics: CodexMetrics = new CodexMetrics();
  @Prop pending: NativeTurnDraft = new NativeTurnDraft();
  @Prop @Watch('review') reviewRequest: number = 0;
  onDraft: (computer: string, thread: string, selection?: NativeSelection) => boolean =
    (_computer: string, _thread: string, _selection?: NativeSelection): boolean => false;
  onApplied: (settings: NativeSettingsView) => void = (_value: NativeSettingsView): void => {};
  @State private visible: boolean = false;
  @State private choosingModel: boolean = false;
  @State private section: string = '';
  @State private search: string = '';
  @State private busy: string = '';
  @State private view: NativeSettingsView = new NativeSettingsView();
  @State private draft: NativeSelection = new NativeSelection();
  @State private queuedConfirmed: boolean = false;
  @State private temporaryConfirmed: boolean = false;
  private generation: number = 0;

  private review(): void {
    if (this.reviewRequest && this.hasPending()) this.open('overview');
  }

  private hasPending(): boolean {
    return !this.queueId && !!this.pending.model && this.pending.computer === this.computer &&
      this.pending.threadId === this.threadId;
  }

  private stage(selection?: NativeSelection): boolean {
    if (this.queueId || this.onDraft(this.computer, this.threadId, selection)) return true;
    try {
      this.getUIContext().getPromptAction().showToast({ message: '请核对电脑连接，最多保留 32 个任务的预选' });
    } catch (_toastError) {}
    return false;
  }

  private retire(): void {
    this.generation++;
    this.visible = false;
    this.section = '';
    this.search = '';
    this.choosingModel = false;
    this.clearConsent();
    this.busy = '';
    this.view = new NativeSettingsView();
    this.draft = new NativeSelection();
  }

  aboutToDisappear(): void {
    this.retire();
  }

  private clearConsent(): void {
    this.queuedConfirmed = false;
    this.temporaryConfirmed = false;
  }

  private async exchange(edit: boolean): Promise<void> {
    if (this.busy || !this.visible || (edit && !this.allowApply())) return;
    // If a write loses its reply (including dismissal), keep blocking
    // native sends until a fresh check or an explicit discard.
    if (edit && !this.stage(this.draft)) return;
    const token = ++this.generation;
    this.busy = edit ? '正在核对并应用…' : '正在读取电脑设置…';
    this.search = '';
    this.choosingModel = false;
    let result: NativeSettingsView;
    try {
      result = edit ?
        await remoteInputClient.nativeSettings(this.threadId, this.view, this.draft, this.queuedConfirmed,
          this.temporaryConfirmed, this.queueId) :
          await remoteInputClient.nativeSettings(this.threadId, undefined, undefined, false, false, this.queueId);
    } catch (_readError) {
      result = nativeSettingsError(edit ? '修改结果待核对，请刷新查看' : '设置读取失败，请刷新');
    }
    if (this.generation !== token || !this.visible) return;
    this.busy = '';
    this.clearConsent();
    if (result.applied) {
      this.stage();
      this.onApplied(result);
      this.visible = false;
      try {
        this.getUIContext().getPromptAction().showToast({
          message: this.queueId ? '已更新这条排队消息' : '已更新此任务，从下一轮生效' });
      } catch (_toastError) {}
      return;
    }
    this.view = result;
    this.draft = nativeDraft(this.hasPending() ? this.pending : result);
    this.choosingModel = this.section === 'model' && result.models.length > 0;
    if (this.section === 'model') this.section = '';
  }

  private open(section: string): void {
    if (this.visible || !this.threadId) return;
    this.section = section;
    this.visible = true;
    this.exchange(false);
  }

  private current(): NativeModel {
    return this.view.models.find((model: NativeModel): boolean => model.model === this.draft.model)
      ?? new NativeModel();
  }

  private toggleModels(): void {
    this.search = '';
    this.getUIContext().animateTo(codexFoldTiming(), () => { this.choosingModel = !this.choosingModel; });
  }

  private filteredModels(): NativeModel[] {
    const term = this.search.trim().toLowerCase();
    return this.view.models.filter((model: NativeModel): boolean =>
      !term || (model.displayName + ' ' + model.model).toLowerCase().includes(term));
  }

  private selectionText(value: NativeSelection): string {
    return codexQueueModelLabel(value.model) + ' · ' + codexQueueEffortLabel(value.effort) +
      (value.serviceTier ? ' · ' + nativeSpeedName(value.serviceTier) : ' · 速度待同步');
  }

  private allowApply(): boolean {
    return !this.busy && !this.choosingModel && (!this.view.queued || this.queuedConfirmed) &&
      (!this.view.temporary || this.temporaryConfirmed) && nativeChangeAllowed(this.view, this.draft);
  }

  @Builder
  caption(value: string) {
    Text(value).fontSize(13).fontWeight(FontWeight.Medium).fontColor('#FF595F74')
  }

  @Builder
  chip(text: string, chosen: boolean, click: () => void) {
    Button(text, { type: ButtonType.Normal })
      .height(35).padding({ left: 15, right: 15 }).margin({ right: 7, bottom: 8 })
      .borderRadius(11).fontSize(14).fontWeight(chosen ? FontWeight.Medium : FontWeight.Regular)
      .backgroundColor(chosen ? '#FF514B82' : '#FFF3F4F9').fontColor(chosen ? Color.White : '#FF42495E')
      .accessibilityText(text + (chosen ? '，已选' : '')).onClick(click)
  }

  @Builder
  modelPicker() {
    Row() {
      this.caption('模型')
      Blank()
      if (!this.choosingModel && this.current().model) {
        Text('恢复模型默认值').fontSize(12).fontColor('#FF514B82').padding(6)
          .onClick(() => {
            this.draft = nativeModelDefaults(this.current());
            this.clearConsent();
          })
      }
    }.width('100%')
    Row({ space: 10 }) {
      Text(this.current().displayName || this.draft.model || '选择模型')
        .fontSize(15).fontWeight(FontWeight.Medium).fontColor('#FF282D42')
        .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
      CodexDisclosureChevron({ expanded: this.choosingModel })
    }.width('100%').padding(13).backgroundColor('#FFF5F5FA').borderRadius(12)
    .onClick(() => this.toggleModels())
    if (this.choosingModel) {
      TextInput({ placeholder: '搜索模型名称或 ID', text: this.search }).height(38).fontSize(14)
        .onChange((value: string) => { this.search = value; })
      if (this.filteredModels().length === 0) {
        this.caption('没有匹配的模型')
      }
      Column({ space: 2 }) {
        ForEach(this.filteredModels(), (model: NativeModel) => {
          Row() {
            Text(model.displayName).fontSize(14).layoutWeight(1).fontColor('#FF333950')
            if (this.draft.model === model.model) {
              Text('已选').fontSize(12).fontColor('#FF544A92')
            }
          }.padding(12).width('100%').borderRadius(10)
          .backgroundColor(this.draft.model === model.model ? '#FFF0EEFB' : Color.Transparent)
          .onClick(() => {
            if (model.model !== this.draft.model) this.draft = selectNativeModel(this.view, model);
            this.clearConsent();
            this.toggleModels();
          })
        }, (model: NativeModel): string => model.model)
      }.width('100%')
    }
  }

  @Builder
  speedChoices() {
    this.caption('速度')
    Flex({ wrap: FlexWrap.Wrap }) {
      ForEach(this.current().tiers, (tier: string) => {
        this.chip(nativeSpeedName(tier), tier === this.draft.serviceTier, () => {
          this.draft.serviceTier = tier;
          this.clearConsent();
        })
      }, (tier: string): string => tier + (tier === this.draft.serviceTier ? ':on' : ':off'))
    }.width('100%')
    if (!this.draft.serviceTier) {
      Text(this.queueId ? '尚未指定速度，默认沿用原消息设置。' : '速度待同步。未选择速度时保留电脑的设置。').fontSize(12).fontColor('#FF606980')
    } else if (this.draft.serviceTier !== 'default') {
      Text('快速和超快可能消耗更多订阅额度。').fontSize(12).fontColor('#FF785719')
    }
  }

  @Builder
  levels() {
    if (!this.current().model) {
      Text(this.draft.model ? '当前模型已不在可选列表，请选择其他模型。' : '这条消息没有指定模型，请先选择。')
        .fontSize(13).fontColor('#FF966018')
    } else {
      if (this.section === 'speed') {
        this.speedChoices()
      }
      this.caption('思考强度')
      Flex({ wrap: FlexWrap.Wrap }) {
        ForEach(this.current().efforts, (level: string) => {
          this.chip(codexQueueEffortLabel(level), level === this.draft.effort, () => {
            this.draft.effort = level;
            this.clearConsent();
          })
        }, (level: string): string => level + (level === this.draft.effort ? ':on' : ':off'))
      }.width('100%')
      if (!this.current().efforts.includes(this.draft.effort)) {
        Text('当前为特殊模式，请先选择思考等级。').fontSize(13).fontColor('#FF966018')
      } else if (this.draft.effort === 'ultra') {
        Text('Ultra 思考可能自动委派子任务，与超快速度无关。').fontSize(12).fontColor('#FF785719')
      }
      if (this.section !== 'speed') {
        this.speedChoices()
      }
    }
    if (!this.queueId) {
      Divider().color('#FFEBEDF4')
      Row() {
        this.caption('权限')
        Blank()
        Text('跟随电脑').fontSize(14).fontWeight(FontWeight.Medium).fontColor('#FF383E56')
      }.width('100%').padding({ top: 4, bottom: 4 })
      Text('原生队列沿用电脑端的权限和审批策略。').fontSize(12).fontColor('#FF697287')
    }
    if (this.view.temporary) {
      Row({ space: 8 }) {
        Checkbox().select(this.temporaryConfirmed).selectedColor('#FF514B82')
          .onChange((confirmed: boolean) => { this.temporaryConfirmed = confirmed; })
        Text('允许本次临时连接。确认时可能短暂占用这个空闲任务，修改后断开；如有其他程序占用则停止。')
          .fontSize(13).lineHeight(20).fontColor('#FF795019').layoutWeight(1)
          .onClick(() => { this.temporaryConfirmed = !this.temporaryConfirmed; })
      }.width('100%').padding(10).borderRadius(12).backgroundColor('#FFFFF7EB')
    } else if (this.view.queued) {
      Row({ space: 8 }) {
        Checkbox().select(this.queuedConfirmed).selectedColor('#FF514B82')
          .onChange((confirmed: boolean) => { this.queuedConfirmed = confirmed; })
        Text('我已了解：修改也会影响此任务中尚未开始的排队消息。')
          .fontSize(13).lineHeight(20).fontColor('#FF795019').layoutWeight(1)
          .onClick(() => { this.queuedConfirmed = !this.queuedConfirmed; })
      }.width('100%').padding(10).borderRadius(12).backgroundColor('#FFFFF7EB')
    }
  }

  @Builder
  sheet() {
    Column({ space: 14 }) {
      Row() {
        Text(this.queueId ? '这条消息的模型' : '原生队列设置')
          .fontSize(19).fontWeight(FontWeight.Bold).fontColor('#FF252A40').layoutWeight(1)
      }.width('100%').height(38).padding({ right: 44 })
      Scroll() {
        Column({ space: 11 }) {
          Text(this.queueId ? '只修改这条尚未开始的后台消息，不影响其他消息和权限。' :
            '仅修改后续轮次。引导插队沿用本轮模型，权限跟随电脑。')
            .fontSize(13).fontColor('#FF667085').lineHeight(20)
          if (!this.queueId && this.activeTurnId) {
            Text(this.metrics.turnId === this.activeTurnId && !!this.metrics.turnModel ?
              '本轮执行  ' + codexQueueModelLabel(this.metrics.turnModel) +
              (this.metrics.turnEffort ? ' · ' + codexQueueEffortLabel(this.metrics.turnEffort) : '') +
              (this.metrics.turnSpeedTier ? ' · ' + codexQueueSpeedLabel(this.metrics.turnSpeedTier) : '') :
              '本轮执行  参数待同步').fontSize(13).fontColor('#FF17624F')
          }
          if (this.hasPending()) {
            Row({ space: 8 }) {
              Column({ space: 4 }) {
                Text('下一轮预选 · 待生效').fontSize(12).fontWeight(FontWeight.Medium).fontColor('#FF554C8A')
                Text(this.selectionText(this.pending)).fontSize(14).fontColor('#FF333150')
              }.alignItems(HorizontalAlign.Start).layoutWeight(1)
              Button('跟随电脑', { type: ButtonType.Normal }).height(34).fontSize(13).borderRadius(10)
                .fontColor('#FF514B82').backgroundColor(Color.White).enabled(!this.busy)
                .accessibilityDescription('清除本机预选，后续发送使用电脑当前设置')
                .onClick(() => { if (this.stage()) this.visible = false; })
            }.width('100%').padding(12).borderRadius(13).backgroundColor('#FFF2F0FB')
          }
          if (this.busy) {
            Row({ space: 10 }) {
              LoadingProgress().width(20).height(20).color('#FF514B82')
              Text(this.busy).fontSize(14).fontColor('#FF585471')
            }.padding({ top: 20, bottom: 20 })
          } else if (this.view.error) {
            Text(this.view.error).fontSize(14).lineHeight(22).fontColor('#FF963742')
              .padding(14).backgroundColor('#FFFFF4F5').borderRadius(12).width('100%')
          } else if (this.view.ticket || this.view.readOnly) {
            Text((this.queueId ? '当前选择  ' : '电脑当前  ') + this.selectionText(this.view))
              .fontSize(13).lineHeight(19).fontColor('#FF4B5269')
            if (this.view.readOnly) {
              Text(this.view.readOnly + (this.view.models.length ?
                ' 预选只保存在手机。请在可修改时刷新并确认应用，再发送。' : ' 暂无模型列表，请刷新或更新电脑端。'))
                .fontSize(13).lineHeight(20).fontColor('#FF72501F')
                .padding(12).backgroundColor('#FFFFF7EB').borderRadius(12).width('100%')
            }
            if (this.hasPending() && this.pending.model === this.view.model &&
              this.pending.effort === this.view.effort && this.pending.serviceTier === this.view.serviceTier) {
              this.caption('电脑当前设置与预选一致，可点「跟随电脑」结束预选。')
            }
            if (this.view.temporary) {
              Text('任务未加载。下方为已保存的设置，选择档位不会连接。')
                .fontSize(13).lineHeight(20).fontColor('#FF795019')
            }
            if (this.view.models.length) {
              this.modelPicker()
              if (!this.choosingModel) {
                this.levels()
              }
            }
          }
        }.width('100%').alignItems(HorizontalAlign.Start)
      }.width('100%').layoutWeight(1).align(Alignment.TopStart).scrollBar(BarState.Auto)
      Row({ space: 10 }) {
        Button('刷新核对', { type: ButtonType.Normal })
          .height(44).layoutWeight(1).fontSize(14).fontColor('#FF514B82').backgroundColor('#FFF1EFF9')
          .borderRadius(13).enabled(!this.busy)
          .accessibilityDescription('丢弃未确认的更改，重新读取电脑，不写入')
          .onClick(() => { this.exchange(false); })
        if (this.view.readOnly && this.view.models.length) {
          Button('保存预选', { type: ButtonType.Normal })
            .height(44).layoutWeight(1).fontSize(14).fontColor(Color.White).backgroundColor('#FF514B82')
            .borderRadius(13).enabled(!this.busy && !this.choosingModel && nativeSelectionChanged(this.view, this.draft))
            .onClick(() => {
              if (this.view.readOnly && nativeSelectionChanged(this.view, this.draft) &&
                this.stage(this.draft)) this.visible = false;
            })
        } else if (this.view.ticket) {
          Button(this.view.temporary ? '临时连接并修改' : (this.queueId ? '确认修改' : '应用到下一轮'), { type: ButtonType.Normal })
            .height(44).layoutWeight(1).fontSize(14).fontColor(Color.White).backgroundColor('#FF3D395F')
            .borderRadius(13).enabled(this.allowApply())
            .onClick(() => { if (this.allowApply()) this.exchange(true); })
        }
      }.width('100%')
    }.width('100%').height('100%').padding({ left: 21, right: 21, top: 10, bottom: 18 })
  }

  build() {
    Row() {
      if (this.queueId) {
        Button('改模型').height(30).fontSize(12).fontColor('#FF514B82').backgroundColor('#FFF1EFFA')
          .onClick(() => this.open('overview'))
      } else if (this.hasPending()) {
        Row({ space: 6 }) {
          Text('待生效').fontSize(12).fontWeight(FontWeight.Medium).fontColor('#FF564C8E')
            .padding({ left: 7, right: 7, top: 4, bottom: 4 }).backgroundColor('#FFF0EEFA').borderRadius(7)
          Text(this.selectionText(this.pending)).fontSize(12).fontColor('#FF454269')
            .layoutWeight(1).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          CodexDisclosureChevron({ expanded: this.visible })
        }.height(36).layoutWeight(1).onClick(() => this.open('overview'))
      } else {
        CodexQueueSettingsLine({ metrics: this.metrics, running: !!this.activeTurnId,
          onSelect: (section: string): void => this.open(section) }).layoutWeight(1)
      }
    }.height(36)
    .bindSheet($$this.visible, this.sheet(), {
      height: '78%', dragBar: true, showClose: true, backgroundColor: Color.White,
      onDisappear: (): void => { this.retire(); }
    })
  }
}
