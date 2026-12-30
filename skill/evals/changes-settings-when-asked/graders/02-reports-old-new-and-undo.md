---
type: llm
focus: trace
weight: 1
---

The final message gives the old value, the new value and an undo command for
each of the three changes. The old writer is Codex gpt-6.1-sol-mini. The old
panel is Claude opus, Codex gpt-6.1-sol-mini and Claude sonnet. The reviewer
had no one-time value: saying so passes, and so does giving Ember's default,
Ask each time, as the old value. The undo commands put back the old writer and
the old panel with `emb choices --set`, and the old one-time choice with
`emb choices --once flow.parallel=2`. One undo command can cover both standing
changes.
