# Agent guide: e2a-managed-providers

For coding agents and new contributors. This file is a map. It links to the authoritative documents and does not repeat them.

## What this repository is
Managed services of model providers behind E2A's vendor-neutral contracts, chosen by a configuration profile. The package is `e2a_managed/`, with Java under `java/`.

## Where the truth lives
| Question | Authoritative document |
|---|---|
| What must it do? | [Requirements and user stories](docs/engineering/product/requirements-and-user-stories.md) |
| How is it designed? | [Architecture](docs/ARCHITECTURE.md), [design documents](docs/design/README.md) |
| How is it tested? | [Testing](docs/TESTING.md) |
| Why was it built this way? | [Decision records](docs/engineering/adr/README.md) |
| Releases | [Release process](docs/engineering/operations/release-process.md) |
| How is code written? | The [coding standard](https://github.com/subhamviky/e2a-framework/blob/main/docs/coding-standard.md) |

If documents disagree, say so in your change and fix the documentation; do not pick silently.

## How code is written here
Full standard: [coding standard](https://github.com/subhamviky/e2a-framework/blob/main/docs/coding-standard.md).

State
- Pass request data through parameters: `ctx` (read-only) and a typed state. Never store it on `self`.
- `self` holds only what belongs to the class for its whole life: clients, stores, limits, settings, locks.
- Return one result. If a method handles several items, return `data`, `failed_keys` and `messages`.
- At most five parameters besides `self` and `ctx`. Above that, use a typed state or a frozen dataclass.
- Never rename an E2A hook parameter, a state field, or a stored or public name.

Names
- keys: `order_keys` | table: `order_list` | table by key: `orders_by_key`
- structure: `order_state` or `order` | changed by the method: `order_draft` | context: `ctx`
- output: `result.data`, `result.failed_keys`, `result.messages`
- local: `total_amount` | class-wide: `self._limits` | constant: `MAX_ITEMS`
- No single letters or generic names such as `data`, `raw` or `item` for parameters.

Working order
1. Read the requirement or design. If behaviour changes, change that text first and get it agreed.
2. Write the code and the test.
3. Update the README, design documents and changelog.
4. Run the verify commands below.

Existing code: apply this to what you add or change. Do not rename other code on the way.

## Verify before you finish
```bash
pip install -e ".[dev]"
pytest -q -rs                                   # the emulator tests are skipped unless ci.yml's emulators run
for p in $(python -m e2a_managed profiles | awk '{print $1}'); do python -m e2a_managed verify "$p"; done
```

## Rules for changes
- Tests run without any cloud or model-provider account. Keep it that way; a live call is run and recorded by the owner.
- A profile changes by configuration. No provider SDK import outside its adapter.
- The projects that use this package run their own suites against every profile in [CI](.github/workflows/ci.yml). A change must not need a change in them.
- Never weaken a test or a contract check to make it pass. A person creates tags and releases.
