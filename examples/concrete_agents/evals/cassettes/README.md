# Recorded Gemini API cassettes

Only cassettes from a **real owner-run** of
`python -m examples.concrete_agents.evals.live --live ...` belong here, named
`gemini-<YYYYMMDD>.json`, each with its report
`docs/design/evidence/live-gemini-<YYYYMMDD>.md`. Each cassette header records
who ran it (`recorded_by`), when (`recorded_at`), the git SHA, model and SDK
version, and the note "Free-tier Gemini API run; synthetic data only".

Recorded so far: `gemini-20261221.json` (gemma-4-26b-a4b-it, 2026-12-21), replayed in CI. Offline tests write `fake_*` cassettes to
temporary directories; `fake_*` is ignored by git and a test fails if one is
committed here.
