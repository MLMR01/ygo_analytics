"""External seat controllers and exact replay under the same runtime."""

import hashlib
import json
import platform
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

from .decks import Deck
from .duel import Duel, DuelConfig, DuelState, DuelStep
from .native import NativeCore
from .protocol import (
    ActionCandidate, CardRef, ChoicePrompt, DecisionPrompt, DuelResult,
    OrderingPrompt, PlacementPrompt, SelectionPrompt, UnsupportedMessage,
)
from .runtime import RuntimePaths
from .state import Gameplay, Observation

Decision = ActionCandidate | tuple[int, ...] | tuple[CardRef, ...] | None
Controller = Callable[[Observation], Decision]


class AbortDuel(Exception):
    """A controller can raise this to stop the run voluntarily."""


class UnsupportedDecision(Exception):
    """A controller can raise this when it cannot handle a valid prompt."""


class ReplayMismatch(ValueError):
    """The runtime, game stream, or outcome differs from the recording."""


class RunStatus(Enum):
    COMPLETED = "completed"
    UNSUPPORTED = "unsupported"
    ABORTED = "aborted"
    FAILED = "failed"


@dataclass(frozen=True)
class DuelSetup:
    config: DuelConfig
    decks: tuple[Deck, Deck]

    def __post_init__(self) -> None:
        decks = tuple(self.decks)
        if len(decks) != 2 or any(not isinstance(deck, Deck) for deck in decks):
            raise ValueError("Provide a Deck for each of the two seats")
        object.__setattr__(self, "decks", decks)


@dataclass(frozen=True)
class RuntimeIdentity:
    engine_version: tuple[int, int]
    revisions: tuple[tuple[str, str], ...]
    library_sha256: str
    database_sha256: str
    supplemental_database_sha256: str | None
    scripts_sha256: str
    platform: str
    python: str
    sqlite: str


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _runtime_identity(runtime: RuntimePaths) -> RuntimeIdentity:
    scripts_hash = hashlib.sha256()
    for path in sorted(runtime.scripts.rglob("*.lua")):
        if path.is_file():
            relative = path.relative_to(runtime.scripts).as_posix()
            scripts_hash.update(relative.encode("utf-8") + b"\0")
            scripts_hash.update(bytes.fromhex(_sha256(path)))

    root = runtime.scripts.parent
    manifest = root / "upstream-lock.json"
    revisions = ()
    if (
        runtime.scripts == root / "card_scripts"
        and runtime.library.parent == root / "native"
        and runtime.database == root / "babel_cdb" / "cards.cdb"
        and runtime.supplemental_database in (None, root / "babel_cdb" / "release-betb.cdb")
        and manifest.is_file()
    ):
        entries = json.loads(manifest.read_text(encoding="utf-8"))
        revisions = tuple(sorted((name, source["revision"]) for name, source in entries.items()))

    supplemental = runtime.supplemental_database
    return RuntimeIdentity(
        NativeCore(runtime.load_library()).version(), revisions,
        _sha256(runtime.library), _sha256(runtime.database),
        _sha256(supplemental) if supplemental is not None else None,
        scripts_hash.hexdigest(), platform.platform(),
        f"{platform.python_implementation()} {platform.python_version()}",
        sqlite3.sqlite_version,
    )


@dataclass(frozen=True)
class RecordedStep:
    raw: DuelStep
    prompt: DecisionPrompt | None = None
    response: bytes | None = None


@dataclass(frozen=True)
class ReplayRecord:
    """Privileged in-memory trace. Frames include unrevealed engine data."""

    setup: DuelSetup
    runtime: RuntimeIdentity | None
    steps: tuple[RecordedStep, ...]
    status: RunStatus
    result: DuelResult | None = None
    error: str | None = None


def _encode(prompt: DecisionPrompt, decision: Decision) -> bytes:
    if isinstance(prompt, ChoicePrompt):
        if not isinstance(decision, ActionCandidate):
            raise TypeError("A choice prompt requires one offered action")
        return prompt.encode(decision)
    if decision is not None and not isinstance(decision, tuple):
        raise TypeError("A constrained prompt requires a tuple")
    if isinstance(prompt, PlacementPrompt):
        if decision is None or any(not isinstance(slot, CardRef) for slot in decision):
            raise TypeError("A placement prompt requires offered slot addresses")
        return prompt.encode(decision)
    if isinstance(prompt, (SelectionPrompt, OrderingPrompt)):
        return prompt.encode(decision)
    raise UnsupportedDecision(f"No encoder for {type(prompt).__name__}")


def run_duel(
    runtime: RuntimePaths,
    setup: DuelSetup,
    controllers: tuple[Controller, Controller],
    *,
    max_steps: int = 10_000,
) -> ReplayRecord:
    """Run two interchangeable seat controllers using their observations only."""
    if len(controllers) != 2 or not all(callable(controller) for controller in controllers):
        raise ValueError("Provide a callable controller for each of the two seats")
    if type(max_steps) is not int or max_steps <= 0:
        raise ValueError("max_steps must be a positive integer")
    return _run(runtime, setup, max_steps, controllers=controllers)


def replay_duel(runtime: RuntimePaths, recording: ReplayRecord) -> ReplayRecord:
    """Replay a completed trace and verify the frames, decisions and result."""
    if recording.status is not RunStatus.COMPLETED or recording.runtime is None:
        raise ValueError("Only completed duel recordings can be replayed")
    if not recording.steps or recording.result is None:
        raise ReplayMismatch("Completed recording lacks engine steps or a duel result")
    return _run(runtime, recording.setup, len(recording.steps), expected=recording)


def _run(
    runtime: RuntimePaths,
    setup: DuelSetup,
    max_steps: int,
    *,
    controllers: tuple[Controller, Controller] | None = None,
    expected: ReplayRecord | None = None,
) -> ReplayRecord:
    identity = None
    steps = []
    result = None
    error = None
    try:
        identity = _runtime_identity(runtime)
        if expected is not None and identity != expected.runtime:
            raise ReplayMismatch("Runtime identity differs from the recording")
        with Duel(runtime, setup.config) as duel:
            for seat, deck in enumerate(setup.decks):
                duel.add_deck(deck, team=seat)
            gameplay = Gameplay(duel)
            duel.start()
            for index in range(max_steps):
                try:
                    gameplay.process()
                finally:
                    raw = gameplay.last_step
                    if raw is not None:
                        steps.append(RecordedStep(raw))
                prompt = gameplay.prompt
                steps[-1] = replace(steps[-1], prompt=prompt)
                recorded = expected.steps[index] if expected is not None else None
                if recorded is not None and replace(recorded, response=None) != steps[-1]:
                    raise ReplayMismatch(f"Engine frame or decision differs at step {index + 1}")
                if duel.state is DuelState.ENDED:
                    result = gameplay.result
                    break
                if prompt is None:
                    if recorded is not None and recorded.response is not None:
                        raise ReplayMismatch(f"Unexpected recorded response at step {index + 1}")
                    continue
                observation = gameplay.observe(prompt.seat)
                if recorded is None:
                    response = _encode(observation.prompt, controllers[prompt.seat](observation))
                else:
                    response = recorded.response
                    if response is None:
                        raise ReplayMismatch(f"Missing recorded response at step {index + 1}")
                gameplay.set_response(response)
                steps[-1] = replace(steps[-1], response=response)
            else:
                raise AbortDuel(f"Reached the {max_steps}-step limit")
            if result is None:
                raise RuntimeError("Engine ended without reporting a duel result")
        status = RunStatus.COMPLETED
    except ReplayMismatch as exc:
        if expected is not None:
            raise
        status = RunStatus.FAILED
        error = f"ReplayMismatch: {exc}"
    except (AbortDuel, UnsupportedDecision, UnsupportedMessage) as exc:
        if isinstance(exc, AbortDuel):
            status = RunStatus.ABORTED
        else:
            status = RunStatus.UNSUPPORTED
        error = str(exc)
    except Exception as exc:
        status = RunStatus.FAILED
        error = f"{type(exc).__name__}: {exc}"

    if status is not RunStatus.COMPLETED:
        result = None
    record = ReplayRecord(setup, identity, tuple(steps), status, result, error)
    if expected is not None and record != expected:
        detail = error or "step count, responses, or final result differ"
        raise ReplayMismatch(f"Replay diverged: {detail}")
    return record
