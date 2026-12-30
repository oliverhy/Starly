import { common } from '@kit.AbilityKit';
import { pasteboard } from '@kit.BasicServicesKit';
import connectionLog from '../service/ConnectionLog';
import codexResourceService from '../service/CodexResourceService';
import remoteInputClient from '../service/RemoteInputClient';

@CustomDialog
export struct ConnectionLogViewer {
  controller: CustomDialogController;
  @State private entries: string[] = [];
  @State private loaded: boolean = false;
  @State private captureEnabled: boolean = false;
  @State private changing: boolean = false;
  @State private exporting: boolean = false;

  aboutToAppear(): void {
    this.refresh();
  }

  private async refresh(): Promise<void> {
    this.captureEnabled = await connectionLog.isEnabled();
    this.entries = await connectionLog.lines();
    this.loaded = true;
  }

  private async changeCapture(enabled: boolean): Promise<void> {
    if (this.changing) return;
    this.changing = true;
    try {
      await connectionLog.setEnabled(enabled);
      if (enabled) remoteInputClient.captureConnectionState();
    } catch (_error) {
      this.getUIContext().getPromptAction().showToast({ message: '无法保存连接日志设置' });
    } finally {
      await this.refresh();
      this.changing = false;
    }
  }

  private async exportLog(): Promise<void> {
    if (this.exporting) return;
    this.exporting = true;
    try {
      const entries = await connectionLog.lines();
      if (entries.length === 0) return;
      const context = this.getUIContext().getHostContext() as common.UIAbilityContext;
      await codexResourceService.saveText(context, 'Starly-连接日志.txt',
        `Starly 连接诊断 · ${entries.length} 条\n${entries.join('\n')}\n`);
      this.getUIContext().getPromptAction().showToast({ message: '连接日志已导出' });
    } catch (error) {
      if ((error as Error)?.message !== '已取消保存') {
        this.getUIContext().getPromptAction().showToast({ message: '无法导出日志' });
      }
    } finally {
      this.exporting = false;
    }
  }

  private async copy(): Promise<void> {
    try {
      const entries = await connectionLog.lines();
      if (entries.length === 0) return;
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, entries.join('\n'));
      const property = data.getProperty();
      property.shareOption = pasteboard.ShareOption.LOCALDEVICE;
      data.setProperty(property);
      await pasteboard.getSystemPasteboard().setData(data);
      this.getUIContext().getPromptAction().showToast({ message: '连接日志已复制到本机剪贴板' });
    } catch (_error) {
      this.getUIContext().getPromptAction().showToast({ message: '无法复制日志' });
    }
  }

  build() {
    Column({ space: 10 }) {
      Row({ space: 6 }) {
        Text('连接日志')
          .fontSize(17)
          .fontWeight(FontWeight.Bold)
          .fontColor($r('app.color.text_primary'))
          .layoutWeight(1)
        Button('关闭').height(32).fontSize(11).onClick(() => this.controller.close())
      }
      .width('100%')
      Row({ space: 8 }) {
        Column({ space: 3 }) {
          Text('记录详细连接日志').fontSize(14).fontColor($r('app.color.text_primary'))
          Text(this.captureEnabled ? '正在记录，可复现问题后刷新' : '已关闭；现有记录仍可查看和导出')
            .fontSize(11)
            .fontColor($r('app.color.text_secondary'))
        }
        .layoutWeight(1)
        .alignItems(HorizontalAlign.Start)
        Toggle({ type: ToggleType.Switch, isOn: this.captureEnabled })
          .enabled(this.loaded && !this.changing)
          .onChange((enabled: boolean) => this.changeCapture(enabled))
      }
      .width('100%')
      Text('默认关闭 · 仅保存在本机 · 最多保留最近 7 天内的 400 条 · 不含地址、密钥或聊天内容')
        .width('100%')
        .fontSize(11)
        .lineHeight(16)
        .fontColor($r('app.color.text_secondary'))
      if (!this.loaded || this.entries.length === 0) {
        Text(this.loaded ? (this.captureEnabled ? '暂无连接记录' : '开启记录后可复现并查看') : '正在读取日志…')
          .layoutWeight(1)
          .width('100%')
          .textAlign(TextAlign.Center)
          .fontColor($r('app.color.text_secondary'))
      } else {
        List({ space: 4 }) {
          ForEach([...this.entries].reverse(), (line: string) => {
            ListItem() {
              Text(line)
                .width('100%')
                .fontSize(11)
                .lineHeight(17)
                .fontFamily('monospace')
                .fontColor($r('app.color.text_primary'))
                .padding({ top: 4, bottom: 4 })
            }
          }, (line: string, index: number): string => `${index}-${line}`)
        }
        .width('100%')
        .layoutWeight(1)
        .scrollBar(BarState.Auto)
      }
      Row({ space: 6 }) {
        Button('刷新').layoutWeight(1).height(34).fontSize(12).onClick(() => this.refresh())
        Button('复制').layoutWeight(1).height(34).fontSize(12)
          .enabled(this.entries.length > 0).onClick(() => this.copy())
        Button('导出 TXT').layoutWeight(1).height(34).fontSize(12)
          .enabled(this.entries.length > 0 && !this.exporting).onClick(() => this.exportLog())
      }
      .width('100%')
    }
    .width('100%')
    .height('65%')
    .padding(16)
    .backgroundColor($r('app.color.glass_surface'))
    .borderRadius(22)
    .alignItems(HorizontalAlign.Start)
  }
}
