"""Offline Blue box draft. No Telegram, network, model, or database.

Run from anywhere:

    python examples/components_examples/form_draft_demo/cli.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from botspot.utils.form_draft import (  # noqa: E402
    BLUE_BOX,
    Approve,
    Cancel,
    Consume,
    Draft,
    DraftEvent,
    DraftPhase,
    DraftRefusal,
    Fill,
    FixtureDraftStore,
    FormSchema,
    Later,
    SkipOptional,
    SourceItem,
    next_questions,
    open_draft,
    reduce,
    resume,
    schema_with_required,
    write_back,
)


def _attempt(
    draft: Draft,
    schema: FormSchema,
    event: DraftEvent,
    revision: str,
) -> str:
    try:
        reduce(draft, schema, event, live_source_revision=revision)
    except DraftRefusal as refusal:
        return f"refused:{refusal.code}"
    return "accepted"


def _return_line(item: SourceItem, draft: Draft) -> str:
    parts = [f"{key}={value}" for key, value in draft.values.items()]
    if draft.skipped:
        parts.append("skipped=" + ",".join(draft.skipped))
    parts.append(f"phase={draft.phase.value}")
    parts.append("approved=" + ("yes" if draft.approved else "no"))
    return f"return {item.source_id} " + " ".join(parts)


async def walkthrough() -> list[str]:
    lines: list[str] = []
    store = FixtureDraftStore()
    owner = 7
    item = SourceItem(source_id="box-1", revision="r1", label="Blue box")
    draft = open_draft(source=item, owner_user_id=owner, schema=BLUE_BOX, draft_id="box-1")

    lines.append(f"source {item.source_id} {item.label}")
    draft = reduce(
        draft,
        BLUE_BOX,
        Fill(user_id=owner, field="name", value="Blue box"),
        live_source_revision=item.revision,
    )
    lines.append("filled name")
    draft = reduce(
        draft,
        BLUE_BOX,
        SkipOptional(user_id=owner, field="colour"),
        live_source_revision=item.revision,
    )
    lines.append("skipped colour")
    lines.append("asks " + ",".join(next_questions(draft, BLUE_BOX)))
    lines.append(_return_line(write_back(item, draft), draft))

    draft = reduce(draft, BLUE_BOX, Later(user_id=owner), live_source_revision=item.revision)
    queued = await store.save(draft)
    drafts = await store.count(user_id=owner, source_id=item.source_id)
    lines.append(f"later {item.source_id} drafts={drafts} id={queued}")

    resumed = await resume(
        store,
        user_id=owner,
        source_id=item.source_id,
        schema=BLUE_BOX,
        live_source_revision=item.revision,
    )
    lines.append("reconstruct asks " + ",".join(next_questions(resumed, BLUE_BOX)))
    resumed = reduce(
        resumed,
        BLUE_BOX,
        Fill(user_id=owner, field="location", value="shelf"),
        live_source_revision=item.revision,
    )
    lines.append("filled location")
    returned = write_back(item, resumed)
    lines.append(_return_line(returned, resumed))
    if returned.source_id != item.source_id:
        raise DraftRefusal("other_source")
    completed_id = await store.save(resumed)
    if completed_id != queued:
        raise DraftRefusal("duplicate_draft")

    approved = reduce(
        resumed,
        BLUE_BOX,
        Approve(user_id=owner),
        live_source_revision=item.revision,
    )
    lines.append(f"approve {item.source_id} approved={'yes' if approved.approved else 'no'}")
    await store.save(approved)

    grown = schema_with_required(BLUE_BOX, "weight")
    reopened = await resume(
        store,
        user_id=owner,
        source_id=item.source_id,
        schema=grown,
        live_source_revision=item.revision,
    )
    asked = ",".join(next_questions(reopened, grown))
    lines.append(
        f"schema weight asks {asked} phase={reopened.phase.value} "
        f"approved={'yes' if reopened.approved else 'no'}"
    )
    reopened_id = await store.save(reopened)
    drafts_after = await store.count(user_id=owner, source_id=item.source_id)
    lines.append(f"reopened {item.source_id} drafts={drafts_after} id={reopened_id}")

    cancel_item = SourceItem(source_id="box-2", revision="r1", label="Blue box")
    cancelled = open_draft(
        source=cancel_item, owner_user_id=owner, schema=BLUE_BOX, draft_id="box-2"
    )
    cancelled = reduce(
        cancelled,
        BLUE_BOX,
        Fill(user_id=owner, field="name", value="Blue box"),
        live_source_revision=cancel_item.revision,
    )
    cancelled = reduce(
        cancelled, BLUE_BOX, Cancel(user_id=owner), live_source_revision=cancel_item.revision
    )
    lines.append(
        "cancel "
        f"consume={_attempt(cancelled, BLUE_BOX, Consume(user_id=owner), 'r1')} "
        f"approve={_attempt(cancelled, BLUE_BOX, Approve(user_id=owner), 'r1')}"
    )

    other_item = SourceItem(source_id="box-3", revision="r1", label="Blue box")
    other = open_draft(source=other_item, owner_user_id=owner, schema=BLUE_BOX, draft_id="box-3")
    other = reduce(
        other,
        BLUE_BOX,
        Fill(user_id=owner, field="name", value="Blue box"),
        live_source_revision="r1",
    )
    other = reduce(other, BLUE_BOX, SkipOptional(user_id=owner, field="colour"), live_source_revision="r1")
    other = reduce(
        other,
        BLUE_BOX,
        Fill(user_id=owner, field="location", value="shelf"),
        live_source_revision="r1",
    )
    other = reduce(other, BLUE_BOX, Approve(user_id=owner), live_source_revision="r1")
    await store.save(other)
    hidden = await store.load(user_id=99, source_id=other_item.source_id)
    lines.append(
        "other-user "
        f"load={'missing' if hidden is None else 'present'} "
        f"consume={_attempt(other, BLUE_BOX, Consume(user_id=99), 'r1')} "
        f"approve={_attempt(other, BLUE_BOX, Approve(user_id=99), 'r1')}"
    )

    edited = SourceItem(source_id="box-4", revision="r1", label="Blue box")
    stale = open_draft(source=edited, owner_user_id=owner, schema=BLUE_BOX, draft_id="box-4")
    stale = reduce(
        stale,
        BLUE_BOX,
        Fill(user_id=owner, field="name", value="Blue box"),
        live_source_revision="r1",
    )
    stale = reduce(stale, BLUE_BOX, SkipOptional(user_id=owner, field="colour"), live_source_revision="r1")
    stale = reduce(stale, BLUE_BOX, Later(user_id=owner), live_source_revision="r1")
    await store.save(stale)
    edited_live = edited.model_copy(update={"revision": "r2", "parsed": {"name": "Renamed"}})
    try:
        write_back(edited_live, stale)
        returned = "accepted"
    except DraftRefusal as refusal:
        returned = f"refused:{refusal.code}"
    lines.append(
        "source-edit "
        f"consume={_attempt(stale, BLUE_BOX, Consume(user_id=owner), 'r2')} "
        f"approve={_attempt(stale, BLUE_BOX, Approve(user_id=owner), 'r2')} "
        f"return={returned}"
    )
    if stale.phase is not DraftPhase.postponed or stale.approved:
        raise DraftRefusal("source_changed")
    lines.append("ok")
    return lines


def main() -> None:
    from loguru import logger

    # Queue.add_item logs the stored payload at debug. The walk is the output.
    logger.disable("botspot.components.new.queue_manager")
    for line in asyncio.run(walkthrough()):
        print(line)


if __name__ == "__main__":
    main()
