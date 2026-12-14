import shutil
import subprocess

import pytest

from ai_video_qa.core import (
    analyze_frames,
    check_expectations,
    inspect_video,
    make_contact_sheet,
    parse_fps,
)

SIZE = 32 * 32


def frame(value: int) -> bytes:
    return bytes([value]) * SIZE


def test_parse_fps():
    assert parse_fps("30/1") == 30.0
    assert parse_fps("30000/1001") == pytest.approx(29.97, abs=0.01)
    assert parse_fps("0/0") is None
    assert parse_fps(None) is None


def test_duplicate_run_is_flagged_as_stutter():
    frames = [frame(10), frame(80), frame(80), frame(80), frame(80), frame(160)]
    result = analyze_frames(frames, fps=24)
    assert result["duplicate_frame_count"] == 3
    assert len(result["long_duplicate_runs"]) == 1
    run = result["long_duplicate_runs"][0]
    assert (run["start_frame"], run["end_frame"]) == (1, 4)


def test_black_and_flicker_and_cut():
    frames = [frame(0), frame(100), frame(130), frame(250)]
    result = analyze_frames(frames, fps=24)
    assert result["black_frame_count"] == 1
    # 100 -> 130 is a luma jump without a full scene change.
    assert any(e["frame"] == 2 for e in result["flicker_events"])
    # 130 -> 250 is a probable cut.
    assert any(c["frame"] == 3 for c in result["scene_cuts"])


def test_check_expectations():
    probe = {"width": 720, "height": 1280, "fps": 24.0,
             "frames": 240, "duration_seconds": 10.0}
    checks = check_expectations(
        probe, {"width": 720, "height": 1280, "fps": 30, "frames": 240})
    by_name = {c["name"]: c["ok"] for c in checks}
    assert by_name == {"width": True, "height": True, "fps": False, "frames": True}


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_end_to_end_on_synthetic_video(tmp_path):
    video = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24:duration=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
        check=True,
    )
    report = inspect_video(
        video, expect={"width": 320, "height": 240, "fps": 24, "frames": 48})
    assert report["passed"], report["checks"]
    assert report["probe"]["duration_seconds"] == pytest.approx(2.0, abs=0.05)

    sheet = make_contact_sheet(video, tmp_path / "sheet.jpg", duration_seconds=2.0)
    assert sheet.is_file() and sheet.stat().st_size > 0
