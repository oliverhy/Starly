// Coordinates in the same 16 vp box as codex_log_terminal.svg.
export const TERMINAL_PERIOD_MS: number = 2480;

function phase(ms: number, start: number, duration: number): number {
  const t = Math.max(0, Math.min(1, (ms - start) / duration));
  return t * t * (3 - 2 * t);
}

function terminalLine(c: CanvasRenderingContext2D, x: number, y: number, length: number): void {
  if (length <= 0) return;
  c.beginPath();
  c.moveTo(x, y);
  c.lineTo(x + length, y);
  c.stroke();
}

export function paintCodexTerminal(c: CanvasRenderingContext2D, elapsed: number): void {
  const ms = elapsed % TERMINAL_PERIOD_MS;
  c.clearRect(0, 0, 16, 16);
  c.save();
  c.strokeStyle = '#8D8F92';
  c.lineWidth = 1;
  c.lineCap = 'round';
  c.lineJoin = 'round';
  c.beginPath();
  c.moveTo(4.25, 2.25);
  c.arcTo(13.75, 2.25, 13.75, 13.75, 2);
  c.arcTo(13.75, 13.75, 2.25, 13.75, 2);
  c.arcTo(2.25, 13.75, 2.25, 2.25, 2);
  c.arcTo(2.25, 2.25, 13.75, 2.25, 2);
  c.closePath();
  c.stroke();

  // The shell stays put. Move the bottom edge of the clip upward, so the
  // cursor disappears before the top of the prompt, not in one opacity cut.
  const output = ms >= 1040 && ms < 2140;
  const wipe = output ? phase(ms, 1880, 240) : (ms < 1040 ? phase(ms, 780, 240) : 0);
  c.beginPath();
  c.rect(4, 4, 8, 8 - 8 * wipe);
  c.clip();
  if (output) {
    terminalLine(c, 5.25, 5.75, 5.5 * phase(ms, 1040, 185));
    terminalLine(c, 5.25, 8, 3.5 * phase(ms, 1240, 145));
    terminalLine(c, 5.25, 10.25, 4.5 * phase(ms, 1400, 175));
  } else {
    const enter = ms >= 2140 ? phase(ms, 2140, 190) : 1;
    c.globalAlpha = enter;
    c.translate(0, 1.25 * (1 - enter));
    c.beginPath();
    c.moveTo(5.25, 6.5);
    c.lineTo(6.75, 8);
    c.lineTo(5.25, 9.5);
    c.stroke();
    const blink = ms % 360;
    if (ms < 720) c.globalAlpha = 1 - phase(blink, 90, 60) + phase(blink, 245, 65);
    terminalLine(c, 9, 9.5, 1.75);
  }
  c.restore();
}
