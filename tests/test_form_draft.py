"""Blue box draft: postpone, resume the same item, refuse the wrong actor."""

import subprocess
import sys
from pathlib import Path

import pytest

from botspot.utils.form_draft import (
    BLUE_BOX,
    Approve,
    Cancel,
    Consume,
    DraftPhase,
    DraftRefusal,
    Fill,
    FixtureDraftStore,
    Later,
    SkipOptional,
    SourceItem,
    bind_schema,
    next_questions,
    open_draft,
    reduce,
    resume,
    schema_with_required,
    write_back,
)

ROOT = Path(__file__).resolve().parents[1]
OWNER = 7


def _item(source_id: str = "box-1", revision: str = "r1", **parsed: str) -> SourceItem:
    return SourceItem(source_id=source_id, revision=revision, label="Blue box", parsed=dict(parsed))


def _reduce(draft, event, revision="r1", schema=BLUE_BOX):
    return reduce(draft, schema, event, live_source_revision=revision)


def test_parsed_name_asks_only_location_and_returns_same_item():
    item = _item(name="Blue box")
    draft = open_draft(source=item, owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-1")
    draft = _reduce(draft, SkipOptional(user_id=OWNER, field="colour"))

    assert next_questions(draft, BLUE_BOX) == ["location"]
    returned = write_back(item, draft)
    assert returned.source_id == "box-1"
    assert returned.parsed["name"] == "Blue box"
    assert "location" not in returned.parsed
    assert draft.approved is False
    assert draft.phase is DraftPhase.filling


def test_fill_name_then_skip_optional_does_not_approve():
    item = _item()
    draft = open_draft(source=item, owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-1")
    draft = _reduce(draft, Fill(user_id=OWNER, field="name", value="Blue box"))
    draft = _reduce(draft, SkipOptional(user_id=OWNER, field="colour"))

    assert draft.values == {"name": "Blue box"}
    assert draft.skipped == ("colour",)
    assert next_questions(draft, BLUE_BOX) == ["location"]
    with pytest.raises(DraftRefusal) as refusal:
        _reduce(draft, Approve(user_id=OWNER))
    assert refusal.value.code == "incomplete"


def test_skip_required_and_empty_fill_are_refused():
    item = _item()
    draft = open_draft(source=item, owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-1")
    with pytest.raises(DraftRefusal) as required:
        _reduce(draft, SkipOptional(user_id=OWNER, field="location"))
    assert required.value.code == "required_field"
    with pytest.raises(DraftRefusal) as empty:
        _reduce(draft, Fill(user_id=OWNER, field="name", value="  "))
    assert empty.value.code == "empty"


@pytest.mark.asyncio
async def test_later_reconstructs_one_draft_then_completes_and_reopens():
    item = _item()
    draft = open_draft(source=item, owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-1")
    draft = _reduce(draft, Fill(user_id=OWNER, field="name", value="Blue box"))
    draft = _reduce(draft, SkipOptional(user_id=OWNER, field="colour"))
    draft = _reduce(draft, Later(user_id=OWNER))
    assert draft.phase is DraftPhase.postponed

    store = FixtureDraftStore()
    first_id = await store.save(draft)
    same_id = await store.save(draft)
    assert same_id == first_id
    assert await store.count(user_id=OWNER, source_id="box-1") == 1
    assert len(store.documents.docs) == 1
    assert store.documents.docs[0]["user_id"] == OWNER

    resumed = await resume(
        store,
        user_id=OWNER,
        source_id="box-1",
        schema=BLUE_BOX,
        live_source_revision="r1",
    )
    assert resumed.draft_id == "box-1"
    assert resumed.values["name"] == "Blue box"
    assert next_questions(resumed, BLUE_BOX) == ["location"]
    assert await store.count(user_id=OWNER, source_id="box-1") == 1

    resumed = _reduce(resumed, Fill(user_id=OWNER, field="location", value="shelf"))
    assert resumed.phase is DraftPhase.complete
    assert resumed.approved is False
    returned = write_back(item, resumed)
    assert returned.source_id == item.source_id
    assert returned.parsed == {"name": "Blue box", "location": "shelf"}

    approved = _reduce(resumed, Approve(user_id=OWNER))
    assert approved.approved is True
    grown = schema_with_required(BLUE_BOX, "weight")
    reopened = bind_schema(approved, grown)
    assert reopened.phase is DraftPhase.filling
    assert reopened.approved is False
    assert next_questions(reopened, grown) == ["weight"]
    with pytest.raises(DraftRefusal) as refusal:
        reduce(reopened, grown, Approve(user_id=OWNER), live_source_revision="r1")
    assert refusal.value.code == "incomplete"

    await store.save(approved)
    stored = await resume(
        store,
        user_id=OWNER,
        source_id="box-1",
        schema=grown,
        live_source_revision="r1",
    )
    assert stored.phase is DraftPhase.filling
    assert stored.approved is False
    assert next_questions(stored, grown) == ["weight"]
    assert await store.count(user_id=OWNER, source_id="box-1") == 1


@pytest.mark.asyncio
async def test_second_draft_id_cannot_replace_the_stored_item():
    item = _item()
    draft = open_draft(source=item, owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-1")
    draft = _reduce(draft, Fill(user_id=OWNER, field="name", value="Blue box"))
    draft = _reduce(draft, Later(user_id=OWNER))
    store = FixtureDraftStore()
    await store.save(draft)

    fresh = open_draft(source=item, owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-1b")
    with pytest.raises(DraftRefusal) as refusal:
        await store.save(fresh)
    assert refusal.value.code == "duplicate_draft"
    loaded = await store.load(user_id=OWNER, source_id="box-1")
    assert loaded is not None
    assert loaded.values["name"] == "Blue box"
    assert len(store.documents.docs) == 1


def test_cancel_cannot_consume_or_approve():
    draft = open_draft(source=_item(source_id="box-2"), owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-2")
    draft = _reduce(draft, Fill(user_id=OWNER, field="name", value="Blue box"))
    draft = _reduce(draft, Cancel(user_id=OWNER))
    assert draft.phase is DraftPhase.cancelled
    assert draft.approved is False

    with pytest.raises(DraftRefusal) as consume:
        _reduce(draft, Consume(user_id=OWNER))
    assert consume.value.code == "cancelled"
    with pytest.raises(DraftRefusal) as approve:
        _reduce(draft, Approve(user_id=OWNER))
    assert approve.value.code == "cancelled"
    with pytest.raises(DraftRefusal) as fill:
        _reduce(draft, Fill(user_id=OWNER, field="location", value="shelf"))
    assert fill.value.code == "cancelled"


@pytest.mark.asyncio
async def test_other_user_cannot_consume_or_approve():
    item = _item(source_id="box-3")
    draft = open_draft(source=item, owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-3")
    draft = _reduce(draft, Fill(user_id=OWNER, field="name", value="Blue box"))
    draft = _reduce(draft, SkipOptional(user_id=OWNER, field="colour"))
    draft = _reduce(draft, Later(user_id=OWNER))
    store = FixtureDraftStore()
    await store.save(draft)

    assert await store.load(user_id=99, source_id="box-3") is None
    with pytest.raises(DraftRefusal) as consume:
        _reduce(draft, Consume(user_id=99))
    assert consume.value.code == "other_user"

    draft = await resume(store, user_id=OWNER, source_id="box-3", schema=BLUE_BOX, live_source_revision="r1")
    draft = _reduce(draft, Fill(user_id=OWNER, field="location", value="shelf"))
    assert draft.phase is DraftPhase.complete
    with pytest.raises(DraftRefusal) as approve:
        _reduce(draft, Approve(user_id=99))
    assert approve.value.code == "other_user"
    assert draft.approved is False


def test_source_edit_cannot_consume_or_approve():
    draft = open_draft(source=_item(source_id="box-4"), owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-4")
    draft = _reduce(draft, Fill(user_id=OWNER, field="name", value="Blue box"))
    draft = _reduce(draft, SkipOptional(user_id=OWNER, field="colour"))
    draft = _reduce(draft, Later(user_id=OWNER))

    with pytest.raises(DraftRefusal) as consume:
        _reduce(draft, Consume(user_id=OWNER), revision="r2")
    assert consume.value.code == "source_changed"
    with pytest.raises(DraftRefusal) as fill:
        _reduce(draft, Fill(user_id=OWNER, field="location", value="shelf"), revision="r2")
    assert fill.value.code == "source_changed"

    finished = _reduce(draft, Consume(user_id=OWNER), revision="r1")
    finished = _reduce(finished, Fill(user_id=OWNER, field="location", value="shelf"))
    before = finished.approved
    with pytest.raises(DraftRefusal) as approve:
        _reduce(finished, Approve(user_id=OWNER), revision="r2")
    assert approve.value.code == "source_changed"
    assert finished.approved is before is False
    assert finished.phase is DraftPhase.complete

    edited = _item(source_id="box-4", revision="r2", name="Renamed")
    with pytest.raises(DraftRefusal) as returned:
        write_back(edited, finished)
    assert returned.value.code == "source_changed"
    assert edited.parsed == {"name": "Renamed"}
    assert edited.revision == "r2"


@pytest.mark.asyncio
async def test_store_does_not_construct_queue_manager(monkeypatch):
    def refuse_registry(*_args, **_kwargs):
        raise AssertionError("queue manager registry")

    monkeypatch.setattr(
        "botspot.components.new.queue_manager.QueueManager.__init__",
        refuse_registry,
    )
    store = FixtureDraftStore()
    draft = open_draft(source=_item(), owner_user_id=OWNER, schema=BLUE_BOX, draft_id="box-1")
    draft = _reduce(draft, Fill(user_id=OWNER, field="name", value="Blue box"))
    draft = _reduce(draft, Later(user_id=OWNER))
    await store.save(draft)
    loaded = await store.load(user_id=OWNER, source_id="box-1")
    assert loaded is not None
    assert loaded.values["name"] == "Blue box"


def test_cli_walks_blue_box_offline():
    script = ROOT / "examples" / "components_examples" / "form_draft_demo" / "cli.py"
    proc = subprocess.run(
        [sys.executable, str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "source box-1 Blue box" in out
    assert "asks location" in out
    assert "reconstruct asks location" in out
    assert "later box-1 drafts=1 " in out
    assert "return box-1 name=Blue box location=shelf" in out
    assert "phase=complete approved=no" in out
    assert "schema weight asks weight phase=filling approved=no" in out
    assert "reopened box-1 drafts=1 id=draft-1" in out
    assert "DEBUG" not in proc.stderr
    assert "Item before enrichment" not in proc.stderr
    assert "cancel consume=refused:cancelled approve=refused:cancelled" in out
    assert "other-user load=missing consume=refused:other_user approve=refused:other_user" in out
    assert (
        "source-edit consume=refused:source_changed "
        "approve=refused:source_changed return=refused:source_changed"
    ) in out
    assert out.strip().endswith("ok")
    assert "drafts=2" not in out
