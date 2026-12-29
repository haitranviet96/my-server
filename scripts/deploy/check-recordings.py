"""Check camera activity and decode recent segments locally without logging media paths."""
import datetime
import json
from pathlib import Path
import subprocess
import time
import urllib.request


def recent(root, now):
    latest = {}
    for stamp in (now - 3600, now):
        hour = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc)
        directory = root / hour.strftime("%Y-%m-%d/%H")
        for segment in directory.glob("*/*.mp4"):
            camera = segment.parent.name
            modified = segment.stat().st_mtime
            if 15 <= now - modified <= 180 and modified > latest.get(camera, (0,))[0]:
                latest[camera] = (modified, segment)
    return latest


def main():
    with urllib.request.urlopen("http://127.0.0.1:5000/api/stats", timeout=5) as response:
        cameras = json.load(response)["cameras"]
    if not cameras or not all(stats["camera_fps"] > 0 for stats in cameras.values()):
        raise SystemExit("Check Frigate camera activity")
    segments = recent(Path("/media/frigate/recordings"), time.time())
    if not cameras.keys() <= segments.keys():
        raise SystemExit("Missing recent recording for an active camera")
    for camera in cameras:
        result = subprocess.run([
            "/usr/lib/ffmpeg/7.0/bin/ffmpeg", "-nostdin", "-loglevel", "error", "-xerror",
            "-hwaccel", "vaapi", "-hwaccel_device", "/dev/dri/renderD128",
            "-i", str(segments[camera][1]), "-map", "0:v:0", "-f", "null", "-",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        if result.returncode:
            raise SystemExit("Frigate recording failed VAAPI decoding")
    print(f"Frigate verified {len(cameras)} active cameras and recent recordings.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        raise SystemExit("Frigate recording check unavailable") from None
