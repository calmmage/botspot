"""Card delivery and button state helpers for aiogram/botspot bots."""
from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message

from botspot.utils._addons import card_kit as _tg_kit

if TYPE_CHECKING:
    from botspot.core.dependency_manager import DependencyManager

_DELIVER_KEYS = ("markup", "thread", "silent", "limit", "auto_icons", "extra", "buttons_inside", "log")


def _parse_chat_reply(chat_id: int | str | Message) -> tuple[int, int | None]:
    if isinstance(chat_id, Message):
        return int(chat_id.chat.id), chat_id.message_id
    return int(chat_id), None


def _markup_to_dict(markup: Any) -> dict[str, Any] | None:
    if markup is None or isinstance(markup, dict):
        return markup
    if hasattr(markup, "model_dump"):
        return markup.model_dump(exclude_none=True)
    if hasattr(markup, "to_python"):
        return markup.to_python()
    return None


def _deliver_kwargs(
    html: str,
    fallback_markup: Any,
    raw_kwargs: dict[str, Any],
    *,
    allow_markup: bool = True,
) -> dict[str, Any]:
    out = {k: v for k, v in raw_kwargs.items() if k in _DELIVER_KEYS and v is not None}
    if not allow_markup:
        out.pop("markup", None)
    if "thread" not in out and raw_kwargs.get("message_thread_id") is not None:
        out["thread"] = raw_kwargs["message_thread_id"]
    if "silent" not in out and raw_kwargs.get("disable_notification") is not None:
        out["silent"] = raw_kwargs["disable_notification"]
    if allow_markup and "markup" not in out:
        candidate = raw_kwargs.get("reply_markup")
        if candidate is None and fallback_markup is not None and "<tg-button-row" not in html.lower():
            candidate = fallback_markup
        if (converted := _markup_to_dict(candidate)) is not None:
            out["markup"] = converted
    return out


async def _resolve_bot_chat(
    chat_id: int | str | Message,
    deps: DependencyManager | None,
    reply_to_message_id: int | None = None,
) -> tuple[Any, int, int | None, DependencyManager]:
    if deps is None:
        from botspot.core.dependency_manager import get_dependency_manager

        deps = get_dependency_manager()
    cid, msg_reply_id = _parse_chat_reply(chat_id)
    resolved_reply = reply_to_message_id if reply_to_message_id is not None else msg_reply_id
    return deps.bot, cid, resolved_reply, deps


def _check_api_result(res: dict[str, Any], message_id: int | None = None) -> Any:
    if not res.get("ok"):
        desc = str(res.get("description") or "Telegram rich delivery failed")
        if "message is not modified" in desc.lower():
            return SimpleNamespace(message_id=message_id)
        raise RuntimeError(desc)
    mid = (
        (res.get("result") or {}).get("message_id")
        if isinstance(res.get("result"), dict)
        else message_id
    )
    return SimpleNamespace(message_id=mid or message_id)


def _use_tg_kit_http(bot: Any, tg: Any, fn_name: str) -> bool:
    """Use tg-kit HTTP only when bot has a token and either tests patched tg-kit or session is live HTTP."""
    token = getattr(bot, "token", None)
    if not (isinstance(token, str) and token) or not hasattr(tg, fn_name):
        return False
    if getattr(getattr(tg, fn_name, None), "__module__", "") != "tg_kit.memory":
        return True
    from aiogram.client.session.aiohttp import AiohttpSession

    session = getattr(bot, "session", None)
    return session is None or isinstance(session, AiohttpSession)


def _offline_extra(tg: Any, html: str, raw_kwargs: dict[str, Any], fallback_markup: Any) -> dict[str, Any]:
    extra = {k: v for k, v in raw_kwargs.items() if k not in _DELIVER_KEYS and k != "parse_mode"}
    if "reply_markup" not in extra and (markup := fallback_markup or tg.buttons.extract(html)):
        extra["reply_markup"] = markup
    return extra


def _render_standard(tg: Any, html: str, auto_icons: bool | str) -> str:
    return tg.rich_to_standard_html(tg.prepare(html, auto_icons=auto_icons))


async def send_rich_safe(
    chat_id: int | str | Message,
    html: str,
    *,
    deps: DependencyManager | None = None,
    reply_to_message_id: int | None = None,
    auto_icons: bool | str = "first",
    fallback_markup: Any = None,
    **kwargs: Any,
) -> Any:
    """Send a card via `tg_kit.asend_card` (or standard HTML fallback for offline/tokenless bots)."""
    tg = _tg_kit()
    bot, cid, reply_to, deps = await _resolve_bot_chat(chat_id, deps, reply_to_message_id)
    if _use_tg_kit_http(bot, tg, "asend_card"):
        deliver_kw = _deliver_kwargs(html, fallback_markup, kwargs)
        res = await tg.asend_card(
            bot.token, cid, html, reply_to=reply_to, auto_icons=auto_icons, **deliver_kw
        )
        return _check_api_result(res)
    if isinstance(getattr(bot, "token", None), str) and getattr(bot, "token", None):
        rendered = _render_standard(tg, html, auto_icons)
        extra = _offline_extra(tg, html, kwargs, fallback_markup)
        return await bot.send_message(
            cid, rendered, parse_mode=ParseMode.HTML, reply_to_message_id=reply_to, **extra
        )
    from botspot.utils.send_safe import send_safe

    rendered = tg.prepare(html, auto_icons=auto_icons)
    extra = dict(kwargs)
    if fallback_markup is not None:
        extra["reply_markup"] = fallback_markup
    return await send_safe(
        cid,
        rendered,
        deps=deps,
        reply_to_message_id=reply_to,
        parse_mode=ParseMode.HTML,
        **extra,
    )


async def edit_rich_safe(
    chat_id: int | str | Message,
    message_id: int,
    html: str,
    *,
    deps: DependencyManager | None = None,
    auto_icons: bool | str = "first",
    fallback_markup: Any = None,
    **kwargs: Any,
) -> Any:
    """Edit an existing card in place via `tg_kit.asend_card` (or `bot.edit_message_text`)."""
    tg = _tg_kit()
    bot, cid, _, _ = await _resolve_bot_chat(chat_id, deps)
    if _use_tg_kit_http(bot, tg, "asend_card"):
        deliver_kw = _deliver_kwargs(html, fallback_markup, kwargs)
        res = await tg.asend_card(
            bot.token, cid, html, message_id=message_id, auto_icons=auto_icons, **deliver_kw
        )
        return _check_api_result(res, message_id=message_id)
    rendered = _render_standard(tg, html, auto_icons) if getattr(bot, "token", None) else tg.prepare(html, auto_icons=auto_icons)
    extra = {"parse_mode": ParseMode.HTML, **_offline_extra(tg, html, kwargs, fallback_markup)}
    try:
        return await bot.edit_message_text(rendered, chat_id=cid, message_id=message_id, **extra)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise
        return SimpleNamespace(message_id=message_id)


async def mark_done_safe(
    chat_id: int | str | Message,
    message_id: int,
    data: str,
    *,
    deps: DependencyManager | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Grey a working callback button (`style="link"`) and light the next button via `tg_kit.amark_done`."""
    tg = _tg_kit()
    bot, cid, _, _ = await _resolve_bot_chat(chat_id, deps)
    if _use_tg_kit_http(bot, tg, "amark_done"):
        deliver_kw = _deliver_kwargs("", None, kwargs, allow_markup=False)
        deliver_kw.pop("auto_icons", None)
        return await tg.amark_done(bot.token, cid, message_id, data, **deliver_kw)
    return {"ok": False, "description": "bot has no token or offline session"}
