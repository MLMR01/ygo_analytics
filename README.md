# ygo_analytics

A Python SDK for local Yu-Gi-Oh! analytics using EDOPro resources. Milestone 1.1 provides dependency provisioning and runtime discovery.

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

## Licenses

The SDK is distributed under the [GNU AGPL](LICENSE). OCGCore is AGPL-3.0-or-later, CardScripts ships the AGPL text, and the pinned Lua interpreter carries the MIT license. BabelCDB does not declare a repository-wide license at the pinned revision. The provisioner keeps upstream checkouts and their notices locally. Check the applicable upstream terms before redistributing source, binaries, or card resources.
