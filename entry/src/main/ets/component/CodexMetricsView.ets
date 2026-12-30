import { CodexMetrics, codexMetricPercent, codexOutputSpeed, codexQueueEffortLabel,
  codexQueueModelLabel, codexTokenCount, nativeQueueSpeedText } from '../model/CodexMetrics';
import { CodexDisclosureChevron } from './CodexExecutionRow';
import { codexFoldTiming, codexFoldTransition } from './CodexChatMotion';

@Component
export struct CodexComputerLoad {
  @Prop metrics: CodexMetrics = new CodexMetrics();

  build() {
    Row({ space: 7 }) {
      Text('CPU ' + codexMetricPercent(this.metrics.cpuPercent))
        .fontSize(11).fontColor('#FF475467').maxLines(1)
      Divider().vertical(true).height(10).color('#FFE1E4EC')
      Text('内存 ' + codexMetricPercent(this.metrics.memoryPercent))
        .fontSize(11).fontColor('#FF475467').maxLines(1)
    }
    .alignItems(VerticalAlign.Center)
  }
}

@Component
export struct CodexQueueSettingsLine {
  @Prop metrics: CodexMetrics = new CodexMetrics();

  @Prop running: boolean = false;
  @State private available: number = 0;
  onSelect: (section: string) => void = (_section: string): void => {};

  @Builder
  option(text: string, name: string, key: string) {
    Text(text).height(31).padding({ left: 6, right: 6 })
      .fontSize(11).fontColor('#FF514B82').fontWeight(FontWeight.Medium)
      .backgroundColor('#FFF3F3FA').borderRadius(9).maxLines(1)
      .textOverflow({ overflow: TextOverflow.Ellipsis })
      .accessibilityText(name + '，' + text).onClick(() => this.onSelect(key))
  }

  build() {
    Row({ space: 4 }) {
      Row({ space: 3 }) {
        Image($r('app.media.codex_studio_queue')).width(15).height(15).supportSvg2(true)
        if (this.available >= 248) {
          Text('原生队列').fontSize(11).maxLines(1).fontColor('#FF554F87')
        }
      }.height(31).padding({ left: 5, right: 5 }).borderRadius(9).backgroundColor('#FFF1EFFA')
      .accessibilityText('原生队列设置').onClick(() => this.onSelect('overview'))
      Row({ space: 2 }) {
        Text(!this.metrics.model ? '跟随电脑' :
          (this.metrics.settingsSource === 'lastTurn' ? '上次 ' : (this.metrics.settingsSource === 'saved' ?
            '已存 ' : (this.running && this.available >= 192 ? '下轮 ' : ''))) + codexQueueModelLabel(this.metrics.model))
          .fontSize(11).fontColor('#FF303750').fontWeight(FontWeight.Medium)
          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).flexShrink(1)
        Image($r('app.media.codex_execution_chevron')).width(11).height(11).supportSvg2(true)
      }.height(31).layoutWeight(1).padding({ left: 3, right: 2 })
      .accessibilityText('模型，' + (this.metrics.model || '跟随电脑')).onClick(() => this.onSelect('model'))
      if (this.available >= 125 && this.metrics.effort) {
        this.option(codexQueueEffortLabel(this.metrics.effort), '思考等级', 'effort')
      }
      if (this.available >= 167 && nativeQueueSpeedText(this.metrics) !== '待同步') {
        this.option(nativeQueueSpeedText(this.metrics), '速度', 'speed')
      }
    }
    .width('100%').height(36).alignItems(VerticalAlign.Center)
    .onAreaChange((_old: Area, next: Area): void => { this.available = Math.floor(Number(next.width)); })
  }
}

@Component
export struct CodexTaskMetricsFooter {
  @Prop metrics: CodexMetrics = new CodexMetrics();
  @Prop @Watch('resetExpanded') threadId: string = '';
  @State expanded: boolean = false;

  private resetExpanded(): void { this.expanded = false; }

  private responseTime(): string {
    if (this.metrics.latestResponseAt <= 0) return '—';
    const date = new Date(this.metrics.latestResponseAt);
    return (date.getMonth() + 1) + '/' + date.getDate() + ' ' +
      String(date.getHours()).padStart(2, '0') + ':' + String(date.getMinutes()).padStart(2, '0');
  }

  @Builder
  detail(label: string, value: string) {
    Row({ space: 8 }) {
      Text(label).fontSize(11).fontColor('#FF667085')
      Blank()
      Text(value).fontSize(11).fontColor('#FF344054').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
    }.width('100%').height(17)
  }

  build() {
    Column({ space: 0 }) {
      Button({ type: ButtonType.Normal, stateEffect: false }) {
        Row({ space: 7 }) {
          Text('最近输出 ' + codexOutputSpeed(this.metrics.tokensPerSecond))
            .fontSize(11).fontColor('#FF475467').maxLines(1)
          Divider().vertical(true).height(10).color('#FFE1E4EC')
          Text('累计 ' + codexTokenCount(this.metrics.totalTokens, true) +
            (this.metrics.totalTokens >= 0 ? ' tokens' : ''))
            .fontSize(11).fontColor('#FF475467').maxLines(1)
          Blank().layoutWeight(1)
          CodexDisclosureChevron({ expanded: this.expanded })
        }.width('100%')
      }
      .width('100%').height(26).padding({ left: 10, right: 10 })
      .backgroundColor(Color.Transparent)
      .accessibilityDescription(this.expanded ? '收起任务 Token 明细' : '展开任务 Token 明细')
      .onClick((): void => this.getUIContext().animateTo(codexFoldTiming(), (): void => {
        this.expanded = !this.expanded;
      }))
      if (this.expanded) {
        Column({ space: 1 }) {
          this.detail('最近一次模型响应', this.responseTime())
          this.detail('输出测速', this.metrics.tokensPerSecond >= 0 ? '按观测到的生成时段估算' : '缺少有效计时')
          this.detail('累计输入', codexTokenCount(this.metrics.inputTokens))
          this.detail('累计输出', codexTokenCount(this.metrics.outputTokens))
          if (this.metrics.usageSource === 'local-db' || this.metrics.usageSource === 'legacy') {
            this.detail('累计口径', this.metrics.usageSource === 'local-db' ? 'Codex 本机任务库记录' : 'Codex 旧版累计记录')
          }
        }
        .width('100%').padding({ top: 4, bottom: 4, left: 10, right: 10 })
        .border({ width: { top: 1 }, color: '#FFF0F1F4' })
        .transition(codexFoldTransition())
      }
    }.width('100%').padding({ left: 12, right: 12, top: 2, bottom: 3 })
  }
}
