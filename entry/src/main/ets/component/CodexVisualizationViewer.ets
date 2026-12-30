import { common } from '@kit.AbilityKit';
import { window } from '@kit.ArkUI';
import { CodexVisualizationFrame } from './CodexVisualizationFrame';

@Component
export struct CodexVisualizationViewer {
  fragment: string = '';
  title: string = '交互预览';
  onClose: () => void = (): void => {};
  @State private safeTop: number = 32;
  @State private safeBottom: number = 12;

  aboutToAppear(): void {
    window.getLastWindow(this.getUIContext().getHostContext() as common.UIAbilityContext)
      .then((mainWindow: window.Window): void => {
        const system = mainWindow.getWindowAvoidArea(window.AvoidAreaType.TYPE_SYSTEM);
        const cutout = mainWindow.getWindowAvoidArea(window.AvoidAreaType.TYPE_CUTOUT);
        const navigation = mainWindow.getWindowAvoidArea(window.AvoidAreaType.TYPE_NAVIGATION_INDICATOR);
        this.safeTop = Math.max(24, px2vp(Math.max(system.topRect.height, cutout.topRect.height)));
        this.safeBottom = Math.max(8, px2vp(navigation.bottomRect.height));
      }).catch((): void => {});
  }

  build() {
    Column({ space: 0 }) {
      Row({ space: 8 }) {
        Column({ space: 3 }) {
          Text(this.title || '交互预览').fontSize(15).fontWeight(FontWeight.Medium)
            .fontColor('#FF101828').maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text('隔离预览 · 不访问网络和设备文件').fontSize(10).fontColor('#FF667085')
        }
        .layoutWeight(1)
        .alignItems(HorizontalAlign.Start)
        Button('关闭').height(36).fontSize(12).backgroundColor('#FFF2F4F7')
          .fontColor('#FF344054').onClick(() => this.onClose())
      }
      .width('100%')
      .padding({ left: 16, right: 12, top: 12, bottom: 12 })
      Column() {
        CodexVisualizationFrame({ fragment: this.fragment, fullscreen: true })
      }
      .width('100%')
      .layoutWeight(1)
      .clip(true)
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.safeTop, bottom: this.safeBottom })
    .backgroundColor('#FFFFFFFF')
  }
}
