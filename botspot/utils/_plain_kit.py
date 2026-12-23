"""The part of `tg_kit` that botspot uses, as plain Telegram HTML and an ordinary inline keyboard."""

import html as _html
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aiogram.types import FSInputFile, InputMediaVideo

_ICONS = {"question": "❓", "bulb": "💡", "clock": "⏰", "check": "✅", "warn": "⚠️"}
_ROW_RE = re.compile(r"<tg-button-row\b[^>]*>(.*?)</tg-button-row>", re.S | re.I)
_BUTTON_RE = re.compile(r"<tg-button\b([^>]*)>(.*?)</tg-button>", re.S | re.I)
_ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
_TAG_RE = re.compile(r"<[^>]+>")
_TO_STANDARD = (
    (_ROW_RE, ""),
    (re.compile(r"\s*\n\s*"), " "),
    (re.compile(r"<br\s*/?>", re.I), "\n"),
    (re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", re.S | re.I), r"<b>\1</b>\n\n"),
    (re.compile(r"<summary\b[^>]*>(.*?)</summary>", re.S | re.I), r"<b>\1</b>\n"),
    (re.compile(r"<li\b[^>]*>", re.I), "• "),
    (re.compile(r"</(?:li|tr)>", re.I), "\n"),
    (re.compile(r"</t[dh]>\s*<t[dh]\b[^>]*>", re.I), " · "),
    (re.compile(r"<hr\s*/?>", re.I), "\n"),
    (re.compile(r"</(?:p|ul|ol|table|details|footer)>", re.I), "\n\n"),
    (re.compile(r"</?(?:p|ul|ol|table|thead|tbody|tr|td|th|details|footer|h[1-6]|img)\b[^>]*>", re.I), ""),
    (re.compile(r"[ \t]*\n[ \t]*"), "\n"),
    (re.compile(r"\n{3,}"), "\n\n"),
)


def prepare(html: str, **_: Any) -> str:
    """A card as the HTML tags every Telegram message accepts."""
    pre: list[str] = []

    def keep(match: re.Match[str]) -> str:
        pre.append(match.group(0))
        return f"\x00{len(pre) - 1}\x00"

    text = re.sub(r"<pre\b.*?</pre>", keep, html or "", flags=re.S | re.I)
    if re.search(r"<(?:p|h[1-6]|ul|ol|table|details|footer|br|hr|tg-button-row)\b", text, re.I):
        for pattern, new in _TO_STANDARD:
            text = pattern.sub(new, text)
    return re.sub(r"\x00(\d+)\x00", lambda m: pre[int(m.group(1))], text).strip()


def rich_to_standard_html(html: str) -> str:
    return html


def prose(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return "".join(f"<p>{_html.escape(line, quote=False)}</p>" for line in lines)


def keyboard_html(_markup: dict | None) -> str:
    return ""  # the caller's own reply_markup is sent as it is


def _spec(text: str, *, data: str | None = None, **_: Any) -> dict:
    return {"text": text, "callback_data": data}


def _button(attrs: str, inner: str) -> dict | None:
    a = {k: _html.unescape(v) for k, v in _ATTR_RE.findall(attrs)}
    out = {"text": _html.unescape(_TAG_RE.sub("", inner)).strip()}
    if a.get("data"):
        return {**out, "callback_data": a["data"]}
    if a.get("url"):
        return {**out, "url": a["url"]}
    return {**out, "copy_text": {"text": a["text"]}} if a.get("text") else None


def _extract(html: str) -> dict | None:
    """Buttons written inside a card, as an inline keyboard."""
    found = ([_button(*b) for b in _BUTTON_RE.findall(row)] for row in _ROW_RE.findall(html or ""))
    rows = [kept for row in found if (kept := [b for b in row if b])]
    return {"inline_keyboard": rows} if rows else None


async def _asend_video(bot: Any, chat_id: int | str, path: str | Path, **kw: Any) -> Any:
    kw.pop("allow_square", None)
    thumb = kw.pop("thumb_path", None)
    return await bot.send_video(
        chat_id, FSInputFile(path), thumbnail=FSInputFile(thumb) if thumb else None, supports_streaming=True, **kw
    )


async def _aedit_video(bot: Any, chat_id: int | str, message_id: int, path: str | Path, **kw: Any) -> Any:
    thumb = kw.get("thumb_path")
    media = InputMediaVideo(
        media=FSInputFile(path),
        thumbnail=FSInputFile(thumb) if thumb else None,
        caption=kw.get("caption"),
        parse_mode=kw.get("parse_mode"),
        supports_streaming=True,
    )
    return await bot.edit_message_media(
        media, chat_id=chat_id, message_id=message_id, reply_markup=kw.get("reply_markup")
    )


icons = SimpleNamespace(tag=lambda name: _ICONS.get(name, ""))
buttons = SimpleNamespace(
    spec=_spec, _render=lambda spec, _state: spec, row_html=lambda *_, **__: "", extract=_extract
)
video = SimpleNamespace(asend_video=_asend_video, aedit_video=_aedit_video)
