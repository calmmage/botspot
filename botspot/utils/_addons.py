"""Optional add-ons: the `tg_kit` card package and a local friends list. Botspot works without both."""

from typing import Any

try:
    from botspot import _local
except ImportError:
    _local = None


def card_kit() -> Any:
    """`tg_kit` when it is installed, plain Telegram HTML with an ordinary keyboard otherwise."""
    try:
        import tg_kit
    except ImportError:
        from botspot.utils import _plain_kit as tg_kit
    return tg_kit


def is_local_friend(user_id: int | None) -> bool:
    return _local is not None and _local.is_friend(user_id)
