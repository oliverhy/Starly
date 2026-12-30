// Deliberately render a safe Markdown subset as native text, never as HTML.
import { CodexInlineRange, CodexResource, isPendingCodexBrowserCaption } from './CodexModels';

export class CodexMarkdownBlock {
  kind: string = 'paragraph';
  text: string = '';
  marker: string = '';
  language: string = '';
  level: number = 0;
  key: string = '';
  offset: number = -1;
  resourceIndex: number = -1;
  imageIndex: number = -1;
  tableRows: CodexMarkdownTableRow[] = [];
  tableWidth: number = 0;
}

export class CodexMarkdownSpan {
  text: string = '';
  kind: string = 'plain';
  resourceIndex: number = -1;
}

export class CodexMarkdownLayout {
  blocks: CodexMarkdownBlock[] = [];
  consumedResources: number[] = [];
  consumedImages: number[] = [];
}

export class CodexMarkdownTableRow {
  cells: string[] = [];
  spans: CodexMarkdownSpan[][] = [];
  header: boolean = false;
  key: string = '';
}

function tableCells(line: string, row?: CodexMarkdownTableRow, offset: number = -1,
  resources: CodexResource[] = []): string[] {
  let value = line.trim();
  const left = line.length - line.trimStart().length + (value.startsWith('|') ? 1 : 0);
  if (value.startsWith('|')) value = value.substring(1);
  if (value.endsWith('|') && !value.endsWith('\\|')) value = value.substring(0, value.length - 1);
  const cells: string[] = [];
  let cellStart = 0;
  const commit = (end: number): void => {
    const raw = value.substring(cellStart, end);
    const trimmed = raw.trim();
    cells.push(trimmed.replace(/\\\|/g, '|'));
    if (row !== undefined) {
      // Offsets count original UTF-16 code units, including escaped pipes.
      const at = offset < 0 ? -1 : offset + left + cellStart + raw.length - raw.trimStart().length;
      const parts = parseCodexInline(trimmed, at, resources);
      parts.forEach((part: CodexMarkdownSpan): void => { part.text = part.text.replace(/\\\|/g, '|'); });
      row.spans.push(parts);
    }
    cellStart = end + 1;
  };
  let inlineTicks = 0;
  for (let i = 0; i < value.length; i += 1) {
    if (value.charAt(i) === '\\' && value.charAt(i + 1) === '|') {
      i += 1;
    } else if (value.charAt(i) === '`') {
      const start = i;
      while (i + 1 < value.length && value.charAt(i + 1) === '`') i += 1;
      const length = i - start + 1;
      if (inlineTicks === length) inlineTicks = 0;
      else if (inlineTicks === 0 && value.indexOf('`'.repeat(length), i + 1) >= 0) inlineTicks = length;
    } else if (value.charAt(i) === '|' && inlineTicks === 0) {
      commit(i);
    }
  }
  commit(value.length);
  return cells;
}

function isTableSeparator(line: string): boolean {
  const cells = tableCells(line);
  return cells.length > 1 && cells.every((cell: string): boolean => /^:?-{3,}:?$/.test(cell));
}

export function parseCodexTable(source: string, offset: number = -1,
  resources: CodexResource[] = []): CodexMarkdownTableRow[] {
  const lines = source.split('\n');
  const rows: CodexMarkdownTableRow[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    const lineOffset = offset;
    if (offset >= 0) offset += lines[i].length + 1;
    if (i === 1 && isTableSeparator(lines[i])) continue;
    const row = new CodexMarkdownTableRow();
    row.cells = tableCells(lines[i], row, lineOffset, resources);
    row.header = rows.length === 0;
    row.key = `row-${i}`;
    rows.push(row);
  }
  return rows;
}

export function codexTableWidth(source: string): number {
  const rows = parseCodexTable(source);
  let columns = 1;
  rows.forEach((row: CodexMarkdownTableRow): void => { columns = Math.max(columns, row.cells.length); });
  return Math.min(columns, 20) * 128;
}

function codexMarkdownKey(index: number, value: string): string {
  let hash = 2166136261;
  for (let i = 0; i < value.length; i += 1) {
    hash = Math.imul(hash ^ value.charCodeAt(i), 16777619);
  }
  return `${index}-${hash >>> 0}`;
}

// A resource can be referenced twice, or be replaced in place when the
// Bridge supplies its preview. Keep paths and URLs out of the ArkUI key.
export function codexMarkdownResourceKey(resource: CodexResource, index: number): string {
  return codexMarkdownKey(index, JSON.stringify(resource));
}

function makeBlock(kind: string, text: string, index: number, marker: string = '',
  language: string = '', level: number = 0, offset: number = -1): CodexMarkdownBlock {
  const block = new CodexMarkdownBlock();
  block.kind = kind;
  block.text = text;
  block.marker = marker;
  block.language = language;
  block.level = level;
  block.offset = offset;
  block.key = codexMarkdownKey(index, `${kind}\n${level}\n${marker}\n${language}\n${text}`);
  return block;
}

// The live checkpoint, annotation filter and full renderer must agree on
// where a list or a code example starts and ends.
const CODEX_FENCE_OPEN = /^\s{0,3}(`{3,}|~{3,})([^\n]*)$/;
const CODEX_FENCE_CLOSE = /^\s{0,3}(`{3,}|~{3,})\s*$/;
const CODEX_LIST_ITEM = /^(\s*)([-+*]|\d+[.)])\s+(.+)$/;

export function parseCodexMarkdown(source: string, resources: CodexResource[] = []): CodexMarkdownBlock[] {
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  const offsets: number[] = [];
  let nextOffset = 0;
  lines.forEach((line: string): void => {
    offsets.push(nextOffset);
    nextOffset += line.length + 1;
  });
  const blocks: CodexMarkdownBlock[] = [];
  let paragraph: string[] = [];
  let paragraphOffset = -1;
  let fence = '';
  let fenceLength = 0;
  let language = '';
  let code: string[] = [];
  const listIndents: number[] = [];

  const flushParagraph = (): void => {
    if (paragraph.length > 0) {
      blocks.push(makeBlock('paragraph', paragraph.join('\n'), blocks.length, '', '', 0, paragraphOffset));
      paragraph = [];
      paragraphOffset = -1;
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (fence.length > 0) {
      const closing = line.match(CODEX_FENCE_CLOSE);
      if (closing && closing[1].charAt(0) === fence && closing[1].length >= fenceLength) {
        blocks.push(makeBlock('code', code.join('\n'), blocks.length, '', language));
        code = [];
        fence = '';
        fenceLength = 0;
        language = '';
      } else {
        code.push(line);
      }
      continue;
    }
    const opening = line.match(CODEX_FENCE_OPEN);
    if (opening) {
      flushParagraph();
      listIndents.length = 0;
      fence = opening[1].charAt(0);
      fenceLength = opening[1].length;
      language = opening[2].trim().split(/\s+/)[0].substring(0, 30);
      continue;
    }
    if (line.trim().length === 0) {
      flushParagraph();
      continue;
    }
    if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      flushParagraph();
      listIndents.length = 0;
      const table: string[] = [line, lines[i + 1]];
      i += 1;
      while (i + 1 < lines.length && lines[i + 1].trim().length > 0 &&
        lines[i + 1].includes('|')) {
        i += 1;
        table.push(lines[i]);
      }
      // Avoid unbounded horizontal layouts; keep exceptionally wide tables as
      // selectable source text instead of silently dropping columns.
      const tooWide = table.some((row: string): boolean => tableCells(row).length > 20);
      const block = makeBlock(tooWide ? 'paragraph' : 'table', table.join('\n'), blocks.length,
        '', '', 0, offsets[i - table.length + 1]);
      if (!tooWide) {
        block.tableRows = parseCodexTable(block.text, block.offset, resources);
        block.tableRows.forEach((row: CodexMarkdownTableRow): void => {
          block.tableWidth = Math.max(block.tableWidth, row.cells.length * 128);
        });
      }
      blocks.push(block);
      continue;
    }
    const heading = line.match(/^\s{0,3}(#{1,6})\s+(.+)$/);
    if (heading) {
      flushParagraph();
      listIndents.length = 0;
      blocks.push(makeBlock('heading', heading[2], blocks.length, '', '', heading[1].length,
        offsets[i] + line.length - heading[2].length));
      continue;
    }
    if (paragraph.length === 1 && /^ {0,3}(?:=+|-+)\s*$/.test(line)) {
      const level = line.trim().startsWith('=') ? 1 : 2;
      blocks.push(makeBlock('heading', paragraph[0], blocks.length, '', '', level, paragraphOffset));
      paragraph = [];
      paragraphOffset = -1;
      continue;
    }
    const list = line.match(CODEX_LIST_ITEM);
    if (list) {
      flushParagraph();
      const indent = list[1].length;
      while (listIndents.length > 0 && listIndents[listIndents.length - 1] >= indent) listIndents.pop();
      listIndents.push(indent);
      const task = list[3].match(/^\[([ xX])\]\s+(.+)$/);
      const marker = task ? (task[1] === ' ' ? '☐' : '☑') : (/^\d/.test(list[2]) ? list[2] : '•');
      const body = task ? task[2] : list[3];
      blocks.push(makeBlock('list', body, blocks.length, marker, '',
        Math.min(3, Math.floor(list[1].length / 2)), offsets[i] + line.length - body.length));
      continue;
    }
    const quote = line.match(/^\s{0,3}>\s?(.*)$/);
    if (quote) {
      flushParagraph();
      listIndents.length = 0;
      blocks.push(makeBlock('quote', quote[1], blocks.length, '', '', 0,
        offsets[i] + line.length - quote[1].length));
      continue;
    }
    if (/^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      flushParagraph();
      listIndents.length = 0;
      blocks.push(makeBlock('divider', '', blocks.length));
      continue;
    }
    const continuation = line.match(/^([ \t]+)(\S.*)$/);
    if (continuation && listIndents.length > 0) {
      const indent = continuation[1].length;
      while (listIndents.length > 0 && indent < listIndents[listIndents.length - 1] + 2) listIndents.pop();
      if (listIndents.length > 0) {
        flushParagraph();
        const parent = listIndents[listIndents.length - 1];
        blocks.push(makeBlock('listContinuation', continuation[2], blocks.length, '', '',
          Math.min(3, Math.floor(parent / 2)), offsets[i] + indent));
        continue;
      }
    }
    listIndents.length = 0;
    if (paragraph.length === 0) paragraphOffset = offsets[i];
    paragraph.push(line);
  }
  flushParagraph();
  if (fence.length > 0) {
    // Streaming output may not have delivered the closing fence yet.
    blocks.push(makeBlock('code', code.join('\n'), blocks.length, '', language));
  }
  return blocks;
}

function parseCodexInlineStyles(source: string): CodexMarkdownSpan[] {
  // Interactive desktop-only visualizations cannot be executed in a chat.
  source = source.replace(/::codex-inline-vis\{[^}]+\}/g, '可视化内容请在电脑端查看');
  const spans: CodexMarkdownSpan[] = [];
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|~~[^~\n]+~~|\*[^*\n]+\*|_[^_\n]+_)/g;
  let offset = 0;
  let match: RegExpExecArray | null = pattern.exec(source);
  while (match !== null) {
    if (match[0].startsWith('_')) {
      // An underscore inside an identifier (for example foo_bar_baz) is not
      // an emphasis delimiter. Do not consume its characters or styling.
      const before = match.index > 0 ? source.charAt(match.index - 1) : '';
      const afterIndex = match.index + match[0].length;
      const after = afterIndex < source.length ? source.charAt(afterIndex) : '';
      const inside = match[0].slice(1, -1);
      if ((before.length > 0 && /[A-Za-z0-9_\\]/.test(before)) ||
        (after.length > 0 && /[A-Za-z0-9_]/.test(after)) || inside.trim() !== inside) {
        match = pattern.exec(source);
        continue;
      }
    }
    if (match.index > offset) {
      const plain = new CodexMarkdownSpan();
      plain.text = source.substring(offset, match.index);
      spans.push(plain);
    }
    const styled = new CodexMarkdownSpan();
    styled.kind = match[0].startsWith('`') ? 'code' :
      (match[0].startsWith('**') ? 'bold' : (match[0].startsWith('~~') ? 'strike' : 'italic'));
    styled.text = styled.kind === 'code' || styled.kind === 'italic' ?
      match[0].slice(1, -1) : match[0].slice(2, -2);
    spans.push(styled);
    offset = match.index + match[0].length;
    match = pattern.exec(source);
  }
  if (offset < source.length || spans.length === 0) {
    const plain = new CodexMarkdownSpan();
    plain.text = source.substring(offset);
    spans.push(plain);
  }
  return spans;
}

// This is a presentation-only conversion. Keep the original message for
// history, deduplication and future protocol versions; unknown/malformed data
// remains visible rather than being silently discarded.
export function formatCodexSystemReply(role: string, source: string): string {
  const open = '<send_user_message_question_reply>';
  const close = '</send_user_message_question_reply>';
  if (role !== 'user') return source;
  const wrapped = source.trim();
  if (!wrapped.startsWith(open) || !wrapped.endsWith(close)) return source;
  try {
    const value: Object = JSON.parse(wrapped.substring(open.length, wrapped.length - close.length)) as Object;
    if (!Array.isArray(value) || value.length === 0 || value.length > 50) return source;
    const answers: string[] = [];
    for (let index = 0; index < value.length; index += 1) {
      const raw: Object = value[index] as Object;
      if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) return source;
      const item = raw as Record<string, Object>;
      if (typeof item['questionItemId'] !== 'string' || typeof item['answer'] !== 'string') return source;
      const answer = String(item['answer']).trim();
      if (answer.length === 0) return source;
      answers.push(answer);
    }
    return answers.length === 1 ? answers[0] :
      answers.map((answer: string, index: number): string => `${index + 1}. ${answer}`).join('\n');
  } catch (_error) {
    return source;
  }
}

class CodexAnnotationRange {
  start: number = 0;
  end: number = 0;
}

export class CodexMarkdownPresentation {
  source: string = '';
  inlineResources: CodexResource[] = [];
}

function codexAnnotationRanges(source: string): CodexAnnotationRange[] {
  const ranges: CodexAnnotationRange[] = [];
  const tokens = /(`+)|:codex-annotation\{[ \t]*index="[1-9]\d*"(?:[ \t]+id="[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")?[ \t]*\}/g;
  const ticks = /`+/g;
  let fence = '';
  let fenceLength = 0;
  let offset = 0;
  source.split('\n').forEach((line: string): void => {
    const lineStart = offset;
    offset += line.length + 1;
    if (fence.length > 0) {
      const close = line.match(CODEX_FENCE_CLOSE);
      if (close && close[1].charAt(0) === fence && close[1].length >= fenceLength) {
        fence = '';
        fenceLength = 0;
      }
      return;
    }
    const open = line.match(CODEX_FENCE_OPEN);
    if (open) {
      fence = open[1].charAt(0);
      fenceLength = open[1].length;
      return;
    }
    if (!line.includes(':codex-annotation{') || /^(?: {4}|\t)/.test(line)) return;
    tokens.lastIndex = 0;
    let token = tokens.exec(line);
    while (token !== null) {
      const start = token.index;
      const end = tokens.lastIndex;
      const before = start > 0 ? line.charAt(start - 1) : '';
      if (token[1]) {
        if (before !== '\\') {
          ticks.lastIndex = end;
          let closing = ticks.exec(line);
          while (closing !== null && closing[0].length !== token[1].length) closing = ticks.exec(line);
          if (closing !== null) tokens.lastIndex = ticks.lastIndex;
        }
      } else if (before === '' || !/[A-Za-z0-9_:/\\-]/.test(before)) {
        const range = new CodexAnnotationRange();
        // Drop the separating space too when metadata ends the display line.
        let displayStart = start;
        if (line.substring(end).trim().length === 0) {
          while (displayStart > 0 && /[ \t]/.test(line.charAt(displayStart - 1))) displayStart -= 1;
        }
        range.start = lineStart + displayStart;
        range.end = lineStart + end;
        ranges.push(range);
      }
      token = tokens.exec(line);
    }
  });
  return ranges;
}

// Keep the original prompt intact for queue identity and history matching.
// Only shorten a complete, generated attachment footer in the phone view.
function phoneAttachmentText(source: string): string {
  const marker = '[Starly 手机附件 · 本机路径，仅作资料]';
  const start = source.lastIndexOf(marker);
  if (start < 0 || (start > 0 && source[start - 1] !== '\n')) return source;
  const lines = source.slice(start + marker.length).trim().split(/\r?\n/);
  const names: string[] = [];
  let videoDir = '';
  for (const line of lines) {
    if (videoDir && line === '视频抽帧预览：' + videoDir + 'frames.jpg') {
      videoDir = '';
      continue;
    }
    const match = line.match(/^(.+[\\/]phone_attachments[\\/][0-9a-f]{20}-[0-9a-f]{32}[\\/])file-([^\\/]+)$/);
    if (!match) return source;
    names.push(match[2]);
    videoDir = match[1];
  }
  return source.slice(0, start) + '附件：' + names.join('、');
}

export function prepareCodexMarkdownPresentation(role: string, source: string,
  resources: CodexResource[] = []): CodexMarkdownPresentation {
  const result = new CodexMarkdownPresentation();
  result.source = formatCodexSystemReply(role, source);
  if (role === 'user' && result.source === source) result.source = phoneAttachmentText(source);
  // Converted replies are not offset-compatible with the original JSON.
  result.inlineResources = result.source === source ? resources : [];
  if (role !== 'assistant' || !source.includes(':codex-annotation{')) return result;
  // The Bridge's resource offsets use UTF-16 units after normalizing newlines.
  const normalized = source.replace(/\r\n?/g, '\n');
  const removed = codexAnnotationRanges(normalized);
  if (removed.length === 0) return result;
  const text: string[] = [];
  let cursor = 0;
  removed.forEach((range: CodexAnnotationRange): void => {
    text.push(normalized.substring(cursor, range.start));
    cursor = range.end;
  });
  text.push(normalized.substring(cursor));
  result.source = text.join('');
  // Keep resource indices and originals intact; remap only the rendering offsets.
  result.inlineResources = resources.map((resource: CodexResource): CodexResource => {
    const projected = new CodexResource();
    projected.kind = resource.kind;
    resource.inlineRanges.forEach((range: CodexInlineRange): void => {
      let shift = 0;
      for (let i = 0; i < removed.length; i += 1) {
        const span = removed[i];
        if (span.end <= range.start) shift += span.end - span.start;
        else if (span.start < range.start + range.length) return;
        else break;
      }
      const projectedRange = new CodexInlineRange();
      projectedRange.start = range.start - shift;
      projectedRange.length = range.length;
      projectedRange.kind = range.kind;
      projectedRange.imageIndex = range.imageIndex;
      projected.inlineRanges.push(projectedRange);
    });
    return projected;
  });
  return result;
}

export function formatCodexMessageForDisplay(role: string, source: string): string {
  return prepareCodexMarkdownPresentation(role, source).source;
}

// A directive can span many network frames. Hold only a possible metadata
// suffix while work is active; never edit the source, history or code examples.
export function visibleCodexStreamText(source: string): string {
  if (isPendingCodexBrowserCaption(source)) return '';
  const start = source.lastIndexOf(':');
  if (start < 0 || source.length - start > 160 ||
    (start > 0 && /[A-Za-z0-9_:/\\-]/.test(source.charAt(start - 1)))) return source;
  const tail = source.substring(start);
  const marker = ':codex-annotation{';
  if (!marker.startsWith(tail)) {
    if (!tail.startsWith(marker)) return source;
    const fields = tail.substring(marker.length).trimStart();
    if (!'index="'.startsWith(fields) &&
      !/^index="[1-9]\d*(?:"(?:[ \t]+(?:i|id|id=|id="[0-9a-fA-F-]{0,36}"?)?)?[ \t]*)?$/.test(fields)) return source;
  }
  const prefix = source.substring(0, start);
  const line = prefix.substring(prefix.lastIndexOf('\n') + 1);
  // A literal inside a still-open inline code span is not a directive.
  let tickLength = 0;
  for (const ticks of line.match(/`+/g) ?? []) {
    if (!tickLength) tickLength = ticks.length;
    else if (ticks.length === tickLength) tickLength = 0;
  }
  if (tickLength) return source;
  const probe = prefix + ':codex-annotation{index="1"}';
  const ranges = codexAnnotationRanges(probe);
  const last = ranges[ranges.length - 1];
  return last && last.end === probe.length ? prefix.substring(0, last.start) : source;
}

// A blank line is a safe checkpoint only outside fences and continuing lists.
// Leave ambiguous/incomplete Markdown in the suffix until more text arrives.
function codexMarkdownCheckpoint(source: string): number {
  let end = 0;
  let fence = '';
  let fenceLength = 0;
  let inList = false;
  let start = 0;
  let newline = source.indexOf('\n');
  while (newline >= 0) {
    const rawLine = source.substring(start, newline);
    // A metadata-only line is blank for the parser and cannot end a list.
    // Keep the checkpoint in the original wire coordinates.
    const line = !fence && rawLine.includes(':codex-annotation{') ?
      formatCodexMessageForDisplay('assistant', rawLine) : rawLine;
    if (fence) {
      const close = line.match(CODEX_FENCE_CLOSE);
      if (close && close[1].charAt(0) === fence && close[1].length >= fenceLength) fence = '';
    } else {
      const open = line.match(CODEX_FENCE_OPEN);
      if (open) {
        fence = open[1].charAt(0);
        fenceLength = open[1].length;
        inList = false;
      } else if (line.trim().length === 0) {
        if (!inList) end = newline + 1;
      } else if (CODEX_LIST_ITEM.test(line)) {
        inList = true;
      } else if (!/^\s/.test(line)) {
        inList = false;
      }
    }
    start = newline + 1;
    newline = source.indexOf('\n', start);
  }
  return end;
}

// Per-view cache for text-only assistant output. Resource-bearing messages
// still go through the full renderer so all Bridge offsets remain authoritative.
export class CodexMarkdownStream {
  private previous: string = '';
  private prefix: CodexMarkdownBlock[] = [];
  private inputOffset: number = 0;
  private displayOffset: number = 0;

  render(source: string): CodexMarkdownBlock[] {
    const normalized = source.replace(/\r\n?/g, '\n');
    if (!normalized.startsWith(this.previous)) {
      this.prefix = [];
      this.inputOffset = 0;
      this.displayOffset = 0;
    }
    this.previous = normalized;
    const suffix = normalized.substring(this.inputOffset);
    const end = codexMarkdownCheckpoint(suffix);
    if (end > 0) {
      const stable = formatCodexMessageForDisplay('assistant', suffix.substring(0, end));
      this.prefix.push(...this.parseAtTail(stable));
      this.inputOffset += end;
      this.displayOffset += stable.length;
    }
    const live = formatCodexMessageForDisplay('assistant', normalized.substring(this.inputOffset));
    return [...this.prefix, ...this.parseAtTail(live)];
  }

  private parseAtTail(source: string): CodexMarkdownBlock[] {
    return parseCodexMarkdown(source).map((block: CodexMarkdownBlock, index: number): CodexMarkdownBlock => {
      block.key = (this.prefix.length + index) + block.key.substring(block.key.indexOf('-'));
      if (block.offset >= 0) block.offset += this.displayOffset;
      return block;
    });
  }
}

export function parseCodexInline(source: string, offset: number = -1,
  resources: CodexResource[] = []): CodexMarkdownSpan[] {
  if (offset < 0 || resources.length === 0) return parseCodexInlineStyles(source);
  const ranges: CodexMarkdownSpanRange[] = [];
  resources.forEach((resource: CodexResource, resourceIndex: number): void => {
    resource.inlineRanges.forEach((range: CodexInlineRange): void => {
      if (range.kind === 'link' && range.start >= offset &&
        range.start + range.length <= offset + source.length) {
        const item = new CodexMarkdownSpanRange();
        item.start = range.start - offset;
        item.length = range.length;
        item.resourceIndex = resourceIndex;
        ranges.push(item);
      }
    });
  });
  ranges.sort((a: CodexMarkdownSpanRange, b: CodexMarkdownSpanRange): number => a.start - b.start);
  const spans: CodexMarkdownSpan[] = [];
  let cursor = 0;
  ranges.forEach((range: CodexMarkdownSpanRange): void => {
    if (range.start < cursor || range.length <= 0) return;
    if (range.start > cursor) spans.push(...parseCodexInlineStyles(source.substring(cursor, range.start)));
    const linked = new CodexMarkdownSpan();
    linked.text = source.substring(range.start, range.start + range.length);
    linked.kind = 'link';
    linked.resourceIndex = range.resourceIndex;
    spans.push(linked);
    cursor = range.start + range.length;
  });
  if (cursor < source.length) spans.push(...parseCodexInlineStyles(source.substring(cursor)));
  return spans.length > 0 ? spans : parseCodexInlineStyles(source);
}

class CodexMarkdownSpanRange {
  start: number = 0;
  length: number = 0;
  resourceIndex: number = -1;
  imageIndex: number = -1;
}

export function buildCodexMarkdownLayout(source: string, resources: CodexResource[],
  imageCount: number): CodexMarkdownLayout {
  const layout = new CodexMarkdownLayout();
  const blocks = parseCodexMarkdown(source, resources);
  if (resources.length === 0) {
    layout.blocks = blocks;
    return layout;
  }
  blocks.forEach((block: CodexMarkdownBlock, index: number): void => {
    // Splitting an earlier paragraph into image/text children shifts later
    // indices. Reuse the parsed block and its text hash at its new position.
    if (layout.blocks.length !== index) {
      block.key = layout.blocks.length + block.key.substring(block.key.indexOf('-'));
    }
    const canDecorate = block.offset >= 0 &&
      ['paragraph', 'heading', 'list', 'listContinuation', 'quote'].includes(block.kind);
    if (!canDecorate) {
      layout.blocks.push(block);
      return;
    }
    const pictures: CodexMarkdownSpanRange[] = [];
    resources.forEach((resource: CodexResource, resourceIndex: number): void => {
      resource.inlineRanges.forEach((range: CodexInlineRange): void => {
        if (range.start < block.offset || range.length <= 0 ||
          range.start + range.length > block.offset + block.text.length) return;
        if (range.kind === 'image' && range.imageIndex >= 0 && range.imageIndex < imageCount) {
          const picture = new CodexMarkdownSpanRange();
          picture.start = range.start - block.offset;
          picture.length = range.length;
          picture.resourceIndex = resourceIndex;
          picture.imageIndex = range.imageIndex;
          pictures.push(picture);
        } else if (range.kind === 'link' && resource.kind === 'visualization') {
          const visualization = new CodexMarkdownSpanRange();
          visualization.start = range.start - block.offset;
          visualization.length = range.length;
          visualization.resourceIndex = resourceIndex;
          pictures.push(visualization);
        }
      });
    });
    if (pictures.length === 0) {
      layout.blocks.push(block);
      return;
    }
    pictures.sort((a: CodexMarkdownSpanRange, b: CodexMarkdownSpanRange): number => a.start - b.start);
    let cursor = 0;
    const continuationKind = block.kind === 'list' || block.kind === 'listContinuation' ? 'listContinuation' : 'paragraph';
    pictures.forEach((picture: CodexMarkdownSpanRange): void => {
      if (picture.start < cursor) return;
      if (picture.start > cursor) {
        layout.blocks.push(makeBlock(cursor === 0 ? block.kind : continuationKind,
          block.text.substring(cursor, picture.start), layout.blocks.length,
          cursor === 0 ? block.marker : '', block.language, block.level, block.offset + cursor));
      }
      const isVisualization = resources[picture.resourceIndex].kind === 'visualization';
      const image = makeBlock(isVisualization ? 'visualization' : 'image',
        block.text.substring(picture.start, picture.start + picture.length),
        layout.blocks.length, '', '', 0, block.offset + picture.start);
      image.resourceIndex = picture.resourceIndex;
      image.imageIndex = picture.imageIndex;
      layout.blocks.push(image);
      if (!layout.consumedResources.includes(picture.resourceIndex)) {
        layout.consumedResources.push(picture.resourceIndex);
      }
      if (!isVisualization && !layout.consumedImages.includes(picture.imageIndex)) {
        layout.consumedImages.push(picture.imageIndex);
      }
      cursor = picture.start + picture.length;
    });
    if (cursor < block.text.length) {
      layout.blocks.push(makeBlock(cursor === 0 ? block.kind : continuationKind, block.text.substring(cursor),
        layout.blocks.length, cursor === 0 ? block.marker : '', block.language, block.level, block.offset + cursor));
    }
  });
  // ArkUI reuses a ForEach child by key. The plaintext can arrive before
  // the link metadata, so refresh just the blocks whose click targets change.
  layout.blocks.forEach((block: CodexMarkdownBlock): void => {
    if (block.resourceIndex >= 0) {
      block.key += `-r${block.resourceIndex}-i${block.imageIndex}`;
      return;
    }
    let position = 0;
    let linkHash = 2166136261;
    let hasLinks = false;
    const visit = (parts: CodexMarkdownSpan[]): void => {
      parts.forEach((span: CodexMarkdownSpan): void => {
        if (span.kind === 'link') {
          hasLinks = true;
          linkHash = Math.imul(linkHash ^ position, 16777619);
          linkHash = Math.imul(linkHash ^ span.text.length, 16777619);
          linkHash = Math.imul(linkHash ^ span.resourceIndex, 16777619);
          if (!layout.consumedResources.includes(span.resourceIndex)) layout.consumedResources.push(span.resourceIndex);
        }
        position += span.text.length;
      });
      position += 1;
    };
    if (block.kind === 'table') {
      block.tableRows.forEach((row: CodexMarkdownTableRow): void => { row.spans.forEach(visit); });
    } else if (['paragraph', 'heading', 'list', 'listContinuation', 'quote'].includes(block.kind)) {
      visit(parseCodexInline(block.text, block.offset, resources));
    }
    if (hasLinks) block.key += `-links${linkHash >>> 0}`;
  });
  return layout;
}

// Per view, not per message history. Only tokens ending before a newline
// are stable. Retain the original token count and span boundaries.
export class CodexCodeHighlightStream {
  source: string = '';
  language: string = '';
  spans: CodexMarkdownSpan[] = [];
  count: number = 0;
  cursor: number = 0;
  tokens: number = 0;

  clear(): void {
    this.source = '';
    this.language = '';
    this.spans = [];
    this.count = 0;
    this.cursor = 0;
    this.tokens = 0;
  }
}

// A bounded, non-executing highlighter for common source snippets. Unknown or
// very large code is deliberately left as selectable plain text.
export function highlightCodexCode(source: string, language: string, stream?: CodexCodeHighlightStream): CodexMarkdownSpan[] {
  const supported: string[] = ['js', 'javascript', 'ts', 'typescript', 'ets', 'json', 'python', 'py',
    'rust', 'rs', 'go', 'bash', 'sh', 'shell', 'yaml', 'yml', 'java', 'kotlin', 'sql', 'css', 'html'];
  const kind = language.trim().toLowerCase();
  if (source.length > 12000 || !supported.includes(kind)) {
    stream?.clear();
    const plain = new CodexMarkdownSpan();
    plain.text = source;
    return [plain];
  }
  const keywords: string[] = ['const', 'let', 'var', 'function', 'return', 'class', 'import', 'export',
    'from', 'if', 'else', 'for', 'while', 'try', 'catch', 'async', 'await', 'new', 'true', 'false',
    'null', 'undefined', 'def', 'self', 'None', 'True', 'False', 'with', 'as', 'in', 'raise', 'fn',
    'pub', 'use', 'mod', 'impl', 'struct', 'enum', 'match', 'mut', 'let', 'package', 'func', 'type',
    'interface', 'public', 'private', 'static', 'void', 'SELECT', 'FROM', 'WHERE', 'INSERT', 'UPDATE'];
  const pattern = /(\/\/[^\n]*|#[^\n]*|--[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z_0-9]*\b)/g;
  if (stream && (kind !== stream.language || !source.startsWith(stream.source))) stream.clear();
  const spans: CodexMarkdownSpan[] = stream ? stream.spans.slice(0, stream.count) : [];
  let cursor = stream?.cursor ?? 0;
  let tokenCount = stream?.tokens ?? 0;
  let stableEnd = stream ? source.lastIndexOf('\n') : -1;
  pattern.lastIndex = cursor;
  let match: RegExpExecArray | null = pattern.exec(source);
  while (match !== null && tokenCount < 1500) {
    if (match.index > cursor) {
      const plain = new CodexMarkdownSpan();
      plain.text = source.substring(cursor, match.index);
      spans.push(plain);
      // An unmatched quote can absorb later tokens when the next chunk
      // closes a multiline literal. Never checkpoint beyond that quote.
      if (stableEnd >= 0 && /["'\x60]/.test(plain.text)) stableEnd = -1;
    }
    const token = new CodexMarkdownSpan();
    token.text = match[0];
    if (token.text.startsWith('"') || token.text.startsWith("'") || token.text.startsWith('`')) {
      token.kind = 'code_string';
    } else if ((token.text.startsWith('#') && ['python', 'py', 'bash', 'sh', 'shell', 'yaml', 'yml'].includes(kind)) ||
      (token.text.startsWith('//') && !['json', 'python', 'py', 'bash', 'sh', 'shell', 'yaml', 'yml'].includes(kind)) ||
      (token.text.startsWith('--') && kind === 'sql')) {
      token.kind = 'code_comment';
    } else if (/^\d/.test(token.text)) {
      token.kind = 'code_number';
    } else if (keywords.includes(token.text)) {
      token.kind = 'code_keyword';
    }
    spans.push(token);
    cursor = match.index + match[0].length;
    tokenCount += 1;
    if (stream && cursor <= stableEnd) {
      stream.count = spans.length;
      stream.cursor = cursor;
      stream.tokens = tokenCount;
    }
    match = pattern.exec(source);
  }
  if (cursor < source.length || spans.length === 0) {
    const plain = new CodexMarkdownSpan();
    plain.text = source.substring(cursor);
    spans.push(plain);
  }
  if (stream) {
    stream.source = source;
    stream.language = kind;
    stream.spans = spans;
  }
  return spans;
}
