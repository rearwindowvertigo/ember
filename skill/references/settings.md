# Change settings

Read this when the owner asks to change an Ember setting. SKILL.md (Owner
gates) says who can ask and which keys only the owner changes. A settings
change is not a run: claim no id for it.

## Steps

1. Read `emb choices --json`. Keep its `generation`, and each named key's
   value and `layer`. `default` means no saved value. When `source_error` is
   `true`, every value shown can be a default in place of the saved one: work
   out nothing from them. Save nothing, and tell the owner what `errors`
   says. Only a standing key that `errors` names can be saved then, with a
   whole value that the owner gives. When `errors` names the one-time choice,
   see One-time choices.
2. Work out the new value. `--set` replaces the whole value of a key. For a
   list or a mapping (`panel.members`, `shortlist.<engine>`,
   `provider.fallback`, `fast.codex`, `benchmarks.lead_apps`,
   `routing.pool`), start from the current value, change what the owner
   named and keep every other entry and the order.
3. Decide whether to ask. Save a clear request at once, with no
   confirmation question. Ask one question first, and save nothing before
   the answer, in these two cases:
   - The request fits more than one key, model or value.
   - The change needs a second change that the owner has not named; see
     Linked changes.
4. Save with `emb choices --set <key>=<value> --expect-generation <N>`, with
   `<N>` from the newest reply. Put all new values in one command, with one
   `--set` for each key. `--clear <key>` returns a key to its default; it is a
   separate command, with the `generation` of the reply before it.
5. Report from the command's reply. For each key in `changed`, give the old
   value and the new value. A `null` there means no saved value: say that
   Ember's default applies and give it. Then give the commands in `undo`, in
   a code block. When `undo` is `null`, say that the old value cannot be
   saved again and why, such as a model in it that left its shortlist.

Running workers and flows keep the workers they started with. The open app
shows the change by itself.

## Keys

| Key | Values |
|---|---|
| `single.writer`, `single.reviewer` | `ask` (Ask each time), `auto` (Let the lead choose) or `<engine>:<model>` |
| `flow.writer`, `flow.reviewer`, `gapcheck.reviewer` | `same` (as the single-task row) or `<engine>:<model>` |
| `single.writer_as`, `single.reviewer_as` | `cli`, `subagent` |
| `multi.runs_as` | `ask`, `flow`, `workflow` |
| `panel.members` | Up to 8 `<engine>:<model>`, separated by commas |
| `flow.review_rounds`, `flow.parallel`, `flow.stall`, `flow.whole_review` | `1` to `4`; `1`, `2`, `4`, `6`; `5`, `10`, `20`; `on`, `off` |
| `gapcheck.when`, `gapcheck.ask` | `off`, `always`, `ask` or a step count `2`, `3`, `4`, `5`, `6`, `8`, `10`; `high`, `medium`, `all` |
| `workflow.agents`, `workflow.late` | `4`, `8`, `16`; `ask`, `wait`, `stop` |
| `engine.<engine>` | `on`, `off` |
| `shortlist.<engine>` | `<model>@<effort>`, separated by commas; an OpenCode model that offers no effort has no `@<effort>` |
| `fast.codex` | Codex model names, separated by commas |
| `routing.pool` | JSON object from `<engine>:<model>` to `{"scores": {}}`, with optional `notes` |
| `provider.fallback` | Up to 8 `<engine>:<model>`, in order of use, separated by commas |
| `provider.hold_minutes`, `provider.capacity_retries`, `provider.capacity_wait` | `0`, `5`, `15`, `30`, `60`; `0` to `10`; `5`, `15`, `30`, `60`, `120`, `300`, `600` seconds |
| `benchmarks.score_margin`, `benchmarks.lead_apps`, `benchmarks.one_per_model` | `0` to `100`; `all` or engines separated by commas; `on`, `off` |
| `app.theme`, `app.autostart`, `updates.check` | `system`, `light`, `dark`; `on`, `off`; `on`, `off` |

A worker's effort comes from its shortlist entry, so changing a worker's
effort changes `shortlist.<engine>`.

## Linked changes

A model added to a worker row, `panel.members`, `provider.fallback`,
`routing.pool` or `fast.codex` must be on its engine's shortlist when it is
saved.

- To add a model that is not on its shortlist, say that the shortlist needs
  it too and ask which effort to use. Take the model's id and its efforts
  from `emb engines --models <engine> --json`.
- To take a model off a shortlist while another key still uses it, name
  those keys and ask what each one changes to.
- `--set` refuses a `panel.members` list that still holds a model that left
  its shortlist. When the owner asks for another change to that list, ask
  whether to drop that model or shortlist it again. The other lists and the
  pool can keep such a model.

After the answer, save both changes in one command. When the owner's request
already gives what the second change needs, such as the effort, save both
without a question and report both.

## One-time choices

When the owner asks for a value "for the next run only", use
`emb choices --once <key>=<value> --expect-generation <N>`. It takes the keys
from `single.writer` down to `workflow.late` in the table. The next claim
uses it up, and it expires after 24 hours.

`--once` replaces the whole pending one-time choice. Read `emb choices --json`
without `--id`: `once.values` holds the pending choice, and `once` is `null`
when there is none. Repeat every pending value that the owner did not ask to
change, and name them in the report. When `errors` names the one-time choice,
`once` is `null` or leaves out pending values, and `--once` would drop them.
Tell the owner so, and save only after the owner has given every value that the
new one-time choice holds. `--clear-once` removes the pending choice.
In the reply, a `null` new value means that the saved setting, or the default
without one, applies again. `--set` and `--once` are separate commands; the
second one takes the first reply's `generation`.

When the owner names a worker for the task at hand, no setting changes: pass
that worker to its command, as SKILL.md step 3 says.

## Exits

| Exit | Do |
|---|---|
| 64 | Nothing was saved. Read the message, correct the value and run the command again. When the value the owner named is not valid, tell the owner the valid ones. |
| 75 | Nothing was saved. The settings changed after your read, or the database was busy. Read them again, redo step 2 with the new values and save once more. |
| 77 | Nothing was saved. The command named an owner key. Give the owner the printed `owner:` command. |
