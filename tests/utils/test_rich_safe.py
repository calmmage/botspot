"""Tests for card delivery helpers in botspot.utils.rich_safe."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram.enums import ParseMode
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from botspot.core.botspot_settings import BotspotSettings
from botspot.core.dependency_manager import DependencyManager
from botspot.utils import (
    edit_rich_safe as pkg_edit_rich_safe,
)
from botspot.utils import (
    mark_done_safe as pkg_mark_done_safe,
)
from botspot.utils import (
    send_rich_safe as pkg_send_rich_safe,
)
from botspot.utils.rich_safe import edit_rich_safe, mark_done_safe, send_rich_safe
from botspot.utils.send_safe import send_rich_safe as reexported_send_rich_safe
from tests.telegram import DEFAULT_CHAT_ID, BotClient, make_message

tg_kit = pytest.importorskip("tg_kit")


class _FakeBotNoToken:
    token = None

    def __init__(self) -> None:
        self.sent: list[tuple] = []
        self.edited: list[tuple] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        return SimpleNamespace(message_id=100 + len(self.sent))

    async def edit_message_text(self, text, **kwargs):
        self.edited.append((text, kwargs))
        return SimpleNamespace(message_id=kwargs.get("message_id"))


def _deps_for_fake(fake_bot) -> DependencyManager:
    settings = BotspotSettings(telegram_bot_token="123456:fake", _env_file=None)
    return DependencyManager(bot=fake_bot, botspot_settings=settings)


@pytest.mark.asyncio
async def test_token_backed_send_edit_and_mark_done(monkeypatch):
    client = BotClient()
    calls: list[tuple] = []

    async def fake_asend_card(token, chat_id, html, **kw):
        calls.append(("asend", token, chat_id, html, kw))
        return {"ok": True, "result": {"message_id": kw.get("message_id") or 321}}

    async def fake_amark_done(token, chat_id, message_id, data, **kw):
        calls.append(("amark", token, chat_id, message_id, data, kw))
        return {"ok": True, "result": {"message_id": message_id}}

    monkeypatch.setattr(tg_kit, "asend_card", fake_asend_card)
    monkeypatch.setattr(tg_kit, "amark_done", fake_amark_done)

    assert pkg_send_rich_safe is send_rich_safe
    assert reexported_send_rich_safe is send_rich_safe
    assert pkg_edit_rich_safe is edit_rich_safe
    assert pkg_mark_done_safe is mark_done_safe

    sent = await send_rich_safe(DEFAULT_CHAT_ID, "<p><b>Карточка</b></p>")
    assert sent.message_id == 321
    assert calls[0][:4] == ("asend", client.bot.token, DEFAULT_CHAT_ID, "<p><b>Карточка</b></p>")

    edited = await edit_rich_safe(DEFAULT_CHAT_ID, 321, "<p><b>Обновлено</b></p>")
    assert edited.message_id == 321
    assert calls[1][4]["message_id"] == 321

    marked = await mark_done_safe(DEFAULT_CHAT_ID, 321, "btn:1")
    assert marked["ok"] is True
    assert calls[2][:5] == ("amark", client.bot.token, DEFAULT_CHAT_ID, 321, "btn:1")


@pytest.mark.asyncio
async def test_message_as_chat_id_forwards_reply_to(monkeypatch):
    BotClient()
    calls: list[dict] = []

    async def fake_asend_card(token, chat_id, html, **kw):
        calls.append({"chat_id": chat_id, **kw})
        return {"ok": True, "result": {"message_id": 55}}

    monkeypatch.setattr(tg_kit, "asend_card", fake_asend_card)
    msg = make_message("ping", chat_id=777, message_id=19)
    await send_rich_safe(msg, "<p><b>Ответ</b></p>")
    assert calls[0]["chat_id"] == 777
    assert calls[0]["reply_to"] == 19


@pytest.mark.asyncio
async def test_fake_bot_no_token_falls_back_to_send_safe_and_edit():
    fake = _FakeBotNoToken()
    deps = _deps_for_fake(fake)

    res = await send_rich_safe(42, "<p><b>Привет</b></p>", deps=deps, reply_to_message_id=5)
    assert res.message_id == 101
    assert fake.sent[0][0] == 42
    assert "Привет</b></p>" in fake.sent[0][1]
    assert fake.sent[0][2]["parse_mode"] == ParseMode.HTML
    assert fake.sent[0][2]["reply_to_message_id"] == 5

    ed = await edit_rich_safe(42, 101, "<p><b>Готово</b></p>", deps=deps)
    assert ed.message_id == 101
    assert "Готово</b></p>" in fake.edited[0][0]
    assert fake.edited[0][1]["chat_id"] == 42

    res_mark = await mark_done_safe(42, 101, "x:1", deps=deps)
    assert res_mark["ok"] is False


@pytest.mark.asyncio
async def test_aiogram_kwargs_filtered_and_fallback_markup_converted(monkeypatch):
    BotClient()
    calls: list[dict] = []

    async def fake_asend_card(token, chat_id, html, **kw):
        calls.append({"html": html, **kw})
        return {"ok": True, "result": {"message_id": kw.get("message_id") or 88}}

    async def fake_amark_done(token, chat_id, message_id, data, **kw):
        calls.append({"mark_done": data, **kw})
        return {"ok": True, "result": {"message_id": message_id}}

    monkeypatch.setattr(tg_kit, "asend_card", fake_asend_card)
    monkeypatch.setattr(tg_kit, "amark_done", fake_amark_done)

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Go", callback_data="go")]])
    await send_rich_safe(
        DEFAULT_CHAT_ID,
        "<p><b>Body</b></p>",
        fallback_markup=kb,
        parse_mode=ParseMode.HTML,
        disable_notification=True,
        message_thread_id=7,
        disable_web_page_preview=True,
    )
    assert calls[0]["silent"] is True
    assert calls[0]["thread"] == 7
    assert "parse_mode" not in calls[0]
    assert "disable_web_page_preview" not in calls[0]
    assert calls[0]["markup"]["inline_keyboard"][0][0]["callback_data"] == "go"

    await edit_rich_safe(
        DEFAULT_CHAT_ID,
        88,
        '<p><b>Row</b></p><tg-button-row><tg-button type="callback_data" data="x">X</tg-button></tg-button-row>',
        fallback_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    assert "markup" not in calls[1]
    assert "parse_mode" not in calls[1]

    await mark_done_safe(
        DEFAULT_CHAT_ID, 88, "go", disable_notification=True, message_thread_id=7, parse_mode=ParseMode.HTML
    )
    assert calls[2] == {"mark_done": "go", "thread": 7, "silent": True}


def test_import_rich_safe_without_prior_send_safe():
    repo = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-c", "import botspot.utils.rich_safe as r; assert callable(r.send_rich_safe)"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
