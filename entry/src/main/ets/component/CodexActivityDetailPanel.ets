import { CodexMessage } from '../model/CodexModels';
import { CodexActivityDetail, codexActivityDetailLines } from '../model/CodexActivityDetail';
import remoteInputClient from '../service/RemoteInputClient';
import { CodexMarkdownView } from './CodexMarkdownView';

@Component
export struct CodexActivityDetailPanel {
  @Prop threadId: string = '';
  @Prop message: CodexMessage = new CodexMessage();
  onMessageHold: (text: string, event: GestureEvent) => void = (_text: string, _event: GestureEvent): void => {};
  @State private loading: boolean = false;
  @State private error: string = '';
  @State private lines: string[] = [];
  private owner: string = '';

  aboutToAppear(): void {
    this.owner = remoteInputClient.createRequestId();
    if (this.message.activityDetailVersion === 1) this.loadDetail();
  }

  aboutToDisappear(): void {
    remoteInputClient.closeCodexActivityDetails(this.owner);
    this.owner = '';
  }

  private async loadDetail(): Promise<void> {
    if (!this.owner || this.loading) return;
    const owner = this.owner;
    this.loading = true;
    this.error = '';
    try {
      const detail: CodexActivityDetail = await remoteInputClient.readCodexActivityDetail(
        owner, this.threadId, this.message.turnId, this.message.id);
      if (owner === this.owner) this.lines = codexActivityDetailLines(detail);
    } catch (error) {
      if (owner === this.owner) this.error = String(error).replace(/^Error:\s*/, '');
    } finally {
      if (owner === this.owner) this.loading = false;
    }
  }

  build() {
    Column({ space: 5 }) {
      if (this.lines.length > 0) {
        ForEach(this.lines, (line: string): void => {
          Text(line).fontSize(13).fontColor('#FF182233').copyOption(CopyOptions.LocalDevice).width('100%')
        }, (line: string, index: number): string => index + ':' + line)
      } else if (this.message.activityDetail.length > 0) {
        CodexMarkdownView({ source: this.message.activityDetail, foreground: '#FF182233' })
      }
      if (this.loading) {
        Text('正在读取执行详情…').fontSize(12).fontColor('#FF626C80')
      } else if (this.error) {
        Text(this.error).fontSize(12).fontColor('#FF8A5312')
        Button('重试').height(32).fontSize(12).fontColor('#FF514694').backgroundColor('#FFF0EEFA')
          .onClick((): void => { this.loadDetail(); })
      }
    }.width('100%').alignItems(HorizontalAlign.Start)
      .priorityGesture(LongPressGesture({ repeat: false, duration: 430 })
        .onAction((event: GestureEvent): void => this.onMessageHold(
          this.lines.length > 0 ? this.lines.join('\n') : this.message.activityDetail, event)))
  }
}
