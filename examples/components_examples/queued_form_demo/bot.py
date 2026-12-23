"""Explicit opt-in route for an already configured base_bot/QueueManager owner.

Call setup_dispatcher on the owner's Dispatcher. Core BotManager continues to
own user_interactions registration. This module never starts or configures a bot.
"""

from aiogram import Dispatcher
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from botspot.commands_menu import botspot_command
from botspot.components.new.queue_manager import get_queue_manager
from botspot.utils.queued_form import FormRecord, QueuedForm, install_guard


def summary(record: FormRecord) -> str:
    assert record.draft is not None
    phase = record.draft.phase.value
    return (
        record.source.label
        + " · "
        + {
            "postponed": "Saved for later. Continue with /form " + record.source.source_id,
            "complete": "Details saved. Approval is separate: /approve_form "
            + record.source.source_id,
            "cancelled": "Cancelled. Your saved details remain on this item.",
        }[phase]
    )


def setup_dispatcher(dp: Dispatcher, *, enabled: bool = False, manager=None):
    if not enabled:
        return None
    owner = QueuedForm(manager or get_queue_manager(), install_guard(dp))

    @botspot_command("form", "Continue item details")
    async def form(message: Message, command: CommandObject, state: FSMContext):
        if message.from_user is None:
            return None
        record = await owner.run(
            user_id=message.from_user.id,
            chat_id=message.chat.id,
            source_id=command.args or "",
            state=state,
        )
        # Direct one-shot status; send_safe's generic fallback retries unknown sends.
        await message.answer(summary(record), parse_mode=None)
        return record

    @botspot_command("approve_form", "Approve completed details")
    async def approve(message: Message, command: CommandObject):
        if message.from_user is None:
            return None
        record = await owner.approve(
            user_id=message.from_user.id, chat_id=message.chat.id, source_id=command.args or ""
        )
        await message.answer("Approved. No action was executed.", parse_mode=None)
        return record

    dp.message.register(form, Command("form"))
    dp.message.register(approve, Command("approve_form"))
    return owner
