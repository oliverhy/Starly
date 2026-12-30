import { CodexSubmitMotion, islandActionLabel, islandWidth, submitConfirmed, submitEase, submitLabel,
  submitSoft, submitSpring, submitStep } from './CodexSubmitMotion';

const TAU: number = Math.PI * 2;

function tint(from: number, to: number, t: number): string {
  const r = Math.round((from >> 16) * (1 - t) + (to >> 16) * t);
  const g = Math.round(((from >> 8) & 255) * (1 - t) + ((to >> 8) & 255) * t);
  const b = Math.round((from & 255) * (1 - t) + (to & 255) * t);
  return 'rgb(' + r + ',' + g + ',' + b + ')';
}

function disk(c: CanvasRenderingContext2D, x: number, y: number, radius: number, color: string): void {
  c.fillStyle = color;
  c.beginPath();
  c.arc(x, y, radius, 0, TAU);
  c.fill();
}

function paintMark(c: CanvasRenderingContext2D, phase: string, ms: number, age: number, color: string, alpha: number): void {
  c.save();
  c.lineWidth = 1.6;
  c.lineCap = 'round';
  c.lineJoin = 'round';
  c.strokeStyle = color;
  c.beginPath();
  if (submitConfirmed(phase)) {
    const factor = 0.64 + 0.36 * submitSpring(age / 420);
    c.scale(factor, factor);
    disk(c, 0, 0, 8.75, color);
    const tick = submitSoft((age - 110) / 265);
    c.strokeStyle = '#FFFFFF';
    c.beginPath();
    c.moveTo(-4.4, 0.2);
    c.lineTo(-4.4 + 3 * Math.min(1, tick * 3), 0.2 + 2.9 * Math.min(1, tick * 3));
    if (tick > 1 / 3) c.lineTo(-1.4 + 6 * (tick * 1.5 - 0.5), 3.1 - 6.3 * (tick * 1.5 - 0.5));
    c.stroke();
  } else if (phase === 'activate') {
    const pulse = Math.min(1, (age % 1750) / 1487.5);
    c.save();
    c.globalAlpha = alpha * 0.4 * (1 - pulse);
    disk(c, 0, 0, 4.5 + pulse * 5, color);
    c.restore();
    disk(c, 0, 0, 4.5, color);
  } else if (phase.startsWith('multi:')) {
    for (let i = 0; i < 3; i++) {
      c.moveTo(-8, -4 + i * 4);
      c.lineTo(0, i * 4);
      c.lineTo(8, -4 + i * 4);
    }
    c.lineTo(8, 4);
    c.moveTo(-8, -4);
    c.lineTo(0, -8);
    c.lineTo(8, -4);
    c.stroke();
  } else if (phase === 'occupied') {
    c.rect(-8, -7, 16, 11);
    c.moveTo(0, 4); c.lineTo(0, 8); c.moveTo(-4, 8); c.lineTo(4, 8);
    c.moveTo(-2, -3); c.lineTo(-2, 0); c.moveTo(2, -3); c.lineTo(2, 0);
    c.stroke();
  } else if (phase === 'lookup') {
    c.arc(0, 0, 8, 3.66, 9.14);
    c.moveTo(-8, -7); c.lineTo(-8, -3); c.lineTo(-4, -3);
    c.moveTo(0, -4); c.lineTo(0, 0); c.lineTo(3, 2); c.stroke();
  } else if (phase === 'queued' || phase === 'accepted' || phase === 'steer') {
    const beat = 0.75 + 0.25 * submitSpring(age / 350) + 0.0175 * (1 + Math.cos(ms / 170));
    c.scale(beat, beat);
    for (let j = 0; j < 3; j++) {
      c.moveTo(-8, -6 + 4.5 * j);
      c.lineTo(j === 0 ? 5 : (j === 1 ? 0 : -3), -6 + 4.5 * j);
    }
    c.moveTo(8.5, 3.5);
    c.arc(4.3, 3.5, 4.2, 0, TAU);
    c.moveTo(4.3, 1.5);
    c.lineTo(4.3, 3.5);
    c.lineTo(5.8, 4.6);
    c.stroke();
  } else {
    c.rotate(ms * 0.00686);
    c.save();
    c.globalAlpha = alpha * 0.21;
    c.arc(0, 0, 7.4, 0, TAU);
    c.stroke();
    c.restore();
    c.beginPath();
    c.arc(0, 0, 7.4, -Math.PI / 2, 0);
    c.stroke();
    disk(c, 7.4, 0, 1.25, color);
  }
  c.restore();
}

function pill(c: CanvasRenderingContext2D, center: number, width: number, radius: number, color: string): void {
  const span = width / 2 - radius;
  c.beginPath();
  c.arc(center + span, 0, radius, -Math.PI / 2, Math.PI / 2);
  c.arc(center - span, 0, radius, Math.PI / 2, Math.PI * 1.5);
  c.closePath();
  c.fillStyle = color;
  c.fill();
}

function paintAction(c: CanvasRenderingContext2D, phase: string, label: string, age: number, opacity: number,
  pressed: number, opened: number): void {
  const multi = phase.startsWith('multi:');
  const amber = phase === 'activate' || phase === 'lookup';
  const end = islandWidth(phase) / 2 - (multi ? 42 : 7);
  const width: number = phase === 'lookup' ? 83 : phase === 'occupied' ? 76 : 94;
  const grow = submitSpring((age - 78) / 295);
  c.save();
  const alpha = opacity * Math.min(1, grow);
  if (alpha <= 0) {
    c.restore();
    return;
  }
  c.globalAlpha = alpha;
  c.translate(end - width / 2 - 12 * (1 - grow), 0);
  const scale = 0.84 + 0.16 * grow - 0.08 * pressed;
  c.scale(scale, scale);
  pill(c, 0, width, 16, amber ? '#955C10' : (phase === 'occupied' ? '#565E74' : '#61559F'));
  c.fillStyle = '#FFFFFF';
  c.font = 'normal 550 12.5vp sans-serif';
  c.textBaseline = 'middle';
  c.textAlign = 'center';
  const glyph = phase !== 'occupied' && (!multi || label === '引导插队');
  c.fillText(label, glyph ? 10 : 0, 0);
  c.strokeStyle = '#FFFFFF'; c.lineWidth = 1.5; c.lineCap = 'round'; c.lineJoin = 'round';
  if (glyph) {
    c.save();
    c.translate(20 - width / 2, 0);
    c.beginPath();
    if (phase === 'activate') {
      c.scale(1 + pressed * 0.25, 1 + pressed * 0.25);
      c.moveTo(1, -7); c.lineTo(-6, 1); c.lineTo(-1, 1); c.lineTo(-1, 7);
      c.lineTo(6, -1); c.lineTo(1, -1); c.closePath();
    } else if (phase === 'lookup') {
      c.arc(0, 0, 5, 3.5, 8.88); c.moveTo(-5, -5); c.lineTo(-5, -1); c.lineTo(-1, -1);
    } else {
      c.translate(pressed * 7, -pressed * 3);
      c.globalAlpha = alpha * (1 - pressed);
      c.moveTo(-6, 5); c.quadraticCurveTo(-6, -2, 0, -2); c.lineTo(6, -2);
      c.moveTo(2, -6); c.lineTo(6, -2); c.lineTo(2, 2);
    }
    c.stroke(); c.restore();
  }
  c.restore();
  if (multi) {
    c.save(); c.globalAlpha = alpha;
    c.translate(end + 21, 0); c.rotate(Math.PI * opened);
    disk(c, 0, 0, 15, '#E4E0F8');
    c.strokeStyle = '#61559F'; c.lineWidth = 1.65; c.lineCap = 'round';
    c.beginPath(); c.moveTo(-4, -2); c.lineTo(0, 2); c.lineTo(4, -2); c.stroke();
    c.restore();
  }
}

function paintFace(c: CanvasRenderingContext2D, phase: string, color: string, ms: number,
  age: number, opacity: number, offset: number, pressed: number, opened: number, canGuide: boolean,
  labelAlpha: number = 1): void {
  if (!phase || opacity <= 0) return;
  c.save();
  // Drawing commands are buffered on ArkUI. Reading globalAlpha back
  // before a flush can return a different frame's value (or undefined).
  c.globalAlpha = opacity;
  const label = submitLabel(phase);
  const button = islandActionLabel(phase);
  const left = button ? -islandWidth(phase) / 2 + 14 : -(label.length * 13.5 + 28) / 2;
  if (button) {
    c.save();
    paintAction(c, phase, phase.startsWith('multi:') && !canGuide ? '查看队列' : button,
      age, opacity, pressed, opened);
    c.restore();
  }
  // In the reference the label and action are siblings, not nested fades.
  c.globalAlpha = opacity * labelAlpha;
  c.translate(left + 10, offset);
  paintMark(c, phase, ms, age, color, opacity * labelAlpha);
  c.font = 'normal 500 13.5vp sans-serif';
  c.fillStyle = color;
  c.textAlign = 'left';
  c.textBaseline = 'middle';
  c.fillText(label, 18, 0);
  c.restore();
}

// A small transparent canvas stays out of the list's layout. Only its layer
// travels during the flight; the main page never receives frame updates.
export const ISLAND_WIDTH: number = 282;
export const ISLAND_HEIGHT: number = 78;

export function paintSubmitIsland(c: CanvasRenderingContext2D, motion: CodexSubmitMotion,
  ms: number, flying: boolean, pressed: number = 0, opened: number = 0, canGuide: boolean = true): void {
  c.clearRect(0, 0, ISLAND_WIDTH, ISLAND_HEIGHT);
  const enter = submitStep(ms, 310, 860);
  const arrival = submitSoft(enter);
  const rise = Math.min(1, arrival / 0.58);
  const settle = Math.max(0, (arrival - 0.58) / 0.42);
  const lift = (37 * rise - 3 * settle) / 34;
  const exit = motion.exit(ms);
  const fold = flying ? submitEase(exit, 0, 350) : 0;
  const retreat = flying ? 0 : submitEase(exit, 0, 330);
  const opacity = rise * (1 - (flying ? submitEase(exit, 485, 605) : retreat));
  if (opacity <= 0) return;
  const roll = motion.roll(ms);
  const age = motion.elapsed(ms);
  const prev = motion.previous || motion.phase;
  const curr = motion.phase;
  const green = submitConfirmed(curr);
  const color = tint(islandTone(prev, false), islandTone(curr, false), roll);
  const grow = islandActionLabel(curr) && motion.previous ? submitSpring(age / 350) : roll;
  const width = islandWidth(prev) + (islandWidth(curr) - islandWidth(prev)) * grow;
  const extra = (islandActionLabel(prev) ? 1 - grow : 0) + (islandActionLabel(curr) ? grow : 0);
  const radius = 19 - 12 * fold + 3 * extra * (1 - fold);
  const span = (width - 38 - 6 * extra) * (1 - fold) / 2;
  c.save();
  c.globalAlpha = opacity;
  c.translate(ISLAND_WIDTH / 2, ISLAND_HEIGHT / 2 + 34 * (1 - lift) + retreat * 9);
  const scale = 0.74 + 0.285 * rise - 0.025 * settle - 0.13 * retreat;
  c.scale(scale, scale);
  c.beginPath();
  c.arc(span, 0, radius, -Math.PI / 2, Math.PI / 2);
  c.arc(-span, 0, radius, Math.PI / 2, 1.5 * Math.PI);
  c.closePath();
  c.save();
  c.shadowColor = green ? 'rgba(22,118,83,0.14)' : 'rgba(97,85,159,0.15)';
  c.shadowBlur = 11;
  c.shadowOffsetY = 5;
  c.fillStyle = tint(islandTone(prev, true), islandTone(curr, true), roll);
  c.fill();
  c.restore();
  c.strokeStyle = color;
  c.globalAlpha = opacity * 0.17;
  c.lineWidth = 1;
  c.stroke();
  c.globalAlpha = opacity;
  const bead = submitEase(exit, 110, 355);
  if (flying && bead > 0) {
    c.save();
    c.globalAlpha = opacity * bead;
    c.fillStyle = '#167653';
    c.fill();
    c.restore();
  }
  const face = 1 - submitEase(exit, 0, 176);
  if (face <= 0) {
    c.restore();
    return;
  }
  c.clip();
  c.globalAlpha = opacity * face;
  c.scale(1 - fold * 0.42, 1 - fold * 0.42);
  const alpha = opacity * face;
  const out = submitSoft(age / 225);
  const incoming = motion.previous ? submitSoft((age - 16) / 292) : submitSoft((ms - 332) / 310);
  paintFace(c, motion.previous, color, ms, ms, alpha * (1 - out),
    -19 * out, pressed, opened, canGuide);
  paintFace(c, motion.phase, color, ms, age, alpha,
    (motion.previous ? 20 : 5) * (1 - incoming), pressed, opened, canGuide, incoming);
  c.restore();
}

function islandTone(phase: string, bg: boolean): number {
  if (submitConfirmed(phase)) return bg ? 0xEFF9F5 : 0x167653;
  if (phase === 'activate' || phase === 'lookup' || phase === 'waking' || phase === 'checking') {
    return bg ? 0xFFF6E4 : 0x915913;
  }
  if (phase === 'occupied') return bg ? 0xF3F5FB : 0x5D6479;
  return bg ? 0xF3F1FC : 0x61559F;
}
