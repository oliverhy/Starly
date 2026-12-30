export const CODEX_PROCESSING_LABEL: string = 'Codex 正在处理...';
export const CODEX_PROCESSING_PERIOD: number = 2800;

export class CodexProcessingDot {
  lift: number = 0;
  scaleX: number = 1;
  scaleY: number = 1;
  opacity: number = 0.53;
}

function processingMix(from: number, to: number, fraction: number): number {
  const t = Math.max(0, Math.min(1, fraction));
  return from + (to - from) * t * t * (3 - 2 * t);
}

export function codexProcessingDot(elapsed: number, index: number): CodexProcessingDot {
  const t = Math.max(0, elapsed - index * 120) % 1400 / 1400;
  const dot = new CodexProcessingDot();
  if (t < 0.18) {
    const p = t / 0.18;
    dot.lift = processingMix(0, 3, p);
    dot.scaleX = processingMix(1, 0.90, p);
    dot.scaleY = processingMix(1, 1.16, p);
    dot.opacity = processingMix(0.53, 0.95, p);
  } else if (t < 0.35) {
    const p = (t - 0.18) / 0.17;
    dot.lift = processingMix(3, 0, p);
    dot.scaleX = processingMix(0.90, 1.10, p);
    dot.scaleY = processingMix(1.16, 0.86, p);
    dot.opacity = processingMix(0.95, 0.69, p);
  } else if (t < 0.53) {
    const p = (t - 0.35) / 0.18;
    dot.scaleX = processingMix(1.10, 1, p);
    dot.scaleY = processingMix(0.86, 1, p);
    dot.opacity = processingMix(0.69, 0.53, p);
  }
  return dot;
}

export function codexProcessingSweepCenter(progress: number, width: number): number {
  // Measure the whole label including the periods. Move fully outside both
  // edges so the hold and loop seam remain solid.
  const pass = Math.max(0, Math.min(1, progress / 0.70));
  return width * (-0.38 + 1.76 * pass);
}
