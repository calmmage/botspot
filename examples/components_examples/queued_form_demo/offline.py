"""Real aiogram dispatcher/protocol, fake transport and disposable owner database."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, InlineKeyboardMarkup, Message, Update, User

from botspot.components.features import user_interactions as ui
from botspot.components.new.queue_manager import QueueItem, QueueManager, QueueManagerSettings
from botspot.utils.form_draft import BLUE_BOX, FixtureDocuments, SourceItem
from botspot.utils.queued_form import FormRecord
from examples.components_examples.queued_form_demo.bot import setup_dispatcher


class MemoryCollection(FixtureDocuments):
    """The same collection API used by Queue; only fault injection is added."""

    def __init__(self):
        super().__init__()
        self.unknown_write = False
        self.filters = []
        self.unknown_write_at = None

    async def update_one(self, filt, update):
        self.filters.append(deepcopy(filt))
        result = await super().update_one(filt, update)
        if self.unknown_write or len(self.filters) == self.unknown_write_at:
            self.unknown_write = False
            raise TimeoutError("fictional write committed; acknowledgement lost")
        return result


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.outbox = asyncio.Queue()
        self.transcript = []
        self.serial = 0
        self.unknown_send = False

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("Offline transport forbids downloads")
        yield b""  # pragma: no cover

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, AnswerCallbackQuery):
            return True
        if not isinstance(method, (SendMessage, EditMessageText)):
            raise AssertionError(f"Offline transport forbids {type(method).__name__}")
        self.serial += 1
        assert method.chat_id is not None
        assert method.reply_markup is None or isinstance(method.reply_markup, InlineKeyboardMarkup)
        message = Message(
            message_id=getattr(method, "message_id", None) or self.serial,
            date=datetime.now(timezone.utc),
            chat=Chat(id=int(method.chat_id), type="private"),
            from_user=User(id=bot.id, is_bot=True, first_name="Offline form"),
            text=method.text,
            reply_markup=method.reply_markup,
        ).as_(bot)
        self.transcript.append(
            {
                "method": type(method).__name__,
                "text": method.text,
                "buttons": [[b.text for b in row] for row in method.reply_markup.inline_keyboard]
                if method.reply_markup
                else [],
            }
        )
        if isinstance(method, SendMessage):
            await self.outbox.put(message)
            if self.unknown_send:
                self.unknown_send = False
                raise TimeoutError("fictional send accepted; acknowledgement lost")
        return message


class Rehearsal:
    """No .env, credentials, network, Mongo client, polling, model or singleton init."""

    def __init__(self, collection=None):
        self.collection = collection if collection is not None else MemoryCollection()
        self.stack = ExitStack()
        self.session = FakeSession()
        self.bot = Bot(token="123456:" + "A" * 35, session=self.session)
        self.dp = Dispatcher()
        self.update_id = 0

    def __enter__(self):
        db = {"botspot_queue_default": self.collection}
        with patch("botspot.utils.deps_getters.get_database", return_value=db):
            self.manager = QueueManager(
                QueueManagerSettings.model_construct(enabled=True), single_user_mode=False
            )
        # Existing owner config creates its usual queue. Adapter only gets it.
        self.queue = self.manager.create_queue(use_timestamp=False)
        deps = SimpleNamespace(bot=self.bot)
        self.stack.enter_context(
            patch("botspot.core.dependency_manager.get_dependency_manager", return_value=deps)
        )
        self.owner = setup_dispatcher(self.dp, enabled=True, manager=self.manager)
        assert self.owner is not None
        ui.setup_dispatcher(self.dp)  # The same Core registration, real handlers.
        return self

    def __exit__(self, *args):
        self.stack.close()

    async def seed(self):
        record = FormRecord(
            owner_user_id=7,
            source=SourceItem(source_id="box-1", revision="r1", label="Blue box"),
            form_schema=BLUE_BOX,
        )
        await self.queue.add_item(
            QueueItem.model_validate({"_id": "box-row", "data": record.model_dump_json()}),
            user_id=7,
        )

    def message(self, text, *, actor=7, chat=7):
        self.update_id += 1
        return Message(
            message_id=1000 + self.update_id,
            date=datetime.now(timezone.utc),
            chat=Chat(id=chat, type="private"),
            from_user=User(id=actor, is_bot=False, first_name="Fictional user"),
            text=text,
        )

    async def text(self, text, *, actor=7, chat=7):
        msg = self.message(text, actor=actor, chat=chat)
        return await self.dp.feed_update(self.bot, Update(update_id=self.update_id, message=msg))

    async def click(self, prompt, label, *, actor=7, data=None):
        self.update_id += 1
        if data is None:
            data = next(
                b.callback_data
                for row in prompt.reply_markup.inline_keyboard
                for b in row
                if b.text == label
            )
        callback = CallbackQuery(
            id=str(self.update_id),
            from_user=User(id=actor, is_bot=False, first_name="Fictional user"),
            chat_instance="offline",
            message=prompt,
            data=data,
        )
        return await self.dp.feed_update(
            self.bot, Update(update_id=self.update_id, callback_query=callback)
        )

    async def prompt(self):
        return await asyncio.wait_for(self.session.outbox.get(), timeout=2)

    async def read(self):
        assert self.owner is not None
        return (await self.owner.load(user_id=7, source_id="box-1"))[2]


async def demo():
    with Rehearsal() as first:
        await first.seed()
        task = asyncio.create_task(first.text("/form box-1"))
        prompt = await first.prompt()
        assert "name" in prompt.text
        await first.text("Blue box")
        prompt = await first.prompt()
        assert "location" in prompt.text
        await first.click(prompt, "Later")
        paused = await task
        assert paused.source.parsed == {"name": "Blue box"}
        captured = list(first.session.transcript)
        collection = first.collection
    # New manager, dispatcher, bot, FSM and adapter; only owner collection survives.
    with Rehearsal(collection) as second:
        task = asyncio.create_task(second.text("/form box-1"))
        prompt = await second.prompt()
        assert "location" in prompt.text
        await second.text("shelf")
        prompt = await second.prompt()
        assert "colour (optional)" in prompt.text
        await second.click(prompt, "Skip")
        completed = await task
        assert completed.draft.approved is False
        assert completed.source.source_id == "box-1"
        assert completed.source.parsed == {"name": "Blue box", "location": "shelf"}
        assert len(collection.docs) == 1
        captured.extend(second.session.transcript)
        print("Later → reconstructed QueueManager → location → optional Skip")
        print("same row=box-row source=box-1 rows=1 values=Blue box,shelf approved=false")
        print("ok — actual dispatcher, fake transport; no provider calls")
        return captured


if __name__ == "__main__":
    asyncio.run(demo())
