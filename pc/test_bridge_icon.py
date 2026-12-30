from pathlib import Path
import tempfile
import unittest

from PIL import Image

from pc.bridge_icon import WINDOWS_ICON_SIZES, render_bridge_icon, write_bridge_ico


class BridgeIconTests(unittest.TestCase):
    def test_tray_scale_retains_both_marks_and_transparency(self) -> None:
        for size in (16, 32, 64):
            with self.subTest(size=size):
                icon = render_bridge_icon(size)
                self.assertEqual(icon.mode, "RGBA")
                self.assertEqual(icon.size, (size, size))
                self.assertEqual(icon.getpixel((0, 0))[3], 0)
                pixels = [pixel for pixel in icon.get_flattened_data() if pixel[3] == 255]
                self.assertTrue(any(r > 215 and g > 215 and b > 215 for r, g, b, _a in pixels))
                self.assertTrue(any(g > 205 and b > 190 and r < 190 for r, g, b, _a in pixels))

    def test_ico_contains_native_windows_sizes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "StarlyBridge.ico"
            write_bridge_ico(destination)
            with Image.open(destination) as icon:
                self.assertEqual(icon.ico.sizes(), {(size, size) for size in WINDOWS_ICON_SIZES})
                for size in WINDOWS_ICON_SIZES:
                    frame = icon.ico.getimage((size, size)).convert("RGBA")
                    self.assertEqual(frame.tobytes(), render_bridge_icon(size).tobytes())
