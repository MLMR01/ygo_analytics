# Phase 1 progress

## 1.1 Dependency provisioning — COMPLETE

Implementation lives in the `ygo_analytics` package, `ygo-provision` command, and packaged upstream lock. The lock records OCGCore, its Lua gitlink, CardScripts, and BabelCDB. The provisioner uses upstream Meson and Ninja to build the shared library in a staging directory before publishing the runtime.

- `python -m pip install -r requirements-provision.txt`, `python -m pip install --no-build-isolation --no-deps .`, and `python -m pip check` succeeded in a fresh virtual environment.
- `ygo-provision /workspace/work/runtime` fetched the locked revisions and compiled OCGCore 11.0. A second invocation reused the provisioned runtime.
- `YGO_TEST_RUNTIME=/workspace/work/runtime python -m unittest discover -s tests -v` passed all four tests. They cover loading the library, opening the real database and locating the matching Pot of Greed script, explicit path overrides, and missing file errors.
- Upstream ScriptChecker at `d7f2e3a59d7f2afe619232e32130a627162d0af9` built with `sh build.sh`. Running `script_syntax_check /workspace/work/script-smoke` beside the built shared library exited successfully with the root Lua helpers, `unofficial/proc_unofficial.lua`, and `official/c55144522.lua` from the pinned CardScripts revision.

Verified on Debian 13 x86-64 with CPython 3.12.14 and GCC 14.2.0. Other environments and the broader card catalog have yet to be verified.

## 1.2 Native Python bindings — COMPLETE

`ygo_analytics.native` binds the pinned OCGCore 11.0 API using standard-library `ctypes`. The binding reuses the 1.1 library loader and owns callback lifetimes, native duel destruction, and copies of engine buffers. The implementation was checked against the pinned OCGCore headers, EDOPro's dynamic loader, ScriptChecker, and the `ctypes` approaches in [yugioh-agent](https://github.com/cjiang1209/yugioh-agent/tree/a83f506c42c40211cbf4c002a3532bc8b9f32653/env) and [ygo-harness](https://github.com/kwabenaa/ygo-harness/blob/09109ee12e25570b8aaa61958eb09631bfa397b0/engine/ocgapi.py). The raw C API is small enough to bind directly without another dependency.

- `python -m pip install --no-build-isolation --no-deps .` and `python -m pip check` succeeded.
- `YGO_TEST_RUNTIME=/workspace/work/runtime python -X faulthandler -m unittest discover -s tests -v` passed all 10 tests. The C++ layout probe matched the pinned headers. Native tests cover version, creation and destruction, card/script/log callbacks, query and message copies, response submission, and callback error cleanup.

Verified with the same Debian 13 x86-64, CPython 3.12.14, and GCC 14.2.0 environment as 1.1. The native tests use one synthetic card and fixture scripts. Production resource adapters belong to 1.3.

## 1.3 Card and deck management — COMPLETE

`cards.py` exposes SQLite metadata and the native card reader, `scripts.py` resolves CardScripts and loads its global helpers, and `decks.py` implements YDK I/O and active-deck insertion. The field mappings, Lua bootstrap order and deck insertion order follow [EDOPro](https://github.com/edo9300/edopro/tree/e34c0b9566c7d2ce0c28ca59bb434bf99458746b/gframe).

- `python -m pip install --no-build-isolation --no-deps .` and `python -m pip check` succeeded.
- `YGO_TEST_RUNTIME=/workspace/work/runtime python -X faulthandler -m unittest discover -s tests -v` passed all 18 tests on Debian 13 x86-64 with the pinned OCGCore 11.0, BabelCDB and CardScripts revisions.
- The real-card integration loaded a 40-card Main and five-card Extra into OCGCore from a Blue-Eyes YDK, verified their order with native queries, and confirmed that the six Side Deck cards were excluded. OCGCore reported no Lua errors during the test.

The Ars Magna Elfnote deck verification resolved every passcode with default discovery. OCGCore loaded 40 Main and 15 Extra cards in order, excluded all 15 Side cards, and reported no Lua errors.

The adapter uses the primary CDB, the supplemental release CDB when present, and unpacked Lua directories. The test stops after loading and querying the deck. Running a real-card duel through its lifecycle belongs to 1.4.

## 1.4 Duel lifecycle — COMPLETE

`duel.py` provides explicit seed, player and rule configuration, pre-start deck and card insertion, start, raw processing and response submission, query access, and context-managed cleanup. It preserves native statuses and stops on `END` or the upstream `MSG_WIN` frame. Setup and engine failures release the native handle before the database connection.

- `python -m pip install --no-build-isolation --no-deps .` and `python -m pip check` succeeded.
- `YGO_TEST_RUNTIME=/workspace/work/runtime python -X faulthandler -m unittest discover -s tests -v` passed all 22 tests on Debian 13 x86-64 with pinned OCGCore 11.0.
- The Blue-Eyes fixture reached a native idle prompt, accepted an end-phase response, and advanced. A deck-out fixture ended when OCGCore emitted `MSG_WIN` with `CONTINUE`. Failure tests verified cleanup after missing card data and unsuccessful initialization.

Messages, responses and queries remain raw. Protocol decoding is Milestone 1.5.

## 1.5 Gameplay protocol and state — COMPLETE

`protocol.py` decodes supported OCGCore 11.0 messages and encodes prompt responses. `state.py` projects field, card and zone queries through `Gameplay` and exposes a separate seat observation. The layouts were checked against the pinned OCGCore headers and implementation and EDOPro's client and server handlers.

- `python -m pip install --no-build-isolation --no-deps .` and `python -m pip check` succeeded.
- `YGO_TEST_RUNTIME=/workspace/work/runtime python -X faulthandler -m unittest discover -s tests -v` passed all 26 tests on Debian 13 x86-64 with pinned OCGCore 11.0.
- The complete real-card test resolved Pot of Greed, summoned Battle Ox, placed a face-down Spell for the other seat, and ended on a direct attack. It checked retry handling, duplicate-card addresses, raw response mappings, and seat visibility.

The protocol coverage follow-up adds tribute and incremental selection, card reveals, hand shuffles, and card hints. The full suite passed all 35 tests. The structured tests cover Ra, Dark Paladin with matching replay, Nibiru, and Stratos with and without Infinite Impermanence, Ash Blossom, or Ghost Ogre.

Coverage is limited to the documented message and query types. Instance addresses are local to a board position, with movement endpoints exposed when available. Replay and external controllers belong to 1.6.

## 1.6 External control and replay — COMPLETE

`replay.py` runs per-seat controllers on filtered observations and keeps a privileged in-memory recording of setup, runtime identity, native frames, prompts and submitted responses. Completed traces are replayed from a new duel with step-by-step comparison. Runs distinguish completion, unsupported behavior, aborts and failures.

- `python -m pip install --no-build-isolation --no-deps .` and `python -m pip check` succeeded.
- `YGO_TEST_RUNTIME=/workspace/work/runtime python -X faulthandler -m unittest discover -s tests -v` passed all 29 tests on Debian 13 x86-64 with pinned OCGCore 11.0.
- Two complete real-card lines both replayed exactly. The alternative skipped the Pot of Greed activation before summoning. Tests also cover runtime and stream mismatches, aborts, unsupported messages, and invalid controller returns.

Replay is verified for completed traces on the tested runtime. Recordings are in memory. Public SDK consolidation is Milestone 1.7.

## 1.7 Public SDK and packaging — NOT STARTED

Prerequisite 1.6 is complete.
