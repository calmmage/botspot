"""Telegram card builders for botspot user interactions."""

import html as html_lib
import re
from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from botspot.components.middlewares.i18n import t
from botspot.utils.rich_safe import _markup_to_dict

_BLOCK_TAG_RE = re.compile(r"<(?:h[1-6]|p|ul|ol|details|table|hr|footer|blockquote)\b", re.I)
_INLINE_HTML_RE = re.compile(r"<(?:b|strong|i|em|u|s|code|pre|a|tg-emoji|tg-spoiler)\b", re.I)
_STATUS_PREFIX_RE = re.compile(r"^[\s⏰⭐✅❌💡❗⚠️]+")
_FIRST_P_RE = re.compile(r"^<p>(.*?)</p>(.*)$", re.S)


def strip_status_prefix(text: str) -> str:
    """Strip leading whitespace and raw status emojis before rendering a card icon."""
    return _STATUS_PREFIX_RE.sub("", (text or "").strip()).strip()


def footer_html(tg: Any, icon_name: str, text: str) -> str:
    """Build a muted card footer prefixed with a custom tg-emoji icon."""
    cleaned = html_lib.escape(strip_status_prefix(text), quote=False)
    return f"<footer>{tg.icons.tag(icon_name)} {cleaned}</footer>"


def _prepend_question_icon(tg: Any, body: str) -> str:
    if "<tg-emoji" in body:
        return body
    q_icon = tg.icons.tag("question")
    if body.startswith("<p><b>"):
        return f"<p><b>{q_icon} {body[6:]}"
    if match := _FIRST_P_RE.match(body):
        first, rest = match.groups()
        return f"<p><b>{q_icon} {first}</b></p>{rest}"
    return f"<p><b>{q_icon}</b></p>{body}"


def question_html(tg: Any, question: str, *, parse_mode: str | None = None) -> str:
    """Render the base question card HTML without hint footer or buttons."""
    raw = (question or "").strip()
    is_html = (parse_mode or "").upper() == "HTML" or bool(_INLINE_HTML_RE.search(raw))
    if _BLOCK_TAG_RE.search(raw):
        return raw
    if is_html:
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        parts = [
            f"<p><b>{line}</b></p>" if (i == 0 and not line.lower().startswith("<b")) else f"<p>{line}</p>"
            for i, line in enumerate(lines)
        ]
        return _prepend_question_icon(tg, "".join(parts) or f"<p>{raw}</p>")
    return _prepend_question_icon(tg, tg.prose(raw))


def markup_buttons_html(tg: Any, reply_markup: Any) -> str:
    """Convert an InlineKeyboardMarkup into compact tg-button-row HTML."""
    if isinstance(reply_markup, InlineKeyboardMarkup) and (d := _markup_to_dict(reply_markup)) is not None:
        return tg.keyboard_html(d)
    return ""


def build_prompt_html(
    tg: Any, base_html: str, *, add_hint: bool = False, buttons_html: str = ""
) -> str:
    """Assemble initial prompt HTML with optional hint footer and inline buttons."""
    hint = footer_html(tg, "bulb", t("user_interactions.hint")) if add_hint else ""
    return f"{base_html}{hint}{buttons_html}"


def prepare_choice_prompt(
    tg: Any,
    choices: list[str] | dict[str, str],
    default_choice: str | None,
    highlight_default: bool,
    columns: int | None,
    button_icons: dict[str, str] | None = None,
) -> tuple[dict[str, str], str | None, str, InlineKeyboardMarkup]:
    """Build normalized choice mapping, compact rich button rows, and fallback markup."""
    choice_map = {c: c for c in choices} if isinstance(choices, list) else dict(choices)
    if default_choice is None and choice_map:
        default_choice = next(iter(choice_map))
    per_row = columns if (columns and columns >= 1) else 3
    icons_map = button_icons or {}
    rich_buttons, kb_rows, kb_items = [], [], []
    for data, text in choice_map.items():
        state = "bright" if (highlight_default and data == default_choice) else "dim"
        spec = tg.buttons.spec(text, data=f"choice_{data}", icon=icons_map.get(data))
        rich_buttons.append(tg.buttons._render(spec, state))
        kb_items.append(InlineKeyboardButton(text=text, callback_data=f"choice_{data}"))
        if len(kb_items) == per_row:
            kb_rows.append(kb_items)
            kb_items = []
    if kb_items:
        kb_rows.append(kb_items)
    rows_html = "".join(
        tg.buttons.row_html(rich_buttons[i : i + per_row], align="left")
        for i in range(0, len(rich_buttons), per_row)
    )
    return choice_map, default_choice, rows_html, InlineKeyboardMarkup(inline_keyboard=kb_rows)


def timeout_card_html(
    tg: Any, base_html: str, default_choice: str | None, choice_map: dict[str, str] | None
) -> str:
    """Render the edited card HTML shown when a prompt times out."""
    if default_choice is not None:
        label = choice_map.get(default_choice, default_choice) if choice_map else default_choice
        status_text = t("user_interactions.timeout_auto_selected", choice=label)
    else:
        status_text = t("user_interactions.timeout")
    return base_html + footer_html(tg, "clock", status_text)


def selected_card_html(tg: Any, base_html: str, label: str) -> str:
    """Render the edited card HTML shown after a button selection."""
    return base_html + footer_html(tg, "check", t("user_interactions.selected", choice=label))


def late_response_html(tg: Any) -> str:
    """Render the rich card HTML for an expired/late text response."""
    return f"<p>{tg.icons.tag('warn')} {html_lib.escape(t('user_interactions.late_response'), quote=False)}</p>"
