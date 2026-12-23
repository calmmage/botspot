# Botspot

- Always bump `version` in `pyproject.toml` when there are changes.
- “EXTREME MINIMALISM”, “USE BOTSPOT DEFAULTS”, “ONE FEATURE AT A TIME”: use `base_bot`, `commands_menu` and default component settings.
- Use components through `deps` or dedicated getters. System-level error handling owns logging/reporting; do not add local exception handlers. Types: Pydantic; formatting: Black/isort, 100 columns.
- Setup: `make setup` → `make doctor`. Tests: `make test`; lint: `make check`; format: `make fix`. Setup neither collects Telegram credentials nor starts a live bot.
- Adding components or implementing a queue bot: [guide and examples](AGENT_GUIDE.md). Registration touches settings, dependency manager, bot manager, getter and an `examples/base_bot` example.

