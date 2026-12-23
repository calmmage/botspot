"""Cards, questions and videos when `tg_kit` is not installed."""

import asyncio
import sys

import pytest
from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from botspot.components.features.user_interactions import ask_user_choice, input_manager
from botspot.utils import _addons, _plain_kit, send_rich_safe
from tests.telegram import DEFAULT_CHAT_ID, BotClient


@pytest.fixture(autouse=True)
def _no_kit(monkeypatch):
    monkeypatch.setitem(sys.modules, "tg_kit", None)
    monkeypatch.setattr(_addons, "_local", None)
    input_manager._pending_requests = {}
    assert _addons.card_kit() is _plain_kit


def test_card_becomes_standard_telegram_html():
    card = (
        "<h3>Title</h3>\n<p>One <b>two</b></p>\n<ul><li>a</li><li>b</li></ul>"
        "<table><tr><td>x</td><td>y</td></tr></table><footer>end</footer><pre>keep\n  this</pre>"
    )
    text = _plain_kit.prepare(card)
    assert text == "<b>Title</b>\n\nOne <b>two</b>\n\n• a\n• b\n\nx · y\n\nend\n\n<pre>keep\n  this</pre>"
    assert _plain_kit.prepare("plain\n  text") == "plain\n  text"


@pytest.mark.asyncio
async def test_card_buttons_become_an_inline_keyboard():
    client = BotClient()
    await send_rich_safe(
        DEFAULT_CHAT_ID,
        '<p>Pick</p><tg-button-row><tg-button type="callback_data" data="a:1">Yes &amp; go</tg-button>'
        '<tg-button type="url" url="https://example.com/?a=1&amp;b=2">Site</tg-button></tg-button-row>',
    )
    sent = client.session.by_method("sendMessage")[-1]
    assert sent.text == "Pick"
    yes, site = sent.reply_markup.inline_keyboard[0]
    assert (yes.text, yes.callback_data) == ("Yes & go", "a:1")
    assert site.url == "https://example.com/?a=1&b=2"


@pytest.mark.asyncio
async def test_choice_question_works_from_buttons_to_answer():
    router = Router()

    @router.message(Command("choose"))
    async def choose(message: Message, state: FSMContext):
        answer = await ask_user_choice(message.chat.id, "Tea or coffee?", ["Tea", "Coffee"], state, timeout=2)
        await message.answer(f"got {answer}")

    client = BotClient(router, ask_user={"enabled": True})
    task = asyncio.create_task(client.send("/choose"))
    await asyncio.sleep(0.05)
    question = client.session.by_method("sendMessage")[-1]
    assert "Tea or coffee?" in question.text
    assert "<p>" not in question.text and "<footer>" not in question.text
    assert [b.text for row in question.reply_markup.inline_keyboard for b in row] == ["Tea", "Coffee"]
    await client.callback("choice_Coffee", message_id=1, message_text="Tea or coffee?", chat_id=DEFAULT_CHAT_ID)
    await task
    assert "got Coffee" in client.texts()
    assert "Selected: Coffee" in client.session.by_method("editMessageText")[0].text
