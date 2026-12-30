import { CodexResource } from './CodexModels';

export const ATTACHMENT_RANGE_BYTES: number = 262144;

export class CodexInlineFrame {
  resource: CodexResource = new CodexResource();
  ratio: number = 1;
}

// Reference to the already scaled JPEG only, never a path or a remote URL.
export function codexInlineFrame(source: string): CodexInlineFrame | undefined {
  if (!source.startsWith('starly-frame:')) return undefined;
  const parts = /^starly-frame:([0-9a-f]{32}):([1-9]\d{0,5}):([1-9]\d{0,2}):([1-9]\d{0,2})$/.exec(source);
  if (!parts || Number(parts[2]) > ATTACHMENT_RANGE_BYTES || Number(parts[3]) > 720 ||
    Number(parts[4]) > 720) return undefined;
  const frame = new CodexInlineFrame();
  frame.resource.kind = 'image';
  frame.resource.hasThumbnail = true;
  frame.resource.resourceId = parts[1];
  frame.resource.version = parts[1];
  frame.resource.size = Number(parts[2]);
  frame.ratio = Number(parts[3]) / Number(parts[4]);
  return frame;
}

export class AttachmentReadSpec {
  frameMessageId: string = '';
  owner: string = '';
  thread: string = '';
  resource: CodexResource = new CodexResource();
  mode: string = 'range';
  offset: number = 0;
  length: number = 0;
  page: number = 0;
}
export function attachmentReplyData(s: AttachmentReadSpec, wire: Record<string, Object>): string {
  const data = String(wire['data'] ?? '');
  const size = Number(wire['size']);
  if (wire['resourceId'] !== s.resource.resourceId || wire['version'] !== s.resource.version ||
    wire['previewMode'] !== s.mode || Number(wire['total']) !== s.resource.size ||
    !Number.isSafeInteger(size) || size <= 0 || data.length !== Math.ceil(size / 3) * 4 ||
    (s.mode === 'range' && (Number(wire['offset']) !== s.offset || size > ATTACHMENT_RANGE_BYTES ||
      size !== Math.min(s.length, s.resource.size - s.offset))) ||
    (s.mode === 'poster' && (size > ATTACHMENT_RANGE_BYTES || wire['mimeType'] !== 'image/jpeg')) ||
    (s.mode === 'inlineFrame' && (size > ATTACHMENT_RANGE_BYTES || size !== s.resource.size ||
      wire['mimeType'] !== 'image/jpeg' || Number(wire['offset']) !== 0 || !data.startsWith('/9j/'))) ||
    (s.mode === 'thumbnail' && (size > 24 * 1024 || wire['mimeType'] !== 'image/jpeg' ||
      Number(wire['offset']) !== 0 || !data.startsWith('/9j/'))) ||
    (s.mode === 'document' && (size > 2 * 1024 * 1024 || wire['mimeType'] !== 'application/json'))) {
    throw new Error('附件响应无效或原文件已更新，请刷新后重试');
  }
  return data;
}

export class AttachmentRange {
  start: number = 0;
  end: number = 0;
}
// Chromium may request the rest of a huge movie, or only the trailer for seeking.
export function attachmentRange(header: string, total: number): AttachmentRange | undefined {
  if (!Number.isSafeInteger(total) || total <= 0) return undefined;
  const m = /^bytes=(\d*)-(\d*)$/i.exec(header.trim() || 'bytes=0-');
  if (!m || (!m[1] && !m[2])) return undefined;
  const start = m[1] ? Number(m[1]) : Math.max(0, total - Number(m[2]));
  const end = m[1] && m[2] ? Math.min(Number(m[2]), total - 1) : total - 1;
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start >= total || end < start) return undefined;
  const r = new AttachmentRange();
  r.start = start; r.end = Math.min(end, start + ATTACHMENT_RANGE_BYTES - 1);
  return r;
}
