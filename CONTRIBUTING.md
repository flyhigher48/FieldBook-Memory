# Contributing to FieldBook

Thanks for your interest. Bug reports, documentation fixes, new domain packs and code changes are all welcome.

## Before you start

- For a bug, open an issue. Include the FieldBook version, your OS and Python version, and the output of `fieldbook doctor`.
- For a larger change, such as a new retrieval stage, a new adapter or a vault schema change, open an issue first so we can agree on the approach.
- Security problems go through [SECURITY.md](SECURITY.md), not public issues.

## Development setup

Requirements: Python 3.11 or newer and git. Node 22 is needed only to type-check the TypeScript adapters.

```bash
git clone <this repository>
cd FieldBook-Memory
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[test]"
```

## Checks to run before a pull request

CI runs the same checks on Linux, Windows and macOS.

```bash
# unit and integration tests
python -m pytest -q

# the bundled sample vault must stay valid
fieldbook --root tests/fixtures/sample-project lint --fail
```

If you changed the OpenCode plugin (`opencode/plugins/fieldbook.ts`), type-check it:

```bash
mkdir -p /tmp/tc && cd /tmp/tc
npm init -y >/dev/null
npm install @opencode/plugin typescript @types/node
cp <repo>/opencode/plugins/fieldbook.ts .
npx tsc --noEmit --strict --target es2022 --module nodenext \
  --moduleResolution nodenext --skipLibCheck --types node fieldbook.ts
```

Tests must not need network access, a model endpoint or an installed agent. Stub model calls (see the fake models in `tests/test_observer.py`), and set `MEMORY_GLOBAL_DIR=""` if your own machine has a global vault.

## Retrieval changes

If you change ranking, planning or pack building, run the retrieval benchmark before and after the change, and put both sets of numbers in the pull request:

```bash
fieldbook bench retrieval
```

See [bench/retrieval/RESULTS.md](bench/retrieval/RESULTS.md) for the current baseline and [bench/tasks/README.md](bench/tasks/README.md) for task-level benchmarks.

## Adding a domain pack

A pack is a folder containing a `pack.toml` with entity types, link types, extractors and checks. The bundled packs in [fieldbook_memory/packs/](fieldbook_memory/packs/) are the examples to follow. To add a bundled pack:

1. Create `fieldbook_memory/packs/<name>/__init__.py` and `pack.toml`.
2. Add the package to `packages` and `package-data` in `pyproject.toml`.
3. Add tests with small fixtures under `tests/fixtures/`.

Fixtures must be synthetic or freely redistributable. Do not commit output from proprietary tools or real project data.

## Style

- Python: standard library first. A new runtime dependency needs a good reason; put optional ones behind an extra.
- Keep vault files human-readable Markdown, and keep schema changes backwards-compatible through `fieldbook migrate`.
- Add a line to [CHANGELOG.md](CHANGELOG.md) under "Unreleased" for any change users will notice.

## License of contributions

FieldBook is licensed under the [Apache License 2.0](LICENSE). Unless you state otherwise, any contribution you intentionally submit for inclusion is licensed under the same terms, as set out in section 5 of the license, with no additional terms or conditions.
