"""ask_user / ask_user_choice / ask_user_confirmation through the real dispatcher."""

import asyncio
import re

import pytest
from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.methods import DeleteMessage, EditMessageText
from aiogram.types import Message
from botspot.components.features.user_interactions import (
    ask_user,
    ask_user_choice,
    ask_user_choice_raw,
    ask_user_confirmation,
    input_manager,
)
from botspot.utils.rich_safe import _tg_kit
from tests.telegram import DEFAULT_CHAT_ID, BotClient


def _strip_tg_emoji(html: str) -> str:
    return re.sub(r"<tg-emoji\b[^>]*>.*?</tg-emoji>", "", html, flags=re.S)


def _patch_asend_card(monkeypatch, fake) -> None:
    if not hasattr(_tg_kit(), "asend_card"):
        pytest.skip("needs tg_kit; tests/utils/test_plain_kit.py covers botspot without it")
    monkeypatch.setattr(_tg_kit(), "asend_card", fake)


def _install_fake_asend_card(monkeypatch, *, message_id: int = 77) -> list[dict]:
    calls: list[dict] = []

    async def fake_asend_card(token: str, chat_id: int, html: str, **kw):
        calls.append({"token": token, "chat_id": chat_id, "html": html, **kw})
        return {"ok": True, "result": {"message_id": kw.get("message_id") or message_id}}

    _patch_asend_card(monkeypatch, fake_asend_card)
    return calls


@pytest.fixture(autouse=True)
def _clear_input_manager():
    input_manager._pending_requests = {}
    yield
    input_manager._pending_requests = {}


def _router() -> Router:
    return Router()


@pytest.mark.asyncio
async def test_ask_user_collects_the_next_text_reply():
    router = _router()

    @router.message(Command("ask"))
    async def ask(message: Message, state: FSMContext):
        answer = await ask_user(message.chat.id, "What is your name?", state, timeout=2)
        await message.answer(f"got {answer}")

    client = BotClient(router, ask_user={"enabled": True})
    ask_task = asyncio.create_task(client.send("/ask"))
    for _ in range(50):
        if any("What is your name?" in t for t in client.texts()):
            break
        await asyncio.sleep(0.02)
    else:
        raise AssertionError("bot never asked the question")

    await client.send("Alice")
    await ask_task
    assert any("got Alice" in t for t in client.texts())


@pytest.mark.asyncio
async def test_ask_user_times_out_without_a_reply():
    router = _router()

    @router.message(Command("ask"))
    async def ask(message: Message, state: FSMContext):
        answer = await ask_user(message.chat.id, "Name?", state, timeout=0.05)
        await message.answer("none" if answer is None else answer)

    client = BotClient(router, ask_user={"enabled": True})
    await client.send("/ask")
    texts = client.texts()
    assert any(t == "none" or "none" in t for t in texts)
    edited = client.session.by_method("editMessageText")
    assert edited
    assert any("time limit" in (m.text or "") or "No response" in (m.text or "") for m in edited)


@pytest.mark.asyncio
async def test_ask_user_choice_via_inline_button():
    router = _router()

    @router.message(Command("choose"))
    async def choose(message: Message, state: FSMContext):
        pick = await ask_user_choice(message.chat.id, "Pick one", ["red", "blue"], state, timeout=2)
        await message.answer(f"picked {pick}")

    client = BotClient(router, ask_user={"enabled": True})
    choose_task = asyncio.create_task(client.send("/choose"))
    question = None
    for _ in range(50):
        sent = client.session.by_method("sendMessage")
        if sent and getattr(sent[-1], "reply_markup", None):
            question = sent[-1]
            break
        await asyncio.sleep(0.02)
    assert question is not None
    keyboard = question.reply_markup.inline_keyboard
    assert [[btn.text for btn in row] for row in keyboard] == [["red", "blue"]]
    assert all("⭐" not in btn.text for row in keyboard for btn in row)

    await client.callback(
        "choice_blue",
        message_id=question.message_id if hasattr(question, "message_id") else 1,
        message_text="Pick one",
        chat_id=DEFAULT_CHAT_ID,
    )
    await choose_task
    assert any("picked blue" in t for t in client.texts())
    edited = client.session.by_method("editMessageText")
    assert len(edited) == 1
    assert "Selected: blue" in (edited[0].text or "")


@pytest.mark.asyncio
async def test_ask_user_confirmation_yes_via_callback():
    router = _router()

    @router.message(Command("sure"))
    async def sure(message: Message, state: FSMContext):
        ok = await ask_user_confirmation(message.chat.id, "Are you sure?", state, timeout=2)
        await message.answer("yes" if ok else "no")

    client = BotClient(router, ask_user={"enabled": True})
    task = asyncio.create_task(client.send("/sure"))
    question = None
    for _ in range(50):
        sent = client.session.by_method("sendMessage")
        if sent and getattr(sent[-1], "reply_markup", None):
            question = sent[-1]
            break
        await asyncio.sleep(0.02)
    assert question is not None
    await client.callback("choice_yes", message_text="Are you sure?")
    await task
    assert any(t == "yes" for t in client.texts())


@pytest.mark.asyncio
async def test_ask_user_rich_card_and_timeout_footer(monkeypatch):
    tg = _tg_kit()
    calls = _install_fake_asend_card(monkeypatch)
    router = _router()

    @router.message(Command("ask"))
    async def ask(message: Message, state: FSMContext):
        answer = await ask_user(message.chat.id, "Deploy now?", state, timeout=0.05)
        await message.answer("none" if answer is None else answer)

    client = BotClient(router, ask_user={"enabled": True})
    await client.send("/ask")

    assert len(calls) == 2
    sent_html, timed_out_html = calls[0]["html"], calls[1]["html"]
    assert "<p><b>" in sent_html
    assert tg.icons.tag("question") in sent_html
    assert calls[1].get("message_id") == 77
    assert "<footer>" in timed_out_html
    assert tg.icons.tag("clock") in timed_out_html
    assert "No response received within the time limit." in timed_out_html
    assert "⏰" not in _strip_tg_emoji(timed_out_html)
    assert tg.lint_rich_html(sent_html) == []
    assert tg.lint_rich_html(timed_out_html) == []


@pytest.mark.asyncio
async def test_ask_user_choice_rich_buttons_callback_and_timeout(monkeypatch):
    tg = _tg_kit()
    calls = _install_fake_asend_card(monkeypatch)
    router = _router()

    @router.message(Command("choose"))
    async def choose(message: Message, state: FSMContext):
        pick = await ask_user_choice(
            message.chat.id, "Pick one", {"red": "Red", "blue": "Blue"}, state, timeout=2
        )
        await message.answer(f"picked {pick}")

    @router.message(Command("auto"))
    async def auto(message: Message, state: FSMContext):
        pick = await ask_user_choice(
            message.chat.id, "Pick auto", {"red": "Red", "blue": "Blue"}, state, timeout=0.05
        )
        await message.answer(f"auto {pick}")

    client = BotClient(router, ask_user={"enabled": True})
    choose_task = asyncio.create_task(client.send("/choose"))
    for _ in range(50):
        if calls:
            break
        await asyncio.sleep(0.02)
    assert len(calls) == 1
    prompt_html = calls[0]["html"]
    assert '<tg-button-row align="left">' in prompt_html
    assert '<tg-button type="callback_data" data="choice_red" style="primary">Red</tg-button>' in prompt_html
    assert '<tg-button type="callback_data" data="choice_blue">Blue</tg-button>' in prompt_html
    assert "⭐" not in _strip_tg_emoji(prompt_html)
    assert tg.lint_rich_html(prompt_html) == []

    await client.callback("choice_blue", message_id=77, message_text="Pick one", chat_id=DEFAULT_CHAT_ID)
    await choose_task
    assert len(calls) == 2
    edited_html = calls[1]["html"]
    assert calls[1].get("message_id") == 77
    assert "<tg-button-row" not in edited_html
    assert f"<footer>{tg.icons.tag('check')} Selected: Blue</footer>" in edited_html
    assert tg.lint_rich_html(edited_html) == []

    calls.clear()
    await client.send("/auto")
    assert any("auto red" in t for t in client.texts())
    assert len(calls) == 2
    timeout_html = calls[1]["html"]
    assert "<tg-button-row" not in timeout_html
    assert f"<footer>{tg.icons.tag('clock')} Auto-selected: Red</footer>" in timeout_html
    assert "⏰" not in _strip_tg_emoji(timeout_html)
    assert tg.lint_rich_html(timeout_html) == []


@pytest.mark.asyncio
async def test_ask_user_confirmation_rich_buttons(monkeypatch):
    tg = _tg_kit()
    calls = _install_fake_asend_card(monkeypatch)
    router = _router()

    @router.message(Command("sure"))
    async def sure(message: Message, state: FSMContext):
        ok = await ask_user_confirmation(message.chat.id, "Proceed?", state, timeout=2)
        await message.answer("yes" if ok else "no")

    client = BotClient(router, ask_user={"enabled": True})
    task = asyncio.create_task(client.send("/sure"))
    for _ in range(50):
        if calls:
            break
        await asyncio.sleep(0.02)
    assert len(calls) == 1
    prompt_html = calls[0]["html"]
    assert prompt_html.count('<tg-button-row align="left">') == 1
    assert 'data="choice_yes" style="primary">Yes</tg-button>' in prompt_html
    assert f'data="choice_no">{tg.icons.tag("cross")} No</tg-button>' in prompt_html
    assert tg.lint_rich_html(prompt_html) == []

    await client.callback("choice_yes", message_id=77, message_text="Proceed?", chat_id=DEFAULT_CHAT_ID)
    await task
    assert len(calls) == 2
    assert f"<footer>{tg.icons.tag('check')} Selected: Yes</footer>" in calls[1]["html"]


@pytest.mark.asyncio
async def test_ask_user_choice_raw_hint_replacement_and_cleanup(monkeypatch):
    tg = _tg_kit()
    calls = _install_fake_asend_card(monkeypatch)
    router = _router()

    @router.message(Command("hinted"))
    async def hinted(message: Message, state: FSMContext):
        res = await ask_user_choice_raw(
            message.chat.id, "Choose or type", ["a", "b"], state, timeout=2, add_hint=True, cleanup=False
        )
        await message.answer(f"res {res}")

    @router.message(Command("clean"))
    async def clean(message: Message, state: FSMContext):
        res = await ask_user_choice_raw(
            message.chat.id, "Temp choice", ["a", "b"], state, timeout=2, add_hint=True, cleanup=True
        )
        await message.answer(f"clean {getattr(res, 'text', res)}")

    client = BotClient(router, ask_user={"enabled": True})
    t1 = asyncio.create_task(client.send("/hinted"))
    for _ in range(50):
        if calls:
            break
        await asyncio.sleep(0.02)
    assert len(calls) == 1
    sent_hint_html = calls[0]["html"]
    assert f"<footer>{tg.icons.tag('bulb')} Tip: You can choose an option or type your own response.</footer>" in sent_hint_html
    assert tg.lint_rich_html(sent_hint_html) == []

    await client.callback("choice_a", message_id=77, message_text="Choose or type", chat_id=DEFAULT_CHAT_ID)
    await t1
    assert len(calls) == 2
    edited_html = calls[1]["html"]
    assert edited_html.count("<footer>") == 1
    assert "Tip:" not in edited_html
    assert f"<footer>{tg.icons.tag('check')} Selected: a</footer>" in edited_html

    calls.clear()
    t2 = asyncio.create_task(client.send("/clean"))
    for _ in range(50):
        if calls:
            break
        await asyncio.sleep(0.02)
    await client.send("custom reply")
    await t2
    assert len(calls) == 1
    assert any("clean custom reply" in t for t in client.texts())
    deleted = client.session.by_method("deleteMessage")
    assert any(getattr(m, "message_id", None) == 77 for m in deleted)
    assert len(deleted) >= 2


@pytest.mark.asyncio
async def test_answer_survives_when_the_question_message_cannot_be_edited():
    router = _router()

    @router.message(Command("choose"))
    async def choose(message: Message, state: FSMContext):
        pick = await ask_user_choice(message.chat.id, "Pick one", ["red", "blue"], state, timeout=2)
        await message.answer(f"picked {pick}")

    client = BotClient(router, ask_user={"enabled": True})
    edit = EditMessageText(chat_id=DEFAULT_CHAT_ID, message_id=1, text="Pick one")
    client.session.fail(
        "editMessageText", TelegramBadRequest(method=edit, message="message to edit not found")
    )
    task = asyncio.create_task(client.send("/choose"))
    for _ in range(50):
        if any("Pick one" in t for t in client.texts()):
            break
        await asyncio.sleep(0.02)
    await client.callback("choice_blue", message_text="Pick one")
    await task
    assert "picked blue" in client.texts()
    assert not input_manager._pending_requests


@pytest.mark.asyncio
async def test_default_choice_survives_when_the_timeout_note_cannot_be_shown():
    router = _router()

    @router.message(Command("choose"))
    async def choose(message: Message, state: FSMContext):
        pick = await ask_user_choice(message.chat.id, "Pick", ["red", "blue"], state, timeout=0.05)
        await message.answer(f"picked {pick}")

    client = BotClient(router, ask_user={"enabled": True})
    edit = EditMessageText(chat_id=DEFAULT_CHAT_ID, message_id=1, text="Pick")
    client.session.fail(
        "editMessageText", TelegramBadRequest(method=edit, message="message can't be edited")
    )
    await client.send("/choose")
    assert "picked red" in client.texts()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["choose", "typed", "clean", "late"])
async def test_answer_survives_when_the_rich_card_cannot_be_updated(monkeypatch, command):
    calls: list[dict] = []

    async def asend_card(token: str, chat_id: int, html: str, **kw):
        calls.append(kw)
        if kw.get("message_id"):
            return {"ok": False, "description": "message can't be edited"}
        return {"ok": True, "result": {"message_id": 77}}

    _patch_asend_card(monkeypatch, asend_card)
    router = _router()

    @router.message(Command(command))
    async def choose(message: Message, state: FSMContext):
        pick = await ask_user_choice_raw(
            message.chat.id, "Pick one", ["red", "blue"], state,
            timeout=0.05 if command == "late" else 2, cleanup=command == "clean",
        )
        await message.answer(f"picked {getattr(pick, 'text', pick)}")

    client = BotClient(router, ask_user={"enabled": True})
    client.session.fail(
        "deleteMessage",
        TelegramBadRequest(method=DeleteMessage(chat_id=DEFAULT_CHAT_ID, message_id=77), message="can't delete"),
    )
    task = asyncio.create_task(client.send(f"/{command}"))
    for _ in range(50):
        if calls:
            break
        await asyncio.sleep(0.02)
    if command == "choose":
        await client.callback("choice_blue", message_id=77, message_text="Pick one", chat_id=DEFAULT_CHAT_ID)
    elif command != "late":
        await client.send("green")
    await task
    expected = {"choose": "blue", "typed": "green", "clean": "green", "late": "None"}[command]
    assert f"picked {expected}" in client.texts()
    assert not input_manager._pending_requests
