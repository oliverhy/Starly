"""One icon source for the Starly Windows executable, window and notification area."""

from pathlib import Path

from PIL import Image, ImageDraw


WINDOWS_ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
_SCALE = 12
_SIDE = 64 * _SCALE


def render_bridge_icon(size: int) -> Image.Image:
    """Render the four-point star and paired nodes on a transparent blue tile."""
    if not 16 <= size <= 512:
        raise ValueError("Bridge icon must be between 16 and 512 pixels")

    def box(left: float, top: float, right: float, bottom: float) -> tuple[int, int, int, int]:
        return (round(left * _SCALE), round(top * _SCALE),
                round(right * _SCALE), round(bottom * _SCALE))

    def points(vertices: list[tuple[float, float]]) -> list[tuple[int, int]]:
        return [(round(x * _SCALE), round(y * _SCALE)) for x, y in vertices]

    # A high-contrast silhouette matters even on dark Windows taskbars.
    mask = Image.new("L", (_SIDE, _SIDE))
    ImageDraw.Draw(mask).rounded_rectangle(box(2, 2, 62, 62), radius=15 * _SCALE, fill=255)
    tile = Image.new("RGBA", (_SIDE, _SIDE))
    draw = ImageDraw.Draw(tile)
    top = (34, 106, 234)
    bottom = (33, 41, 121)
    for y in range(_SIDE):
        weight = y / (_SIDE - 1)
        color = tuple(round(start + (end - start) * weight) for start, end in zip(top, bottom))
        draw.line((0, y, _SIDE - 1, y), fill=(*color, 255))
    tile.putalpha(mask)

    # The star stays broad through its center so it survives the 16 px scale.
    draw.polygon(points([(25.5, 10), (30.0, 21.2), (41.5, 25.5), (30.0, 30.0),
                         (25.5, 41.5), (21.2, 30.0), (10, 25.5), (21.2, 21.2)]),
                 fill="#F9FCFF")
    # Two paired nodes with a short, rounded path; no lettering at tray scale.
    node = "#99FBE8"
    draw.line(points([(33.5, 50.0), (42.0, 50.0), (50.0, 39.5)]),
              fill=node, width=round(4.3 * _SCALE), joint="curve")
    draw.ellipse(box(29.0, 45.5, 38.0, 54.5), fill=node)
    draw.ellipse(box(45.5, 35.0, 54.5, 44.0), fill=node)
    icon = tile.resize((size, size), Image.Resampling.LANCZOS)
    # Drop barely visible resampling spill outside the tile at 16 px.
    icon.putalpha(icon.getchannel("A").point([0, 0, 0, 0, *range(4, 256)]))
    return icon


def write_bridge_ico(destination: Path) -> None:
    frames = [render_bridge_icon(size) for size in WINDOWS_ICON_SIZES]
    frames[-1].save(destination, format="ICO",
                   sizes=[(size, size) for size in WINDOWS_ICON_SIZES], append_images=frames[:-1])
