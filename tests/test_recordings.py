import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("recordings", ROOT / "scripts/deploy/check-recordings.py")
recordings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recordings)


class RecordingSelection(unittest.TestCase):
    def test_midnight_boundary_and_closed_segments(self):
        now = 1735689620  # 2025-01-01 00:00:20 UTC
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, age in [
                ("2024-12-31/23/back/segment.mp4", 50),
                ("2024-12-31/23/front/previous.mp4", 60),
                ("2025-01-01/00/front/latest.mp4", 18),
                ("2025-01-01/00/front/open.mp4", 1),
                ("2024-12-31/23/stale/old.mp4", 181),
            ]:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                os.utime(path, (now - age, now - age))
            result = recordings.recent(root, now)
            self.assertEqual(set(result), {"front", "back"})
            self.assertEqual(result["front"][1].name, "latest.mp4")

    def test_empty_recording_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(recordings.recent(Path(tmp), 1735689620), {})
