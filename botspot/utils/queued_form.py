"""Opt-in forms on an existing QueueManager row, using the form_draft reducer.

No queue creation, inserts, timers, execution or automatic approval. The owner
stores FormRecord JSON in its existing QueueItem.data. Unknown sends retain a
persisted pending token; a new adapter refuses to resend them.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any
from uuid import uuid4

from aiogram import BaseMiddleware, Dispatcher
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from pydantic import BaseModel, ConfigDict

from botspot.components.features import user_interactions as ui
from botspot.components.new.queue_manager import Queue, QueueManager
from botspot.utils.form_draft import (
    Approve,
    Cancel,
    Consume,
    Draft,
    DraftPhase,
    DraftRefusal,
    Fill,
    FormSchema,
    Later,
    SkipOptional,
    SourceItem,
    bind_schema,
    next_questions,
    open_draft,
    reduce,
    write_back,
)


class FormRecord(BaseModel):
    """Typed source and draft envelope inside the owner's existing data field."""

    model_config = ConfigDict(extra="forbid")
    owner_user_id: int
    source: SourceItem
    form_schema: FormSchema
    draft: Draft | None = None
    pending: str | None = None


@dataclass
class PromptScope:
    owner: int
    choices: dict[str, str]
    response: str | None = None
    action: str | None = None
    answered: bool = False


class FormInputGuard(BaseMiddleware):
    """Bind actual ask_user input to private actor and nonce-bearing controls.

    Install before the existing user_interactions handlers. Other requests are
    untouched. Text remains text (typing 'cancel' never impersonates a button).
    """

    def __init__(self):
        self.active: dict[int, PromptScope] = {}
        self.inflight: set[int] = set()

    async def __call__(self, handler, event, data):
        if not isinstance(event, (Message, CallbackQuery)):
            return await handler(event, data)
        message = event.message if isinstance(event, CallbackQuery) else event
        if not isinstance(message, Message):
            return await handler(event, data)
        scope = self.active.get(message.chat.id)
        if scope is None:
            return await handler(event, data)
        actor = event.from_user
        if message.chat.type != "private" or actor is None or actor.id != scope.owner:
            return None
        request = ui.input_manager.get_active_request(message.chat.id)
        state = data.get("state")
        if request is None or state is None:
            return None
        if (await state.get_data()).get("handler_id") != request.handler_id:
            return None
        if scope.answered or request.response is not None:
            return None
        if isinstance(event, CallbackQuery):
            token = (event.data or "").removeprefix("choice_")
            if token not in scope.choices:
                return None
            scope.action = scope.choices[token]
            # Correlation stays in the incoming button; the existing renderer
            # gets a human label, never our nonce in its "Selected" receipt.
            label = {"later": "Later", "cancel": "Cancel", "skip": "Skip"}[scope.action]
            scope.response = label
            event = event.model_copy(update={"data": "choice_" + label})
        else:
            if not event.text or not event.text.strip() or event.text.startswith("/"):
                return None
            scope.response = event.text
        scope.answered = True
        return await handler(event, data)


def install_guard(dp: Dispatcher) -> FormInputGuard:
    guard = FormInputGuard()
    dp.message.outer_middleware(guard)
    dp.callback_query.outer_middleware(guard)
    return guard


class QueuedForm:
    def __init__(self, manager: QueueManager, guard: FormInputGuard, *, key: str = "default"):
        self.queue: Queue = manager.get_queue(key)
        self.guard = guard

    async def load(self, *, user_id: int, source_id: str) -> tuple[Any, str, FormRecord]:
        if user_id <= 0:
            raise DraftRefusal("other_user")
        rows = await self.queue.get_records(user_id=user_id)
        matches = []
        for row in rows:
            record = FormRecord.model_validate_json(row["data"])
            if record.source.source_id == source_id:
                if row.get("user_id") != user_id or record.owner_user_id != user_id:
                    raise DraftRefusal("other_user")
                if record.draft is not None and (
                    record.draft.owner_user_id != user_id or record.draft.source_id != source_id
                ):
                    raise DraftRefusal("other_source")
                matches.append((row["_id"], row["data"], record))
        if len(matches) != 1:
            raise DraftRefusal("missing" if not matches else "duplicate_source")
        return matches[0]

    async def _save(self, row_id: Any, before: str, record: FormRecord) -> str:
        after = record.model_dump_json()
        matched = await self.queue.update_data_if(
            row_id, user_id=record.owner_user_id, expected_data=before, data=after
        )
        if not matched:
            raise DraftRefusal("stale_record")
        actual_id, actual, _ = await self.load(
            user_id=record.owner_user_id, source_id=record.source.source_id
        )
        if actual_id != row_id or actual != after:
            raise DraftRefusal("persistence_unknown")
        return after

    @staticmethod
    def _private(user_id: int, chat_id: int):
        if user_id <= 0 or chat_id != user_id:
            raise DraftRefusal("private_owner_required")

    async def run(
        self,
        *,
        user_id: int,
        chat_id: int,
        source_id: str,
        state: FSMContext,
        timeout: float = 60,
    ) -> FormRecord:
        self._private(user_id, chat_id)
        # Reserve synchronously before any database await. Per-row CAS cannot
        # serialize different source rows competing for the same ask_user chat.
        if chat_id in self.guard.inflight or ui.input_manager.get_active_request(chat_id):
            raise DraftRefusal("question_active")
        self.guard.inflight.add(chat_id)
        try:
            return await self._run(
                user_id=user_id, chat_id=chat_id, source_id=source_id, state=state, timeout=timeout
            )
        finally:
            self.guard.inflight.remove(chat_id)

    async def _run(
        self, *, user_id: int, chat_id: int, source_id: str, state: FSMContext, timeout: float
    ) -> FormRecord:
        row_id, before, record = await self.load(user_id=user_id, source_id=source_id)
        if record.pending:
            raise DraftRefusal("delivery_unknown")
        if chat_id in self.guard.active or ui.input_manager.get_active_request(chat_id):
            raise DraftRefusal("question_active")
        draft = record.draft or open_draft(
            source=record.source,
            owner_user_id=user_id,
            schema=record.form_schema,
            draft_id=str(row_id),
        )
        if draft.schema_revision != record.form_schema.revision:
            draft = draft.model_copy(update={"approved": False})
        draft = bind_schema(draft, record.form_schema)
        draft = reduce(
            draft,
            record.form_schema,
            Consume(user_id=user_id),
            live_source_revision=record.source.revision,
        )
        record = record.model_copy(update={"draft": draft})
        before = await self._save(row_id, before, record)
        while draft.phase is DraftPhase.filling:
            key = next_questions(draft, record.form_schema)[0]
            spec = next(f for f in record.form_schema.fields if f.key == key)
            nonce = uuid4().hex
            labels = {"later": "Later", "cancel": "Cancel"}
            if not spec.required:
                labels = {"skip": "Skip", **labels}
            choices = {f"{nonce}:{action}": label for action, label in labels.items()}
            scope = PromptScope(user_id, {f"{nonce}:{action}": action for action in labels})
            # Commit intent before sending. Exceptions deliberately retain it. No resend.
            record = record.model_copy(update={"pending": nonce})
            before = await self._save(row_id, before, record)
            self.guard.active[chat_id] = scope
            question = (
                f"<b>{escape(record.source.label)}</b> · {escape(key)}"
                f"{' (optional)' if not spec.required else ''}\nType your answer."
            )
            try:
                if spec.required:
                    keyboard = InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(text=label, callback_data=f"choice_{token}")
                                for token, label in choices.items()
                            ]
                        ]
                    )
                    response = await ui.ask_user(
                        chat_id,
                        question,
                        state,
                        timeout=timeout,
                        reply_markup=keyboard,
                        notify_on_timeout=False,
                        parse_mode="HTML",
                    )
                else:
                    response = await ui.ask_user_choice(
                        chat_id,
                        question,
                        choices,
                        state,
                        timeout=timeout,
                        default_choice="__hold__",
                        highlight_default=False,
                        columns=3,
                        notify_on_timeout=False,
                        parse_mode="HTML",
                    )
            finally:
                # _ask_user_base sends before its try/finally. On uncertain send,
                # remove only our orphan request; persisted pending still holds.
                request = ui.input_manager.get_active_request(chat_id)
                state_data = await state.get_data()
                if request and state_data.get("handler_id") == request.handler_id:
                    ui.input_manager.remove_request(chat_id, request.handler_id)
                    await state.clear()
                self.guard.active.pop(chat_id, None)
            if not scope.answered and response in (None, "__hold__"):
                event = Later(user_id=user_id)
            elif not scope.answered or scope.response != response:
                raise DraftRefusal("unbound_response")
            elif scope.action == "later":
                event = Later(user_id=user_id)
            elif scope.action == "cancel":
                event = Cancel(user_id=user_id)
            elif scope.action == "skip":
                event = SkipOptional(user_id=user_id, field=key)
            else:
                assert response is not None
                event = Fill(user_id=user_id, field=key, value=response)
            draft = reduce(
                draft, record.form_schema, event, live_source_revision=record.source.revision
            )
            record = record.model_copy(
                update={
                    "draft": draft,
                    "pending": None,
                    "source": write_back(record.source, draft),
                }
            )
            before = await self._save(row_id, before, record)
        return record

    async def approve(self, *, user_id: int, chat_id: int, source_id: str) -> FormRecord:
        """Explicit separate action. This stores approval only; never executes."""
        self._private(user_id, chat_id)
        row_id, before, record = await self.load(user_id=user_id, source_id=source_id)
        if record.pending or record.draft is None:
            raise DraftRefusal("incomplete")
        draft = bind_schema(record.draft, record.form_schema)
        draft = reduce(
            draft,
            record.form_schema,
            Approve(user_id=user_id),
            live_source_revision=record.source.revision,
        )
        record = record.model_copy(update={"draft": draft})
        await self._save(row_id, before, record)
        return record
