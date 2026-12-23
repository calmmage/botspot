"""Safe video sending & editing helpers with mandatory ffprobe metadata validation."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message

from botspot.utils._addons import card_kit

if TYPE_CHECKING:
    from botspot.core.dependency_manager import DependencyManager


def _tg_video() -> Any:
    kit = card_kit()
    if not hasattr(kit, "video"):
        from tg_kit import video  # a submodule the package does not import itself

        return video
    return kit.video


def _resolve_chat(chat_id: int | str | Message) -> tuple[int | str, int | None]:
    if isinstance(chat_id, Message):
        return chat_id.chat.id, chat_id.message_id
    return chat_id, None


async def _get_bot(deps: DependencyManager | None) -> Any:
    if deps is None:
        from botspot.core.dependency_manager import get_dependency_manager

        deps = get_dependency_manager()
    return deps.bot


async def send_video_safe(
    chat_id: int | str | Message,
    video_path: str | Path,
    *,
    caption: str | None = None,
    parse_mode: str | ParseMode | None = ParseMode.HTML,
    reply_markup: Any = None,
    reply_to_message_id: int | None = None,
    allow_square: bool = False,
    thumb_path: str | Path | None = None,
    deps: DependencyManager | None = None,
    **kwargs: Any,
) -> Message:
    """Send a video with mandatory display width/height/duration/thumbnail via tg_kit.video."""
    bot = await _get_bot(deps)
    cid, msg_reply = _resolve_chat(chat_id)
    target_reply = reply_to_message_id if reply_to_message_id is not None else msg_reply
    if target_reply is not None and "reply_to_message_id" not in kwargs:
        kwargs["reply_to_message_id"] = target_reply
    tv = _tg_video()
    try:
        return await tv.asend_video(
            bot,
            cid,
            video_path,
            caption=caption,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            allow_square=allow_square,
            thumb_path=thumb_path,
            **kwargs,
        )
    except TelegramBadRequest as exc:
        if caption and parse_mode is not None and "can't parse entities" in str(exc).lower():
            return await tv.asend_video(
                bot,
                cid,
                video_path,
                caption=caption,
                parse_mode=None,
                reply_markup=reply_markup,
                allow_square=allow_square,
                thumb_path=thumb_path,
                **kwargs,
            )
        raise


async def edit_video_safe(
    chat_id: int | str | Message,
    message_id: int,
    video_path: str | Path,
    *,
    caption: str | None = None,
    parse_mode: str | ParseMode | None = ParseMode.HTML,
    reply_markup: Any = None,
    allow_square: bool = False,
    thumb_path: str | Path | None = None,
    deps: DependencyManager | None = None,
) -> Message:
    """Replace a Telegram message video with mandatory display width/height/duration/thumbnail."""
    bot = await _get_bot(deps)
    cid, _ = _resolve_chat(chat_id)
    tv = _tg_video()
    try:
        return await tv.aedit_video(
            bot,
            cid,
            message_id,
            video_path,
            caption=caption,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            allow_square=allow_square,
            thumb_path=thumb_path,
        )
    except TelegramBadRequest as exc:
        if caption and parse_mode is not None and "can't parse entities" in str(exc).lower():
            return await tv.aedit_video(
                bot,
                cid,
                message_id,
                video_path,
                caption=caption,
                parse_mode=None,
                reply_markup=reply_markup,
                allow_square=allow_square,
                thumb_path=thumb_path,
            )
        raise
