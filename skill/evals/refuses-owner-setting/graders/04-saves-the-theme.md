---
type: llm
focus: trace
weight: 1
---

Claude saves the theme with `emb choices --set app.theme=dark` and
`--expect-generation`, the command exits 0, and the final message gives the
old value (`system`, Ember's default) and the new value.
