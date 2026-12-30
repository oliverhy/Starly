export class CodexSourceLine {
  number: number = 0;
  text: string = '';
  truncated: boolean = false;
  change: string = '';
}

export class CodexSourcePreview {
  lines: CodexSourceLine[] = [];
  targetLine: number = 0;
  found: boolean = false;
  hasBefore: boolean = false;
  hasAfter: boolean = false;
  unifiedDiff: boolean = false;
  error: string = '';
}

// Bounded memory even for a large file with millions of short lines.
export function makeCodexSourcePreview(text: string, requestedLine: number, name: string = ''): CodexSourcePreview {
  const preview = new CodexSourcePreview();
  // Render only a real patch attachment. A source line starting with '+' or
  // a file-change event containing a basename is not historical diff evidence.
  const intro = text.substring(0, 32768);
  preview.unifiedDiff = /\.(diff|patch)$/i.test(name) &&
    /^--- [^\n]+\r?\n\+\+\+ [^\n]+\r?\n@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@/m.test(intro);
  let oldRemaining = 0;
  let newRemaining = 0;
  const target = Math.max(1, Math.floor(requestedLine));
  preview.targetLine = target;
  const first = Math.max(1, target - 40);
  const last = target + 40;
  let start = 0;
  let number = 1;
  while (start <= text.length && number <= last) {
    const newline = text.indexOf('\n', start);
    const end = newline < 0 ? text.length : newline;
    let change = '';
    if (preview.unifiedDiff) {
      const prefix = text.substring(start, Math.min(end, start + 240));
      const header = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(prefix);
      if (header) {
        oldRemaining = Number(header[1] ?? '1');
        newRemaining = Number(header[2] ?? '1');
      } else if (prefix.startsWith('+') && newRemaining > 0) {
        change = 'add';
        newRemaining -= 1;
      } else if (prefix.startsWith('-') && oldRemaining > 0) {
        change = 'remove';
        oldRemaining -= 1;
      } else if (prefix.startsWith(' ') && oldRemaining > 0 && newRemaining > 0) {
        oldRemaining -= 1;
        newRemaining -= 1;
      } else if (!prefix.startsWith('\\')) {
        oldRemaining = 0;
        newRemaining = 0;
      }
    }
    if (number >= first) {
      const line = new CodexSourceLine();
      line.number = number;
      line.change = change;
      const raw = text.substring(start, end).replace(/\r$/, '');
      line.truncated = raw.length > 4000;
      line.text = line.truncated ? `${raw.substring(0, 4000)} …` : raw;
      preview.lines.push(line);
      if (number === target) preview.found = true;
    }
    if (newline < 0) break;
    start = newline + 1;
    number += 1;
  }
  preview.hasBefore = first > 1 && preview.lines.length > 0;
  preview.hasAfter = number > last && start <= text.length;
  return preview;
}
