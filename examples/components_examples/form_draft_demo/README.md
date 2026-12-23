# Form draft demo

Postpone the unfinished fields of one item, then continue only what is still required.

> be able to postpone processing / filling out the details about an item

Fictional item: Blue box. Required `name` and `location`. Optional `colour`.

```bash
python examples/components_examples/form_draft_demo/cli.py
```

Run it from the Botspot checkout. It prints the walk on stdout and does not call Telegram, a model, or a database.

The reducer is `botspot/utils/form_draft.py`. The fixture store keeps one `QueueItem` per owner and source id. It does not register a queue, a collection, or a scheduler.

What this run shows:

- Fill name, skip colour, and the only question left is location.
- Later stores that draft. Reconstructing it asks location again and returns the same `box-1`.
- Location completes the draft. Adding required `weight` reopens it and asks only `weight`.
- Cancel, another user, and an edited source cannot consume or approve the draft.

Which real bot schema adopts this is still open. This demo does not wire `ask_user` or the live queue.
