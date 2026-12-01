"""tools/capture_shots.py: the simulator's address, the arguments, the picture. No browser is started."""

import importlib.util
import io
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

SPEC = importlib.util.spec_from_file_location("capture_shots", Path(__file__).resolve().parent.parent / "tools" / "capture_shots.py")
shots = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(shots)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


class UrlTest(unittest.TestCase):
    def test_the_state_is_held_still(self):
        q = query(shots.simulator_url("playguard"))
        self.assertEqual((q["lang"], q["theme"], q["still_focus"], q["no_festive"]), ("en-US", "dark", "1", "1"))
        self.assertEqual(q["now"], str(shots.NOW))

    def test_the_first_screen_is_the_shots_own(self):
        self.assertNotIn("tab", query(shots.simulator_url("playguard")))
        self.assertEqual(query(shots.simulator_url("playshelf"))["tab"], "catalogue")
        self.assertEqual(query(shots.simulator_url("playguard", tab="console"))["tab"], "console")

    def test_a_release_has_no_commit(self):
        self.assertEqual(query(shots.simulator_url("playguard", version="1.4.0"))["version"], "1.4.0:")
        self.assertNotIn("version", query(shots.simulator_url("playguard")))

    def test_another_simulator(self):
        url = shots.simulator_url("playguard", base="https://guard.boreale.dev/pr-9/simulator/")
        self.assertTrue(url.startswith("https://guard.boreale.dev/pr-9/simulator/?"))


class ArgumentsTest(unittest.TestCase):
    def test_a_value_per_shot(self):
        self.assertEqual(shots.per_shot(["playguard=1.4.0", "playshelf=2.0.0"], "--version"), {"playguard": "1.4.0", "playshelf": "2.0.0"})

    def test_an_unknown_shot_or_no_value_is_refused(self):
        for bad in ("atlas=1", "playguard", "playguard="):
            with self.assertRaises(SystemExit):
                shots.per_shot([bad], "--version")


class PictureTest(unittest.TestCase):
    def test_the_picture_is_960_by_540_webp(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not installed")
        png = io.BytesIO()
        Image.new("RGB", (1208, 680), (10, 20, 30)).save(png, "PNG")
        with Image.open(io.BytesIO(shots.to_webp(png.getvalue()))) as image:
            self.assertEqual((image.format, image.size), ("WEBP", (960, 540)))


if __name__ == "__main__":
    unittest.main()
