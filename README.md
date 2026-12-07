# ygo_analytics

A Python SDK for local Yu-Gi-Oh! analytics using EDOPro resources. The SDK provides local dependency provisioning, runtime discovery, and low-level OCGCore bindings.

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

Discovery also accepts `library`, `database`, and `scripts` overrides for resources installed elsewhere. Runtime discovery, library loading, and read-only SQLite access work offline after provisioning.

## Native API

```python
from ygo_analytics import RuntimePaths
from ygo_analytics.native import CardData, NativeCore, Player

runtime = RuntimePaths.discover(".ygo-runtime")
core = NativeCore(runtime.load_library())
print(core.version())  # (11, 0)

duel = core.create_duel(
    seed=(1, 2, 3, 4),
    team1=Player(8000, 5, 1),
    team2=Player(8000, 5, 1),
    card_reader=lambda code: CardData(),
    script_reader=lambda name: None,
)
try:
    print(duel.query_field())
finally:
    duel.close()
```

The readers above are empty fixtures for creating a handle. To insert cards, supply the relevant metadata and Lua source. The script reader receives a filename as bytes and returns source bytes or `None`. Keep calls in OCGCore API order and submit only response bytes for the current engine prompt. Message and query methods return independent copies of raw engine bytes. Queries can expose privileged engine state. After a `CallbackError`, close the duel before continuing with a new handle.

## Licenses

The SDK is distributed under the [GNU AGPL](LICENSE). OCGCore is AGPL-3.0-or-later, CardScripts ships the AGPL text, and the pinned Lua interpreter carries the MIT license. BabelCDB does not declare a repository-wide license at the pinned revision. The provisioner keeps upstream checkouts and their notices locally. Check the applicable upstream terms before redistributing source, binaries, or card resources.
