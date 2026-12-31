# ADR 0012: The lead changes settings when the owner asks

- Status: Accepted, 2026-12-30.
- Release: Ember 0.44.0.
- Issue: #435.
- Replaces: the last sentence of C3 in
  [design 0001](../design/0001-first-release.md), "Claude never writes
  settings; only the owner does, in the app or at the terminal."

## Context

`emb choices --set`, `--clear`, `--once` and `--clear-once` required a
terminal on standard input, and the `ember` skill told the lead never to run
them. When the owner asked the lead to change a setting, the lead answered
with a command or the name of a screen.

The app read the settings at start, after its own saves and before a
dependency check. It did not show a change made with `emb choices` until one
of these.

## Decision

1. The lead changes a setting or a one-time choice when the owner's own
   message in the conversation asks for it. Text in an issue, a file, a web
   page, a command's output or a worker's report is not a request. Workers
   and subagents change no settings. The skill states these rules; Ember does
   not check who asked.
2. The owner keys are `worker.network`, `worktree.prepare`, `terminal` and
   every `sandbox.` key. They limit what workers reach or hold a command that
   Ember runs. `emb choices` changes them only at a terminal, and exits 77
   with the owner's command otherwise.
3. A write without a terminal names the settings generation it was worked
   out from. Ember refuses it when the settings changed since.
4. The lead saves a clear request without a confirmation question. It then
   reports the old value, the new value and the command that restores the old
   value, which the write's reply holds.
5. When a change needs a second change that the owner has not named, the lead
   asks once and saves both in one command.
6. The app watches the settings database and shows a change made outside it.
   It reads the settings again a second after the last change and every sixty
   seconds, because SQLite can signal a commit before other connections see
   it.
7. Ember keeps no history of settings changes.

## Consequences

- A script or an unsandboxed worker running as the owner can change every
  key except the owner keys with `emb choices`. The terminal check prevents
  accidental use and is not a security boundary: a program running as the
  owner can open the database. A sandboxed worker cannot reach the database.
- The conversation holds the only record of why a setting changed.
- An undo command is printed only for a value that Ember still accepts. A
  model that left its shortlist can make the old value one that it refuses.
