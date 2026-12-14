import json

from ai_video_qa.cli import main
from ai_video_qa.prompt_spec import parse_prompt_spec


def test_chinese_prompt_with_storyboard_ranges():
    result = parse_prompt_spec(
        "横向 16∶9，1280×720，24 帧每秒，连续 238 帧，片长约 9.92 秒。"
        "00.000—00.250 秒先看着镜头，00.250—00.750 秒身体前探。")
    assert result["consistent"], result["warnings"]
    assert result["spec"] == {"width": 1280, "height": 720, "fps": 24,
                              "frames": 238, "duration_seconds": 9.92}
    assert result["aspect_ratio"] == "16:9"


def test_seconds_plus_frames():
    result = parse_prompt_spec("720x1280, 30fps, 12 秒又 5 帧")
    assert result["consistent"], result["warnings"]
    assert result["effective_spec"]["frames"] == 365
    assert result["effective_spec"]["duration_seconds"] == 12.1667


def test_inconsistent_arithmetic_is_flagged():
    result = parse_prompt_spec(
        "720x1280, 30 fps, 365 frames, 10 seconds")
    assert not result["consistent"]
    assert any("mismatch" in w for w in result["warnings"])


def test_aspect_mismatch_is_flagged():
    result = parse_prompt_spec("9:16 vertical, 1280x720, 24 fps, 240 frames")
    assert not result["consistent"]
    assert any("aspect" in w for w in result["warnings"])


def test_cli_prompt_writes_expect_json(tmp_path):
    spec = tmp_path / "spec.json"
    code = main(["prompt", "720x1280 24fps 240 frames 10 seconds",
                 "--spec-out", str(spec)])
    assert code == 0
    assert json.loads(spec.read_text()) == {
        "width": 720, "height": 1280, "fps": 24,
        "frames": 240, "duration_seconds": 10}


def test_chinese_numerals():
    result = parse_prompt_spec(
        "十二秒又五帧的竖屏视频，720×1280，每秒三十帧，全片三百六十五帧")
    assert result["consistent"], result["warnings"]
    assert result["effective_spec"]["fps"] == 30
    assert result["effective_spec"]["frames"] == 365
    assert result["effective_spec"]["duration_seconds"] == 12.1667
