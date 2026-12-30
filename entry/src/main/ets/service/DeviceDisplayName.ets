import { common } from '@kit.AbilityKit';
import { deviceInfo, settings } from '@kit.BasicServicesKit';

const MAX_NAME_LENGTH: number = 48;

export function normalizeDeviceDisplayName(value: string): string {
  const cleaned = String(value ?? '').replace(/[\u0000-\u001F\u007F-\u009F\u2028-\u202E\u2066-\u2069]/g, ' ').trim();
  if (/^(unknown|undefined|null|default|starly harmonyos)$/i.test(cleaned)) return '';
  return Array.from(cleaned).slice(0, MAX_NAME_LENGTH).join('').trim();
}

class DeviceDisplayName {
  private systemName: string = '';

  refresh(context: common.UIAbilityContext): void {
    try {
      this.systemName = normalizeDeviceDisplayName(settings.getValueSync(context, settings.general.DEVICE_NAME, ''));
    } catch (_error) {
      // Some system builds restrict custom device names to privileged apps.
      // Do not request extra access for the bridge's optional display label.
      this.systemName = '';
    }
  }

  modelLabel(): string {
    try {
      return normalizeDeviceDisplayName(deviceInfo.marketName) ||
        normalizeDeviceDisplayName(deviceInfo.productModel) || 'HarmonyOS 设备';
    } catch (_error) {
      return 'HarmonyOS 设备';
    }
  }

  current(): string {
    return this.systemName || this.modelLabel();
  }
}

export default new DeviceDisplayName();
