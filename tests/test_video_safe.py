"""Tests for botspot.utils.video_safe."""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from botspot.utils.video_safe import edit_video_safe, send_video_safe

SquareVideoError = pytest.importorskip("tg_kit.video").SquareVideoError


def _make_video(path: Path, width: int, height: int) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=navy:s={width}x{height}:d=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def test_send_and_edit_video_safe_pass_metadata(tmp_path: Path) -> None:
    clip = _make_video(tmp_path / "vert.mp4", 360, 640)
    bot = SimpleNamespace(
        send_video=AsyncMock(return_value=SimpleNamespace(message_id=7, video=SimpleNamespace(width=360, height=640, duration=2))),
        edit_message_media=AsyncMock(return_value=SimpleNamespace(message_id=7, video=SimpleNamespace(width=360, height=640, duration=2))),
    )
    deps = SimpleNamespace(bot=bot)
    asyncio.run(send_video_safe(-1001, clip, caption="<b>Hi</b>", deps=deps))
    kw = bot.send_video.await_args.kwargs
    assert (kw["width"], kw["height"], kw["duration"], kw["supports_streaming"]) == (360, 640, 2, True)
    assert kw["thumbnail"] is not None

    asyncio.run(edit_video_safe(-1001, 7, clip, caption="<b>New</b>", deps=deps))
    media = bot.edit_message_media.await_args.kwargs["media"]
    assert (media.width, media.height, media.duration, media.supports_streaming) == (360, 640, 2, True)


def test_send_video_safe_blocks_square(tmp_path: Path) -> None:
    sq = _make_video(tmp_path / "sq.mp4", 400, 400)
    deps = SimpleNamespace(bot=SimpleNamespace(send_video=AsyncMock()))
    with pytest.raises(SquareVideoError):
        asyncio.run(send_video_safe(-1001, sq, deps=deps))
