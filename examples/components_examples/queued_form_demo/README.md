# Continue the same queued item

Run the offline example from this checkout:

```sh
python -m examples.components_examples.queued_form_demo.offline
```

Blue box is fictional. Real QueueManager, Queue, Dispatcher, FSM and ask_user handlers run against one disposable in-memory collection and a fake aiogram BaseSession. Nothing reads a bot token, starts polling or calls Telegram, Mongo or a model.

The existing default queue row stores `FormRecord.model_dump_json()` in `QueueItem.data`: typed owner, `SourceItem`, `FormSchema`, optional `Draft`, and a pending prompt token. Its outer `user_id` must match the envelope owner, including single-user mode. This example expects the owner's queue data contract to be FormRecord; unrelated or malformed records fail validation. It does not migrate existing data or create a separate forms collection. The fixture seeds its one row; the adapter only updates that existing row.

For an already configured base_bot owner, call this example's `setup_dispatcher(dp, enabled=True)` once on its existing Dispatcher. It gets the existing default QueueManager queue. The default is `enabled=False`, which registers nothing and resolves no dependencies. Core BotManager continues to initialize QueueManager only when its existing flag is enabled and to register the existing user_interactions handlers. No new Core component or enable flag was added. This example supplies the dispatcher extension rather than invoking base_bot.main, which reads credentials and starts polling.

The commands are `/form box-1` and the separate `/approve_form box-1`. Completing fields never approves or executes anything. An owner integrates its own source ID instead of box-1. Only private chats whose actor ID equals chat ID are accepted. Text supplies values; nonce-bound buttons select Later, Cancel and optional Skip. Timeout postpones; it never defaults to Skip or approval. Returned answers update the same source's parsed values. A new required schema field reopens the draft on return; in-flight source/schema/owner edits reject stale answers.

`Queue.update_data_if` matches exact `_id`, `user_id`, and previous serialized data, sets only `data`, returns matched status, and never inserts. The adapter verifies readback. Unknown persistence cannot create duplicate drafts because it never inserts a draft row; a retry reads the same identity. A persisted pending prompt after uncertain sending is held as `delivery_unknown`, including across manager/FSM reconstruction. There is deliberately no resend/recovery button: existing-owner reconciliation must establish what happened before clearing that marker. Generic `send_safe` retries are avoided on the one-shot status reply. Final status delivery may remain unknown without changing the saved form.

One active form per registered owner chat is reserved before any database await; concurrent different source rows cannot steal the existing ask_user state. Do not register duplicate owner adapters on one dispatcher, or run parallel polling owners. Existing runtime ownership still applies.

```sh
python -m pytest -q -o log_cli=false tests/test_queued_form.py tests/test_form_draft.py tests/test_imports.py
```

Boundary evidence: actor and stale callback rejection; source/schema/owner CAS rejection; cancel; optional timeout; explicit approval; unknown send and three unknown-write positions; reconstruction; different-source concurrency. Captured requests and browser screenshots are not native Telegram rendering or live provider acceptance.
