"""Tests for keryx.tasks.store."""

import asyncio
import sqlite3
import stat
from datetime import UTC, datetime, timedelta, timezone

import pytest

from keryx.tasks import store as store_module
from keryx.tasks.models import Task, TaskKind, TaskStatus
from keryx.tasks.store import (
    _V3_COLUMNS,
    _V4_COLUMNS,
    _V5_COLUMNS,
    BUSY_TIMEOUT_S,
    TaskStore,
)


@pytest.fixture(params=["file", "memory"])
async def store(request, tmp_path):
    path = tmp_path / "tasks.db" if request.param == "file" else ":memory:"
    task_store = TaskStore(path)
    yield task_store
    await task_store.close()


def _task(**overrides) -> Task:
    defaults = dict(id=None, kind=TaskKind.AGENT, description="add README")
    defaults.update(overrides)
    return Task(**defaults)


# --- create / get --------------------------------------------------------


async def test_create_assigns_id_and_does_not_mutate_argument(store):
    task = _task()

    created = await store.create(task)

    assert task.id is None  # the argument passed in is untouched
    assert isinstance(created.id, int)


async def test_create_then_get_round_trips_every_field(store):
    task = Task(
        id=None,
        kind=TaskKind.AGENT,
        description="ship the release",
        status=TaskStatus.RUNNING,
        project="orchard-sensor-net",
        cwd="/repo",
        model="claude-opus-5",
        agent="codex",
        claude_session_id="sess-42",
        summary="shipped",
        report_path="/data/tasks/1.md",
        error=None,
        origin_channel="phone",
        origin_caller="+15550001111",
        callback_requested=True,
        callback_number="+15550002222",
        announced=True,
        sms_sent=True,
        created_at=datetime(2026, 8, 18, 9, 0, 0, tzinfo=UTC),
        started_at=datetime(2026, 8, 18, 9, 1, 0, tzinfo=UTC),
        finished_at=datetime(2026, 8, 18, 9, 5, 0, 500000, tzinfo=UTC),
    )

    created = await store.create(task)
    fetched = await store.get(created.id)

    assert fetched == created


async def test_create_preserves_tz_aware_utc_datetime(store):
    when = datetime(2026, 1, 1, tzinfo=UTC)
    task = _task(created_at=when)

    created = await store.create(task)
    fetched = await store.get(created.id)

    assert fetched.created_at == when
    assert fetched.created_at.tzinfo == UTC


async def test_get_missing_id_returns_none(store):
    result = await store.get(999)

    assert result is None


# --- update ----------------------------------------------------------------


async def test_update_patches_only_given_fields(store):
    task = await store.create(_task())

    updated = await store.update(task.id, status=TaskStatus.DONE, summary="ok")

    assert updated.status == TaskStatus.DONE
    assert updated.summary == "ok"
    assert updated.description == task.description  # untouched field preserved

    persisted = await store.get(task.id)
    assert persisted == updated


async def test_update_unknown_field_raises_value_error(store):
    task = await store.create(_task())

    with pytest.raises(ValueError):
        await store.update(task.id, bogus_field="x")


async def test_update_missing_id_raises_key_error(store):
    with pytest.raises(KeyError):
        await store.update(999, status=TaskStatus.DONE)


async def test_update_with_no_fields_returns_current_task(store):
    task = await store.create(_task())

    result = await store.update(task.id)

    assert result == task


async def test_concurrent_updates_do_not_clobber_each_other(store):
    """Two overlapping patches must both survive: an update rewrites every column."""
    task = await store.create(_task())

    for _ in range(20):
        await store.update(task.id, status=TaskStatus.QUEUED, callback_requested=False)
        await asyncio.gather(
            store.update(task.id, status=TaskStatus.RUNNING),
            store.update(task.id, callback_requested=True),
        )
        fresh = await store.get(task.id)
        assert (fresh.status, fresh.callback_requested) == (TaskStatus.RUNNING, True)


# --- list --------------------------------------------------------------------


async def test_list_orders_newest_first(store):
    first = await store.create(_task(description="first"))
    second = await store.create(_task(description="second"))
    third = await store.create(_task(description="third"))

    tasks = await store.list()

    assert [t.id for t in tasks] == [third.id, second.id, first.id]


async def test_list_filters_by_status(store):
    queued = await store.create(_task(status=TaskStatus.QUEUED))
    done = await store.create(_task(status=TaskStatus.DONE))

    result = await store.list(status=TaskStatus.DONE)

    assert [t.id for t in result] == [done.id]
    assert queued.id not in [t.id for t in result]


async def test_list_respects_limit(store):
    for i in range(5):
        await store.create(_task(description=f"task {i}"))

    result = await store.list(limit=2)

    assert len(result) == 2


async def test_list_empty_store_returns_empty_list(store):
    result = await store.list()

    assert result == []


# --- count_created_since ------------------------------------------------------


async def test_count_created_since_boundary(store):
    now = datetime(2026, 8, 18, 12, 0, 0, tzinfo=UTC)
    await store.create(_task(created_at=now - timedelta(hours=1)))
    await store.create(_task(created_at=now))
    await store.create(_task(created_at=now + timedelta(hours=1)))

    count = await store.count_created_since(now)

    assert count == 2  # exact boundary is inclusive, the older one is excluded


async def test_count_created_since_converts_non_utc_to_utc(store):
    now_utc = datetime(2026, 8, 18, 12, 0, 0, tzinfo=UTC)
    await store.create(_task(created_at=now_utc))

    since_other_tz = now_utc.astimezone(timezone(timedelta(hours=-4)))
    count = await store.count_created_since(since_other_tz)

    assert count == 1


# --- usage_by_project ------------------------------------------------------


async def test_usage_is_summed_per_project_most_expensive_first(store):
    await store.create(_task(project="orchard", input_tokens=100, output_tokens=10, cost_usd=0.5))
    await store.create(_task(project="orchard", input_tokens=50, output_tokens=5, cost_usd=0.25))
    await store.create(_task(project="beehive", input_tokens=900, output_tokens=90, cost_usd=2.0))

    groups = await store.usage_by_project()

    assert [(g.project, g.tasks, g.input_tokens, g.output_tokens, g.cost_usd) for g in groups] == [
        ("beehive", 1, 900, 90, 2.0),
        ("orchard", 2, 150, 15, 0.75),
    ]


async def test_usage_keeps_unnamed_work_apart_from_housekeeping(store):
    await store.create(_task(cost_usd=1.0, input_tokens=10, output_tokens=1))
    # Housekeeping is housekeeping whatever it named: it is not the project's work.
    await store.create(_task(internal=True, project="orchard", cost_usd=0.5))

    groups = await store.usage_by_project()

    assert [(g.project, g.internal, g.tasks) for g in groups] == [
        (None, False, 1),
        (None, True, 1),
    ]


async def test_usage_never_turns_unknown_into_zero(store):
    await store.create(_task(project="orchard"))  # from before tasks recorded their spend
    await store.create(_task(project="orchard", input_tokens=40, output_tokens=4))  # Codex
    await store.create(_task(project="beehive"))

    groups = {g.project: g for g in await store.usage_by_project()}

    assert groups["orchard"].tasks == 2
    assert groups["orchard"].measured == 1
    assert groups["orchard"].priced == 0
    assert groups["orchard"].cost_usd is None
    assert groups["beehive"].input_tokens == 0 and groups["beehive"].measured == 0


async def test_an_unpriced_group_sorts_after_every_priced_one(store):
    for _ in range(3):
        await store.create(_task(project="busy"))
    await store.create(_task(project="cheap", cost_usd=0.01))

    groups = await store.usage_by_project()

    assert [g.project for g in groups] == ["cheap", "busy"]


async def test_usage_counts_only_tasks_created_since(store):
    now = datetime.now(UTC)
    await store.create(_task(project="orchard", cost_usd=5.0, created_at=now - timedelta(days=40)))
    await store.create(_task(project="orchard", cost_usd=1.0, created_at=now - timedelta(days=1)))

    recent = await store.usage_by_project(since=now - timedelta(days=30))
    ever = await store.usage_by_project()

    assert [(g.tasks, g.cost_usd) for g in recent] == [(1, 1.0)]
    assert [(g.tasks, g.cost_usd) for g in ever] == [(2, 6.0)]


async def test_usage_of_an_empty_store_is_empty(store):
    assert await store.usage_by_project() == []


# --- close -----------------------------------------------------------------


async def test_close_is_idempotent():
    task_store = TaskStore(":memory:")
    await task_store.close()
    await task_store.close()  # must not raise


def test_the_busy_timeout_is_set_explicitly(tmp_path):
    """Cross-process contention is normal here: `keryx serve` holds the database open for
    the life of the service while the CLI opens it from a terminal. Waiting is the right
    answer; "database is locked" mid-call is not."""
    store = TaskStore(tmp_path / "tasks.db")

    (millis,) = store._conn.execute("PRAGMA busy_timeout").fetchone()

    assert millis == int(BUSY_TIMEOUT_S * 1000)


async def test_the_database_is_created_owner_only(tmp_path):
    """Row text is what was asked for out loud and what came back, plus the WAL sidecars."""
    path = tmp_path / "tasks.db"
    task_store = TaskStore(path)
    await task_store.create(_task(description="something private"))
    await task_store.close()

    for candidate in (path, path.with_name("tasks.db-wal"), path.with_name("tasks.db-shm")):
        if candidate.exists():
            assert stat.S_IMODE(candidate.stat().st_mode) == 0o600, candidate


async def test_store_persists_across_instances_for_file_path(tmp_path):
    path = tmp_path / "tasks.db"
    store1 = TaskStore(path)
    created = await store1.create(_task(description="persisted"))
    await store1.close()

    store2 = TaskStore(path)
    fetched = await store2.get(created.id)
    await store2.close()

    assert fetched is not None
    assert fetched.description == "persisted"


# --- reported / internal (schema v3) ---------------------------------------


async def _finished(store, description: str, **overrides) -> Task:
    """A task already in a terminal state, the way the notifier leaves one behind."""
    defaults = dict(status=TaskStatus.DONE, summary="all done", finished_at=datetime.now(UTC))
    defaults.update(overrides)
    return await store.create(_task(description=description, **defaults))


async def test_a_finished_task_starts_out_unreported(store):
    created = await _finished(store, "rewrite the ingest script")

    assert created.reported_at is None
    assert [task.id for task in await store.list_unreported()] == [created.id]


async def test_unreported_covers_failures_but_not_running_or_cancelled_work(store):
    done = await _finished(store, "done")
    failed = await _finished(store, "failed", status=TaskStatus.FAILED, error="boom")
    await store.create(_task(description="still going", status=TaskStatus.RUNNING))
    await _finished(store, "cancelled", status=TaskStatus.CANCELLED)

    assert [task.id for task in await store.list_unreported()] == [done.id, failed.id]


async def test_unreported_is_oldest_first_so_it_reads_as_a_sequence(store):
    first = await _finished(store, "first")
    second = await _finished(store, "second")

    assert [task.id for task in await store.list_unreported()] == [first.id, second.id]


async def test_unreported_respects_its_limit_while_the_count_stays_honest(store):
    for index in range(4):
        await _finished(store, f"task {index}")

    assert len(await store.list_unreported(limit=2)) == 2
    assert await store.count_unreported() == 4


async def test_count_by_status_counts_each_asked_status_and_leaves_out_housekeeping(store):
    for status in (TaskStatus.RUNNING, TaskStatus.QUEUED, TaskStatus.QUEUED, TaskStatus.DONE):
        await store.create(_task(status=status))
    await store.create(_task(status=TaskStatus.RUNNING, internal=True))

    counts = await store.count_by_status(TaskStatus.RUNNING, TaskStatus.QUEUED)

    assert counts == {TaskStatus.RUNNING: 1, TaskStatus.QUEUED: 2}


async def test_count_by_status_is_zero_for_a_status_with_no_tasks(store):
    assert await store.count_by_status(TaskStatus.RUNNING) == {TaskStatus.RUNNING: 0}


async def test_mark_reported_stamps_only_the_ids_that_needed_it(store):
    first = await _finished(store, "first")
    second = await _finished(store, "second")
    when = datetime(2026, 8, 25, 14, 0, tzinfo=UTC)

    stamped = await store.mark_reported([first.id, second.id, 999], when=when)

    assert stamped == [first.id, second.id]
    assert (await store.get(first.id)).reported_at == when
    assert await store.list_unreported() == []


async def test_marking_a_task_reported_twice_keeps_the_first_time(store):
    task = await _finished(store, "already said")
    first_time = datetime(2026, 8, 25, 14, 0, tzinfo=UTC)
    await store.mark_reported([task.id], when=first_time)

    stamped = await store.mark_reported([task.id], when=datetime(2026, 8, 26, 9, 0, tzinfo=UTC))

    assert stamped == []  # nothing to say a second time
    assert (await store.get(task.id)).reported_at == first_time


@pytest.mark.parametrize("status", [TaskStatus.QUEUED, TaskStatus.RUNNING])
async def test_an_unfinished_task_cannot_be_marked_reported(store, status):
    """There is no result yet to have told them; a stamp now would hide the one to come."""
    task = await store.create(_task(status=status))

    assert await store.mark_reported([task.id], when=datetime.now(UTC)) == []
    assert (await store.get(task.id)).reported_at is None


async def test_closing_out_an_interrupted_task_spares_one_that_finished_meanwhile(store):
    """`resume_queued` reads the `running` rows, then closes them: a task that finished
    between the two keeps its result rather than reading as interrupted."""
    stuck = await store.create(_task(status=TaskStatus.RUNNING))
    finished = await _finished(store, "the real result")

    await store.fail_interrupted([stuck.id, finished.id], "stopped", datetime.now(UTC))

    assert (await store.get(stuck.id)).status is TaskStatus.FAILED
    assert (await store.get(stuck.id)).summary == "stopped"
    assert (await store.get(finished.id)).status is TaskStatus.DONE
    assert (await store.get(finished.id)).summary == "all done"


async def test_mark_reported_with_no_ids_is_a_no_op(store):
    assert await store.mark_reported([], when=datetime.now(UTC)) == []


async def test_internal_tasks_stay_out_of_the_digest_the_lists_and_the_cap(store):
    await _finished(store, "their work")
    await _finished(store, "keryx's own memory update", internal=True)

    assert [task.description for task in await store.list_unreported()] == ["their work"]
    assert [task.description for task in await store.list()] == ["their work"]
    assert await store.count_created_since(datetime(2026, 1, 1, tzinfo=UTC)) == 1


async def test_internal_tasks_are_visible_when_asked_for(store):
    await _finished(store, "their work")
    await _finished(store, "housekeeping", internal=True)

    listed = await store.list(include_internal=True)

    assert {task.description for task in listed} == {"their work", "housekeeping"}


# --- search / by session ---------------------------------------------------


async def test_search_requires_every_term_and_looks_at_the_summary_too(store):
    await _finished(store, "wire up the orchard poller", summary="polls every 15 minutes")
    await _finished(store, "unrelated work", summary="nothing to do with it")

    assert len(await store.search(["orchard"])) == 1
    assert len(await store.search(["orchard", "poller"])) == 1
    assert len(await store.search(["orchard", "kayak"])) == 0
    assert len(await store.search(["minutes"])) == 1  # matched in the summary


async def test_search_treats_wildcards_as_literal_characters(store):
    await _finished(store, "plain description")

    assert await store.search(["%"]) == []
    assert await store.search(["_"]) == []


async def test_search_ignores_housekeeping_and_an_empty_query(store):
    await _finished(store, "memory update for the orchard call", internal=True)

    assert await store.search(["orchard"]) == []
    assert await store.search([]) == []


async def test_tasks_can_be_found_by_the_call_that_dispatched_them(store):
    first = await store.create(_task(description="one", origin_session_id="sess-a"))
    second = await store.create(_task(description="two", origin_session_id="sess-a"))
    await store.create(_task(description="other", origin_session_id="sess-b"))

    found = await store.list_for_session("sess-a")

    assert [task.id for task in found] == [first.id, second.id]
    assert await store.list_for_session("") == []


# --- migration -------------------------------------------------------------


def _v2_database(path) -> None:
    """A tasks.db as schema v2 left it: no `reported_at`, no `internal`."""
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version (version) VALUES (2)")
    conn.execute(
        "CREATE TABLE tasks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, description TEXT NOT NULL,"
        "status TEXT NOT NULL, project TEXT, cwd TEXT, model TEXT NOT NULL,"
        "claude_session_id TEXT, summary TEXT, report_path TEXT, error TEXT,"
        "origin_channel TEXT NOT NULL, origin_caller TEXT, origin_session_id TEXT,"
        "callback_requested INTEGER NOT NULL DEFAULT 0, callback_number TEXT,"
        "callback_note TEXT, announced INTEGER NOT NULL DEFAULT 0,"
        "sms_sent INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,"
        "started_at TEXT, finished_at TEXT)"
    )
    conn.execute(
        "INSERT INTO tasks (kind, description, status, model, origin_channel, created_at,"
        " finished_at) VALUES ('agent', 'old finished work', 'done', 'claude-opus-5',"
        " 'phone', '2026-08-01T09:00:00+00:00', '2026-08-01T09:05:00+00:00')"
    )
    conn.execute(
        "INSERT INTO tasks (kind, description, status, model, origin_channel, created_at)"
        " VALUES ('agent', 'old queued work', 'queued', 'claude-opus-5', 'phone',"
        " '2026-08-01T09:00:00+00:00')"
    )
    conn.close()


async def test_a_v2_database_gains_the_new_columns(tmp_path):
    path = tmp_path / "tasks.db"
    _v2_database(path)

    store = TaskStore(path)
    try:
        tasks = await store.list()
        assert {task.description for task in tasks} == {"old finished work", "old queued work"}
        assert all(task.internal is False for task in tasks)
    finally:
        await store.close()


async def test_work_that_finished_before_the_upgrade_counts_as_already_told(tmp_path):
    """Otherwise the first call after the upgrade opens by reading out the whole history."""
    path = tmp_path / "tasks.db"
    _v2_database(path)

    store = TaskStore(path)
    try:
        assert await store.list_unreported() == []
        finished = next(t for t in await store.list() if t.description == "old finished work")
        assert finished.reported_at == datetime(2026, 8, 1, 9, 5, tzinfo=UTC)
    finally:
        await store.close()


async def test_a_migration_that_dies_halfway_leaves_nothing_half_done(tmp_path, monkeypatch):
    """Columns added one at a time and committed each would leave the file "duplicate
    column" on every later start; the upgrade is all or nothing instead."""
    path = tmp_path / "tasks.db"
    _v2_database(path)
    # The last step fails after every earlier column has been added.
    monkeypatch.setattr(store_module, "_V6_COLUMNS", ("cost_usd REAL", "cost_usd REAL"))
    with pytest.raises(sqlite3.OperationalError):
        TaskStore(path)
    monkeypatch.undo()

    store = TaskStore(path)
    try:
        assert len(await store.list()) == 2
    finally:
        await store.close()


async def test_migrating_is_idempotent_across_reopens(tmp_path):
    path = tmp_path / "tasks.db"
    _v2_database(path)

    for _ in range(3):
        store = TaskStore(path)
        await store.close()

    store = TaskStore(path)
    try:
        assert len(await store.list()) == 2
    finally:
        await store.close()


async def test_a_v2_database_walks_all_the_way_up_in_one_go(tmp_path):
    """Two versions behind means both steps run, not just the last one."""
    path = tmp_path / "tasks.db"
    _v2_database(path)

    store = TaskStore(path)
    try:
        tasks = await store.list()
        # v3 added these two...
        assert all(task.internal is False for task in tasks)
        assert any(task.reported_at is not None for task in tasks)
        # ...and v4 this one, defaulted off: nothing written before it asked for a restart.
        assert all(task.needs_restart is False for task in tasks)
    finally:
        await store.close()


async def test_every_task_from_before_there_was_a_choice_ran_on_claude(tmp_path):
    """v5 adds `agent`; the rows already there were all Claude's, and must say so.

    A follow-up resumes on the task's own agent, so a wrong default here would hand a
    Claude session id to an agent that cannot resume it.
    """
    path = tmp_path / "tasks.db"
    _v2_database(path)

    store = TaskStore(path)
    try:
        assert {task.agent for task in await store.list()} == {"claude"}
    finally:
        await store.close()


async def test_an_older_build_that_names_no_agent_still_writes_claude(tmp_path):
    """The database runs ahead of the code: a build from before v5 inserts without it."""
    path = tmp_path / "tasks.db"
    await TaskStore(path).close()  # a v5 file
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute(
        "INSERT INTO tasks (kind, description, status, model, origin_channel, created_at)"
        " VALUES ('agent', 'from the old build', 'queued', 'claude-opus-5', 'phone',"
        " '2026-09-24T09:00:00+00:00')"
    )
    conn.close()

    store = TaskStore(path)
    try:
        assert [task.agent for task in await store.list()] == ["claude"]
    finally:
        await store.close()


async def test_a_v5_database_gains_tokens_and_cost_and_keeps_its_rows(tmp_path):
    """v6 adds what a task spent. Rows from before spent nothing anyone recorded: NULL."""
    path = tmp_path / "tasks.db"
    _v2_database(path)
    conn = sqlite3.connect(path, isolation_level=None)
    for column in (*_V3_COLUMNS, *_V4_COLUMNS, *_V5_COLUMNS):
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {column}")
    conn.execute("UPDATE schema_version SET version = 5")
    conn.close()

    store = TaskStore(path)
    try:
        tasks = await store.list()
        assert {task.description for task in tasks} == {"old finished work", "old queued work"}
        assert {(t.input_tokens, t.output_tokens, t.cost_usd) for t in tasks} == {
            (None, None, None)
        }
        updated = await store.update(tasks[0].id, input_tokens=10, output_tokens=2, cost_usd=0.5)
        assert (updated.input_tokens, updated.output_tokens, updated.cost_usd) == (10, 2, 0.5)
    finally:
        await store.close()


async def test_a_v6_database_gains_the_slack_columns_and_keeps_its_rows(tmp_path):
    """v7 and v8 add where a task lives on Slack. Rows from before live nowhere: NULL."""
    path = tmp_path / "tasks.db"
    _v2_database(path)
    conn = sqlite3.connect(path, isolation_level=None)
    for column in (*_V3_COLUMNS, *_V4_COLUMNS, *_V5_COLUMNS, *store_module._V6_COLUMNS):
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {column}")
    conn.execute("UPDATE schema_version SET version = 6")
    conn.close()

    store = TaskStore(path)
    try:
        tasks = await store.list()
        assert {task.description for task in tasks} == {"old finished work", "old queued work"}
        assert {(t.slack_workspace, t.slack_channel, t.slack_thread_ts, t.slack_seen,
                 t.slack_reruns, t.slack_reruns_on) for t in tasks} == {
            (None, None, None, None, 0, None)
        }
        await store.update(tasks[0].id, slack_workspace="default", slack_channel="D1",
                           slack_thread_ts="17.000100")
        found = await store.find_by_slack_thread("default", "D1", "17.000100")
        assert found is not None and found.id == tasks[0].id
    finally:
        await store.close()


@pytest.mark.parametrize(
    ("version", "extra"),
    [
        # The cut reviewed first: v7 with a column for the latest message alone.
        (7, ("slack_last_ts TEXT",)),
        # The cut after it: v8 with where a task was asked apart from where it is answered.
        # (Before the team was kept beside the thread: v8 grew while it was unreleased.)
        (8, ("slack_last_ts TEXT", "slack_asked_channel TEXT", "slack_asked_ts TEXT",
             "slack_seen TEXT", "slack_reruns INTEGER NOT NULL DEFAULT 0",
             "slack_reruns_on TEXT")),
    ],
)
async def test_a_database_an_earlier_cut_of_this_branch_touched_is_read_without_complaint(
    tmp_path, caplog, version, extra
):
    """Its dead columns are kept (a build that still writes one must not break) and are
    passed over without the "newer schema" warning, which would be untrue of them."""
    from keryx.tasks import models

    path = tmp_path / "tasks.db"
    _v2_database(path)
    conn = sqlite3.connect(path, isolation_level=None)
    for column in (*_V3_COLUMNS, *_V4_COLUMNS, *_V5_COLUMNS, *store_module._V6_COLUMNS,
                   *store_module._V7_COLUMNS, *extra):
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {column}")
    conn.execute("UPDATE schema_version SET version = ?", (version,))
    conn.close()
    models._warned_columns.clear()

    store = TaskStore(path)
    try:
        [task, _] = await store.list()
        await store.heard_on_slack(task.id, "17.000100", rerun_on="2026-11-23")
        assert (await store.get(task.id)).slack_seen == "17.000100"
        assert await store.count_slack_reruns_on("2026-11-23") == 1
        # And it has every column of today's v8, the team beside a thread included.
        made = await store.create(Task(id=None, kind=TaskKind.AGENT, description="x",
                                       slack_workspace="default", slack_team_id="T0A",
                                       slack_channel="D1", slack_thread_ts="17.000100"))
        assert (await store.get(made.id)).slack_team_id == "T0A"
    finally:
        await store.close()
    assert "ignoring task column" not in caplog.text


async def test_a_task_remembers_the_last_few_slack_messages_it_acted_on(store):
    task = await store.create(Task(id=None, kind=TaskKind.AGENT, description="x"))

    for n in range(25):
        await store.heard_on_slack(task.id, f"1700000000.{n:06d}")
    await store.heard_on_slack(task.id, "1700000000.000010")  # again: still held once

    seen = (await store.get(task.id)).slack_seen.split()
    assert len(seen) == 20 and seen.count("1700000000.000010") == 1
    # Kept in the order of the messages: the oldest is what makes room, always.
    assert (seen[0], seen[-1]) == ("1700000000.000005", "1700000000.000024")
    assert seen == sorted(seen)
    with pytest.raises(KeyError):
        await store.heard_on_slack(999, "1700000000.000001")


async def test_slack_reruns_are_counted_by_the_day_and_start_again_on_a_new_one(store):
    task = await store.create(Task(id=None, kind=TaskKind.AGENT, description="x"))
    other = await store.create(Task(id=None, kind=TaskKind.AGENT, description="y"))

    await store.heard_on_slack(task.id, "1.000001", rerun_on="2026-11-23")
    await store.heard_on_slack(task.id, "1.000002", rerun_on="2026-11-23")
    await store.heard_on_slack(other.id, "1.000003", rerun_on="2026-11-23")
    await store.heard_on_slack(other.id, "1.000004")  # heard, and no run of it

    assert await store.count_slack_reruns_on("2026-11-23") == 3
    await store.heard_on_slack(task.id, "2.000001", rerun_on="2026-11-24")
    assert await store.count_slack_reruns_on("2026-11-24") == 1
    assert await store.count_slack_reruns_on("2026-11-23") == 1
    assert (await store.get(task.id)).slack_reruns == 1


async def test_a_task_is_found_by_the_slack_thread_it_lives_in(store):
    kept = await store.create(Task(id=None, kind=TaskKind.AGENT, description="in a thread",
                                   slack_workspace="work", slack_channel="D1",
                                   slack_thread_ts="17.000100"))
    await store.create(Task(id=None, kind=TaskKind.AGENT, description="housekeeping",
                            internal=True, slack_workspace="work", slack_channel="D1",
                            slack_thread_ts="17.000100"))

    assert (await store.find_by_slack_thread("work", "D1", "17.000100")).id == kept.id
    # The same timestamp in another conversation, or another workspace, is another thread.
    assert await store.find_by_slack_thread("work", "D2", "17.000100") is None
    assert await store.find_by_slack_thread("default", "D1", "17.000100") is None
    assert await store.find_by_slack_thread("work", "D1", "17.000200") is None


# --- a database that has run ahead of us -----------------------------------


def _add_a_later_column(path) -> None:
    """What a newer build's `_migrate` does to the shared file, from another process."""
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("ALTER TABLE tasks ADD COLUMN escalated_at TEXT")
    conn.execute("UPDATE tasks SET escalated_at = '2026-08-25T22:15:46+00:00'")
    conn.close()


async def test_a_column_added_under_a_running_store_does_not_break_reads(tmp_path):
    """Regression for the 2026-08-25 outage (`unexpected keyword argument 'reported_at'`).

    The migration runs in whichever process opens `tasks.db` first, and `keryx serve`
    holds the `Task` it imported at startup — so a self-edit that adds a column reaches
    the database while the running service is still a build behind. That gap used to make
    every read raise, which took out `dispatch_task`, the manager's own failure path and
    the notifier at once: three queued tasks never ran.
    """
    path = tmp_path / "tasks.db"
    store = TaskStore(path)
    try:
        created = await store.create(_task(description="dispatched before the upgrade"))

        _add_a_later_column(path)

        assert (await store.get(created.id)).description == "dispatched before the upgrade"
        assert [task.id for task in await store.list()] == [created.id]
        assert await store.count_unreported() == 0
    finally:
        await store.close()


async def test_a_column_we_cannot_model_survives_an_update(tmp_path):
    """Dropping it on read must not mean dropping it on the write back.

    `update` rewrites every column it knows from a `Task` it just read, so a column read
    as nothing would be written back as nothing — the newer build's data, quietly deleted
    by the older one. It names its columns instead, and leaves the rest of the row alone.
    """
    path = tmp_path / "tasks.db"
    store = TaskStore(path)
    try:
        created = await store.create(_task())
        _add_a_later_column(path)

        updated = await store.update(created.id, status=TaskStatus.RUNNING)
        assert updated.status is TaskStatus.RUNNING

        conn = sqlite3.connect(path)
        try:
            kept = conn.execute(
                "SELECT escalated_at FROM tasks WHERE id = ?", (created.id,)
            ).fetchone()[0]
        finally:
            conn.close()
        assert kept == "2026-08-25T22:15:46+00:00"
    finally:
        await store.close()


async def test_a_thread_is_found_only_in_the_team_it_was_recorded_in(store):
    """The name a workspace is connected under can come to mean another team."""
    task = await store.create(Task(id=None, kind=TaskKind.AGENT, description="x",
                                   slack_workspace="default", slack_team_id="T0A",
                                   slack_channel="D1", slack_thread_ts="17.000100"))
    bare = await store.create(Task(id=None, kind=TaskKind.AGENT, description="y",
                                   slack_workspace="default", slack_channel="D2",
                                   slack_thread_ts="17.000100"))

    found = await store.find_by_slack_thread("default", "D1", "17.000100", team_id="T0A")
    assert found.id == task.id
    assert await store.find_by_slack_thread("default", "D1", "17.000100", team_id="T0B") is None
    assert await store.find_by_slack_thread("default", "D1", "17.000100") is None
    assert (await store.find_by_slack_thread("default", "D2", "17.000100")).id == bare.id
