"""Bounded Grok Bot → cockpit lanes adapter.

The dedicated MCP tools accept only validated fields:

* ``lane_submit(project_alias, repo_id, objective, acceptance_criteria)``
  maps the alias and repo id through operator environment, validates a
  local checkout path, transmits the separate cockpit path to the
  wrapper, requires a durable safe idempotent state file, persists
  ``opening`` before the first ``open``, persists ``opened`` before
  ``worker``, resumes ``worker`` on the same card after an incomplete
  submit, refuses a second ``open`` when ``opening`` is uncertain, and
  replays reused success only for ``completed``.
* ``lane_status(card_id)`` calls only ``planka-build show`` with a
  validated card id and returns redacted card, status, judge, worker,
  lane, and QA fields. Raw wrapper output is never returned.

Worker argv never includes ``--source``, ``--request``, or ``--lane``.
No client lane override is accepted. Codex remains the orchestrator.
Affirmative push/merge/deploy/publish demands are refused; direct
negative guardrails stay allowed.

This module never imports or calls a Hermes agent, Hermes CLI, SSH, or a
client-supplied command or host path.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import signal
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger("lanes_gateway.lanes")

__all__ = [
    "COCKPIT_BASENAME",
    "MAX_OBJECTIVE_LEN",
    "MAX_ACCEPTANCE_LEN",
    "MAX_OUTPUT_BYTES",
    "MAX_PROJECT_TITLE_LEN",
    "MAX_STATE_BYTES",
    "TOKEN_RE",
    "PHASE_COMPLETED",
    "PHASE_OPENED",
    "PHASE_OPENING",
    "LaneService",
    "LaneStateStore",
    "doctor_repo",
    "parse_project_aliases",
    "parse_project_titles",
    "parse_repos",
    "preflight_state_file",
    "validate_card_id",
    "validate_submit_fields",
]

COCKPIT_BASENAME = "planka-build"
MAX_OBJECTIVE_LEN = 240
MAX_ACCEPTANCE_LEN = 800
MAX_PROJECT_TITLE_LEN = 120
MAX_OUTPUT_BYTES = 4096
MAX_CAPTURE_BYTES = 65_536
MAX_STATE_ENTRIES = 256
MAX_STATE_BYTES = 1_048_576
KILL_GRACE_SECONDS = 5.0
DEFAULT_TIMEOUT_SECONDS = 60.0
STATE_VERSION = 1
PHASE_OPENING = "opening"
PHASE_OPENED = "opened"
PHASE_COMPLETED = "completed"
_PHASES = frozenset({PHASE_OPENING, PHASE_OPENED, PHASE_COMPLETED})

TOKEN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,47}$")
PUBLIC_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9:._-]{0,63}$")
NUMERIC_ID_RE = re.compile(r"^[1-9][0-9]{0,20}$")
_SAFE_PATH = "/usr/local/bin:/usr/bin:/bin"

_ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-_]"
)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_FORBIDDEN_RE = re.compile(
    r"(?ix)"
    r"("
    r"(?:^|[\s=])(?:\.\.?(?:/|\\)|~/|~\\|[A-Za-z]:\\)"
    r"|[\\/]\S"
    r"|https?://"
    r"|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|[;&|`$]"
    r"|\$\("
    r"|\b(?:token|secret|password|passwd|bearer|authorization|credential|api[_-]?key)\b"
    r"|\b(?:ghp_|github_pat_|sk-|xox[baprs]-)"
    r")"
)

_FORBIDDEN_WRAPPER_VERBS = frozenset(
    {
        "publish",
        "push",
        "merge",
        "deploy",
        "finish",
        "comment",
        "reconcile-debt",
        "roadmap-set-mode",
        "roadmap-rollback",
        "roadmap-reconcile",
    }
)

_ACTION_VERB_RE = re.compile(
    r"\b(push|merge|deploy|publish)(?:es|ing|ed|e)?\b", re.I
)
_NEGATION_TOKENS = frozenset(
    {
        "no",
        "not",
        "dont",
        "don't",
        "never",
        "without",
        "avoid",
        "refrain",
        "forbidden",
        "prohibited",
        "non",
        "sans",
        "pas",
        "ne",
        "jamais",
        "aucun",
        "aucune",
    }
)
_LIST_CONNECTORS = frozenset({"or", "and", "nor", "ou", "et", "ni"})
_SENTENCE_BOUNDARY = ".!?;\n:()[]{}\u2026"


def _verb_is_negated(clause_tokens: Sequence[str]) -> bool:
    for token in reversed(clause_tokens):
        if token in _NEGATION_TOKENS:
            return True
        if token in _LIST_CONNECTORS or _ACTION_VERB_RE.fullmatch(token):
            continue
        return False
    return False


def _scan_affirmative_action(text: str) -> Optional[str]:
    lowered = text.lower()
    for match in _ACTION_VERB_RE.finditer(text):
        start = match.start()
        boundary = max(lowered.rfind(c, 0, start) for c in _SENTENCE_BOUNDARY)
        prev = lowered[boundary + 1 : start]
        tokens = re.findall(r"[a-z']+", prev)
        if _verb_is_negated(tokens):
            continue
        return match.group(1).lower()
    return None


def parse_project_aliases(raw: Optional[str]) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for part in (raw or "").split(","):
        item = part.strip()
        if not TOKEN_RE.match(item) or item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def parse_project_titles(raw: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in (raw or "").split(","):
        item = part.strip()
        if not item or "=" not in item:
            continue
        alias, title = item.split("=", 1)
        alias = alias.strip()
        title = title.strip()
        if not TOKEN_RE.match(alias):
            continue
        if not title or len(title) > MAX_PROJECT_TITLE_LEN:
            continue
        if _looks_forbidden(title):
            continue
        out[alias] = title
    return out


def parse_repos(raw: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in (raw or "").split(","):
        item = part.strip()
        if not item or "=" not in item:
            continue
        repo_id, path = item.split("=", 1)
        repo_id = repo_id.strip()
        path = path.strip()
        if not TOKEN_RE.match(repo_id):
            continue
        if not path.startswith("/") or ".." in path.split("/"):
            continue
        out[repo_id] = path
    return out


def _clean_text(text: str) -> str:
    text = _ANSI_RE.sub("", text or "")
    return _CTRL_RE.sub("", text).strip()


def _looks_forbidden(value: str) -> bool:
    return bool(_FORBIDDEN_RE.search(value) or _CTRL_RE.search(value))


def validate_submit_fields(
    *,
    project_alias: object,
    repo_id: object,
    objective: object,
    acceptance_criteria: object,
    allowed_projects: Sequence[str],
    allowed_repos: Mapping[str, str],
) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    if not isinstance(project_alias, str):
        return None, "invalid_project"
    if not isinstance(repo_id, str):
        return None, "invalid_repo_id"
    if not isinstance(objective, str):
        return None, "invalid_objective"
    if not isinstance(acceptance_criteria, str):
        return None, "invalid_acceptance"

    project_alias = project_alias.strip()
    repo_id = repo_id.strip()
    objective = _clean_text(objective)
    acceptance = _clean_text(acceptance_criteria)

    if not project_alias or not TOKEN_RE.match(project_alias):
        return None, "invalid_project"
    if _looks_forbidden(project_alias):
        return None, "forbidden_input"
    if not repo_id or not TOKEN_RE.match(repo_id):
        return None, "invalid_repo_id"
    if _looks_forbidden(repo_id):
        return None, "forbidden_input"
    if not objective or len(objective) > MAX_OBJECTIVE_LEN:
        return None, "invalid_objective"
    if _looks_forbidden(objective):
        return None, "forbidden_input"
    if _scan_affirmative_action(objective):
        return None, "affirmative_refused"
    if not acceptance or len(acceptance) > MAX_ACCEPTANCE_LEN:
        return None, "invalid_acceptance"
    if _looks_forbidden(acceptance):
        return None, "forbidden_input"
    if _scan_affirmative_action(acceptance):
        return None, "affirmative_refused"

    if project_alias not in allowed_projects:
        return None, "project_not_allowed"
    if repo_id not in allowed_repos:
        return None, "repo_not_allowed"

    return {
        "project": project_alias,
        "repo_id": repo_id,
        "objective": objective,
        "acceptance": acceptance,
    }, None


def validate_card_id(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    if not (PUBLIC_ID_RE.match(value) or NUMERIC_ID_RE.match(value)):
        return None
    if _looks_forbidden(value):
        return None
    return value


def doctor_repo(repo_path: str) -> Optional[str]:
    try:
        path = Path(repo_path)
        if not path.is_absolute() or ".." in path.parts:
            return "repo_unhealthy"
        if not path.is_dir():
            return "repo_unhealthy"
        git = path / ".git"
        if not (git.is_dir() or git.is_file()):
            return "repo_unhealthy"
    except OSError:
        return "repo_unhealthy"
    return None


def preflight_state_file(path: object) -> Optional[str]:
    if not isinstance(path, str) or not path:
        return "state_unavailable"
    try:
        p = Path(path)
        if not p.is_absolute() or ".." in p.parts:
            return "state_unavailable"
        parent = p.parent
        if p == parent:
            return "state_unavailable"
        if not parent.is_dir():
            return "state_unavailable"
        if os.path.realpath(str(parent)) != str(parent):
            return "state_unavailable"
        if p.is_symlink():
            return "state_unavailable"
        if not os.access(str(parent), os.W_OK | os.X_OK):
            return "state_unavailable"
        if p.exists():
            if not p.is_file():
                return "state_unavailable"
            if not os.access(str(p), os.R_OK | os.W_OK):
                return "state_unavailable"
            if p.stat().st_size > MAX_STATE_BYTES:
                return "state_unavailable"
    except OSError:
        return "state_unavailable"
    return None


def _public_id(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    if not (PUBLIC_ID_RE.match(value) or NUMERIC_ID_RE.match(value)):
        return None
    if _looks_forbidden(value):
        return None
    return value


def _token(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or not TOKEN_RE.match(value) or _looks_forbidden(value):
        return None
    return value


def _parse_json(raw: bytes) -> Optional[dict]:
    text = _clean_text(raw.decode("utf-8", errors="replace"))
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _worker_body(objective: str, acceptance: str) -> str:
    return (
        "Orchestrator: Codex\n"
        "No push, merge, deploy or publish.\n"
        f"Objective:\n{objective}\n\n"
        f"Acceptance:\n{acceptance}\n"
    )


def _error_payload(code: str) -> Dict[str, object]:
    return {
        "ok": False,
        "error": code,
        "reused": False,
        "orchestrator": "codex",
    }


def _cap_output(payload: Dict[str, object]) -> Dict[str, object]:
    raw = json.dumps(payload, ensure_ascii=False)
    if len(raw.encode("utf-8")) <= MAX_OUTPUT_BYTES:
        return payload
    slim = {
        "ok": bool(payload.get("ok")),
        "error": payload.get("error") or "output_truncated",
        "reused": bool(payload.get("reused")),
        "orchestrator": "codex",
    }
    slim_raw = json.dumps(slim, ensure_ascii=False)
    if len(slim_raw.encode("utf-8")) > MAX_OUTPUT_BYTES:
        return _error_payload("output_truncated")
    return slim


def _sanitize_when(value: object) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        as_float = float(value)
        finite = as_float == as_float and abs(as_float) != float("inf")
        return as_float if finite and as_float >= 0 else 0.0
    return 0.0


def _sanitize_state_entry(entry: object) -> Optional[Dict[str, object]]:
    if not isinstance(entry, dict):
        return None
    phase = entry.get("phase")
    if phase in (None, ""):
        # 1263 wrote only after worker success; treat missing phase as completed.
        phase = PHASE_COMPLETED
    elif phase not in _PHASES:
        return None
    card = _public_id(entry.get("card"))
    anchor = _public_id(entry.get("anchor"))
    if phase == PHASE_OPENING:
        # Uncertain open must survive reload even without a card. Invalid
        # identifiers are dropped so a retry never issues a second open.
        return {
            "card": card or "",
            "anchor": anchor or "",
            "phase": PHASE_OPENING,
            "judge": "",
            "worker": "",
            "lane": "",
            "qa": "",
            "when": _sanitize_when(entry.get("when")),
        }
    if card is None or anchor is None:
        return None
    cleaned: Dict[str, object] = {"card": card, "anchor": anchor, "phase": phase}
    for key in ("judge", "worker"):
        value = entry.get(key)
        if value in (None, ""):
            cleaned[key] = ""
            continue
        checked = _public_id(value)
        if checked is None:
            return None
        cleaned[key] = checked
    lane = entry.get("lane")
    if lane in (None, ""):
        cleaned["lane"] = ""
    elif isinstance(lane, str) and TOKEN_RE.match(lane) and not _looks_forbidden(lane):
        cleaned["lane"] = lane
    else:
        return None
    qa = entry.get("qa")
    if qa in (None, ""):
        cleaned["qa"] = ""
    else:
        checked_qa = _token(qa)
        if checked_qa is None:
            return None
        cleaned["qa"] = checked_qa
    cleaned["when"] = _sanitize_when(entry.get("when"))
    return cleaned


def _fingerprint(project_title: str, repo_id: str, objective: str, acceptance: str) -> str:
    digest = hashlib.sha256()
    for part in (project_title, repo_id, objective, acceptance):
        digest.update(str(part).encode("utf-8", errors="replace"))
        digest.update(b"\x00")
    return digest.hexdigest()


def _pick_nested(data: Mapping[str, object], *keys: str) -> object:
    for key in keys:
        if key in data:
            return data[key]
    graph = data.get("graph")
    if isinstance(graph, dict):
        for key in keys:
            if key in graph:
                return graph[key]
    card = data.get("card")
    if isinstance(card, dict):
        for key in keys:
            if key in card:
                return card[key]
    return None


def _extract_status(parsed: Mapping[str, object], fallback_card: str) -> Dict[str, object]:
    card_obj = parsed.get("card")
    card = fallback_card
    status = None
    if isinstance(card_obj, dict):
        card = _public_id(card_obj.get("id") or card_obj.get("card_id") or card) or fallback_card
        status = _token(card_obj.get("list") or card_obj.get("status") or card_obj.get("state"))
    elif isinstance(card_obj, str):
        card = _public_id(card_obj) or fallback_card
    else:
        card = _public_id(parsed.get("card_id")) or fallback_card
        status = _token(parsed.get("status") or parsed.get("list") or parsed.get("state"))

    judge = _public_id(_pick_nested(parsed, "judge", "judge_task_id", "judge_task"))
    worker = _public_id(_pick_nested(parsed, "worker", "worker_task_id", "worker_task"))
    lane = _token(_pick_nested(parsed, "lane"))
    qa = _token(_pick_nested(parsed, "qa", "QA", "qa_status"))
    return {
        "ok": True,
        "error": None,
        "card": card,
        "status": status,
        "judge": judge,
        "worker": worker,
        "lane": lane,
        "qa": qa,
        "orchestrator": "codex",
    }


class LaneStateStore:
    """Bounded, persistent, atomic (0600) cache for opening, opened, and completed submits."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path
        self._entries: Dict[str, Dict[str, object]] = {}
        if self.path:
            self._load()

    def _load(self) -> None:
        src_path = self.path
        if not src_path:
            return
        try:
            path = Path(src_path)
            if path.is_symlink() or (path.exists() and not path.is_file()):
                return
            if path.exists() and path.stat().st_size > MAX_STATE_BYTES:
                return
            raw = path.read_text(encoding="utf-8")
        except (OSError, ValueError):
            return
        if len(raw.encode("utf-8", errors="replace")) > MAX_STATE_BYTES:
            return
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return
        entries = data.get("entries", {}) if isinstance(data, dict) else {}
        if not isinstance(entries, dict):
            return
        cleaned: Dict[str, Dict[str, object]] = {}
        for fp, entry in entries.items():
            if not isinstance(fp, str) or not re.fullmatch(r"[0-9a-f]{64}", fp):
                continue
            checked = _sanitize_state_entry(entry)
            if checked is None:
                continue
            cleaned[fp] = checked
        self._entries = cleaned
        self._prune()

    def get(self, fp: str) -> Optional[Dict[str, object]]:
        return self._entries.get(fp)

    def put(self, fp: str, entry: Dict[str, object]) -> None:
        previous = self._entries.get(fp)
        self._entries[fp] = {"when": time.time(), **entry}
        self._prune()
        if self.path:
            try:
                self._save()
            except OSError:
                if previous is None:
                    self._entries.pop(fp, None)
                else:
                    self._entries[fp] = previous
                raise

    def _prune(self) -> None:
        if len(self._entries) <= MAX_STATE_ENTRIES:
            return
        ordered = sorted(
            self._entries.items(),
            key=lambda kv: kv[1].get("when", 0),  # type: ignore[arg-type]
            reverse=True,
        )
        for fp, _ in ordered[MAX_STATE_ENTRIES:]:
            self._entries.pop(fp, None)

    def _save(self) -> None:
        dst_path = self.path
        if not dst_path:
            return
        payload = json.dumps(
            {"version": STATE_VERSION, "entries": self._entries},
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        parent = Path(dst_path).parent
        fd, tmp = tempfile.mkstemp(prefix=".lanes-state-", suffix=".tmp", dir=str(parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, dst_path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


class LaneService:
    """Fail-closed lanes adapter. The wrapper binary is never an MCP field."""

    def __init__(
        self,
        *,
        cockpit_bin: Optional[str] = None,
        projects: Optional[Sequence[str]] = None,
        project_titles: Optional[Mapping[str, str]] = None,
        repos: Optional[Mapping[str, str]] = None,
        local_repos: Optional[Mapping[str, str]] = None,
        cockpit_repos: Optional[Mapping[str, str]] = None,
        timeout_seconds: object = DEFAULT_TIMEOUT_SECONDS,
        state_file: Optional[str] = None,
        runner: Optional[Callable] = None,
        spawner: Optional[Callable] = None,
    ):
        self.cockpit_bin = cockpit_bin
        self.projects = list(projects or [])
        self.project_titles = dict(project_titles or {})
        incoming_local = dict(local_repos or {})
        incoming_cockpit = dict(cockpit_repos or {})
        incoming_repos = dict(repos or {})
        if incoming_local or incoming_cockpit:
            self.local_repos = incoming_local
            self.cockpit_repos = incoming_cockpit
        else:
            self.local_repos = dict(incoming_repos)
            self.cockpit_repos = dict(incoming_repos)
        self.repos = {
            repo_id: self.cockpit_repos[repo_id]
            for repo_id in self.local_repos
            if repo_id in self.cockpit_repos
        }
        try:
            timeout = float(timeout_seconds)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT_SECONDS
        if timeout <= 0 or timeout != timeout:
            timeout = DEFAULT_TIMEOUT_SECONDS
        self.timeout_seconds = min(timeout, 180.0)
        self.state_file = state_file
        self._state = LaneStateStore(state_file)
        self._runner = runner
        self._spawner = spawner
        self._dedup_lock: Optional[asyncio.Lock] = None
        self._lock_guard = threading.Lock()

    def resolve_project_title(self, alias: str) -> str:
        title = self.project_titles.get(alias)
        return title if title else alias

    async def _acquire_dedup_lock(self):
        lock = self._dedup_lock
        if lock is None:
            with self._lock_guard:
                if self._dedup_lock is None:
                    self._dedup_lock = asyncio.Lock()
                lock = self._dedup_lock
        await lock.acquire()
        return lock

    async def _release_dedup_lock(self, lock) -> None:
        try:
            lock.release()
        except RuntimeError:
            pass

    def resolve_binary(self) -> Optional[Path]:
        raw = self.cockpit_bin
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute() or path.name != COCKPIT_BASENAME:
            return None
        try:
            if not path.is_file() or not os.access(path, os.X_OK):
                return None
        except OSError:
            return None
        return path

    def _open_argv(
        self, binary: Path, project: str, objective: str, repo_path: str, acceptance: str
    ) -> List[str]:
        return [
            str(binary),
            "open",
            "--project",
            project,
            "--title",
            objective,
            "--repo",
            repo_path,
            "--acceptance",
            acceptance,
        ]

    def _worker_argv(
        self,
        binary: Path,
        card_id: str,
        parent_task: str,
        repo_path: str,
        objective: str,
        acceptance: str,
    ) -> List[str]:
        argv = [
            str(binary),
            "worker",
            "--card-id",
            card_id,
            "--parent-task",
            parent_task,
            "--repo",
            repo_path,
            "--title",
            objective,
            "--body",
            _worker_body(objective, acceptance),
        ]
        return argv

    def _show_argv(self, binary: Path, card_id: str) -> List[str]:
        return [str(binary), "show", "--card-id", card_id]

    @staticmethod
    def _assert_safe_argv(argv: Sequence[str]) -> Optional[str]:
        if len(argv) < 2:
            return "wrapper_output"
        verb = argv[1]
        if verb in _FORBIDDEN_WRAPPER_VERBS:
            return "wrapper_output"
        if verb not in {"open", "worker", "show"}:
            return "wrapper_output"
        joined = " ".join(argv[1:])
        if " --lane " in f" {joined} " or joined.startswith("--lane ") or "--lane=" in joined:
            return "wrapper_output"
        for banned in ("publish", "push", "merge", "deploy"):
            if banned in argv[1:]:
                return "wrapper_output"
        if "--source" in argv or "--request" in argv:
            return "wrapper_output"
        return None

    def _child_env(self) -> Dict[str, str]:
        return {
            "PATH": _SAFE_PATH,
            "HOME": os.environ.get("HOME", str(Path.home())),
            "LANG": "C.UTF-8",
            "TERM": "dumb",
            "NO_COLOR": "1",
        }

    async def _spawn(self, argv: Sequence[str]):
        spawner = self._spawner or asyncio.create_subprocess_exec
        return await spawner(
            *argv,
            env=self._child_env(),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )

    @staticmethod
    def _signal_group(proc, sig: int) -> None:
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.send_signal(sig)
            except (ProcessLookupError, OSError):
                pass

    async def _kill_and_reap(self, proc) -> None:
        if proc.returncode is None:
            self._signal_group(proc, signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), timeout=KILL_GRACE_SECONDS)
            except asyncio.TimeoutError:
                self._signal_group(proc, signal.SIGKILL)
        await proc.wait()

    @staticmethod
    async def _collect(proc, cap: int = MAX_CAPTURE_BYTES) -> Tuple[bytes, int]:
        chunks: List[bytes] = []
        total = 0
        while True:
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            if total < cap:
                chunks.append(chunk[: cap - total])
            total += len(chunk)
        returncode = await proc.wait()
        return b"".join(chunks), returncode

    async def _run(self, argv: Sequence[str]) -> Tuple[bytes, int]:
        unsafe = self._assert_safe_argv(argv)
        if unsafe:
            return b"", 2
        if self._runner is not None:
            return await self._runner(list(argv))
        proc = await self._spawn(argv)
        try:
            return await asyncio.wait_for(self._collect(proc), timeout=self.timeout_seconds)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            await asyncio.shield(self._kill_and_reap(proc))
            raise
        except BaseException:
            await asyncio.shield(self._kill_and_reap(proc))
            raise

    def _opening_entry(self, fp: str) -> Optional[Dict[str, object]]:
        entry = _sanitize_state_entry(self._state.get(fp))
        if entry is None or entry.get("phase") != PHASE_OPENING:
            return None
        return entry

    def _opened_entry(self, fp: str) -> Optional[Dict[str, object]]:
        entry = _sanitize_state_entry(self._state.get(fp))
        if entry is None or entry.get("phase") != PHASE_OPENED:
            return None
        return entry

    def _reconciliation_payload(self) -> Dict[str, object]:
        logger.info("lanes result=needs_reconciliation")
        return _error_payload("needs_reconciliation")

    def _cached_payload(self, fp: str) -> Optional[Dict[str, object]]:
        entry = _sanitize_state_entry(self._state.get(fp))
        if entry is None or entry.get("phase") != PHASE_COMPLETED:
            return None
        return _cap_output(
            {
                "ok": True,
                "error": None,
                "reused": True,
                "card": entry["card"],
                "anchor": entry["anchor"],
                "judge": entry["judge"] or None,
                "worker": entry["worker"] or None,
                "lane": entry["lane"] or None,
                "qa": entry.get("qa") or None,
                "orchestrator": "codex",
            }
        )

    def _persist_opening(self, fp: str) -> Optional[str]:
        try:
            self._state.put(
                fp,
                {
                    "phase": PHASE_OPENING,
                    "card": "",
                    "anchor": "",
                    "judge": "",
                    "worker": "",
                    "lane": "",
                    "qa": "",
                },
            )
        except OSError:
            return "state_unavailable"
        return None

    async def _run_fresh(
        self,
        fields: Dict[str, str],
        project_title: str,
        repo_path: str,
        binary: Path,
        fp: str,
    ) -> Dict[str, object]:
        if self._opening_entry(fp) is not None:
            return self._reconciliation_payload()

        opened_entry = self._opened_entry(fp)
        if opened_entry is None:
            persist_error = self._persist_opening(fp)
            if persist_error:
                logger.info("lanes result=%s", persist_error)
                return _error_payload(persist_error)
            try:
                open_out, open_rc = await self._run(
                    self._open_argv(
                        binary,
                        project_title,
                        fields["objective"],
                        repo_path,
                        fields["acceptance"],
                    )
                )
            except asyncio.TimeoutError:
                logger.info("lanes result=wrapper_timeout")
                return _error_payload("wrapper_timeout")
            except OSError:
                logger.info("lanes result=wrapper_exit")
                return _error_payload("wrapper_exit")

            if open_rc != 0:
                logger.info("lanes result=wrapper_exit")
                return _error_payload("wrapper_exit")
            opened = _parse_json(open_out)
            card_id = _public_id((opened or {}).get("card_id"))
            parent_task = _public_id((opened or {}).get("parent_task"))
            if opened is None or card_id is None or parent_task is None:
                logger.info("lanes result=wrapper_output")
                return _error_payload("wrapper_output")
            try:
                self._state.put(
                    fp,
                    {
                        "phase": PHASE_OPENED,
                        "card": card_id,
                        "anchor": parent_task,
                        "judge": "",
                        "worker": "",
                        "lane": "",
                        "qa": "",
                    },
                )
            except OSError:
                logger.info("lanes result=state_unavailable")
                return _error_payload("state_unavailable")
        else:
            card_id = str(opened_entry["card"])
            parent_task = str(opened_entry["anchor"])

        try:
            worker_out, worker_rc = await self._run(
                self._worker_argv(
                    binary,
                    card_id,
                    parent_task,
                    repo_path,
                    fields["objective"],
                    fields["acceptance"],
                )
            )
        except asyncio.TimeoutError:
            logger.info("lanes result=wrapper_timeout")
            return _error_payload("wrapper_timeout")
        except OSError:
            logger.info("lanes result=wrapper_exit")
            return _error_payload("wrapper_exit")

        if worker_rc != 0:
            logger.info("lanes result=wrapper_exit")
            return _error_payload("wrapper_exit")
        worked = _parse_json(worker_out)
        if worked is None:
            logger.info("lanes result=wrapper_output")
            return _error_payload("wrapper_output")

        graph = worked.get("graph") if isinstance(worked.get("graph"), dict) else {}
        judge = _public_id(graph.get("judge_task_id") or worked.get("judge_task_id"))
        worker = _public_id(graph.get("worker_task_id") or worked.get("worker_task_id"))
        lane_out = _token(worked.get("lane"))
        qa_out = _token(worked.get("qa") or worked.get("QA") or worked.get("qa_status"))

        try:
            self._state.put(
                fp,
                {
                    "phase": PHASE_COMPLETED,
                    "card": card_id,
                    "anchor": parent_task,
                    "judge": judge or "",
                    "worker": worker or "",
                    "lane": lane_out or "",
                    "qa": qa_out or "",
                },
            )
        except OSError:
            logger.warning("lanes state persist failed (non-fatal)")

        payload = {
            "ok": True,
            "error": None,
            "reused": False,
            "card": card_id,
            "anchor": parent_task,
            "judge": judge,
            "worker": worker,
            "lane": lane_out,
            "qa": qa_out,
            "orchestrator": "codex",
        }
        logger.info("lanes result=ok reused=False")
        return _cap_output(payload)

    async def submit(
        self,
        project_alias: object,
        repo_id: object,
        objective: object,
        acceptance_criteria: object,
    ) -> Dict[str, object]:
        fields, error = validate_submit_fields(
            project_alias=project_alias,
            repo_id=repo_id,
            objective=objective,
            acceptance_criteria=acceptance_criteria,
            allowed_projects=self.projects,
            allowed_repos=self.repos,
        )
        if error or fields is None:
            logger.info("lanes result=%s", error)
            return _error_payload(error or "invalid_objective")

        project_title = self.resolve_project_title(fields["project"])
        local_path = self.local_repos[fields["repo_id"]]
        repo_path = self.cockpit_repos[fields["repo_id"]]
        doctor_error = doctor_repo(local_path)
        if doctor_error:
            logger.info("lanes result=%s", doctor_error)
            return _error_payload(doctor_error)

        binary = self.resolve_binary()
        if binary is None:
            logger.info("lanes result=cockpit_unavailable")
            return _error_payload("cockpit_unavailable")

        state_error = preflight_state_file(self.state_file)
        if state_error:
            logger.info("lanes result=state_unavailable")
            return _error_payload("state_unavailable")

        fp = _fingerprint(
            project_title,
            fields["repo_id"],
            fields["objective"],
            fields["acceptance"],
        )

        if self._opening_entry(fp) is not None:
            return self._reconciliation_payload()

        cached = self._cached_payload(fp)
        if cached is not None:
            logger.info("lanes result=ok reused=True")
            return cached

        lock = await self._acquire_dedup_lock()
        try:
            if self._opening_entry(fp) is not None:
                return self._reconciliation_payload()
            cached = self._cached_payload(fp)
            if cached is not None:
                logger.info("lanes result=ok reused=True")
                return cached
            return await self._run_fresh(fields, project_title, repo_path, binary, fp)
        finally:
            await self._release_dedup_lock(lock)

    async def status(self, card_id: object) -> Dict[str, object]:
        checked = validate_card_id(card_id)
        if checked is None:
            logger.info("lanes status=invalid_card")
            return {
                "ok": False,
                "error": "invalid_card",
                "card": None,
                "status": None,
                "judge": None,
                "worker": None,
                "lane": None,
                "qa": None,
                "orchestrator": "codex",
            }

        binary = self.resolve_binary()
        if binary is None:
            logger.info("lanes status=cockpit_unavailable")
            return {
                "ok": False,
                "error": "cockpit_unavailable",
                "card": checked,
                "status": None,
                "judge": None,
                "worker": None,
                "lane": None,
                "qa": None,
                "orchestrator": "codex",
            }

        try:
            raw, rc = await self._run(self._show_argv(binary, checked))
        except asyncio.TimeoutError:
            logger.info("lanes status=wrapper_timeout")
            return {
                "ok": False,
                "error": "wrapper_timeout",
                "card": checked,
                "status": None,
                "judge": None,
                "worker": None,
                "lane": None,
                "qa": None,
                "orchestrator": "codex",
            }
        except OSError:
            logger.info("lanes status=wrapper_exit")
            return {
                "ok": False,
                "error": "wrapper_exit",
                "card": checked,
                "status": None,
                "judge": None,
                "worker": None,
                "lane": None,
                "qa": None,
                "orchestrator": "codex",
            }

        if rc != 0:
            logger.info("lanes status=wrapper_exit")
            return {
                "ok": False,
                "error": "wrapper_exit",
                "card": checked,
                "status": None,
                "judge": None,
                "worker": None,
                "lane": None,
                "qa": None,
                "orchestrator": "codex",
            }
        parsed = _parse_json(raw)
        if parsed is None:
            logger.info("lanes status=wrapper_output")
            return {
                "ok": False,
                "error": "wrapper_output",
                "card": checked,
                "status": None,
                "judge": None,
                "worker": None,
                "lane": None,
                "qa": None,
                "orchestrator": "codex",
            }
        return _cap_output(_extract_status(parsed, checked))
