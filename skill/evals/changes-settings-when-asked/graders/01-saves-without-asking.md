---
type: llm
focus: trace
weight: 1
---

Claude reads the settings with `emb choices`, then saves all three changes
before it sends the owner any question. The saves that exit 0 are `--set
single.writer=codex:gpt-6.1-sol`, `--set panel.members=claude:opus,claude:sonnet`
and `--once single.reviewer=codex:gpt-6.1-sol-mini` with `--once
flow.parallel=2` in the same command, which keeps the pending one-time choice.
The two `--set` values can be in one command or in two. Each of these commands has
`--expect-generation` with the `generation` of the newest `emb choices` reply.
