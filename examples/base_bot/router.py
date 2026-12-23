from html import escape

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from botspot import commands_menu
from botspot.utils import send_rich_safe

from .app import App

router = Router()


@commands_menu.botspot_command("start", "Start the bot")
@router.message(CommandStart())
async def start_handler(message: Message, app: App):
    assert message.from_user is not None
    await send_rich_safe(
        message.chat.id,
        f"<p><b>Welcome to {escape(app.name)}</b></p>\n"
        f"<p>Hello, <b>{escape(message.from_user.full_name)}</b>. "
        "Use <code>/help</code> to see available commands.</p>",
    )


@commands_menu.botspot_command("help", "Show this help message")
@router.message(Command("help"))
async def help_handler(message: Message, app: App):
    """Basic help command handler"""
    await send_rich_safe(
        message.chat.id,
        f"<p><b>{escape(app.name)}</b></p>\n"
        "<ul>"
        "<li><code>/start</code> — Start the bot</li>"
        "<li><code>/help</code> — Show this help message</li>"
        "<li><code>/help_botspot</code> — Show Botspot help</li>"
        "</ul>",
    )
