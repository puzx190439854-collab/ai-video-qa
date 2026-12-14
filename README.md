# ai-video-qa

**Did the video generator actually deliver what you asked for?**

You prompt for *720×1280, 30 fps, 365 frames, 12.17 seconds* — and get back
something that is quietly 24 fps, 240 frames, with a stutter where the edit
slow-stretched a clip and a flicker where the background was redrawn frame to
frame. `ai-video-qa` checks the file you actually received:

- **Spec verification** — resolution, fps, real decoded frame count and
  duration against what you asked for (container metadata is not trusted;
  frames are counted).
- **Stutter detection** — runs of near-duplicate consecutive frames, with
  timestamps.
- **Flicker detection** — abrupt mean-luma jumps that are not scene cuts.
- **Black frames** and **probable scene cuts**, so you can sanity-check edit
  points.
- **Contact sheet** — a grid of sampled frames for a fast visual pass.
- **JSON report** and a meaningful exit code, so it drops into CI or a
  generation pipeline.

Pure Python standard library + FFmpeg. No pip dependencies.

## Install

Requires [FFmpeg](https://ffmpeg.org/download.html) (`ffmpeg` and `ffprobe`
on your PATH) and Python 3.10+.

```bash
pip install ai-video-qa   # once published to PyPI
# or from a checkout:
pip install .
```

## Usage

```bash
# Check a clip against the spec from your prompt
ai-video-qa clip.mp4 --expect 720x1280 --fps 30 --frames 365 --duration 12.167

# Just inspect, and make a contact sheet
ai-video-qa clip.mp4 --contact-sheet sheet.jpg

# Machine-readable report for a pipeline
ai-video-qa clip.mp4 --expect 720x1280 --fps 24 --json report.json
echo $?   # 0 = spec met, 1 = spec failed (or warnings with --strict), 2 = error
```

Example output:

```
File:     clip.mp4
Codec:    h264
Size:     720x1280
FPS:      24.0
Duration: 10.0s
Frames:   240

Spec checks:
  [PASS] width: expected 720, got 720
  [PASS] height: expected 1280, got 1280
  [FAIL] fps: expected 30.0, got 24.0
  [FAIL] frames: expected 365, got 240

Analysis:
  scene cuts:        3
  duplicate frames:  6 in 1 run(s)
    stutter? frames 152-158 (6.333s-6.583s)
  black frames:      0
  flicker events:    2
    luma jump 18.4 at 0.792s (frame 19)

Result: FAIL
```

You can also keep the spec in a file and reuse it for every generation:

```bash
cat > spec.json <<'EOF'
{"width": 720, "height": 1280, "fps": 30, "frames": 365, "duration_seconds": 12.167}
EOF
ai-video-qa clip.mp4 --expect-json spec.json --strict
```

### As a library

```python
from ai_video_qa import inspect_video

report = inspect_video("clip.mp4", expect={"width": 720, "height": 1280, "fps": 30})
if not report["passed"]:
    print(report["checks"], report["warnings"])
```

## How it works

`ffprobe` reads the stream and counts real frames. For defect analysis the
video is decoded once, downscaled to 32×32 grayscale, and each frame is
compared with its predecessor: near-zero mean absolute difference means a
repeated frame, a large luma jump without a large overall difference means
flicker, and a very large difference means a scene cut. Downscaling keeps
this fast — a 10-second clip analyzes in well under a second — and makes the
checks robust to compression noise.

## Limitations

- Duplicate/flicker thresholds are heuristics tuned for generated short-form
  video; a deliberately static shot will be reported as a duplicate run.
  Treat warnings as "look here", not proof of a defect.
- It checks the file, not the content: it cannot tell you whether the product
  in frame matches your reference image. Pair it with a contact sheet and
  your own eyes for that.

## Development

```bash
pip install pytest
pytest
```

## License

MIT
