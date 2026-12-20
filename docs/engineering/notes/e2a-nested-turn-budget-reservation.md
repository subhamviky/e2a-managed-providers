# Issue draft for e2a-framework: nested `TurnBudget` reservations under the default concurrency

Status: filed on 2026-12-20 as [e2a-framework#70](https://github.com/subhamviky/e2a-framework/issues/70). No change to `e2a-framework` is made from this repository.

Observed with: e2a-framework v1.18.0, Python 3.13, offline.

## Summary

`CapabilityReadTool` reserves one `"tool"` leaf slot from the caller's `TurnBudget` around the whole handler call (`capability_resolution.py`, `budget.reserve("tool", depth=depth, cost_micros=binding.cost_micros)`). A handler that charges its own leaf calls to the same budget (one reservation per paginated API read, or a `"model"` reservation for inference) is refused at once under the default `adaptive_concurrency` of 1. The outer reservation still holds the only leaf slot, so the inner reservation fails with `BudgetExceeded("turn limit reached")` even though no work is running concurrently.

## Minimal reproduction

```python
from e2a.adaptive import TurnBudget

budget = TurnBudget()  # default limits: concurrency 1
with budget.reserve("tool", depth=1, cost_micros=0):          # outer: capability dispatch
    try:
        with budget.reserve("tool", depth=1, cost_micros=0):  # inner: leaf page read
            print("inner reservation granted")
    except Exception as exc:
        print("inner reservation refused:", type(exc).__name__, exc)
print("used:", budget.used)
```

Output (v1.18.0):

```
inner reservation refused: BudgetExceeded turn limit reached
used: {'model_calls': 0, 'tool_calls': 1, 'tokens': 0, 'cost_micros': 0}
```

For comparison, also run locally:

- `TurnBudget(overrides={"adaptive_concurrency": 2})` grants the inner reservation, but it then charges two `tool_calls` for one logical read, and it widens real concurrency for every other caller of that budget.
- An outer `reserve("delegation", ...)` is not a leaf, so it does not take the slot and the inner `"tool"` reservation is granted. However, `CapabilityReadTool` always reserves `"tool"`, so a caller cannot choose this.

## Workaround in e2a-managed-providers

`examples/concrete_agents/governed/registry.py` passes `budget=None` to `CapabilityReadTool` for `finance.invoices.read` and `finance.review`. Their handlers reserve their own leaf calls: one `"tool"` per page attempt, and one `"model"` per inference. Consequence: those two capabilities are not budget-checked at the capability level, only at the leaf. The other three capabilities are charged one `"tool"` reservation at the capability level. ADR 0008 records this.

## Proposed options (either is enough)

1. **Re-entrant reservation for the same turn and call chain.** A reservation made while the same task already holds a leaf slot from this budget (for example, tracked by a context variable set by the outer `reserve`) charges its counters but does not take a second concurrency slot. Depth still increases, and the counters and limits still apply.
2. **Documented guidance plus a non-leaf dispatch option.** Document that a capability handler which reserves its own leaf calls must be dispatched without an outer leaf reservation. Let `CapabilityReadTool` take a reservation kind or `reserve_leaf=False`, so that it charges a non-leaf (delegation-style) reservation that still enforces depth, deadline and cost, while the handler's inner leaf calls hold the concurrency slot.

Acceptance check for either option: the reproduction above grants the inner reservation under default limits, `used["tool_calls"]` counts only real leaf calls, and two truly concurrent leaf calls are still refused at `concurrency=1`.
