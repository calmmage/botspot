"""Only the new owner boundary and actual dispatcher journeys, all offline."""

import asyncio

import pytest
from aiogram import Dispatcher

from botspot.components.features import user_interactions as ui
from botspot.utils.form_draft import DraftPhase, DraftRefusal, schema_with_required
from examples.components_examples.queued_form_demo.bot import setup_dispatcher
from examples.components_examples.queued_form_demo.offline import Rehearsal, demo


@pytest.mark.asyncio
async def test_real_dispatcher_later_reconstruction_optional_skip_same_item():
    transcript = await demo()
    assert any("location" in row["text"] for row in transcript)
    assert any("Approval is separate" in row["text"] for row in transcript)


def test_disabled_route_does_not_resolve_owner_or_register_handlers():
    dp = Dispatcher()
    assert setup_dispatcher(dp) is None
    assert not dp.message.handlers
    assert not dp.callback_query.handlers


@pytest.mark.asyncio
async def test_conditional_queue_update_is_owner_scoped_and_stale_safe():
    with Rehearsal() as r:
        await r.seed()
        original = r.collection.docs[0]["data"]
        for actor, before in ((99, original), (7, "stale")):
            assert not await r.queue.update_data_if(
                "box-row", user_id=actor, expected_data=before, data="overwritten"
            )
        assert r.collection.docs[0]["data"] == original
        assert len(r.collection.docs) == 1
        assert r.collection.filters[-1] == {"_id": "box-row", "user_id": 7, "data": "stale"}


@pytest.mark.asyncio
async def test_foreign_actor_stale_callback_and_unknown_choice_do_not_answer():
    with Rehearsal() as r:
        await r.seed()
        task = asyncio.create_task(r.text("/form box-1"))
        name = await r.prompt()
        await r.click(name, "Cancel", actor=99)
        await r.text("intruder", actor=99)
        await r.click(name, "", data="choice_approve")
        assert (await r.read()).draft.values == {}
        assert not task.done()
        await r.text("Blue box")
        location = await r.prompt()
        await r.click(name, "Cancel")  # Old prompt, same actor and same current FSM.
        assert not task.done()
        assert (await r.read()).draft.phase is DraftPhase.filling
        await r.click(location, "Later")
        record = await task
        assert record.draft.values == {"name": "Blue box"}
        assert record.draft.phase is DraftPhase.postponed


@pytest.mark.asyncio
async def test_blank_answer_keeps_same_prompt_open_for_valid_answer():
    with Rehearsal() as r:
        await r.seed()
        task = asyncio.create_task(r.text("/form box-1"))
        await r.prompt()
        pending = (await r.read()).pending
        sent = len(r.session.transcript)
        await r.text("   \t\n")
        assert not task.done()
        assert (await r.read()).pending == pending
        assert len(r.session.transcript) == sent
        await r.text("Blue box")
        location = await r.prompt()
        assert "location" in location.text
        await r.click(location, "Later")
        record = await task
        assert record.pending is None
        assert record.draft.values == {"name": "Blue box"}
        assert record.draft.phase is DraftPhase.postponed
        assert len(r.collection.docs) == 1


@pytest.mark.asyncio
async def test_cancel_refuses_resume_and_approval_without_consuming():
    with Rehearsal() as r:
        await r.seed()
        task = asyncio.create_task(r.text("/form box-1"))
        prompt = await r.prompt()
        await r.click(prompt, "Cancel")
        record = await task
        assert record.draft.phase is DraftPhase.cancelled
        assert record.source.parsed == {}
        for command in ("/form box-1", "/approve_form box-1"):
            with pytest.raises(DraftRefusal, match="cancelled"):
                await r.text(command)
        assert not (await r.read()).draft.approved


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["source", "schema", "owner"])
async def test_changed_source_schema_or_owner_cannot_take_inflight_answer(change):
    with Rehearsal() as r:
        await r.seed()
        task = asyncio.create_task(r.text("/form box-1"))
        await r.prompt()
        current = await r.read()
        if change == "source":
            current.source.revision = "r2"
        elif change == "schema":
            current.form_schema = schema_with_required(current.form_schema, "weight")
        else:
            r.collection.docs[0]["user_id"] = 99
        r.collection.docs[0]["data"] = current.model_dump_json()
        await r.text("stale answer")
        with pytest.raises(DraftRefusal, match="stale_record"):
            await task
        assert r.collection.docs[0]["data"] == current.model_dump_json()
        assert current.draft.values == {}


@pytest.mark.asyncio
async def test_unknown_send_reconstructed_owner_holds_and_does_not_resend():
    with Rehearsal() as r:
        await r.seed()
        r.session.unknown_send = True
        with pytest.raises(TimeoutError, match="send accepted"):
            await r.text("/form box-1")
        assert (await r.read()).pending
        assert ui.input_manager.get_active_request(7) is None
        collection = r.collection
    with Rehearsal(collection) as rebuilt:
        with pytest.raises(DraftRefusal, match="delivery_unknown"):
            await rebuilt.text("/form box-1")
        assert not rebuilt.session.transcript
        assert len(collection.docs) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("write_number", [1, 2])
async def test_unknown_persistence_uses_same_row_and_verified_readback(write_number):
    with Rehearsal() as r:
        await r.seed()
        r.collection.unknown_write_at = write_number
        with pytest.raises(TimeoutError, match="write committed"):
            await r.text("/form box-1")
        assert not r.session.transcript
        collection = r.collection
    with Rehearsal(collection) as rebuilt:
        if write_number == 2:
            with pytest.raises(DraftRefusal, match="delivery_unknown"):
                await rebuilt.text("/form box-1")
            assert not rebuilt.session.transcript
        else:
            task = asyncio.create_task(rebuilt.text("/form box-1"))
            prompt = await rebuilt.prompt()
            await rebuilt.click(prompt, "Later")
            await task
        assert len(collection.docs) == 1
        assert (await rebuilt.read()).draft.draft_id == "box-row"


@pytest.mark.asyncio
async def test_unknown_answer_commit_resumes_next_field_without_duplicate():
    with Rehearsal() as r:
        await r.seed()
        task = asyncio.create_task(r.text("/form box-1"))
        await r.prompt()
        r.collection.unknown_write = True
        await r.text("Blue box")
        with pytest.raises(TimeoutError):
            await task
        collection = r.collection
    with Rehearsal(collection) as rebuilt:
        task = asyncio.create_task(rebuilt.text("/form box-1"))
        prompt = await rebuilt.prompt()
        assert "location" in prompt.text
        await rebuilt.click(prompt, "Later")
        record = await task
        assert record.draft.values == {"name": "Blue box"}
        assert len(collection.docs) == 1


@pytest.mark.asyncio
async def test_optional_timeout_postpones_without_skipping_or_approving():
    with Rehearsal() as r:
        await r.seed()
        current = await r.read()
        current.source.parsed = {"name": "Blue box", "location": "shelf"}
        r.collection.docs[0]["data"] = current.model_dump_json()
        state = r.dp.fsm.get_context(bot=r.bot, chat_id=7, user_id=7)
        record = await r.owner.run(
            user_id=7, chat_id=7, source_id="box-1", state=state, timeout=0.01
        )
        assert record.draft.phase is DraftPhase.postponed
        assert record.draft.skipped == ()
        assert not record.draft.approved
        assert record.pending is None


@pytest.mark.asyncio
async def test_explicit_approval_only_and_added_required_field_reopens():
    with Rehearsal() as r:
        await r.seed()
        task = asyncio.create_task(r.text("/form box-1"))
        await r.prompt()
        await r.text("Blue box")
        await r.prompt()
        await r.text("shelf")
        colour = await r.prompt()
        await r.click(colour, "Skip")
        completed = await task
        assert not completed.draft.approved
        approved = await r.text("/approve_form box-1")
        assert approved.draft.approved
        approved.form_schema = schema_with_required(approved.form_schema, "weight")
        r.collection.docs[0]["data"] = approved.model_dump_json()
        with pytest.raises(DraftRefusal, match="incomplete"):
            await r.text("/approve_form box-1")
        # Drain status messages, then reopen the same source under its new schema.
        while not r.session.outbox.empty():
            r.session.outbox.get_nowait()
        task = asyncio.create_task(r.text("/form box-1"))
        weight = await r.prompt()
        assert "weight" in weight.text
        assert not (await r.read()).draft.approved
        await r.click(weight, "Later")
        await task
        assert len(r.collection.docs) == 1


@pytest.mark.asyncio
async def test_foreign_owner_private_identity_and_source_revision_reject():
    with Rehearsal() as r:
        await r.seed()
        with pytest.raises(DraftRefusal, match="private_owner_required"):
            await r.text("/form box-1", actor=99, chat=7)
        with pytest.raises(DraftRefusal, match="missing"):
            await r.text("/form box-1", actor=99, chat=99)
        task = asyncio.create_task(r.text("/form box-1"))
        prompt = await r.prompt()
        await r.click(prompt, "Later")
        await task
        current = await r.read()
        current.source.revision = "r2"
        r.collection.docs[0]["data"] = current.model_dump_json()
        with pytest.raises(DraftRefusal, match="source_changed"):
            await r.text("/form box-1")
        assert not (await r.read()).draft.approved


@pytest.mark.asyncio
async def test_different_source_forms_cannot_race_for_one_chat():
    with Rehearsal() as r:
        await r.seed()
        other = await r.read()
        other.source.source_id = "box-2"
        from botspot.components.new.queue_manager import QueueItem

        await r.queue.add_item(QueueItem(id="box-row-2", data=other.model_dump_json()), user_id=7)
        reached, release = asyncio.Event(), asyncio.Event()
        original = r.collection.update_one

        async def barrier(filt, update):
            if filt["_id"] == "box-row":
                reached.set()
                await release.wait()
            return await original(filt, update)

        r.collection.update_one = barrier
        first = asyncio.create_task(r.text("/form box-1"))
        await asyncio.wait_for(reached.wait(), timeout=2)
        with pytest.raises(DraftRefusal, match="question_active"):
            await asyncio.wait_for(r.text("/form box-2"), timeout=0.2)
        assert not r.session.transcript
        release.set()
        prompt = await r.prompt()
        await r.text("Blue box")
        location = await r.prompt()
        await r.click(location, "Later")
        record = await first
        assert record.draft.values == {"name": "Blue box"}
        _, _, untouched = await r.owner.load(user_id=7, source_id="box-2")
        assert untouched.draft is None
        assert not r.owner.guard.inflight
        assert "name" in prompt.text
