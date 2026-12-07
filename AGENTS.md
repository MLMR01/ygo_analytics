# AGENTS.md — EDOPro Analytics

## 1. Mission

Build a lightweight, platform-agnostic Python SDK around the existing EDOPro ecosystem for local Yu-Gi-Oh! statistical simulation, combo discovery, target-board planning, deck inference and optimization. OpenAI integration is a later, optional application layer.

The project is an integration and analytics library, not a new game engine.

## 2. Upstream dependencies

Primary dependencies (verify actual compatibility before selecting revisions):

- OCGCore: https://github.com/edo9300/ygopro-core
- CardScripts: https://github.com/ProjectIgnis/CardScripts
- BabelCDB: https://github.com/ProjectIgnis/BabelCDB

Implementation references:

- EDOPro: https://github.com/edo9300/edopro
- ScriptChecker: https://github.com/ProjectIgnis/ScriptChecker

Inspect upstream implementations and existing reusable bindings before writing custom integration code. Pin compatible revisions and record transitive dependencies. Preserve upstream source and comply with applicable licenses; do not assume that downloaded resources or native binaries may be redistributed.

## 3. Engineering principles

- Python first; minimize custom native code and unnecessary abstractions.
- OCGCore is authoritative for game rules and legal decision prompts; CardScripts implements card effects; BabelCDB supplies card metadata.
- Do not duplicate game rules or independently qualify the entire upstream mechanics catalog.
- Validate our integration, including accurate decoding, response encoding, state projection and resource ownership.
- Keep the public API platform-agnostic. Encapsulate environment-specific build, loading and provisioning details. Do not hardcode paths or assume a particular shell or binary format.
- Separate SDK source, Python environment, native runtime, upstream resources and user-generated data. Do not commit downloaded dependencies, compiled binaries or virtual environments by default.
- Normal simulation must run locally without external services after provisioning.
- Prefer standard Python packaging, clear types, small modules and explicit errors. Select binding and build technologies based on upstream evidence rather than predetermined choices.
- Preserve card-instance identity, decision ownership and seat-visible information. Keep privileged engine data separate from policy observations.
- Do not silently skip unknown messages, invent legal actions or classify incomplete/error executions as completed duels.
- Record exact dependencies, initial configuration and ordered responses for reproducibility. Do not promise replay across different engine revisions or environments without evidence.

## 4. Milestone execution rules

Implement only the milestone explicitly requested by the user. Read this file, README.md and docs/progress.md before starting; if the latter files do not exist, create minimal versions as needed. Inspect existing code and tests. Confirm prerequisite deliverables are present; report blockers rather than silently expanding scope. Milestones are separate work packages, not necessarily dependency-independent.

For each milestone:

1. Implement the smallest coherent working solution.
2. Add or update focused integration tests and run relevant existing regressions.
3. Update README.md only as needed and record actual progress in docs/progress.md.
4. Report changes, commands executed, actual results, limitations, and remaining work.
5. Submit a focused pull request when repository access permits; otherwise report the branch and commit. Do not merge or start the next milestone without authorization.

Use concise documentation. No separate mechanics qualification campaigns, large stress programs or formal stage-gate reports are required. Investigate defects in the integration when encountered. Never claim tests were executed or passed without evidence.

## 5. Phase 1 — Python SDK milestones

### 1.1 — Dependency provisioning

Prerequisites: none.

- Establish minimal installable package structure and dependency lock configuration.
- Identify compatible upstream revisions and automate retrieval and native library build/provisioning using supported upstream methods.
- Implement native library discovery/loading and card resource discovery with configurable locations.
- Document prerequisites, setup, licenses and actual supported environments.

Done when Python can import the package, load the native library, open the card database and locate the Lua scripts. Verify these through focused integration tests. Do not implement gameplay bindings yet.

### 1.2 — Native Python bindings

Prerequisite: 1.1.

- Evaluate existing bindings and select a maintainable minimal approach.
- Bind engine version, duel creation/configuration, card insertion, start, processing, message retrieval, response submission, queries and destruction.
- Represent native types, constants and callbacks accurately against pinned headers. Implement callback lifetime, buffer ownership, error handling and cleanup.
- Provide callback interfaces with minimal fixtures; production database and script integration belongs to 1.3.

Done when Python can retrieve the engine version and create/destroy a duel through the actual native API. Verify native signatures and lifecycle with focused tests.

### 1.3 — Card and deck management

Prerequisite: 1.2.

- Implement SQLite card metadata access and lookup by ID/name.
- Expose available card types, attributes, stats, levels/ranks, Link data and archetype metadata without inventing missing values.
- Implement script resolution and production card-data/script callbacks according to the upstream contract.
- Read/write standard YDK files with Main, Extra and Side Deck representation; preserve order and duplicates. Do not insert Side Deck cards into an active duel.

Done when Python can load a real deck, retrieve card metadata and supply required card data and scripts to the engine. Test representative lookups, deck parsing and callback integration.

### 1.4 — Duel lifecycle

Prerequisite: 1.3.

- Provide a Python duel object with explicit configuration, seeded initialization, player setup, card insertion, start, processing, raw messages, raw responses, queries and deterministic cleanup.
- Handle engine statuses and termination explicitly; expose context-manager support.
- Use upstream-defined seed representation and rule options.

Done when Python can initialize and advance a real-card duel, submit a known response and close it correctly. Raw messages are acceptable at this milestone. Test normal lifecycle and failure cleanup.

### 1.5 — Gameplay protocol and state

Prerequisite: 1.4.

- Decode upstream messages and query results using pinned protocol definitions and reference implementations.
- Expose structured game states, player states, zones, card instances, decision prompts, action candidates, events and duel results.
- Preserve target identity, controller, location, sequence and other available distinctions. Represent multi-selection, placement, ordering and other constrained decisions without inventing a flat list of independent legal actions.
- Keep seat-visible observations separate from privileged data; represent unknown values explicitly.
- Document supported message types and fail explicitly on unsupported types.

Done when Python accurately interprets the messages and decision candidates required for a representative complete real-card duel. Test decoding, response mappings, target disambiguation and observation correctness. Expand coverage incrementally as analytical use cases require it.

### 1.6 — External control and replay

Prerequisite: 1.5.

- Provide interchangeable external controller/policy interfaces for both seats.
- Encode and submit supported decisions; let OCGCore determine gameplay legality.
- Record initial configuration, ordered decks, seeds, dependency versions, events and responses; keep privileged replay data separate from policy observations.
- Implement replay and compare relevant events, decisions and outcomes under identical pinned conditions.
- Distinguish completed, unsupported, aborted and failed executions. Do not assume engine state cloning exists.

Done when an external Python controller completes a real-card duel and replays it with matching decisions and outcomes. Include a representative alternative decision path and test replay and error handling.

### 1.7 — Public SDK and packaging

Prerequisite: 1.6.

- Consolidate a coherent public Python API and package metadata.
- Provide documented setup, dependency provisioning, examples and an end-to-end integration test.
- Document supported mechanics/messages, runtime requirements, licenses and known limitations.
- Establish initial package version. Distribution of native binaries or upstream resources is not required.

Done when a fresh Python environment can install the SDK, provision dependencies and execute the complete duel and replay example without modifying source code. Report the environments actually tested.

## 6. Future roadmap (not authorized by Phase 1)

- Phase 2: Statistical simulation, controlled experiments and Monte Carlo.
- Phase 3: Forward combo discovery and reachability.
- Phase 4: Backward combo discovery and target-board planning.
- Phase 5: Deck inference from partial observations.
- Phase 6: Deck optimization, consistency and resilience.
- Phase 7: Optional OpenAI API and Agents SDK integration.

Do not implement these phases until explicitly authorized. Keep target-board planning separate from inference of unknown deck composition. Do not introduce GUI, networking or cloud runtime requirements into Phase 1.

## 7. Progress tracking

Maintain docs/progress.md with one entry per milestone: status (NOT STARTED, IN PROGRESS, COMPLETE or BLOCKED), implementation reference, test commands/results, limitations and next prerequisites. Mark COMPLETE only when the stated completion criterion is demonstrated. An incomplete milestone may be submitted for review with its limitations clearly stated.

## 8. Final reporting format

- Milestone and status.
- Implementation summary.
- Tests executed and actual results.
- Known limitations, blockers and decisions made.
- Pull request or commit reference, if available.

Stop after the authorized milestone.
