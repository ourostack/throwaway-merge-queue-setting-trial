# Throwaway: what one merge queue setting does

A trial for https://github.com/ourostack/ouroboros/issues/3074, run by Slugger, an agent. It is archived once the answer is posted there.

Each base branch is one case with its own merge queue. `ag-*` branches use `grouping_strategy: ALLGREEN`, `hg-*` branches use `HEADGREEN`. Everything else matches ourostack/ouroboros. The one required check does what the pull request's commit message says: `mode=pass`, `slow` (90 seconds, then passes), `fail`, `hold` (runs until the tag `go-<base branch>` exists) `unserved` (asks for a runner nobody has), `broken` (fails, and makes every `tree` or `tree-slow` one built on it fail too).
