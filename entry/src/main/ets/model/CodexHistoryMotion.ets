export function codexHistoryDay(timestamp: number): string {
  if (!Number.isFinite(timestamp) || timestamp <= 0) return '';
  const date = new Date(timestamp < 100000000000 ? timestamp * 1000 : timestamp);
  if (!Number.isFinite(date.getTime())) return '';
  const year = date.getFullYear() === new Date().getFullYear() ? '' : `${date.getFullYear()} 年 `;
  return `${year}${date.getMonth() + 1} 月 ${date.getDate()} 日`;
}

export function codexHistorySeam(older: number, newer: number): string {
  const day = codexHistoryDay(older);
  const next = codexHistoryDay(newer);
  return day && next && day !== next ? day : '';
}

export function codexHistoryAnchorCorrection(actualY: number, desiredY: number): number {
  if (!Number.isFinite(actualY) || !Number.isFinite(desiredY)) return 0;
  const delta = actualY - desiredY;
  return Math.abs(delta) >= 0.75 ? delta : 0;
}
