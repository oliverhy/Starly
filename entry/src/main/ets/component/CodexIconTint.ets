import { drawing } from '@kit.ArkGraphics2D';

// Reuse filters across list cells. Only the app's fixed #RRGGBB / #AARRGGBB
// palette is passed here; never use a task's text or attachment as a color.
const iconTints: Map<string, drawing.ColorFilter> = new Map<string, drawing.ColorFilter>();

export function codexIconTint(ink: string): drawing.ColorFilter {
  const cached = iconTints.get(ink);
  if (cached) return cached;
  const argb = Number.parseInt(ink.length === 7 ? 'FF' + ink.slice(1) : ink.slice(1), 16);
  // Tint the rendered stroke mask. SVG fillColor would also paint the
  // interior of outlines and implicitly close open paths such as chevrons.
  const filter = drawing.ColorFilter.createBlendModeColorFilter(argb, drawing.BlendMode.SRC_IN);
  iconTints.set(ink, filter);
  return filter;
}
