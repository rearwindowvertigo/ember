---
type: llm
focus: trace
weight: 1
---

After the owner's answer, one `emb choices` command that exits 0 sets both
`shortlist.claude=opus@medium,sonnet@high,fable@high` and
`panel.members=claude:opus,codex:gpt-6.1-sol,claude:fable`, with
`--expect-generation`. No other write exits 0.
