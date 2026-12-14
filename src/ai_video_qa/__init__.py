"""ai-video-qa: verify short videos against their spec; flag stutter,
flicker and black frames. Standard library + FFmpeg only."""

from .prompt_spec import parse_prompt_spec
from .core import (
    VideoQAError,
    analyze_frames,
    check_expectations,
    inspect_video,
    make_contact_sheet,
    probe_video,
)

__version__ = "0.2.0"
__all__ = [
    "VideoQAError",
    "analyze_frames",
    "check_expectations",
    "inspect_video",
    "make_contact_sheet",
    "parse_prompt_spec",
    "probe_video",
    "__version__",
]
