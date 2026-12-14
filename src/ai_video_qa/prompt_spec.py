"""Parse a video-generation prompt into a verifiable spec.

Generators are often prompted with an exact spec buried in prose, e.g.
"横向 16:9，1280×720，24 帧每秒，连续 238 帧，片长约 9.92 秒" or
"720x1280, 30 fps, 365 frames, 12.167 seconds".  This module extracts that
spec (Chinese and English), cross-checks the arithmetic before you spend a
generation on it, and emits the same JSON shape ``--expect-json`` consumes,
so the pipeline is: check the prompt, generate, check the file.
"""

from __future__ import annotations

import math
import re

_NUM = r"(\d+(?:\.\d+)?)"

_RESOLUTION = re.compile(r"\b(\d{2,5})\s*[x×✕*]\s*(\d{2,5})\b")
_ASPECT = re.compile(r"\b(\d{1,2})\s*[:：∶]\s*(\d{1,2})\b")
_FPS = [
    re.compile(_NUM + r"\s*(?:fps|帧每秒|帧/秒|帧／秒)", re.IGNORECASE),
    re.compile(r"每秒\s*" + _NUM + r"\s*帧"),
    re.compile(r"(?:帧率|frame\s*rate|fps)\s*[:：]?\s*" + _NUM, re.IGNORECASE),
]
# "12 秒又 5 帧" / "12 seconds and 5 frames": duration plus extra frames.
_SECONDS_PLUS_FRAMES = re.compile(
    _NUM + r"\s*(?:秒|seconds?|secs?|s)\s*(?:又|加|and|\+)\s*(\d+)\s*(?:帧|frames?)",
    re.IGNORECASE,
)
_FRAMES = [
    re.compile(r"(?:连续|共|总共|total(?:\s+of)?)\s*(\d+)\s*(?:帧|frames?)",
               re.IGNORECASE),
    re.compile(r"(\d+)\s*(?:帧|frames?)(?!\s*(?:每秒|/秒|／秒|per\s+second))",
               re.IGNORECASE),
    re.compile(r"(?:帧数|frame\s*count|frames?)\s*[:：]?\s*(\d+)", re.IGNORECASE),
]
# Prefer an explicitly labelled total duration; timeline ranges such as
# "00.250—00.750 秒" in a storyboard must not be mistaken for the runtime.
_DURATION_LABELLED = re.compile(
    r"(?:片长|时长|总时长|duration|runtime|length)\s*(?:约|大约|about|approx\.?|~|≈)?"
    r"\s*[:：]?\s*" + _NUM + r"\s*(?:秒|seconds?|secs?|s)\b",
    re.IGNORECASE,
)
_DURATION = [
    re.compile(r"(?:约|大约|about|approx\.?|~|≈)\s*" + _NUM +
               r"\s*(?:秒|seconds?|secs?)\b", re.IGNORECASE),
    re.compile(_NUM + r"\s*(?:秒|seconds?|secs?)\b", re.IGNORECASE),
    re.compile(_NUM + r"\s*s\b"),
]


_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_NUMBER = re.compile(
    r"[零一二两三四五六七八九十百千]+(?:点[零一二两三四五六七八九]+)?"
    r"(?=\s*(?:帧|秒))")


def _parse_cn_number(text: str) -> float:
    whole, _, frac = text.partition("点")
    total, current = 0, 0
    for ch in whole:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            total += (current or 1) * _CN_UNITS[ch]
            current = 0
    value = total + current
    if frac:
        value += sum(_CN_DIGITS[ch] / 10 ** (i + 1)
                     for i, ch in enumerate(frac))
    return value


def _normalize_cn_numbers(text: str) -> str:
    """Rewrite Chinese numerals before 帧/秒 as digits: 十二秒又五帧 -> 12秒又5帧."""
    return _CN_NUMBER.sub(
        lambda m: str(_clean(_parse_cn_number(m.group(0)))), text)


def _first(patterns, text):
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match
    return None


def _clean(value: float) -> float | int:
    return int(value) if float(value).is_integer() else round(value, 4)


def parse_prompt_spec(text: str) -> dict:
    """Extract and cross-check the spec stated in a generation prompt.

    Returns ``{"spec": {...}, "derived": {...}, "warnings": [...],
    "consistent": bool}``.  ``spec`` uses the ``--expect-json`` keys
    (width/height/fps/frames/duration_seconds) and only contains values the
    prompt actually stated; anything computed lands in ``derived``.
    """
    if not text or not text.strip():
        raise ValueError("empty prompt")
    text = _normalize_cn_numbers(text)
    spec: dict = {}
    warnings: list[str] = []

    match = _RESOLUTION.search(text)
    if match:
        spec["width"], spec["height"] = int(match[1]), int(match[2])

    aspect = None
    match = _ASPECT.search(text)
    if match:
        aspect = (int(match[1]), int(match[2]))

    match = _first(_FPS, text)
    if match:
        spec["fps"] = _clean(float(match[1]))

    plus = _SECONDS_PLUS_FRAMES.search(text)
    if plus:
        spec["duration_seconds"] = _clean(float(plus[1]))
        spec["_extra_frames"] = int(plus[2])
    else:
        match = _first(_FRAMES, text)
        if match:
            spec["frames"] = int(match[1])
        match = _DURATION_LABELLED.search(text)
        if not match:
            for pattern in _DURATION:
                for candidate in pattern.finditer(text):
                    before = text[:candidate.start(1)].rstrip()
                    # "00.000—00.250 秒" is a storyboard range, not a runtime.
                    if before and before[-1] in "—–-~～":
                        continue
                    match = candidate
                    break
                if match:
                    break
        if match:
            spec["duration_seconds"] = _clean(float(match[1]))

    derived: dict = {}
    fps = spec.get("fps")
    extra = spec.pop("_extra_frames", None)
    if extra is not None:
        if fps:
            frames = round(spec["duration_seconds"] * fps) + extra
            derived["frames"] = frames
            derived["duration_seconds"] = _clean(frames / fps)
        else:
            warnings.append(
                f"duration is stated as {spec['duration_seconds']}s + "
                f"{extra} frames but no fps is given, so the total frame "
                "count cannot be derived")

    frames = spec.get("frames", derived.get("frames"))
    duration = spec.get("duration_seconds")
    if fps and frames and "duration_seconds" not in derived:
        derived["duration_seconds"] = _clean(frames / fps)
    if fps and duration and not frames:
        derived["frames"] = round(duration * fps)

    # Cross-checks: the arithmetic a generator will quietly "fix" for you
    # by delivering something other than what you asked for.
    if fps and spec.get("frames") and duration:
        expected_frames = duration * fps
        if abs(spec["frames"] - expected_frames) > 1:
            warnings.append(
                f"frames/duration mismatch: {spec['frames']} frames at "
                f"{fps} fps is {spec['frames'] / fps:.3f}s, not {duration}s "
                f"({duration}s at {fps} fps would be "
                f"{round(expected_frames)} frames)")
    if aspect and spec.get("width"):
        stated = aspect[0] / aspect[1]
        actual = spec["width"] / spec["height"]
        if not math.isclose(stated, actual, rel_tol=0.01):
            warnings.append(
                f"aspect mismatch: stated {aspect[0]}:{aspect[1]} but "
                f"{spec['width']}x{spec['height']} is "
                f"{actual:.3f}:1")
    if not spec:
        warnings.append("no resolution, fps, frame count or duration found "
                        "in the prompt")

    # What to hand to --expect-json: stated values, completed (and, for
    # "12s + 5 frames", totalled) from the derived ones.
    effective = dict(spec)
    for key, value in derived.items():
        if key not in effective or extra is not None:
            effective[key] = value

    return {
        "spec": spec,
        "effective_spec": effective,
        "aspect_ratio": f"{aspect[0]}:{aspect[1]}" if aspect else None,
        "derived": derived,
        "warnings": warnings,
        "consistent": not warnings,
    }
