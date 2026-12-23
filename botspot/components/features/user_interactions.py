"""Interactive user prompt and inline choice helpers for botspot bots."""

import asyncio
from datetime import datetime
from typing import Any, Awaitable

from aiogram import Bot, F, types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InaccessibleMessage, InlineKeyboardMarkup, Message
from botspot.components.features._user_interaction_cards import (
    build_prompt_html,
    late_response_html,
    markup_buttons_html,
    prepare_choice_prompt,
    question_html,
    selected_card_html,
    timeout_card_html,
)
from botspot.components.middlewares.i18n import t
from botspot.utils.internal import get_logger
from botspot.utils.rich_safe import _tg_kit, edit_rich_safe, send_rich_safe
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings

logger = get_logger()


class AskUserSettings(BaseSettings):
    enabled: bool = True
    default_timeout: int = 1200

    class Config:
        env_prefix = "BOTSPOT_ASK_USER_"
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


class UserInputState(StatesGroup):
    waiting = State()


class PendingRequest(BaseModel):
    question: str
    handler_id: str
    created_at: datetime = Field(default_factory=datetime.now)
    event: asyncio.Event | None = None
    response: str | None = None
    raw_response: Message | None = None
    question_html: str = ""
    choices: dict[str, str] | None = None
    cleanup: bool = False
    card_updated: bool = False

    class Config:
        arbitrary_types_allowed = True

    def __init__(self, **data):
        super().__init__(**data)
        if self.event is None:
            self.event = asyncio.Event()


class UserInputManager:
    def __init__(self):
        self._pending_requests: dict[int, dict[str, PendingRequest]] = {}

    def add_request(
        self, chat_id: int, handler_id: str, question: str, *,
        question_html: str = "", choices: dict[str, str] | None = None, cleanup: bool = False,
    ) -> None:
        self._pending_requests.setdefault(chat_id, {})[handler_id] = PendingRequest(
            question=question, handler_id=handler_id,
            question_html=question_html, choices=choices, cleanup=cleanup,
        )

    def get_active_request(self, chat_id: int) -> PendingRequest | None:
        requests = self._pending_requests.get(chat_id)
        return min(requests.values(), key=lambda req: req.created_at) if requests else None

    def remove_request(self, chat_id: int, handler_id: str) -> None:
        if chat_id in self._pending_requests:
            self._pending_requests[chat_id].pop(handler_id, None)
            if not self._pending_requests[chat_id]:
                del self._pending_requests[chat_id]


input_manager = UserInputManager()


async def _tidy_question(action: Awaitable[Any]) -> None:
    """Edit or delete a question message. A failure never costs the user's answer."""
    try:
        await action
    except (TelegramAPIError, RuntimeError, OSError) as e:
        logger.warning(f"Could not update the question message: {type(e).__name__}")


def _resolve_timeout(timeout: float | None, deps: Any) -> float | None:
    resolved = deps.botspot_settings.ask_user.default_timeout if timeout is None else timeout
    return None if resolved == 0 else resolved


async def _cleanup_prompt_messages(
    bot: Bot, chat_id: int, sent_message: Any, mid: int | None, raw_response: Message | None
) -> None:
    if isinstance(sent_message, Message):
        await _tidy_question(sent_message.delete())
    elif mid is not None:
        await _tidy_question(bot.delete_message(chat_id, mid))
    if raw_response:
        await _tidy_question(raw_response.delete())


async def _edit_card(chat_id: int, mid: int | None, html_text: str) -> None:
    if mid is None:
        return
    await _tidy_question(edit_rich_safe(chat_id, mid, html_text, fallback_markup=None, auto_icons=False))


async def _finalize_answered_prompt(
    bot: Bot, chat_id: int, sent_message: Any, mid: int | None, request: PendingRequest,
    base_html: str, *, cleanup: bool, has_markup: bool, return_raw: bool,
) -> str | Message | None:
    if cleanup:
        await _cleanup_prompt_messages(bot, chat_id, sent_message, mid, request.raw_response)
    elif has_markup and not request.card_updated:
        await _edit_card(chat_id, mid, base_html)
    return request.raw_response if (return_raw and request.raw_response is not None) else request.response


async def _ask_user_base(
    chat_id: int, question: str, state: FSMContext, timeout: float | None = None,
    reply_markup: InlineKeyboardMarkup | None = None, notify_on_timeout: bool = True,
    default_choice: str | None = None, return_raw: bool = False, cleanup: bool = False, *,
    buttons_html: str | None = None, add_hint: bool = False, choice_map: dict[str, str] | None = None,
    **kwargs,
) -> str | Message | None:
    """Base function for asking user questions with optional rich inline buttons."""
    from botspot.core.dependency_manager import get_dependency_manager

    if not question or not question.strip():
        raise ValueError("Message text cannot be empty")
    if default_choice is not None and return_raw:
        raise ValueError("Cannot return default choice when return_raw is True - conflict of return types")

    deps = get_dependency_manager()
    tg = _tg_kit()
    base_html = question_html(tg, question, parse_mode=kwargs.pop("parse_mode", None))
    resolved_buttons = buttons_html or markup_buttons_html(tg, reply_markup)
    full_html = build_prompt_html(tg, base_html, add_hint=add_hint, buttons_html=resolved_buttons)

    handler_id = f"ask_{id(question)}_{datetime.now().timestamp()}"
    await state.set_state(UserInputState.waiting)
    await state.update_data(handler_id=handler_id)
    input_manager.add_request(chat_id, handler_id, question, question_html=base_html, choices=choice_map, cleanup=cleanup)
    request = input_manager.get_active_request(chat_id)
    if not request:
        logger.error("Failed to create request")
        return None
    assert request.event is not None

    sent_message = await send_rich_safe(chat_id, full_html, fallback_markup=reply_markup, auto_icons=False, **kwargs)
    mid = getattr(sent_message, "message_id", None)
    has_markup = bool(resolved_buttons or isinstance(reply_markup, InlineKeyboardMarkup) or getattr(sent_message, "reply_markup", None))

    try:
        await asyncio.wait_for(request.event.wait(), timeout=_resolve_timeout(timeout, deps))
        return await _finalize_answered_prompt(
            deps.bot, chat_id, sent_message, mid, request, base_html,
            cleanup=cleanup, has_markup=has_markup, return_raw=return_raw,
        )
    except TimeoutError:
        if notify_on_timeout:
            await _edit_card(
                chat_id, mid, timeout_card_html(tg, base_html, default_choice, choice_map)
            )
        return default_choice
    finally:
        input_manager.remove_request(chat_id, handler_id)
        await state.clear()


async def ask_user(
    chat_id: int, question: str, state: FSMContext,
    timeout: float | None = 60.0, cleanup: bool = False, **kwargs,
) -> str | None:
    """Ask user a question and wait for text response."""
    res = await _ask_user_base(chat_id, question, state, timeout, cleanup=cleanup, **kwargs)
    return res if isinstance(res, str) or res is None else res.text


async def ask_user_raw(
    chat_id: int, question: str, state: FSMContext,
    timeout: float | None = 60.0, cleanup: bool = False, **kwargs,
) -> Message | None:
    """Ask user a question and return the raw reply Message."""
    res = await _ask_user_base(chat_id, question, state, timeout=timeout, return_raw=True, cleanup=cleanup, **kwargs)
    return res if isinstance(res, Message) else None


async def _ask_choice_base(
    chat_id: int, question: str, choices: list[str] | dict[str, str], state: FSMContext, *,
    timeout: float | None = 60.0, default_choice: str | None = None, highlight_default: bool = True,
    cleanup: bool = False, add_hint: bool = False, return_raw: bool = False, columns: int | None = 3,
    button_icons: dict[str, str] | None = None, **kwargs,
) -> str | Message | None:
    """Shared implementation for choice-button user prompts."""
    tg = _tg_kit()
    choice_map, resolved_default, buttons_html, keyboard = prepare_choice_prompt(
        tg, choices, default_choice, highlight_default, columns, button_icons=button_icons
    )
    return await _ask_user_base(
        chat_id=chat_id, question=question, state=state, timeout=timeout,
        reply_markup=keyboard, default_choice=None if return_raw else resolved_default,
        return_raw=return_raw, cleanup=cleanup, buttons_html=buttons_html,
        add_hint=add_hint, choice_map=choice_map, **kwargs,
    )


async def ask_user_choice(
    chat_id: int, question: str, choices: list[str] | dict[str, str], state: FSMContext,
    timeout: float | None = 60.0, default_choice: str | None = None, highlight_default: bool = True,
    cleanup: bool = False, columns: int | None = 3, **kwargs,
) -> str | None:
    """Ask user to choose from options using compact rich inline buttons."""
    res = await _ask_choice_base(
        chat_id, question, choices, state, timeout=timeout, default_choice=default_choice,
        highlight_default=highlight_default, cleanup=cleanup, columns=columns, **kwargs,
    )
    return res if isinstance(res, str) or res is None else res.text


async def handle_user_input(message: types.Message, state: FSMContext) -> None:
    """Handler for user text responses."""
    if await state.get_state() != UserInputState.waiting:
        return

    chat_id = message.chat.id
    handler_id = (await state.get_data()).get("handler_id")
    active_request = input_manager.get_active_request(chat_id)
    if not active_request or active_request.handler_id != handler_id:
        await send_rich_safe(chat_id, late_response_html(_tg_kit()), auto_icons=False)
        await state.clear()
        return

    active_request.raw_response = message
    active_request.response = message.text
    assert active_request.event is not None
    active_request.event.set()


async def ask_user_confirmation(
    chat_id: int, question: str, state: FSMContext, timeout: float | None = 60.0,
    default_choice: bool | None = True, cleanup: bool = False, **kwargs,
) -> bool | None:
    """Ask user a yes/no confirmation question using compact inline buttons."""
    default = "yes" if default_choice else "no"
    result = await _ask_choice_base(
        chat_id=chat_id, question=question, choices={"yes": "Yes", "no": "No"},
        state=state, timeout=timeout, default_choice=default, cleanup=cleanup,
        columns=2, button_icons={"yes": "check", "no": "cross"}, **kwargs,
    )
    return True if result == "yes" else (False if result == "no" else None)


async def ask_user_choice_raw(
    chat_id: int, question: str, choices: list[str] | dict[str, str], state: FSMContext,
    timeout: float | None = 60.0, default_choice: str | None = None, highlight_default: bool = True,
    cleanup: bool = False, add_hint: bool = False, columns: int | None = 3, **kwargs,
) -> str | Message | None:
    """Ask user to choose from options using inline buttons or return the raw reply Message."""
    return await _ask_choice_base(
        chat_id, question, choices, state, timeout=timeout, default_choice=default_choice,
        highlight_default=highlight_default, cleanup=cleanup, add_hint=add_hint,
        return_raw=True, columns=columns, **kwargs,
    )


async def handle_choice_callback(callback_query: types.CallbackQuery, state: FSMContext):
    """Handle inline choice callback clicks cleanly without duplicate edits."""
    assert callback_query.data is not None and callback_query.from_user is not None
    logger.info(f"Received choice callback: {callback_query.data} from {callback_query.from_user}")
    if not callback_query.data.startswith("choice_"):
        return

    assert callback_query.message is not None
    chat_id = callback_query.message.chat.id
    handler_id = (await state.get_data()).get("handler_id")
    active_request = input_manager.get_active_request(chat_id)
    if not active_request or active_request.handler_id != handler_id:
        await callback_query.answer(t("user_interactions.choice_invalid"))
        return
    if active_request.response is not None:
        await callback_query.answer(t("user_interactions.choice_recorded"))
        return

    choice = callback_query.data[7:]
    active_request.response = choice
    tg = _tg_kit()
    label = active_request.choices.get(choice, choice) if active_request.choices else choice
    msg_text = callback_query.message.text if not isinstance(callback_query.message, InaccessibleMessage) else None
    base_html = active_request.question_html or question_html(tg, msg_text or active_request.question)
    should_edit = not active_request.cleanup
    if should_edit:
        active_request.card_updated = True
    assert active_request.event is not None
    active_request.event.set()

    await callback_query.answer()
    assert not isinstance(callback_query.message, InaccessibleMessage)
    if not should_edit:
        return

    new_html = selected_card_html(tg, base_html, label)
    try:
        await edit_rich_safe(chat_id, callback_query.message.message_id, new_html, auto_icons=False, fallback_markup=None)
    except TelegramBadRequest as e:
        lower = str(e).lower()
        if "message to edit not found" in lower:
            logger.debug("Message was cleaned up, skipping edit")
        elif "message is not modified" in lower:
            logger.debug("Message content not modified when removing buttons")
        else:
            logger.warning(f"Failed to edit message after choice selection: {e}")
    except Exception as e:
        logger.warning(f"Failed to edit message after choice selection: {e}")


def setup_dispatcher(dp):
    """Register message and callback handlers."""
    dp.message.register(handle_user_input, UserInputState.waiting)
    dp.message.register(handle_user_input, UserInputState.waiting, ~F.text.startswith("/"))
    dp.callback_query.register(
        handle_choice_callback,
        lambda c: c.data and c.data.startswith("choice_"),
        UserInputState.waiting,
    )
