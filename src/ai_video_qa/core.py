"""Core checks for ai-video-qa.

Everything here uses only the Python standard library plus the
``ffmpeg``/``ffprobe`` binaries, so the tool works anywhere FFmpeg does.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path


class VideoQAError(RuntimeError):
    """Raised when a video cannot be probed or decoded."""


def _require(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise VideoQAError(
            f"{binary} not found on PATH. Install FFmpeg first: https://ffmpeg.org/download.html"
        )
    return path


def parse_fps(value: str | int | float | None) -> float | None:
    """Parse an ffprobe frame-rate string such as ``30000/1001``."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) or None
    value = value.strip()
    if not value or value == "0/0":
        return None
    try:
        result = float(Fraction(value))
    except (ValueError, ZeroDivisionError):
        return None
    return result or None


def probe_video(path: str | Path, *, count_frames: bool = True) -> dict:
    """Return container/stream facts about *path* via ffprobe.

    With ``count_frames`` the real decoded frame count is measured instead of
    trusting container metadata, which AI video generators frequently get
    wrong. That is slower, but short-form clips are small.
    """
    ffprobe = _require("ffprobe")
    path = Path(path)
    if not path.is_file():
        raise VideoQAError(f"file not found: {path}")

    cmd = [
        ffprobe, "-v", "error",
        "-select_streams", "v:0",
        "-show_entries",
        "stream=codec_name,width,height,avg_frame_rate,r_frame_rate,"
        "nb_frames,duration:format=duration,size,bit_rate",
        "-of", "json",
    ]
    if count_frames:
        cmd.append("-count_frames")
    cmd.append(str(path))

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise VideoQAError(f"ffprobe failed for {path}: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    if not streams:
        raise VideoQAError(f"no video stream found in {path}")
    stream = streams[0]
    fmt = data.get("format") or {}

    duration = _to_float(stream.get("duration")) or _to_float(fmt.get("duration"))
    fps = parse_fps(stream.get("avg_frame_rate")) or parse_fps(stream.get("r_frame_rate"))
    frames = _to_int(stream.get("nb_read_frames")) or _to_int(stream.get("nb_frames"))
    if frames is None and duration and fps:
        frames = round(duration * fps)

    return {
        "path": str(path),
        "codec": stream.get("codec_name"),
        "width": _to_int(stream.get("width")),
        "height": _to_int(stream.get("height")),
        "fps": round(fps, 3) if fps else None,
        "duration_seconds": round(duration, 3) if duration else None,
        "frames": frames,
        "size_bytes": _to_int(fmt.get("size")),
        "bit_rate": _to_int(fmt.get("bit_rate")),
    }


def _to_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def extract_gray_frames(path: str | Path, *, size: int = 32) -> list[bytes]:
    """Decode every frame downscaled to ``size``x``size`` grayscale bytes."""
    ffmpeg = _require("ffmpeg")
    cmd = [
        ffmpeg, "-v", "error", "-i", str(path),
        "-vf", f"scale={size}:{size}:flags=area,format=gray",
        "-f", "rawvideo", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise VideoQAError(
            f"ffmpeg could not decode {path}: {proc.stderr.decode(errors='replace').strip()}"
        )
    frame_len = size * size
    raw = proc.stdout
    return [raw[i:i + frame_len] for i in range(0, len(raw) - frame_len + 1, frame_len)]


def _mean(frame: bytes) -> float:
    return sum(frame) / len(frame) if frame else 0.0


def _mean_abs_diff(a: bytes, b: bytes) -> float:
    if not a or len(a) != len(b):
        return 255.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def analyze_frames(
    frames: list[bytes],
    fps: float | None,
    *,
    duplicate_threshold: float = 0.5,
    black_threshold: float = 8.0,
    flicker_threshold: float = 12.0,
    cut_threshold: float = 45.0,
) -> dict:
    """Look for the defects AI-generated video most often ships with.

    - near-duplicate consecutive frames (the classic "stutter" from a
      slow-stretch edit or a generator repeating a frame),
    - black frames,
    - abrupt mean-luma jumps that are not scene cuts (flicker),
    - probable scene cuts, so a human can sanity-check the edit points.
    """
    fps = fps or 24.0

    def ts(index: int) -> float:
        return round(index / fps, 3)

    duplicate_runs: list[dict] = []
    run_start: int | None = None
    black_frames: list[int] = []
    flicker_events: list[dict] = []
    scene_cuts: list[dict] = []

    means = [_mean(f) for f in frames]
    for i, mean in enumerate(means):
        if mean <= black_threshold:
            black_frames.append(i)

    for i in range(1, len(frames)):
        diff = _mean_abs_diff(frames[i - 1], frames[i])
        luma_jump = abs(means[i] - means[i - 1])

        if diff <= duplicate_threshold:
            if run_start is None:
                run_start = i - 1
        elif run_start is not None:
            duplicate_runs.append(_run(run_start, i - 1, ts))
            run_start = None

        if diff >= cut_threshold:
            scene_cuts.append({"frame": i, "time_seconds": ts(i), "diff": round(diff, 2)})
        elif luma_jump >= flicker_threshold:
            flicker_events.append(
                {"frame": i, "time_seconds": ts(i), "luma_jump": round(luma_jump, 2)}
            )

    if run_start is not None:
        duplicate_runs.append(_run(run_start, len(frames) - 1, ts))

    # A single repeated frame can be legitimate; long runs are the stutter.
    long_runs = [r for r in duplicate_runs if r["frames"] >= 3]
    flicker_events.sort(key=lambda e: e["luma_jump"], reverse=True)

    return {
        "frames_analyzed": len(frames),
        "duplicate_runs": duplicate_runs,
        "long_duplicate_runs": long_runs,
        "duplicate_frame_count": sum(r["frames"] - 1 for r in duplicate_runs),
        "black_frames": black_frames[:100],
        "black_frame_count": len(black_frames),
        "flicker_events": flicker_events[:10],
        "scene_cuts": scene_cuts,
    }


def _run(start: int, end: int, ts) -> dict:
    return {
        "start_frame": start,
        "end_frame": end,
        "frames": end - start + 1,
        "start_seconds": ts(start),
        "end_seconds": ts(end),
    }


def check_expectations(
    probe: dict,
    expect: dict,
    *,
    fps_tolerance: float = 0.1,
    duration_tolerance: float = 0.05,
) -> list[dict]:
    """Compare probed facts against the spec the video was asked to meet."""
    checks: list[dict] = []

    def add(name, expected, actual, ok):
        if expected is not None:
            checks.append(
                {"name": name, "expected": expected, "actual": actual, "ok": bool(ok)}
            )

    add("width", expect.get("width"), probe.get("width"),
        probe.get("width") == expect.get("width"))
    add("height", expect.get("height"), probe.get("height"),
        probe.get("height") == expect.get("height"))
    if expect.get("fps") is not None:
        actual = probe.get("fps")
        add("fps", expect["fps"], actual,
            actual is not None and abs(actual - expect["fps"]) <= fps_tolerance)
    add("frames", expect.get("frames"), probe.get("frames"),
        probe.get("frames") == expect.get("frames"))
    if expect.get("duration_seconds") is not None:
        actual = probe.get("duration_seconds")
        add("duration_seconds", expect["duration_seconds"], actual,
            actual is not None
            and abs(actual - expect["duration_seconds"]) <= duration_tolerance)
    return checks


def make_contact_sheet(
    path: str | Path,
    out: str | Path,
    *,
    duration_seconds: float | None = None,
    interval: float = 1.0,
    columns: int = 5,
    thumb_width: int = 240,
) -> Path:
    """Write a grid of frames sampled every ``interval`` seconds."""
    ffmpeg = _require("ffmpeg")
    if duration_seconds is None:
        duration_seconds = probe_video(path, count_frames=False)["duration_seconds"] or interval
    count = max(1, math.ceil(duration_seconds / interval))
    rows = math.ceil(count / columns)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"fps=1/{interval},scale={thumb_width}:-2,"
        f"tile={columns}x{rows}:margin=4:padding=4"
    )
    cmd = [ffmpeg, "-v", "error", "-y", "-i", str(path),
           "-vf", vf, "-frames:v", "1", str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out.is_file():
        raise VideoQAError(f"contact sheet failed: {proc.stderr.strip()}")
    return out


def inspect_video(
    path: str | Path,
    *,
    expect: dict | None = None,
    count_frames: bool = True,
    analyze: bool = True,
) -> dict:
    """Full report: probed facts, spec checks, and defect analysis."""
    probe = probe_video(path, count_frames=count_frames)
    checks = check_expectations(probe, expect or {})
    analysis = None
    if analyze:
        frames = extract_gray_frames(path)
        analysis = analyze_frames(frames, probe.get("fps"))
        # Decoded frame count is the ground truth when metadata disagrees.
        if frames and probe.get("frames") != len(frames):
            probe["frames_decoded"] = len(frames)

    warnings: list[str] = []
    if analysis:
        if analysis["long_duplicate_runs"]:
            warnings.append(
                f"{len(analysis['long_duplicate_runs'])} long near-duplicate "
                "frame run(s) — possible stutter"
            )
        if analysis["black_frame_count"]:
            warnings.append(f"{analysis['black_frame_count']} black frame(s)")
        if analysis["flicker_events"]:
            warnings.append(
                f"{len(analysis['flicker_events'])} abrupt luma jump(s) — possible flicker"
            )

    return {
        "probe": probe,
        "checks": checks,
        "passed": all(c["ok"] for c in checks),
        "warnings": warnings,
        "analysis": analysis,
    }
