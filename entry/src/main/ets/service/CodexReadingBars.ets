import { window } from '@kit.ArkUI';

// One owner per conversation page. Never use the most recent window: a preview
// or a second window might become active while a system-bar request is pending.
export class CodexReadingBars {
  private desired: string = '';
  private ownerName: string = '';
  private owner: window.Window | undefined = undefined;
  private hidden: window.SpecificSystemBar[] = [];
  private pending: Promise<void> = Promise.resolve();

  showContentOnly(windowName: string = ''): Promise<void> {
    this.desired = windowName;
    // Serialize transitions so a late hide cannot win over Back or a task change.
    this.pending = this.pending.then((): Promise<void> => this.sync()).catch((): void => {
      // The window may already have been destroyed.
    });
    return this.pending;
  }

  private async sync(): Promise<void> {
    if (this.owner !== undefined) {
      const previous = this.owner;
      if (this.ownerName === this.desired) return;
      await Promise.all(this.hidden.map((name: window.SpecificSystemBar) => this.setBar(previous, name, true)));
      this.owner = undefined;
      this.ownerName = '';
      this.hidden = [];
    }
    if (!this.desired) return;
    const owner = window.findWindow(this.desired);
    // In split-screen the system may defer a hide until the user maximizes
    // the window. Do not leave a deferred change behind on desktop/tablet.
    if (owner.getWindowStatus() !== window.WindowStatusType.FULL_SCREEN) return;
    const system = owner.getWindowAvoidArea(window.AvoidAreaType.TYPE_SYSTEM);
    const bars: window.SpecificSystemBar[] = [];
    if (system.topRect.height > 0 && !owner.getWindowProperties().isFullScreen) bars.push('status');
    if (system.bottomRect.height > 0) bars.push('navigation');
    try {
      const indicator = owner.getWindowAvoidArea(window.AvoidAreaType.TYPE_NAVIGATION_INDICATOR);
      if (indicator.bottomRect.height > 0) bars.push('navigationIndicator');
    } catch (_error) {
      // Not every device exposes a gesture indicator.
    }
    this.owner = owner;
    this.ownerName = this.desired;
    const results = await Promise.all(bars.map((name: window.SpecificSystemBar) => this.setBar(owner, name, false)));
    this.hidden = bars.filter((_name: window.SpecificSystemBar, index: number): boolean => results[index]);
  }

  private async setBar(owner: window.Window, name: window.SpecificSystemBar, visible: boolean): Promise<boolean> {
    try {
      await owner.setSpecificSystemBarEnabled(name, visible, true);
      return true;
    } catch (_error) {
      return false;
    }
  }
}
