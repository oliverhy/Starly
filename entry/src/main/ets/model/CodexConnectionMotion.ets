// Size and keyframe timing from the approved Starly header prototype.
export const CODEX_CONNECTION_PILL_WIDTH: number = 108;
export const CODEX_CONNECTION_PILL_HEIGHT: number = 36;
export const CODEX_CONNECTION_GLYPH_SIZE: number = 16;
export const CODEX_CONNECTION_LABEL_SIZE: number = 12;
export const CODEX_CONNECTION_PILL_PADDING: number = 11;
export const CODEX_CONNECTION_LABEL_GAP: number = 6;
export const CODEX_CONNECTION_CANVAS_INSET: number = 4;
export const CODEX_CONNECTION_CANVAS_SIZE: number = CODEX_CONNECTION_GLYPH_SIZE + 2 * CODEX_CONNECTION_CANVAS_INSET;

export class CodexConnectionMotion {
  readonly kind: string;
  readonly period: number;
  readonly phaseOffset: number;
  readonly lightInk: string;
  readonly darkInk: string;
  readonly symbol: string;
  readonly hint: string;

  constructor(kind: string, period: number, phaseOffset: number, lightInk: string,
    darkInk: string, symbol: string, hint: string) {
    this.kind = kind;
    this.period = period;
    this.phaseOffset = phaseOffset;
    this.lightInk = lightInk;
    this.darkInk = darkInk;
    this.symbol = symbol;
    this.hint = hint;
  }
}

const LAN = new CodexConnectionMotion('lan', 2650, 400, '#14774F', '#68DCB1', '',
  '手机通过局域网直连电脑。');
const WAN = new CodexConnectionMotion('wan', 3800, 650, '#14774F', '#68DCB1', '',
  '手机通过公网中继连接电脑。');
const SWITCHING = new CodexConnectionMotion('switching', 1500, 140, '#716093', '#BDA8EC', '•',
  '正在尝试切换连接通道。');
const PC_OFF = new CodexConnectionMotion('pc-off', 4250, 720, '#69778D', '#AAB7CC', '',
  '当前电脑离线。');
const RELAY_OFF = new CodexConnectionMotion('relay-off', 4100, 840, '#B42318', '#FF9894', '',
  '手机尚未连上公网中继。');
const UNPAIRED = new CodexConnectionMotion('unpaired', 4900, 1120, '#69778D', '#AAB7CC', '•',
  '尚未配对电脑。');
const WAN_UNPAIRED = new CodexConnectionMotion('unpaired', 4900, 1120, '#B54708', '#FFB679', '•',
  '只有局域网配对。请连接电脑所在 Wi-Fi，打开连接电脑补齐公网配对。');
const TIMEOUT = new CodexConnectionMotion('timeout', 4400, 550, '#B54708', '#FFB679', '!',
  '没有在规定时间内收到响应。');
const AUTH = new CodexConnectionMotion('auth', 5000, 230, '#B42318', '#FF9894', '!',
  '连接未通过身份验证。');
const FAILED = new CodexConnectionMotion('failed', 4700, 620, '#B42318', '#FF9894', '!',
  '当前连接已中断，尚未恢复。');

export function codexConnectionMotion(label: string): CodexConnectionMotion {
  switch (label) {
    case '局域网在线': return LAN;
    case '公网在线': return WAN;
    case '正在切换': return SWITCHING;
    case '电脑离线': return PC_OFF;
    case '中继未连接': return RELAY_OFF;
    case '公网未配对': return WAN_UNPAIRED;
    case '连接超时': return TIMEOUT;
    case '认证失败': return AUTH;
    case '连接中断': return FAILED;
    default: return UNPAIRED;
  }
}

export class CodexConnectionFrame {
  x: number = 0;
  y: number = 0;
  scaleX: number = 1;
  scaleY: number = 1;
  alpha: number = 0;
  rotation: number = 0;
  trailScale: number = 1;
  trailAlpha: number = 0;

  reset(): void {
    this.x = 0;
    this.y = 0;
    this.scaleX = 1;
    this.scaleY = 1;
    this.alpha = 0;
    this.rotation = 0;
    this.trailScale = 1;
    this.trailAlpha = 0;
  }
}

class KeyframeEase {
  readonly x1: number;
  readonly y1: number;
  readonly x2: number;
  readonly y2: number;

  constructor(x1: number, y1: number, x2: number, y2: number) {
    this.x1 = x1;
    this.y1 = y1;
    this.x2 = x2;
    this.y2 = y2;
  }
}

const EASE_IN_OUT = new KeyframeEase(.42, 0, .58, 1);
const EASE_PING = new KeyframeEase(.2, .6, .28, 1);
const EASE_SWITCH = new KeyframeEase(.42, 0, .35, 1);
const EASE_CLOCK = new KeyframeEase(.25, .62, .37, 1);
const EASE_BREAK = new KeyframeEase(.2, .57, .37, 1);
const AUTH_TIMES: number[] = [0, .05, .10, .16, .20, .24];
const AUTH_WIDTHS: number[] = [1, 1.18, .91, 1.18, .91, 1];
const AUTH_HEIGHTS: number[] = [1, 1.24, .92, 1.24, .92, 1];

function bezierPoint(t: number, a: number, b: number): number {
  const r = 1 - t;
  return 3 * r * r * t * a + 3 * r * t * t * b + t * t * t;
}

function ease(t: number, start: number, end: number, curve: KeyframeEase): number {
  if (t <= start) return 0;
  if (t >= end) return 1;
  const x = (t - start) / (end - start);
  let low = 0;
  let high = 1;
  for (let i = 0; i < 12; i++) {
    const middle = (low + high) / 2;
    if (bezierPoint(middle, curve.x1, curve.x2) < x) low = middle;
    else high = middle;
  }
  return bezierPoint((low + high) / 2, curve.y1, curve.y2);
}

function mix(a: number, b: number, phase: number): number {
  return a + (b - a) * phase;
}

export function codexConnectionFrame(spec: CodexConnectionMotion, progress: number, motion: boolean,
  frame: CodexConnectionFrame = new CodexConnectionFrame()): CodexConnectionFrame {
  frame.reset();
  if (!motion) return frame;
  // A negative CSS initial animation delay advances the phase of each track.
  const t = (Math.max(0, Math.min(1, progress)) + spec.phaseOffset / spec.period) % 1;
  if (spec.kind === 'lan') {
    const ping = ease(t, 0, .67, EASE_PING);
    frame.scaleX = mix(.60, 2.33, ping);
    frame.scaleY = frame.scaleX;
    frame.alpha = mix(.61, 0, ping);
  } else if (spec.kind === 'wan') {
    frame.rotation = mix(-26, 334, t);
    frame.alpha = t <= .52 ? mix(.40, .78, t / .52) : mix(.78, .40, (t - .52) / .48);
  } else if (spec.kind === 'switching') {
    const travel = t < .45 ? ease(t, 0, .45, EASE_SWITCH) : 1 - ease(t, .55, 1, EASE_SWITCH);
    const part = t < .5 ? t : t - .5;
    const trace = part <= .25 ? ease(part, 0, .25, EASE_IN_OUT) : 1 - ease(part, .25, .5, EASE_IN_OUT);
    frame.x = mix(-3, 3, travel);
    frame.scaleX = mix(.88, 1.14, travel);
    frame.scaleY = frame.scaleX;
    frame.trailScale = mix(.35, 1.30, trace);
    frame.trailAlpha = .30 * trace;
  } else if (spec.kind === 'pc-off' || spec.kind === 'unpaired') {
    const peak = spec.kind === 'pc-off' ? .50 : .54;
    const breath = t <= peak ? ease(t, 0, peak, EASE_IN_OUT) : 1 - ease(t, peak, 1, EASE_IN_OUT);
    frame.scaleX = spec.kind === 'pc-off' ? mix(.75, 1.75, breath) : mix(.64, 1.16, breath);
    frame.scaleY = frame.scaleX;
    frame.alpha = spec.kind === 'pc-off' ? mix(.10, .32, breath) : mix(.14, .59, breath);
  } else if (spec.kind === 'relay-off') {
    const segment = t <= .48 ? ease(t, 0, .48, EASE_IN_OUT) :
      (t <= .76 ? ease(t, .48, .76, EASE_IN_OUT) : ease(t, .76, 1, EASE_IN_OUT));
    frame.x = t <= .48 ? mix(0, 5, segment) : (t <= .76 ? mix(5, 4, segment) : mix(4, 0, segment));
    frame.y = t <= .48 ? mix(0, -3, segment) : (t <= .76 ? mix(-3, -2, segment) : mix(-2, 0, segment));
    frame.scaleX = t <= .48 ? mix(.65, 1, segment) :
      (t <= .76 ? mix(1, .82, segment) : mix(.82, .65, segment));
    frame.scaleY = frame.scaleX;
    frame.alpha = t <= .48 ? mix(.04, .51, segment) :
      (t <= .76 ? mix(.51, .06, segment) : mix(.06, .04, segment));
    frame.rotation = -46;
  } else if (spec.kind === 'timeout') {
    const tick = t <= .51 ? ease(t, 0, .51, EASE_CLOCK) : ease(t, .51, .77, EASE_CLOCK);
    frame.rotation = t <= .51 ? mix(-105, 150, tick) : mix(150, 191, tick);
    frame.alpha = t <= .51 ? mix(.18, .70, tick) : mix(.70, 0, tick);
  } else if (spec.kind === 'auth') {
    if (t >= .24) return frame;
    for (let i = 1; i < AUTH_TIMES.length; i++) {
      if (t > AUTH_TIMES[i]) continue;
      const beat = ease(t, AUTH_TIMES[i - 1], AUTH_TIMES[i], EASE_IN_OUT);
      frame.scaleX = mix(AUTH_WIDTHS[i - 1], AUTH_WIDTHS[i], beat);
      frame.scaleY = mix(AUTH_HEIGHTS[i - 1], AUTH_HEIGHTS[i], beat);
      break;
    }
  } else if (spec.kind === 'failed') {
    if (t <= .17) {
      const start = ease(t, 0, .17, EASE_BREAK);
      frame.x = start;
      frame.scaleX = mix(.79, 1, start);
      frame.alpha = .63 * start;
    } else if (t <= .59) {
      const scatter = ease(t, .17, .59, EASE_BREAK);
      frame.x = mix(1, 3, scatter);
      frame.scaleX = mix(1, 1.16, scatter);
      frame.alpha = mix(.63, 0, scatter);
    } else {
      const settle = ease(t, .86, 1, EASE_BREAK);
      frame.x = mix(3, 0, settle);
      frame.scaleX = mix(1.16, .79, settle);
    }
    frame.scaleY = frame.scaleX;
  }
  return frame;
}
