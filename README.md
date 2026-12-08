# ygo_analytics

A Python SDK for local Yu-Gi-Oh! analytics using EDOPro resources. The SDK provides local dependency provisioning, low-level OCGCore bindings, and card and deck management.

## Install and provision

Verified on Debian 13 x86-64 with CPython 3.12.14 and GCC 14.2. The setup requires Python 3.11 or newer, Git, a C++17 compiler, and network access to GitHub and your Python package index. Other environments have yet to be verified.

In a POSIX shell, from the checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-provision.txt
python -m pip install --no-build-isolation --no-deps .
ygo-provision .ygo-runtime
YGO_TEST_RUNTIME=.ygo-runtime python -m unittest discover -s tests -v
```

The provisioner fetches the commits in [the upstream lock](src/ygo_analytics/upstream-lock.json), including OCGCore's Lua submodule. It builds a shared library using OCGCore's Meson project and Ninja. The destination must be absent, empty, or already provisioned with the same lock. Use `--jobs` to change build parallelism.

## Use local resources

```python
from contextlib import closing

from ygo_analytics import RuntimePaths

runtime = RuntimePaths.discover(".ygo-runtime")
core = runtime.load_library()
with closing(runtime.open_database()) as database:
    assert database.execute("SELECT 1 FROM datas LIMIT 1").fetchone()

print(runtime.scripts)
```

The provisioned runtime opens `cards.cdb` and also attaches `release-betb.cdb` if present. Both are read-only. Card lookups and native callbacks use the release file as a fallback when a passcode is absent from the primary file. Discovery accepts `library`, `database`, `supplemental_database`, and `scripts` overrides. When specifying a custom primary database, pass `supplemental_database` explicitly to use a fallback. These operations work offline after provisioning.

## Load a deck into OCGCore

```python
from contextlib import closing

from ygo_analytics import RuntimePaths
from ygo_analytics.cards import CardDatabase
from ygo_analytics.decks import Deck, insert_deck
from ygo_analytics.native import Location, NativeCore, Player
from ygo_analytics.scripts import ScriptResolver

runtime = RuntimePaths.discover(".ygo-runtime")
core = NativeCore(runtime.load_library())
scripts = ScriptResolver(runtime.scripts)
deck = Deck.read("tests/fixtures/blue-eyes.ydk")

with closing(runtime.open_database()) as connection:
    cards = CardDatabase(connection)
    print(cards.get(deck.main[0]))
    with closing(core.create_duel(
        seed=(1, 2, 3, 4),
        team1=Player(8000, 5, 1),
        team2=Player(8000, 5, 1),
        card_reader=cards.read_card,
        script_reader=scripts.read_script,
    )) as duel:
        scripts.load_globals(duel)
        insert_deck(duel, deck, team=0)
        print(duel.query_count(0, Location.DECK))  # 40
```

`Deck.write(path)` writes Main, Extra, and Side to YDK in file order, including duplicates. `insert_deck` loads only Main and Extra into the specified team before the duel starts. `CardDatabase.find_by_name(name)` returns all exact name matches in passcode order, with ASCII case folding. Keep the read-only connection open until the duel is closed. The card reader raises for unknown passcodes or incomplete native data.

The script reader searches explicit overrides, then the CardScripts root, `official`, and the other immediate subdirectories in name order. It returns `None` for absent scripts, which can be normal for cards without effects. `load_globals` loads `constant.lua` and `utility.lua` before card insertion, including their dependencies through the script reader.

For subsequent native calls, use OCGCore API order and submit only response bytes for the current engine prompt. Queries can expose privileged engine state. After a `CallbackError`, close the duel before continuing with a new handle.

## Advance a duel

```python
from ygo_analytics import RuntimePaths
from ygo_analytics.decks import Deck
from ygo_analytics.duel import Duel, DuelConfig, DuelState

runtime = RuntimePaths.discover(".ygo-runtime")
deck = Deck.read("tests/fixtures/blue-eyes.ydk")

with Duel(runtime, DuelConfig(seed=(1, 2, 3, 4))) as duel:
    duel.add_deck(deck, team=0)
    duel.add_deck(deck, team=1)
    duel.start()
    while duel.state is DuelState.RUNNING:
        step = duel.process()
        print(step.status, step.messages.hex())
```

The configuration takes four unsigned 64-bit OCGCore seed words and defaults to the pinned Master Rule 5 flags. Use `PlayerConfig` to set each team's life points and draw counts. Deck insertion preserves the supplied order. The caller can shuffle its deck before insertion when desired.

`process()` returns one native status and its raw message bytes. At `AWAITING_RESPONSE`, pass upstream-encoded reply bytes to `set_response()` before processing again. The lifecycle stops on native `END` or a `MSG_WIN` frame. The context manager releases the handle and database even if an exception escapes. `state` remains `ENDED` or `FAILED` after cleanup when either was reached, and `closed` reports whether resources have been released.

## Inspect gameplay

Wrap an existing `Duel` in `Gameplay(duel)` and call `gameplay.process()` in place of `duel.process()`. Each call returns structured events and decision prompts. `gameplay.snapshot()` queries both players' life points and zones, card addresses, active chain, turn, phase, and any duel result. For a seat-facing consumer, use `gameplay.observe(seat)`. It omits deck order, hides private card data and the other seat's prompt, and preserves unknown values as `None`.

Read the current seat's prompt from its observation. A `ChoicePrompt` encodes a listed action, while selection, placement, and ordering prompts encode constrained combinations of candidates. Pass the returned bytes to `gameplay.set_response()`. Card addresses distinguish controller, location, sequence, and overlay sequence. Movement events preserve both endpoints. Addresses describe the current position and carry no persistent identifier through shuffles.

The supported wire IDs are listed by the `Message` enum in [protocol.py](src/ygo_analytics/protocol.py). Coverage includes turns, draws, phases, moves, summoning and setting, chain events, battle, life-point updates, card reveals, hand shuffles, card hints, and results. Supported prompts are idle and battle commands, chain and yes/no decisions, options and positions, card multi-selection, weighted tribute selection, incremental selection and deselection, field placement, and card or chain ordering. Unsupported messages, including sum and counter selections, raise `UnsupportedMessage` with the wire ID and stop structured processing. The raw duel API remains available for other protocol work.

## Run controllers and replay

`run_duel(runtime, DuelSetup(config, (deck0, deck1)), (controller0, controller1))` starts a new duel with the supplied order and seed. Each controller receives an `Observation` for its seat and returns an offered `ActionCandidate`, a tuple of indices for selection or ordering, or a tuple of slot addresses for placement. Return `None` for a supported cancel response, or raise `AbortDuel` to stop the run. OCGCore adjudicates the encoded responses.

The in-memory `ReplayRecord` contains the setup, runtime identity, engine frames, decision prompts, ordered response bytes, and outcome. It is privileged. A run reports `COMPLETED`, `UNSUPPORTED`, `ABORTED`, or `FAILED`. A step limit aborts the run. `replay_duel(runtime, record)` reruns a completed trace without controllers, comparing each engine frame and prompt before submitting the recorded response. It raises `ReplayMismatch` for runtime or gameplay divergence. Keep the runtime resources fixed during runs and replay. The identity includes the engine version, provisioned lock revisions where available, runtime file hashes, and platform, Python, and SQLite versions.

## Licenses

The SDK is distributed under the [GNU AGPL](LICENSE). OCGCore is AGPL-3.0-or-later, CardScripts ships the AGPL text, and the pinned Lua interpreter carries the MIT license. BabelCDB does not declare a repository-wide license at the pinned revision. The provisioner keeps upstream checkouts and their notices locally. Check the applicable upstream terms before redistributing source, binaries, or card resources.
