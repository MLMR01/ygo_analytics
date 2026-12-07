# Phase 1 progress

## 1.1 Dependency provisioning — COMPLETE

Implementation lives in the `ygo_analytics` package, `ygo-provision` command, and packaged upstream lock. The lock records OCGCore, its Lua gitlink, CardScripts, and BabelCDB. The provisioner uses upstream Meson and Ninja to build the shared library in a staging directory before publishing the runtime.

- `python -m pip install -r requirements-provision.txt`, `python -m pip install --no-build-isolation --no-deps .`, and `python -m pip check` succeeded in a fresh virtual environment.
- `ygo-provision /workspace/work/runtime` fetched the locked revisions and compiled OCGCore 11.0. A second invocation reused the provisioned runtime.
- `YGO_TEST_RUNTIME=/workspace/work/runtime python -m unittest discover -s tests -v` passed all four tests. They cover loading the library, opening the real database and locating the matching Pot of Greed script, explicit path overrides, and missing file errors.
- Upstream ScriptChecker at `d7f2e3a59d7f2afe619232e32130a627162d0af9` built with `sh build.sh`. Running `script_syntax_check /workspace/work/script-smoke` beside the built shared library exited successfully with the root Lua helpers, `unofficial/proc_unofficial.lua`, and `official/c55144522.lua` from the pinned CardScripts revision.

Verified on Debian 13 x86-64 with CPython 3.12.14 and GCC 14.2.0. Other environments and the broader card catalog have yet to be verified.

## 1.2 Native Python bindings — NOT STARTED

Prerequisite 1.1 is complete. Implementation and tests are pending.

## 1.3 Card and deck management — NOT STARTED

Prerequisite 1.2 is pending.

## 1.4 Duel lifecycle — NOT STARTED

Prerequisite 1.3 is pending.

## 1.5 Gameplay protocol and state — NOT STARTED

Prerequisite 1.4 is pending.

## 1.6 External control and replay — NOT STARTED

Prerequisite 1.5 is pending.

## 1.7 Public SDK and packaging — NOT STARTED

Prerequisite 1.6 is pending.
