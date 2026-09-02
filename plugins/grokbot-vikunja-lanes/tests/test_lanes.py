from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from lanes_gateway.lanes import (
    COCKPIT_BASENAME,
    MAX_OBJECTIVE_LEN,
    MAX_PROJECT_TITLE_LEN,
    MAX_STATE_BYTES,
    PHASE_COMPLETED,
    PHASE_OPENED,
    PHASE_OPENING,
    LaneService,
    LaneStateStore,
    doctor_repo,
    parse_project_aliases,
    parse_project_titles,
    parse_repos,
    preflight_state_file,
    validate_card_id,
    validate_submit_fields,
    _fingerprint,
)


PROJECT = "labx"
REPO_ID = "example-repo"
OBJECTIVE = "Add bounded lanes tool"
ACCEPTANCE = "Schema rejects unsafe input"


def _git_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir(exist_ok=True)
    (repo / ".git").mkdir(exist_ok=True)
    return repo


def _wrapper_bin(root: Path) -> Path:
    binary = root / COCKPIT_BASENAME
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(binary, 0o700)
    return binary


def _state_file(root: Path) -> str:
    return str(root.resolve() / "lanes-state.json")


def _service(root: Path, runner, *, state_file: str | None = "auto") -> LaneService:
    repo = _git_repo(root)
    binary = _wrapper_bin(root)
    return LaneService(
        cockpit_bin=str(binary),
        projects=[PROJECT],
        repos={REPO_ID: str(repo)},
        runner=runner,
        state_file=_state_file(root) if state_file == "auto" else state_file,
    )


async def _submit_async(service: LaneService, **overrides) -> dict:
    kwargs = {
        "project_alias": PROJECT,
        "repo_id": REPO_ID,
        "objective": OBJECTIVE,
        "acceptance_criteria": ACCEPTANCE,
    }
    kwargs.update(overrides)
    return await service.submit(**kwargs)


def _submit(service: LaneService, **overrides):
    return asyncio.run(_submit_async(service, **overrides))


def _restart(service: LaneService, runner, state_file: str) -> LaneService:
    return LaneService(
        cockpit_bin=service.cockpit_bin,
        projects=[PROJECT],
        project_titles=service.project_titles,
        repos=service.repos,
        local_repos=service.local_repos,
        cockpit_repos=service.cockpit_repos,
        runner=runner,
        state_file=state_file,
    )


class FakeWrapper:
    def __init__(
        self,
        *,
        card: str = "vikunja:9",
        parent: str = "anchor-1",
        fail_worker_times: int = 0,
        fail_open_times: int = 0,
        timeout_open: bool = False,
        state_file: str | None = None,
        lock_parent_after_open: Path | None = None,
    ) -> None:
        self.calls: list[list[str]] = []
        self.card = card
        self.parent = parent
        self.fail_worker_times = fail_worker_times
        self.fail_open_times = fail_open_times
        self.timeout_open = timeout_open
        self.worker_attempts = 0
        self.open_attempts = 0
        self.state_file = state_file
        self.state_at_open: dict | None = None
        self.state_at_worker: dict | None = None
        self.lock_parent_after_open = lock_parent_after_open

    def _snapshot_state(self) -> dict | None:
        if self.state_file and Path(self.state_file).exists():
            return json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        return None

    async def __call__(self, argv: list[str]) -> tuple[bytes, int]:
        self.calls.append(list(argv))
        verb = argv[1] if len(argv) > 1 else ""
        if verb == "open":
            self.open_attempts += 1
            self.state_at_open = self._snapshot_state()
            if self.timeout_open:
                raise asyncio.TimeoutError()
            if self.open_attempts <= self.fail_open_times:
                return b"fail", 1
            payload = {"card_id": self.card, "parent_task": self.parent, "state": {"path": argv[-3]}}
            if self.lock_parent_after_open is not None:
                self.lock_parent_after_open.chmod(0o500)
            return json.dumps(payload).encode("utf-8"), 0
        if verb == "worker":
            self.worker_attempts += 1
            self.state_at_worker = self._snapshot_state()
            if self.worker_attempts <= self.fail_worker_times:
                return b"fail", 1
            payload = {
                "graph": {"judge_task_id": "judge-1", "worker_task_id": "worker-1"},
                "lane": "grok",
                "qa": "pending",
                "dispatch_dry_run": {"spawned": []},
            }
            return json.dumps(payload).encode("utf-8"), 0
        if verb == "show":
            payload = {
                "card": {"id": self.card, "list": "Doing", "title": "example", "description": "/tmp/secret"},
                "parent_task": self.parent,
                "judge_task_id": "judge-1",
                "worker_task_id": "worker-1",
                "lane": "grok",
                "qa": "pending",
                "raw": "never-return-this",
            }
            return json.dumps(payload).encode("utf-8"), 0
        return b"unexpected", 2


class SchemaTests(unittest.TestCase):
    def test_valid_fields_pass(self) -> None:
        fields, error = validate_submit_fields(
            project_alias=PROJECT,
            repo_id=REPO_ID,
            objective=OBJECTIVE,
            acceptance_criteria=ACCEPTANCE,
            allowed_projects=[PROJECT],
            allowed_repos={REPO_ID: "/absolute/path/to/example-repo"},
        )
        self.assertIsNone(error)
        assert fields is not None
        self.assertEqual(fields["project"], PROJECT)

    def test_empty_and_oversized_text_rejected(self) -> None:
        allowed = ([PROJECT], {REPO_ID: "/absolute/path/to/example-repo"})
        _, empty = validate_submit_fields(
            project_alias=PROJECT,
            repo_id=REPO_ID,
            objective="   ",
            acceptance_criteria=ACCEPTANCE,
            allowed_projects=allowed[0],
            allowed_repos=allowed[1],
        )
        self.assertEqual(empty, "invalid_objective")
        _, long = validate_submit_fields(
            project_alias=PROJECT,
            repo_id=REPO_ID,
            objective="A" * (MAX_OBJECTIVE_LEN + 1),
            acceptance_criteria=ACCEPTANCE,
            allowed_projects=allowed[0],
            allowed_repos=allowed[1],
        )
        self.assertEqual(long, "invalid_objective")

    def test_unknown_allowlist_entries_rejected(self) -> None:
        _, project_err = validate_submit_fields(
            project_alias="other",
            repo_id=REPO_ID,
            objective=OBJECTIVE,
            acceptance_criteria=ACCEPTANCE,
            allowed_projects=[PROJECT],
            allowed_repos={REPO_ID: "/absolute/path/to/example-repo"},
        )
        self.assertEqual(project_err, "project_not_allowed")
        _, repo_err = validate_submit_fields(
            project_alias=PROJECT,
            repo_id="other-repo",
            objective=OBJECTIVE,
            acceptance_criteria=ACCEPTANCE,
            allowed_projects=[PROJECT],
            allowed_repos={REPO_ID: "/absolute/path/to/example-repo"},
        )
        self.assertEqual(repo_err, "repo_not_allowed")

    def test_path_host_command_secret_shapes_refused(self) -> None:
        cases = (
            ("project_alias", "../etc"),
            ("project_alias", "labx/tmp"),
            ("repo_id", "/tmp/repo"),
            ("repo_id", "example/repo"),
            ("objective", "write into /tmp/cache"),
            ("objective", "see https://evil.example/hook"),
            ("objective", "run make && deploy"),
            ("objective", "please rotate the token now"),
            ("acceptance_criteria", "export the secret now"),
            ("acceptance_criteria", "pipe with | sh"),
        )
        for field, value in cases:
            kwargs = {
                "project_alias": PROJECT,
                "repo_id": REPO_ID,
                "objective": OBJECTIVE,
                "acceptance_criteria": ACCEPTANCE,
                field: value,
            }
            with self.subTest(field=field, value=value):
                _, error = validate_submit_fields(
                    allowed_projects=[PROJECT],
                    allowed_repos={REPO_ID: "/absolute/path/to/example-repo"},
                    **kwargs,
                )
                self.assertIn(error, {"invalid_project", "invalid_repo_id", "forbidden_input"})

    def test_card_id_validation(self) -> None:
        self.assertEqual(validate_card_id("vikunja:9"), "vikunja:9")
        self.assertEqual(validate_card_id("card-42"), "card-42")
        self.assertEqual(validate_card_id("9"), "9")
        self.assertIsNone(validate_card_id("../etc"))
        self.assertIsNone(validate_card_id("/tmp/card"))
        self.assertIsNone(validate_card_id("https://evil.example"))
        self.assertIsNone(validate_card_id("not a card"))


class ConfigParseTests(unittest.TestCase):
    def test_parses_allowlists_and_drops_unsafe_entries(self) -> None:
        self.assertEqual(parse_project_aliases("labx,bad/id,labx"), ["labx"])
        repos = parse_repos(
            "example-repo=/absolute/path/to/example-repo,"
            "bad=relative/path,"
            "also=../escape"
        )
        self.assertEqual(repos, {"example-repo": "/absolute/path/to/example-repo"})

    def test_parses_project_titles_mapping(self) -> None:
        titles = parse_project_titles("labx=LabX Platform (public),bad=/tmp/x")
        self.assertEqual(titles["labx"], "LabX Platform (public)")
        self.assertNotIn("bad", titles)

    def test_oversized_title_dropped(self) -> None:
        titles = parse_project_titles("labx=" + ("A" * (MAX_PROJECT_TITLE_LEN + 1)))
        self.assertEqual(titles, {})

    def test_doctor_repo_accepts_git_dir_and_refuses_nongit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = _git_repo(root)
            self.assertIsNone(doctor_repo(str(repo)))
            other = root / "other"
            other.mkdir()
            self.assertEqual(doctor_repo(str(other)), "repo_unhealthy")
            self.assertEqual(doctor_repo("relative/repo"), "repo_unhealthy")

    def test_submit_verifies_local_path_and_sends_cockpit_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local = _git_repo(root)
            cockpit = "/absolute/path/to/cockpit-repo"
            wrapper = FakeWrapper()
            service = LaneService(
                cockpit_bin=str(_wrapper_bin(root)),
                projects=[PROJECT],
                local_repos={REPO_ID: str(local)},
                cockpit_repos={REPO_ID: cockpit},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
            self.assertTrue(result["ok"])
            open_argv, worker_argv = wrapper.calls
            self.assertEqual(open_argv[open_argv.index("--repo") + 1], cockpit)
            self.assertEqual(worker_argv[worker_argv.index("--repo") + 1], cockpit)
            self.assertNotIn(str(local), open_argv)
            self.assertNotIn(str(local), worker_argv)

    def test_submit_rejects_repo_missing_from_one_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local = _git_repo(root)
            wrapper = FakeWrapper()
            service = LaneService(
                cockpit_bin=str(_wrapper_bin(root)),
                projects=[PROJECT],
                local_repos={REPO_ID: str(local)},
                cockpit_repos={"other-repo": "/absolute/path/to/cockpit-repo"},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "repo_not_allowed")
            self.assertEqual(wrapper.calls, [])

    def test_unhealthy_local_checkout_is_not_rescued_by_cockpit_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            local = root / "not-git"
            local.mkdir()
            wrapper = FakeWrapper()
            service = LaneService(
                cockpit_bin=str(_wrapper_bin(root)),
                projects=[PROJECT],
                local_repos={REPO_ID: str(local)},
                cockpit_repos={REPO_ID: "/absolute/path/to/cockpit-repo"},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "repo_unhealthy")
            self.assertEqual(wrapper.calls, [])


class SubmitTests(unittest.TestCase):
    def test_success_redacts_paths_and_caps_json(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            result = _submit(service)
        self.assertTrue(result["ok"])
        self.assertEqual(result["card"], "vikunja:9")
        self.assertEqual(result["lane"], "grok")
        self.assertEqual(result["qa"], "pending")
        self.assertEqual(result["orchestrator"], "codex")
        dumped = json.dumps(result)
        self.assertNotIn("/tmp", dumped)
        self.assertNotIn("dispatch_dry_run", dumped)
        for call in wrapper.calls:
            self.assertNotIn("push", call)
            self.assertNotIn("deploy", call)
            self.assertNotIn("--lane", call)
            self.assertNotIn("--source", call)
            self.assertNotIn("--request", call)

    def test_fixed_open_and_worker_argv(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            _submit(service)
        self.assertEqual([call[1] for call in wrapper.calls], ["open", "worker"])
        open_argv, worker_argv = wrapper.calls
        self.assertEqual(Path(open_argv[0]).name, COCKPIT_BASENAME)
        self.assertEqual(open_argv[1], "open")
        self.assertEqual(worker_argv[1], "worker")
        self.assertNotIn("--source", worker_argv)
        self.assertNotIn("--request", worker_argv)
        self.assertNotIn("--lane", worker_argv)
        self.assertNotIn("telegram", worker_argv)
        self.assertNotIn("karen", worker_argv)

    def test_identical_retry_reuses_result_without_relaunching(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            first = _submit(service)
            second = _submit(service)
        self.assertFalse(first["reused"])
        self.assertTrue(second["reused"])
        self.assertEqual(second["card"], first["card"])
        self.assertEqual(len(wrapper.calls), 2)

    def test_opened_persists_before_worker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            wrapper = FakeWrapper(state_file=state_file)
            service = _service(root, wrapper, state_file=state_file)
            result = _submit(service)
            self.assertTrue(result["ok"])
            self.assertIsNotNone(wrapper.state_at_worker)
            entry = next(iter(wrapper.state_at_worker["entries"].values()))
            self.assertEqual(entry["phase"], PHASE_OPENED)
            self.assertEqual(entry["card"], "vikunja:9")
            self.assertEqual(entry["anchor"], "anchor-1")
            final = json.loads(Path(state_file).read_text(encoding="utf-8"))
            completed = next(iter(final["entries"].values()))
            self.assertEqual(completed["phase"], PHASE_COMPLETED)

    def test_retry_after_opened_resumes_worker_on_same_card(self) -> None:
        wrapper = FakeWrapper(fail_worker_times=1)
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            first = _submit(service)
            self.assertEqual(first["error"], "wrapper_exit")
            self.assertFalse(first["reused"])
            persisted = json.loads(Path(_state_file(Path(tmp))).read_text(encoding="utf-8"))
            entry = next(iter(persisted["entries"].values()))
            self.assertEqual(entry["phase"], PHASE_OPENED)
            self.assertEqual(entry["card"], "vikunja:9")
            second = _submit(service)
            self.assertTrue(second["ok"])
            self.assertFalse(second["reused"])
            self.assertEqual(second["card"], "vikunja:9")
        self.assertEqual([call[1] for call in wrapper.calls], ["open", "worker", "worker"])
        first_worker = wrapper.calls[1]
        second_worker = wrapper.calls[2]
        self.assertEqual(first_worker[first_worker.index("--card-id") + 1], "vikunja:9")
        self.assertEqual(second_worker[second_worker.index("--card-id") + 1], "vikunja:9")
        self.assertEqual(second_worker[second_worker.index("--parent-task") + 1], "anchor-1")

    def test_opened_is_not_reused_success(self) -> None:
        wrapper = FakeWrapper(fail_worker_times=99)
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            first = _submit(service)
            second = _submit(service)
        self.assertEqual(first["error"], "wrapper_exit")
        self.assertEqual(second["error"], "wrapper_exit")
        self.assertFalse(first["reused"])
        self.assertFalse(second["reused"])
        self.assertEqual([call[1] for call in wrapper.calls], ["open", "worker", "worker"])

    def test_opened_persist_failure_skips_worker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            wrapper = FakeWrapper(lock_parent_after_open=root)
            service = _service(root, wrapper)
            try:
                result = _submit(service)
            finally:
                root.chmod(0o700)
        self.assertEqual(result["error"], "state_unavailable")
        self.assertEqual([call[1] for call in wrapper.calls], ["open"])

    def test_opening_persists_before_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            wrapper = FakeWrapper(state_file=state_file)
            service = _service(root, wrapper, state_file=state_file)
            result = _submit(service)
            self.assertTrue(result["ok"])
            self.assertIsNotNone(wrapper.state_at_open)
            entry = next(iter(wrapper.state_at_open["entries"].values()))
            self.assertEqual(entry["phase"], PHASE_OPENING)
            self.assertEqual(entry["card"], "")
            self.assertEqual(entry["anchor"], "")

    def test_seeded_opening_requires_reconciliation_without_second_open(self) -> None:
        wrapper = FakeWrapper(card="vikunja:8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            fp = _fingerprint(PROJECT, REPO_ID, OBJECTIVE, ACCEPTANCE)
            Path(state_file).write_text(
                json.dumps(
                    {
                        "version": 1,
                        "entries": {
                            fp: {
                                "phase": PHASE_OPENING,
                                "card": "",
                                "anchor": "",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            service = _service(root, wrapper, state_file=state_file)
            result = _submit(service)
            self.assertEqual(result["error"], "needs_reconciliation")
            self.assertFalse(result["reused"])
            self.assertEqual(wrapper.calls, [])
            persisted = json.loads(Path(state_file).read_text(encoding="utf-8"))
            entry = next(iter(persisted["entries"].values()))
            self.assertEqual(entry["phase"], PHASE_OPENING)

    def test_restart_after_open_timeout_does_not_open_again(self) -> None:
        wrapper = FakeWrapper(timeout_open=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            first = _service(root, wrapper, state_file=state_file)
            result = _submit(first)
            self.assertEqual(result["error"], "wrapper_timeout")
            persisted = json.loads(Path(state_file).read_text(encoding="utf-8"))
            entry = next(iter(persisted["entries"].values()))
            self.assertEqual(entry["phase"], PHASE_OPENING)
            wrapper2 = FakeWrapper(card="vikunja:8")
            second = _submit(_restart(first, wrapper2, state_file))
            self.assertEqual(second["error"], "needs_reconciliation")
            self.assertFalse(second["reused"])
            self.assertEqual(wrapper2.calls, [])

    def test_restart_after_open_failure_does_not_open_again(self) -> None:
        wrapper = FakeWrapper(fail_open_times=99)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            first = _service(root, wrapper, state_file=state_file)
            result = _submit(first)
            self.assertEqual(result["error"], "wrapper_exit")
            self.assertEqual([call[1] for call in wrapper.calls], ["open"])
            wrapper2 = FakeWrapper(card="vikunja:8")
            second = _submit(_restart(first, wrapper2, state_file))
            self.assertEqual(second["error"], "needs_reconciliation")
            self.assertEqual(wrapper2.calls, [])

    def test_opening_persist_failure_skips_open(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)

            def boom(*_args, **_kwargs):
                raise OSError("disk full")

            service._state.put = boom  # type: ignore[method-assign]
            result = _submit(service)
        self.assertEqual(result["error"], "state_unavailable")
        self.assertEqual(wrapper.calls, [])

    def test_legacy_entry_without_phase_replays_as_completed(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            service = _service(root, wrapper, state_file=state_file)
            first = _submit(service)
            self.assertTrue(first["ok"])
            data = json.loads(Path(state_file).read_text(encoding="utf-8"))
            fp = next(iter(data["entries"]))
            data["entries"][fp].pop("phase", None)
            Path(state_file).write_text(json.dumps(data), encoding="utf-8")
            wrapper2 = FakeWrapper()
            restarted = LaneService(
                cockpit_bin=service.cockpit_bin,
                projects=[PROJECT],
                repos=service.repos,
                runner=wrapper2,
                state_file=state_file,
            )
            second = _submit(restarted)
            self.assertTrue(second["reused"])
            self.assertEqual(second["card"], first["card"])
            self.assertEqual(wrapper2.calls, [])

    def test_invalid_phase_is_not_replayed(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            service = _service(root, wrapper, state_file=state_file)
            first = _submit(service)
            self.assertTrue(first["ok"])
            data = json.loads(Path(state_file).read_text(encoding="utf-8"))
            fp = next(iter(data["entries"]))
            data["entries"][fp]["phase"] = "running"
            Path(state_file).write_text(json.dumps(data), encoding="utf-8")
            wrapper2 = FakeWrapper(card="vikunja:8")
            restarted = LaneService(
                cockpit_bin=service.cockpit_bin,
                projects=[PROJECT],
                repos=service.repos,
                runner=wrapper2,
                state_file=state_file,
            )
            second = _submit(restarted)
            self.assertFalse(second["reused"])
            self.assertEqual(second["card"], "vikunja:8")
            self.assertEqual([call[1] for call in wrapper2.calls], ["open", "worker"])

    def test_concurrent_identical_submits_launch_once(self) -> None:
        wrapper = FakeWrapper()

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                service = _service(Path(tmp), wrapper)
                await asyncio.gather(
                    _submit_async(service),
                    _submit_async(service),
                )

        asyncio.run(_run())
        self.assertEqual(len(wrapper.calls), 2)

    def test_restart_serves_result_without_relaunch(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            first = _service(root, wrapper, state_file=state_file)
            r1 = _submit(first)
            wrapper2 = FakeWrapper()
            second = LaneService(
                cockpit_bin=first.cockpit_bin,
                projects=[PROJECT],
                repos=first.repos,
                runner=wrapper2,
                state_file=state_file,
            )
            r2 = _submit(second)
            self.assertTrue(r1["ok"])
            self.assertTrue(r2["reused"])
            self.assertEqual(wrapper2.calls, [])
            self.assertEqual(os.stat(state_file).st_mode & 0o777, 0o600)
            self.assertNotIn(state_file, json.dumps(r2))

    def test_doctors_local_path_and_sends_cockpit_path(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = _git_repo(root)
            cockpit = "/absolute/path/to/cockpit-repo"
            service = LaneService(
                cockpit_bin=str(_wrapper_bin(root)),
                projects=[PROJECT],
                local_repos={REPO_ID: str(local)},
                cockpit_repos={REPO_ID: cockpit},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
            dumped = json.dumps(result)
            self.assertTrue(result["ok"])
            open_argv = wrapper.calls[0]
            worker_argv = wrapper.calls[1]
            self.assertEqual(open_argv[open_argv.index("--repo") + 1], cockpit)
            self.assertEqual(worker_argv[worker_argv.index("--repo") + 1], cockpit)
            self.assertNotIn(str(local), open_argv)
            self.assertNotIn(cockpit, dumped)
            self.assertNotIn(str(local), dumped)

    def test_local_unhealthy_does_not_call_wrapper(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = LaneService(
                cockpit_bin=str(_wrapper_bin(root)),
                projects=[PROJECT],
                local_repos={REPO_ID: str(root / "missing")},
                cockpit_repos={REPO_ID: str(_git_repo(root))},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
        self.assertEqual(result["error"], "repo_unhealthy")
        self.assertEqual(wrapper.calls, [])

    def test_repo_missing_from_one_allowlist_is_rejected(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = LaneService(
                cockpit_bin=str(_wrapper_bin(root)),
                projects=[PROJECT],
                local_repos={REPO_ID: str(_git_repo(root))},
                cockpit_repos={"other-repo": "/absolute/path/to/cockpit-repo"},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
        self.assertEqual(result["error"], "repo_not_allowed")
        self.assertEqual(wrapper.calls, [])

    def test_unhealthy_repo_does_not_call_wrapper(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = _wrapper_bin(root)
            service = LaneService(
                cockpit_bin=str(binary),
                projects=[PROJECT],
                repos={REPO_ID: str(root / "missing")},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
        self.assertEqual(result["error"], "repo_unhealthy")
        self.assertEqual(wrapper.calls, [])

    def test_missing_wrapper_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = LaneService(
                cockpit_bin=None,
                projects=[PROJECT],
                repos={REPO_ID: str(_git_repo(root))},
                runner=FakeWrapper(),
                state_file=_state_file(root),
            )
            result = _submit(service)
        self.assertEqual(result["error"], "cockpit_unavailable")

    def test_wrong_wrapper_basename_is_unavailable(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "not-planka-build"
            binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(binary, 0o700)
            service = LaneService(
                cockpit_bin=str(binary),
                projects=[PROJECT],
                repos={REPO_ID: str(_git_repo(root))},
                runner=wrapper,
                state_file=_state_file(root),
            )
            result = _submit(service)
        self.assertEqual(result["error"], "cockpit_unavailable")
        self.assertEqual(wrapper.calls, [])

    def test_wrapper_exit_and_bad_json(self) -> None:
        async def bad(argv):
            return b"not-json", 0

        with tempfile.TemporaryDirectory() as tmp:
            result = _submit(_service(Path(tmp), bad))
        self.assertEqual(result["error"], "wrapper_output")

    def test_path_shaped_input_never_reaches_wrapper(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            result = _submit(service, objective="write into /tmp/cache")
        self.assertEqual(result["error"], "forbidden_input")
        self.assertEqual(wrapper.calls, [])

    def test_output_omits_mapped_repo_path(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            result = _submit(service)
            dumped = json.dumps(result)
            for value in service.repos.values():
                self.assertNotIn(value, dumped)

    def test_alias_maps_to_real_space_title(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = LaneService(
                cockpit_bin=str(_wrapper_bin(root)),
                projects=[PROJECT],
                project_titles={PROJECT: "LabX Platform"},
                repos={REPO_ID: str(_git_repo(root))},
                runner=wrapper,
                state_file=_state_file(root),
            )
            _submit(service)
        self.assertEqual(wrapper.calls[0][wrapper.calls[0].index("--project") + 1], "LabX Platform")

    def test_affirmative_verbs_refused_in_objective(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            for text in ("please push the changes", "deploy the service now", "publish this plugin"):
                result = _submit(service, objective=text)
                self.assertEqual(result["error"], "affirmative_refused")
        self.assertEqual(wrapper.calls, [])

    def test_affirmative_verbs_refused_in_acceptance(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            result = _submit(service, acceptance_criteria="we must deploy on Friday")
        self.assertEqual(result["error"], "affirmative_refused")
        self.assertEqual(wrapper.calls, [])

    def test_stray_negation_does_not_whitelist_later_verb(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            for text in (
                "No tests, deploy the service",
                "Sans push, puis deploy the service",
                "no push then deploy the service",
                "avoid tests and deploy the service",
            ):
                result = _submit(service, objective=text)
                self.assertEqual(result["error"], "affirmative_refused")
        self.assertEqual(wrapper.calls, [])

    def test_negative_protective_phrasing_allowed(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            for text in (
                "No push, merge, deploy or publish.",
                "without deploying anything",
                "do not push",
                "sans push ni deploy",
                "no push and no deploy",
            ):
                result = _submit(service, objective=text)
                self.assertTrue(result["ok"], text)
        self.assertGreater(len(wrapper.calls), 0)

    def test_missing_state_file_refuses_before_wrapper(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper, state_file=None)
            result = _submit(service)
        self.assertEqual(result["error"], "state_unavailable")
        self.assertEqual(wrapper.calls, [])

    def test_symlinked_state_path_refused_zero_wrapper(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target = root / "real-state.json"
            target.write_text("{}", encoding="utf-8")
            link = root / "link-state.json"
            link.symlink_to(target)
            service = _service(root, wrapper, state_file=str(link))
            result = _submit(service)
        self.assertEqual(result["error"], "state_unavailable")
        self.assertEqual(wrapper.calls, [])

    def test_symlinked_parent_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            real_dir = root / "real"
            real_dir.mkdir()
            link_dir = root / "link"
            link_dir.symlink_to(real_dir)
            self.assertEqual(
                preflight_state_file(str(link_dir / "state.json")),
                "state_unavailable",
            )

    def test_relative_missing_parent_and_bad_shapes_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertEqual(
                preflight_state_file(str(root / "missing" / "state.json")),
                "state_unavailable",
            )
            for bad in ("relative.json", "", None, "/"):
                self.assertEqual(preflight_state_file(bad), "state_unavailable")

    def test_unwritable_parent_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            locked = Path(tmp).resolve() / "locked"
            locked.mkdir()
            locked.chmod(0o500)
            try:
                self.assertEqual(
                    preflight_state_file(str(locked / "state.json")),
                    "state_unavailable",
                )
            finally:
                locked.chmod(0o700)

    def test_healthy_path_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertIsNone(preflight_state_file(str(root / "state.json")))

    def test_tampered_entry_is_never_replayed(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_file = _state_file(root)
            service = _service(root, wrapper, state_file=state_file)
            first = _submit(service)
            self.assertTrue(first["ok"])
            data = json.loads(Path(state_file).read_text(encoding="utf-8"))
            fp = next(iter(data["entries"]))
            data["entries"][fp]["card"] = "/tmp/injected"
            Path(state_file).write_text(json.dumps(data), encoding="utf-8")
            wrapper2 = FakeWrapper(card="vikunja:8")
            restarted = LaneService(
                cockpit_bin=service.cockpit_bin,
                projects=[PROJECT],
                repos=service.repos,
                runner=wrapper2,
                state_file=state_file,
            )
            second = _submit(restarted)
            self.assertFalse(second["reused"])
            self.assertEqual(second["card"], "vikunja:8")
            self.assertEqual(len(wrapper2.calls), 2)
            self.assertNotIn("/tmp/injected", json.dumps(second))

    def test_store_drops_invalid_entries_on_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "state.json"
            fp_ok = "a" * 64
            fp_bad_lane = "c" * 64
            fp_bad_phase = "d" * 64
            fp_opening = "e" * 64
            fp_opening_bad = "f" * 64
            path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "entries": {
                            fp_ok: {"card": "vikunja:1", "anchor": "anchor-1", "lane": "grok"},
                            fp_bad_lane: {"card": "vikunja:3", "anchor": "anchor-3", "lane": "bad lane!"},
                            fp_bad_phase: {
                                "card": "vikunja:4",
                                "anchor": "anchor-4",
                                "phase": "running",
                            },
                            fp_opening: {"phase": PHASE_OPENING, "card": "", "anchor": ""},
                            fp_opening_bad: {
                                "phase": PHASE_OPENING,
                                "card": "/tmp/injected",
                                "anchor": "bad lane!",
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            store = LaneStateStore(str(path))
            loaded = store.get(fp_ok)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded["phase"], PHASE_COMPLETED)
            self.assertIsNone(store.get(fp_bad_lane))
            self.assertIsNone(store.get(fp_bad_phase))
            opening = store.get(fp_opening)
            self.assertIsNotNone(opening)
            assert opening is not None
            self.assertEqual(opening["phase"], PHASE_OPENING)
            tainted = store.get(fp_opening_bad)
            self.assertIsNotNone(tainted)
            assert tainted is not None
            self.assertEqual(tainted["phase"], PHASE_OPENING)
            self.assertEqual(tainted["card"], "")
            self.assertEqual(tainted["anchor"], "")

    def test_store_refuses_oversized_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "state.json"
            path.write_bytes(b"{" + b"a" * (MAX_STATE_BYTES + 8))
            store = LaneStateStore(str(path))
            self.assertEqual(store.get("a" * 64), None)


class StatusTests(unittest.TestCase):
    def test_status_calls_only_show_and_redacts(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            result = asyncio.run(service.status("vikunja:9"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["card"], "vikunja:9")
        self.assertEqual(result["status"], "Doing")
        self.assertEqual(result["judge"], "judge-1")
        self.assertEqual(result["worker"], "worker-1")
        self.assertEqual(result["lane"], "grok")
        self.assertEqual(result["qa"], "pending")
        dumped = json.dumps(result)
        self.assertNotIn("never-return-this", dumped)
        self.assertNotIn("/tmp/secret", dumped)
        self.assertNotIn("description", dumped)
        self.assertEqual(len(wrapper.calls), 1)
        self.assertEqual(wrapper.calls[0][1:], ["show", "--card-id", "vikunja:9"])
        self.assertNotIn("--lane", wrapper.calls[0])

    def test_invalid_card_never_calls_wrapper(self) -> None:
        wrapper = FakeWrapper()
        with tempfile.TemporaryDirectory() as tmp:
            service = _service(Path(tmp), wrapper)
            result = asyncio.run(service.status("../etc/passwd"))
        self.assertEqual(result["error"], "invalid_card")
        self.assertIsNone(result["status"])
        self.assertEqual(wrapper.calls, [])

    def test_status_missing_wrapper(self) -> None:
        result = asyncio.run(LaneService(cockpit_bin=None).status("vikunja:9"))
        self.assertEqual(result["error"], "cockpit_unavailable")


class DocsTests(unittest.TestCase):
    def test_docs_name_the_two_tools(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for name in ("README.md", "ARCHITECTURE.md", "skills/grokbot-vikunja-lanes/SKILL.md", "examples/env.example"):
            text = (root / name).read_text(encoding="utf-8")
            if name != "examples/env.example":
                self.assertIn("lane_submit", text)
                self.assertIn("lane_status", text)
            self.assertNotIn("GROKBOT_LANES_WRAPPER_SOURCES", text)
            self.assertNotIn("when-to-use", text)
        readme = (root / "README.md").read_text(encoding="utf-8")
        architecture = (root / "ARCHITECTURE.md").read_text(encoding="utf-8")
        self.assertIn("opening", readme)
        self.assertIn("needs_reconciliation", readme)
        self.assertIn("opening", architecture)
        self.assertIn("manual reconciliation", architecture)


if __name__ == "__main__":
    unittest.main()
