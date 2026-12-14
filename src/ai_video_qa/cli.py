"""Command line interface for ai-video-qa."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import VideoQAError, inspect_video, make_contact_sheet
from .prompt_spec import parse_prompt_spec


def _parse_size(value: str) -> tuple[int, int]:
    try:
        w, h = value.lower().replace("×", "x").split("x", 1)
        return int(w), int(h)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected WIDTHxHEIGHT, got {value!r}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ai-video-qa",
        description=(
            "Verify an AI-generated (or any) short video against the spec it "
            "was supposed to meet, and flag stutter, flicker and black frames."
        ),
    )
    p.add_argument("video", help="video file to inspect")
    p.add_argument("--expect", type=_parse_size, metavar="WxH",
                   help="expected resolution, e.g. 720x1280")
    p.add_argument("--fps", type=float, help="expected frames per second")
    p.add_argument("--frames", type=int, help="expected total frame count")
    p.add_argument("--duration", type=float, metavar="SECONDS",
                   help="expected duration in seconds")
    p.add_argument("--expect-json", metavar="FILE",
                   help='JSON file with any of {"width","height","fps",'
                        '"frames","duration_seconds"}')
    p.add_argument("--contact-sheet", metavar="FILE",
                   help="also write a contact-sheet image of sampled frames")
    p.add_argument("--sheet-interval", type=float, default=1.0,
                   help="seconds between contact-sheet frames (default 1)")
    p.add_argument("--json", metavar="FILE",
                   help="write the full report as JSON to FILE ('-' for stdout)")
    p.add_argument("--fast", action="store_true",
                   help="trust container metadata instead of counting frames")
    p.add_argument("--no-analyze", action="store_true",
                   help="skip duplicate/flicker/black-frame analysis")
    p.add_argument("--strict", action="store_true",
                   help="exit non-zero on warnings as well as failed checks")
    return p


def _prompt_main(argv: list[str]) -> int:
    """`ai-video-qa prompt <file|text> [--spec-out spec.json] [--json]`."""
    p = argparse.ArgumentParser(
        prog="ai-video-qa prompt",
        description="Extract the spec stated in a generation prompt, "
                    "cross-check its arithmetic, and emit a spec file "
                    "for --expect-json.")
    p.add_argument("prompt", help="prompt text, a file containing it, "
                                   "or '-' for stdin")
    p.add_argument("--spec-out", metavar="FILE",
                   help="write the effective spec JSON to FILE")
    p.add_argument("--json", action="store_true",
                   help="print the full result as JSON")
    args = p.parse_args(argv)

    if args.prompt == "-":
        text = sys.stdin.read()
    elif Path(args.prompt).is_file():
        text = Path(args.prompt).read_text(encoding="utf-8")
    else:
        text = args.prompt
    try:
        result = parse_prompt_spec(text)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.spec_out:
        Path(args.spec_out).write_text(
            json.dumps(result["effective_spec"], indent=2) + "\n")
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("Stated spec:   ", json.dumps(result["spec"],
                                            ensure_ascii=False))
        if result["aspect_ratio"]:
            print("Aspect ratio:  ", result["aspect_ratio"])
        if result["derived"]:
            print("Derived:       ", json.dumps(result["derived"],
                                                ensure_ascii=False))
        for warning in result["warnings"]:
            print(f"warning: {warning}")
        if args.spec_out:
            print(f"Spec written:   {args.spec_out}")
        print("\nResult:", "CONSISTENT" if result["consistent"]
              else "INCONSISTENT")
    return 0 if result["consistent"] else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["prompt"]:
        return _prompt_main(argv[1:])
    args = build_parser().parse_args(argv)

    expect: dict = {}
    if args.expect_json:
        try:
            expect.update(json.loads(Path(args.expect_json).read_text()))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: cannot read --expect-json: {exc}", file=sys.stderr)
            return 2
    if args.expect:
        expect["width"], expect["height"] = args.expect
    if args.fps is not None:
        expect["fps"] = args.fps
    if args.frames is not None:
        expect["frames"] = args.frames
    if args.duration is not None:
        expect["duration_seconds"] = args.duration

    try:
        report = inspect_video(
            args.video,
            expect=expect,
            count_frames=not args.fast,
            analyze=not args.no_analyze,
        )
        if args.contact_sheet:
            sheet = make_contact_sheet(
                args.video,
                args.contact_sheet,
                duration_seconds=report["probe"].get("duration_seconds"),
                interval=args.sheet_interval,
            )
            report["contact_sheet"] = str(sheet)
    except VideoQAError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json == "-":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _print_human(report)
        if args.json:
            Path(args.json).write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n"
            )
            print(f"JSON report: {args.json}")

    if not report["passed"]:
        return 1
    if args.strict and report["warnings"]:
        return 1
    return 0


def _print_human(report: dict) -> None:
    probe = report["probe"]
    print(f"File:     {probe['path']}")
    print(f"Codec:    {probe.get('codec')}")
    print(f"Size:     {probe.get('width')}x{probe.get('height')}")
    print(f"FPS:      {probe.get('fps')}")
    print(f"Duration: {probe.get('duration_seconds')}s")
    print(f"Frames:   {probe.get('frames')}"
          + (f" (decoded: {probe['frames_decoded']})"
             if "frames_decoded" in probe else ""))

    if report["checks"]:
        print("\nSpec checks:")
        for check in report["checks"]:
            mark = "PASS" if check["ok"] else "FAIL"
            print(f"  [{mark}] {check['name']}: "
                  f"expected {check['expected']}, got {check['actual']}")

    analysis = report.get("analysis")
    if analysis:
        print("\nAnalysis:")
        print(f"  scene cuts:        {len(analysis['scene_cuts'])}")
        print(f"  duplicate frames:  {analysis['duplicate_frame_count']}"
              f" in {len(analysis['duplicate_runs'])} run(s)")
        for run in analysis["long_duplicate_runs"]:
            print(f"    stutter? frames {run['start_frame']}-{run['end_frame']}"
                  f" ({run['start_seconds']}s-{run['end_seconds']}s)")
        print(f"  black frames:      {analysis['black_frame_count']}")
        print(f"  flicker events:    {len(analysis['flicker_events'])}")
        for event in analysis["flicker_events"][:5]:
            print(f"    luma jump {event['luma_jump']} at "
                  f"{event['time_seconds']}s (frame {event['frame']})")

    if report.get("contact_sheet"):
        print(f"\nContact sheet: {report['contact_sheet']}")
    for warning in report["warnings"]:
        print(f"warning: {warning}")
    print("\nResult:", "PASS" if report["passed"] else "FAIL")


if __name__ == "__main__":
    raise SystemExit(main())
