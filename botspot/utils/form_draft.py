"""Postpone unfinished item fields, then resume only the ones still required.

Pure reducer plus a disposable fixture adapter. The adapter reuses Queue and
QueueItem (id, string data, user scope) and never registers a component,
opens a database, or starts a scheduler.
"""

from __future__ import annotations

from enum import Enum
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from botspot.components.new.queue_manager import Queue, QueueItem


class DraftRefusal(Exception):
    """The draft stays as it was. A missing answer is not approval."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class DraftPhase(str, Enum):
    filling = "filling"
    postponed = "postponed"
    complete = "complete"
    cancelled = "cancelled"


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    required: bool


class FormSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    revision: int
    fields: tuple[FieldSpec, ...]


class SourceItem(BaseModel):
    """The ingested item the draft belongs to. Writes keep this id."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    revision: str
    label: str
    parsed: dict[str, str] = Field(default_factory=dict)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_id: str
    source_id: str
    source_revision: str
    owner_user_id: int
    schema_revision: int
    values: dict[str, str] = Field(default_factory=dict)
    skipped: tuple[str, ...] = ()
    phase: DraftPhase = DraftPhase.filling
    approved: bool = False


class Fill(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: int
    field: str
    value: str


class SkipOptional(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: int
    field: str


class Later(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: int


class Cancel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: int


class Consume(BaseModel):
    """Continue a postponed draft. Does not approve it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: int


class Approve(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: int


DraftEvent = Fill | SkipOptional | Later | Cancel | Consume | Approve

BLUE_BOX = FormSchema(
    name="blue_box",
    revision=1,
    fields=(
        FieldSpec(key="name", required=True),
        FieldSpec(key="location", required=True),
        FieldSpec(key="colour", required=False),
    ),
)


def schema_with_required(schema: FormSchema, key: str) -> FormSchema:
    if any(field.key == key for field in schema.fields):
        raise ValueError(f"field {key} already on schema")
    return schema.model_copy(
        update={
            "revision": schema.revision + 1,
            "fields": schema.fields + (FieldSpec(key=key, required=True),),
        }
    )


def open_draft(
    *,
    source: SourceItem,
    owner_user_id: int,
    schema: FormSchema,
    draft_id: str,
) -> Draft:
    allowed = {field.key for field in schema.fields}
    known = {
        key: value
        for key, value in source.parsed.items()
        if key in allowed and value.strip() != ""
    }
    return Draft(
        draft_id=draft_id,
        source_id=source.source_id,
        source_revision=source.revision,
        owner_user_id=owner_user_id,
        schema_revision=schema.revision,
        values=known,
    )


def write_back(item: SourceItem, draft: Draft) -> SourceItem:
    """Copy filled values onto the same source item. Never a new id.

    A newer source revision is not a place to put the old answers.
    """
    if item.source_id != draft.source_id:
        raise DraftRefusal("other_source")
    if item.revision != draft.source_revision:
        raise DraftRefusal("source_changed")
    parsed = dict(item.parsed)
    parsed.update(draft.values)
    return item.model_copy(update={"parsed": parsed})


def next_questions(draft: Draft, schema: FormSchema) -> list[str]:
    """Required gaps first. A skipped optional is not asked again."""
    required_missing = [
        field.key
        for field in schema.fields
        if field.required and field.key not in draft.values
    ]
    if required_missing:
        return required_missing
    return [
        field.key
        for field in schema.fields
        if not field.required
        and field.key not in draft.values
        and field.key not in draft.skipped
    ]


def bind_schema(draft: Draft, schema: FormSchema) -> Draft:
    """A new required field reopens a finished draft and clears approval."""
    rebound = draft.model_copy(update={"schema_revision": schema.revision})
    if rebound.phase is DraftPhase.cancelled:
        return rebound
    if rebound.phase is DraftPhase.postponed:
        if _satisfied(rebound, schema):
            return rebound
        return rebound.model_copy(update={"approved": False})
    return _sync_phase(rebound, schema)


def reduce(
    draft: Draft,
    schema: FormSchema,
    event: DraftEvent,
    *,
    live_source_revision: str,
) -> Draft:
    _authorize(draft, event, live_source_revision)
    if isinstance(event, Cancel):
        return draft.model_copy(update={"phase": DraftPhase.cancelled, "approved": False})
    if isinstance(event, Later):
        return _later(draft, schema)
    if isinstance(event, Consume):
        return _consume(draft, schema)
    if isinstance(event, Approve):
        return _approve(draft, schema)
    if isinstance(event, Fill):
        return _fill(draft, schema, event)
    if isinstance(event, SkipOptional):
        return _skip(draft, schema, event)
    raise DraftRefusal("unknown_event")


def _authorize(draft: Draft, event: DraftEvent, live_source_revision: str) -> None:
    if event.user_id != draft.owner_user_id:
        raise DraftRefusal("other_user")
    if isinstance(event, Cancel):
        if draft.phase is DraftPhase.cancelled:
            raise DraftRefusal("cancelled")
        return
    if draft.phase is DraftPhase.cancelled:
        raise DraftRefusal("cancelled")
    if live_source_revision != draft.source_revision:
        raise DraftRefusal("source_changed")


def _later(draft: Draft, schema: FormSchema) -> Draft:
    if draft.phase is not DraftPhase.filling:
        raise DraftRefusal("wrong_phase")
    if _satisfied(draft, schema):
        raise DraftRefusal("nothing_to_postpone")
    return draft.model_copy(update={"phase": DraftPhase.postponed, "approved": False})


def _consume(draft: Draft, schema: FormSchema) -> Draft:
    """Continue the stored draft. Postponed becomes filling. Complete stays put."""
    if draft.phase is DraftPhase.postponed:
        draft = draft.model_copy(update={"phase": DraftPhase.filling})
    return _sync_phase(draft, schema)


def _approve(draft: Draft, schema: FormSchema) -> Draft:
    if draft.phase is not DraftPhase.complete or not _satisfied(draft, schema):
        raise DraftRefusal("incomplete")
    if draft.approved:
        return draft
    return draft.model_copy(update={"approved": True, "phase": DraftPhase.complete})


def _fill(draft: Draft, schema: FormSchema, event: Fill) -> Draft:
    if draft.phase is not DraftPhase.filling:
        raise DraftRefusal("wrong_phase")
    spec = _field(schema, event.field)
    if spec is None:
        raise DraftRefusal("unknown_field")
    value = event.value.strip()
    if value == "":
        raise DraftRefusal("empty")
    values = dict(draft.values)
    values[event.field] = value
    skipped = tuple(key for key in draft.skipped if key != event.field)
    return _sync_phase(
        draft.model_copy(update={"values": values, "skipped": skipped, "approved": False}),
        schema,
    )


def _skip(draft: Draft, schema: FormSchema, event: SkipOptional) -> Draft:
    if draft.phase is not DraftPhase.filling:
        raise DraftRefusal("wrong_phase")
    spec = _field(schema, event.field)
    if spec is None:
        raise DraftRefusal("unknown_field")
    if spec.required:
        raise DraftRefusal("required_field")
    if event.field in draft.values:
        raise DraftRefusal("already_filled")
    if event.field in draft.skipped:
        return draft
    return _sync_phase(
        draft.model_copy(update={"skipped": draft.skipped + (event.field,)}),
        schema,
    )


def _field(schema: FormSchema, key: str) -> FieldSpec | None:
    for field in schema.fields:
        if field.key == key:
            return field
    return None


def _satisfied(draft: Draft, schema: FormSchema) -> bool:
    skipped = set(draft.skipped)
    for field in schema.fields:
        if field.required:
            if field.key not in draft.values:
                return False
        elif field.key not in draft.values and field.key not in skipped:
            return False
    return True


def _sync_phase(draft: Draft, schema: FormSchema) -> Draft:
    if draft.phase is DraftPhase.cancelled:
        return draft
    if draft.phase is DraftPhase.postponed:
        if _satisfied(draft, schema):
            return draft
        return draft.model_copy(update={"approved": False})
    if _satisfied(draft, schema):
        return draft.model_copy(update={"phase": DraftPhase.complete})
    return draft.model_copy(update={"phase": DraftPhase.filling, "approved": False})


class _MemoryCursor:
    def __init__(self, docs: list[dict[str, Any]]):
        self._docs = docs

    def limit(self, count: int) -> _MemoryCursor:
        return _MemoryCursor(self._docs[:count])

    def sort(self, key: str, direction: int) -> _MemoryCursor:
        ordered = sorted(self._docs, key=lambda doc: doc.get(key, 0), reverse=direction < 0)
        return _MemoryCursor(ordered)

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        docs = self._docs if length is None else self._docs[:length]
        return [dict(doc) for doc in docs]


class FixtureDocuments:
    """In-memory documents with the motor calls Queue already makes.

    Not a Mongo collection and not registered on QueueManager.
    """

    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []
        self._next_id = 0

    async def insert_one(self, doc: dict[str, Any]) -> SimpleNamespace:
        self._next_id += 1
        stored = dict(doc)
        stored.setdefault("_id", f"draft-{self._next_id}")
        self.docs.append(stored)
        return SimpleNamespace(inserted_id=stored["_id"])

    def find(
        self,
        query: dict[str, Any] | None = None,
        projection: dict[str, Any] | None = None,
    ) -> _MemoryCursor:
        query = query or {}
        matched = [
            _project(doc, projection)
            for doc in self.docs
            if all(doc.get(key) == value for key, value in query.items())
        ]
        return _MemoryCursor(matched)

    async def update_one(self, filt: dict[str, Any], update: dict[str, Any]) -> SimpleNamespace:
        for doc in self.docs:
            if all(doc.get(key) == value for key, value in filt.items()):
                doc.update(update.get("$set", {}))
                return SimpleNamespace(matched_count=1, modified_count=1)
        return SimpleNamespace(matched_count=0, modified_count=0)

    async def delete_one(self, filt: dict[str, Any]) -> SimpleNamespace:
        for index, doc in enumerate(self.docs):
            if all(doc.get(key) == value for key, value in filt.items()):
                del self.docs[index]
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)


def _project(doc: dict[str, Any], projection: dict[str, Any] | None) -> dict[str, Any]:
    if not projection:
        return dict(doc)
    if all(flag == 0 for flag in projection.values()):
        return {key: value for key, value in doc.items() if key not in projection}
    return {key: value for key, value in doc.items() if projection.get(key) == 1 or key == "_id"}


class FixtureDraftStore:
    """One postponed draft per owner and source item, stored as a QueueItem."""

    def __init__(self) -> None:
        self.documents = FixtureDocuments()
        self.queue: Queue[QueueItem] = Queue(
            key="form-draft-fixture",
            item_model=QueueItem,
            collection=self.documents,
            use_timestamp=False,
            use_priority=False,
            use_done=False,
            single_user_mode=False,
        )

    async def save(self, draft: Draft) -> str:
        existing = await self._row(draft.owner_user_id, draft.source_id)
        payload = draft.model_dump_json()
        if existing is None:
            await self.queue.add_item(QueueItem(data=payload), user_id=draft.owner_user_id)
            stored = await self._row(draft.owner_user_id, draft.source_id)
            if stored is None:
                raise DraftRefusal("not_stored")
            return str(stored["_id"])
        current = Draft.model_validate_json(existing["data"])
        if current.draft_id != draft.draft_id:
            raise DraftRefusal("duplicate_draft")
        # QueueItem names the id field `id` and aliases it to `_id`. Pyright
        # only accepts the alias, which is also what the queue store returns.
        item = QueueItem.model_validate({"_id": existing["_id"], "data": payload})
        await self.queue.update_item(item)
        return str(existing["_id"])

    async def load(self, *, user_id: int, source_id: str) -> Draft | None:
        row = await self._row(user_id, source_id)
        if row is None:
            return None
        return Draft.model_validate_json(row["data"])

    async def count(self, *, user_id: int, source_id: str) -> int:
        rows = await self.queue.get_records(user_id=user_id)
        return sum(1 for row in rows if _row_source_id(row) == source_id)

    async def _row(self, user_id: int, source_id: str) -> dict[str, Any] | None:
        rows = await self.queue.get_records(user_id=user_id)
        found = [row for row in rows if _row_source_id(row) == source_id]
        if not found:
            return None
        if len(found) > 1:
            raise DraftRefusal("duplicate_draft")
        return found[0]


def _row_source_id(row: dict[str, Any]) -> str:
    return Draft.model_validate_json(row["data"]).source_id


async def resume(
    store: FixtureDraftStore,
    *,
    user_id: int,
    source_id: str,
    schema: FormSchema,
    live_source_revision: str,
) -> Draft:
    loaded = await store.load(user_id=user_id, source_id=source_id)
    if loaded is None:
        raise DraftRefusal("missing")
    continued = reduce(
        loaded,
        schema,
        Consume(user_id=user_id),
        live_source_revision=live_source_revision,
    )
    return bind_schema(continued, schema)
