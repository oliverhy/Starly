import { curves } from '@kit.ArkUI';

const settle = curves.cubicBezierCurve(0.2, 0.76, 0.3, 1);
const overshoot = curves.cubicBezierCurve(0.2, 1.16, 0.36, 1);
export const CODEX_CHEVRON_SPRING = curves.interpolatingSpring(0, 1, 230, 20);
const pressRelease = curves.cubicBezierCurve(0.24, 1.42, 0.47, 1);
// A small overshoot helps the bubble settle without moving the list.
const messageSettle = curves.cubicBezierCurve(0.24, 1.65, 0.44, 1);
export const CODEX_MESSAGE_ARRIVAL_PAINT_MS: number = 34;
export const CODEX_MESSAGE_ARRIVAL_MAX_WAIT_MS: number = 1050;

export function codexMessageArrivalTiming(): AnimateParam {
  return { duration: 300, curve: messageSettle };
}

export function codexPressTiming(pressed: boolean): AnimateParam {
  return pressed ? { duration: 55, curve: Curve.EaseOut } : { duration: 250, curve: pressRelease };
}

export function codexFoldTiming(): AnimateParam {
  return { duration: 225, curve: settle };
}

export function codexReadingTiming(hiding: boolean): AnimateParam {
  return hiding ? { duration: 240, curve: settle } : { duration: 340, curve: overshoot };
}

// Translate by the bar's own measured height, including any queue or attachment.
export function codexReadingBarTransition(top: boolean): TransitionEffect {
  return TransitionEffect.translate({ y: top ? '-100%' : '100%' }).combine(TransitionEffect.opacity(0));
}

export function codexHistoryRevealTiming(): AnimateParam {
  return { duration: 210, curve: settle };
}

export function codexNavigationTransition(receipt: boolean = false): TransitionEffect {
  return TransitionEffect.asymmetric(
    TransitionEffect.scale({ x: receipt ? 0.76 : 0.80, y: 0.80, centerX: receipt ? '50%' : '100%', centerY: '100%' })
      .combine(TransitionEffect.translate({ y: receipt ? 4 : 12 }))
      .combine(TransitionEffect.opacity(0)).animation({ duration: 430, curve: pressRelease }),
    TransitionEffect.scale({ x: 0.88, y: 0.88, centerX: '100%', centerY: '100%' })
      .combine(TransitionEffect.translate({ y: 7 }))
      .combine(TransitionEffect.opacity(0)).animation({ duration: 210, curve: Curve.EaseIn })
  );
}

export function codexFoldTransition(): TransitionEffect {
  // Only the detail moves a few pixels. The chat scroll position is not animated.
  return TransitionEffect.asymmetric(
    TransitionEffect.opacity(0).combine(TransitionEffect.translate({ y: -5 })).animation(codexFoldTiming()),
    TransitionEffect.opacity(0).combine(TransitionEffect.translate({ y: -4 }))
      .animation({ duration: 155, curve: Curve.EaseIn })
  );
}

export function codexPopupTransition(fromLeft: boolean = false): TransitionEffect {
  // The + popup uses its bottom-left corner, next to the source button.
  const centerX = fromLeft ? '12%' : '50%';
  const centerY = fromLeft ? '100%' : '50%';
  return TransitionEffect.asymmetric(
    TransitionEffect.scale({ x: fromLeft ? 0.25 : 0.92, y: fromLeft ? 0.38 : 0.92, centerX, centerY })
      .combine(TransitionEffect.opacity(fromLeft ? 0.24 : 0))
      .combine(TransitionEffect.translate({ y: fromLeft ? 13 : 5 }))
      .animation({ duration: fromLeft ? 465 : 245, curve: overshoot }),
    TransitionEffect.scale({ x: fromLeft ? 0.25 : 0.95, y: fromLeft ? 0.38 : 0.95, centerX, centerY })
      .combine(TransitionEffect.opacity(0)).animation({ duration: 200, curve: Curve.EaseIn })
  );
}

export class CodexMotionOrigin {
  x: string;
  y: string;

  constructor(x: string = '50%', y: string = '72%') {
    this.x = x;
    this.y = y;
  }
}

export function codexMotionOriginAt(x: number, y: number, width: number, height: number): CodexMotionOrigin {
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(width) ||
    !Number.isFinite(height) || width <= 0 || height <= 0 ||
    x < 0 || y < 0 || x > width || y > height || (x === 0 && y === 0)) {
    return new CodexMotionOrigin();
  }
  return new CodexMotionOrigin(
    `${Math.round(Math.max(5, Math.min(95, 100 * x / width)))}%`,
    `${Math.round(Math.max(5, Math.min(95, 100 * y / height)))}%`
  );
}

export function codexViewerTransition(origin?: CodexMotionOrigin): TransitionEffect {
  const centerX = origin?.x ?? '50%';
  const centerY = origin?.y ?? '72%';
  return TransitionEffect.asymmetric(
    TransitionEffect.scale({ x: origin ? 0.29 : 0.93, y: origin ? 0.32 : 0.93, centerX, centerY })
      .combine(TransitionEffect.opacity(0.2)).animation({ duration: 400, curve: overshoot }),
    TransitionEffect.scale({ x: origin ? 0.29 : 0.95, y: origin ? 0.32 : 0.95, centerX, centerY })
      .combine(TransitionEffect.opacity(0)).animation({ duration: 220, curve: Curve.EaseIn })
  );
}

export function codexViewerMaskTransition(): TransitionEffect {
  return TransitionEffect.opacity(0).animation({ duration: 180, curve: Curve.Ease });
}

export function codexGalleryTransition(direction: number): TransitionEffect {
  const shift: number = direction < 0 ? -26 : 26;
  return TransitionEffect.asymmetric(
    TransitionEffect.translate({ x: shift }).combine(TransitionEffect.opacity(0))
      .animation({ duration: 200, curve: settle }),
    TransitionEffect.translate({ x: -shift }).combine(TransitionEffect.opacity(0))
      .animation({ duration: 155, curve: Curve.EaseIn })
  );
}

export function codexConfirmationTransition(): TransitionEffect {
  return TransitionEffect.asymmetric(
    TransitionEffect.scale({ x: 0.83, y: 0.83 }).combine(TransitionEffect.opacity(0))
      .animation({ duration: 285, curve: pressRelease }),
    TransitionEffect.opacity(0).animation({ duration: 125, curve: Curve.EaseOut })
  );
}

export function codexComposerAttachmentTransition(): TransitionEffect {
  return TransitionEffect.asymmetric(
    TransitionEffect.scale({ x: 0.91, y: 0.91, centerX: '12%', centerY: '100%' })
      .combine(TransitionEffect.translate({ y: 5 })).combine(TransitionEffect.opacity(0.35))
      .animation({ duration: 275, curve: overshoot }),
    TransitionEffect.opacity(0).combine(TransitionEffect.translate({ y: 4 }))
      .animation({ duration: 155, curve: Curve.EaseIn })
  );
}
