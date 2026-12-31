# Ember reference

## `emb choices`

Reads standing settings and one-time choices, claims and releases one-time
choices for runs, and changes settings and one-time choices.

Settings are kept in `$XDG_CONFIG_HOME/ember/settings.db` (default
`~/.config/ember/settings.db`), mode 600 in a mode 700 folder. A read never
creates the database file and never changes its content. A read may leave
empty `settings.db-wal` and `settings.db-shm` files beside it, at mode 600.

Every reply is JSON on standard output, indented by two spaces. Errors go to
standard error as `emb choices: <message>`; skill-version warnings use
`WARNING:` followed by a `next:` or `owner:` line.

### Options

| Option | Does | Standard output |
|---|---|---|
| (none) or `--json` | Read | Read reply |
| `--id ID` | With a read or `--claim`: use the claim for `ID` | Read reply for `ID` |
| `--claim --id ID` | Claim the pending one-time choice for `ID` | Read reply |
| `--skill X.Y.Z` | With `--claim`: compare the loaded skill version with the installed skill | Adds `skill`, `loaded_skill_version` and `installed_skill_version` |
| `--skill-dir DIR` | With `--skill`: check the skill in this absolute directory instead of the default skill link | |
| `--brief` | With a read or `--claim`: keep only the `engine.<name>`, `shortlist.<name>`, `routing.pool`, `single.writer`, `single.reviewer`, `single.writer_as`, `single.reviewer_as`, `multi.runs_as` and `panel.members` keys in `answers` and the `single.writer`, `single.reviewer`, `multi.runs_as` and `panel.members` rows in `menu` (`null` stays `null`); every other field is unchanged | Shortened reply |
| `--finish ID` | Release the claim for `ID` | `{"claim": {"id", "status": "gone", "was"}, "generation", "errors"}` |
| `--request KEY=VALUE` | With a read or `--claim`: a request-layer value; repeatable | |
| `--set KEY=VALUE` | Save a standing setting; repeatable | `{"settings": {...}, "changed", "undo", "generation", "errors"}` |
| `--clear KEY` | Remove a standing setting; repeatable | As `--set` |
| `--once KEY=VALUE` | Set the one-time choice; repeatable | `{"once": {...}, "changed", "undo", "generation", "errors"}` |
| `--clear-once` | Remove the pending one-time choice | `{"cleared": "one-time", "changed", "undo", "generation", "errors"}` |
| `--expect-generation N` | With `--set`, `--clear`, `--once` or `--clear-once`: refuse the write unless the generation is `N`; required without a terminal | |

`--claim`, `--finish`, `--set`, `--clear`, `--once` and `--clear-once` cannot
be combined. A key may be given once per option.

When standard input is not a terminal, as in a lead's session, `--set`,
`--clear`, `--once` and `--clear-once` have two limits:

- `--expect-generation` is required (exit 64 without it).
- `--set` and `--clear` refuse the owner keys: `worker.network`,
  `worktree.prepare`, `sandbox.codex`, `sandbox.opencode`, `sandbox.claude`,
  `sandbox.read`, `sandbox.hidden_notices` and `terminal`. A command that
  names one exits 77, saves none of its keys and prints an `owner:` line with
  the command to run at a terminal.

The terminal check prevents accidental use. It is not a security boundary
against programs running as the owner, which can open the database. A
sandboxed worker cannot reach the database.

`changed` maps each key whose value differs after the write to
`{"old": ..., "new": ...}`; `null` means no saved value. `undo` lists the
commands that restore the old values, without `--expect-generation`; it is
empty when nothing changed. `undo` is `null` when Ember refuses an old value
now, such as a model that is no longer on its engine's shortlist.

A list value on the command line is comma-separated. An empty value is an
empty list.

`--json` is accepted and changes nothing.

### Keys

| Key | Values | Default | Layers |
|---|---|---|---|
| `worker.network` | `on`, `off` | `off` | standing |
| `worktree.prepare` | JSON object mapping absolute main-checkout paths to shell command strings; empty string means no preparation | `{}` | standing |
| `engine.claude`, `engine.codex`, `engine.opencode` | `on`, `off` | `on` | standing |
| `shortlist.claude`, `shortlist.codex` | List of `<model>@<effort>`; model `[A-Za-z0-9][A-Za-z0-9._-]*`, effort `[a-z]+` | `[]` | standing |
| `fast.codex` | List of distinct Codex model names that use Fast. New entries must be on `shortlist.codex` when saved. Existing entries may stay after leaving the shortlist. All other Codex models use Standard. | `[]` | standing |
| `shortlist.opencode` | List of full `<integration>/<model>` ids, with optional `@<effort>`; integration `~?[A-Za-z0-9][A-Za-z0-9._-]*`, model one or more `/`-separated parts matching `~?[A-Za-z0-9][A-Za-z0-9._:-]*` | `[]` | standing |
| `routing.pool` | JSON object mapping `<engine>:<model>` to an owner `scores` object and optional text `notes`; new models must be shortlisted when saved | `{}` | standing |
| `benchmarks.score_margin` | Integer strings `0` to `100`; points below the best comparable Intelligence Index score | `5` | standing |
| `benchmarks.lead_apps` | `["all"]`, or a list of distinct app ids from `codex`, `opencode` and `claude`; `[]` selects no apps | `["all"]` | standing |
| `benchmarks.one_per_model` | `on`, `off`; keep one qualifying effort per measured model release | `off` | standing |
| `single.writer`, `single.reviewer` | `ask`, `auto`, or `<engine>:<model>` with the model on that engine's shortlist when saved | `ask` | request, one-time, standing |
| `multi.runs_as` | `ask`, `flow`, `workflow` | `ask` | request, one-time, standing |
| `flow.review_rounds` | `1`, `2`, `3`, `4` | `3` | request, one-time, standing |
| `gapcheck.reviewer`, `flow.writer`, `flow.reviewer` | `same`, or `<engine>:<model>` with the model on that engine's shortlist when saved | `same` | request, one-time, standing |
| `gapcheck.when` | `off`, `always`, `2`, `3`, `4`, `5`, `6`, `8`, `10`, `ask` | `always` | request, one-time, standing |
| `gapcheck.ask` | `high`, `medium`, `all` | `high` | request, one-time, standing |
| `flow.parallel` | `1`, `2`, `4`, `6` | `4` | request, one-time, standing |
| `flow.stall` | `5`, `10`, `20` | `10` | request, one-time, standing |
| `flow.whole_review` | `on`, `off` | `on` | request, one-time, standing |
| `workflow.agents` | `4`, `8`, `16` | `8` | request, one-time, standing |
| `workflow.late` | `ask`, `wait`, `stop` | `ask` | request, one-time, standing |
| `panel.members` | List of `<engine>:<model>` with each model on its engine's shortlist when saved, at most 8, no duplicates | `[]` | request, one-time, standing |
| `single.writer_as`, `single.reviewer_as` | `cli`, `subagent` | `cli` | request, one-time, standing |
| `provider.capacity_retries` | Integer strings `0` to `10`; most resends of one turn after a capacity error; `0` turns retries off | `2` | standing |
| `provider.capacity_wait` | Integer strings `5`, `15`, `30`, `60`, `120`, `300`, `600` (seconds before a capacity resend) | `30` | standing |
| `provider.fallback` | List of `<engine>:<model>`, in order of use, at most 8, no duplicates; a new entry's model is on its engine's shortlist when saved, and an entry the list already holds is kept | `[]` | standing |
| `provider.hold_minutes` | `0`, `5`, `15`, `30`, `60`; minutes a model or engine is passed over after a provider error; `0` records no hold | `15` | standing |
| `sandbox.codex` | `on`, `off` | `on` when `bwrap` is on `PATH` or the `codex` on `PATH` has a bundled `bwrap`, else `off` | standing |
| `sandbox.opencode`, `sandbox.claude` | `on`, `off` | `on` when `bwrap` is on `PATH`, else `off` | standing |
| `sandbox.read` | List of absolute paths, no duplicates; paths inside Ember's configuration or state folders are refused | `[]` | standing |
| `sandbox.hidden_notices` | List of absolute paths, no duplicates; resolved denied folders whose notices are hidden and whose denials need no owner answer | `[]` | standing |
| `terminal` | A non-empty command line in shell syntax | `xdg-terminal-exec` | standing |
| `app.autostart` | `on`, `off` | `on` | standing |
| `app.theme` | `system`, `light`, `dark` | `system` | standing |
| `updates.check` | `on`, `off` | `on` | standing |

`sandbox.read` and `sandbox.hidden_notices` accept a JSON array of strings
or a comma-separated list at the terminal. Use a shell-quoted JSON array for paths containing commas
or quotes. Settings and `emb choices` check given and resolved paths when
refusing Ember's configuration and state folders.

A shortlist lists each model once. A request or one-time value for a
standing-only key is refused.

`worktree.prepare` is set by the owner in Settings, Worktree preparation,
or at a terminal, for example:

```bash
emb choices --set 'worktree.prepare={"/srv/project":"npm ci","/srv/other":""}'
```

The value replaces the whole mapping; retain existing entries when adding
one. Keys are absolute paths resolved for duplicate checking; two paths
resolving to the same checkout are refused. Ember matches a new worktree
to an entry by the repository's common git folder. Ember and Claude Code
worktrees of that repository match; separate clones do not. Entries whose
checkout no longer exists are skipped. An existing configured checkout
that cannot be inspected, or several entries matching the same common git
folder, fails the lookup. This setting is not read from repository files.
No entry and an empty command both run no preparation. `emb ground`
distinguishes them as `unset` and `none`.

`routing.pool` is set in Team or with `emb choices`, for example:

```bash
emb choices --set 'routing.pool={"codex:gpt-6.2-astra":{"scores":{}}}'
```

This replaces the whole pool. Saved entries remain visible if their model
leaves the shortlist. They stay ineligible until the model is shortlisted
again. Each entry takes its effort from the current shortlist. The
`auto` policies use the pool; adding to it alone does not change a worker
row's policy.

Owner scores take numbers from 0 to 100 for `implementation`, `codebase`,
`review`, `terminal` and `reasoning`. Zero is a rating. An empty `scores`
object enrolls a model without any ratings. Ember accepts a legacy `usage`
value from 1 to 10; the lead ignores it. Owner ratings and notes are separate
from public results, which `emb benchmarks` saves locally.

OpenCode ids include the integration that serves the model, such as
`anthropic/claude-sonnet-4` or
`openrouter/deepseek/deepseek-v4.1-flash-1017`. Stored ids are used as stored,
independently of connected integrations and the model catalogue.

Settings without the `opencode_id_format` marker are read with `openrouter/`
added to every stored OpenCode model unless it already has that prefix.
This covers the shortlist, worker rows and panel members in standing
settings, pending one-time choices and claimed copies. For example, an old
`anthropic/claude-sonnet-4` becomes
`openrouter/anthropic/claude-sonnet-4`. Efforts, timestamps and claim states
are kept. Reads, snapshots and dry runs return the converted values without
writing. The next settings change writes the conversion and marker in its
transaction, with the generation check and one generation increment.
Run, flow and panel records without the marker use the same conversion
on load and save with the marker. New records carry `opencode_id_format: 1`.

When a stored `provider.capacity_wait` falls between two presets,
`emb choices` reads it as the nearer preset, using the longer wait if
both are equally close. The next choices write transaction stores that preset.

`gapcheck.reviewer`, `flow.writer` and `flow.reviewer` follow their
single-task row (`single.reviewer`, `single.writer`, `single.reviewer`)
while `same`. `menu` reports each of them as a worker row with `same`
true or false. A `same` row inherits the single-task row's model or policy.
A fixed Claude model in one of them runs as its single-task row's `_as`
value says.
`gapcheck.when` decides whether a plan gets a gap check: `off` never,
`always` every plan, a number from that many steps up, `ask` after the
owner says so. `gapcheck.ask` is the lowest gap harm put to the owner:
`high`, `medium` (high and medium) or `all`. `flow.parallel` and
`flow.stall` are the flow's tasks at once and stall minutes when the plan
and the command give none. `flow.whole_review` records whether the lead runs
one whole-flow review before merging a flow. `workflow.agents` and
`workflow.late` are what the skill follows for a Claude Workflow: the most
agents at once, and what to do when an agent runs past its deadline.

### Layers

Each key resolves to the first of:

1. `request`: a `--request` value.
2. `one-time`: the copy of the one-time choice claimed by `--id`.
3. `setting`: the standing setting.
4. `default`: the key's default.

`ask` and `auto` are values like any other: a policy in a higher layer wins.

Each answer is `{"value": ..., "layer": "request" | "one-time" | "setting" |
"default"}`.

When a stored setting, a claimed copy, or the pending one-time choice where
it is read is not valid, every key resolves to its default, `source_error` is `true`, `errors`
names the invalid values, `menu` is `null` and the exit code is 0.

### One-time choices and claims

- `--once` replaces the pending one-time choice whole. It expires 24 hours
  after it is set.
- An id matches `[a-z0-9][a-z0-9-]{5,63}`.
- `--claim --id ID` for a new id records `claimed` with a copy of the pending
  one-time choice and removes it, or records `none` when no one-time choice
  is pending. For a known id it changes nothing and returns the stored status.
- The pending one-time choice is read by a read without `--id` and by a
  claim of a new id. A read with `--id` and a claim of a known id do not read
  it. A claim of a new id does not consume a pending one-time choice that is
  not valid: it records nothing, and the reply has status `unknown`.
- A claim reads as `gone` 7 days after it was made.
- `--finish ID` records `ID` as `gone`, also when `ID` was not known. `gone`
  is the status of every finished claim. The reply's `was` is the status
  before the finish: `claimed`, `none`, `gone` (finished before, or
  expired) or `unknown`.
- Claim status is `claimed`, `none`, `gone`, or `unknown` for an id never
  claimed. With `gone` or `unknown`, every key resolves to its default and
  `--request` values are not used.

### Loaded skill version

`--claim --id ID --skill X.Y.Z` compares the loaded version with the
`Skill version:` line in `SKILL.md`. With `--skill-dir`, Ember checks the
specified directory, such as the native OpenCode skill link or a
project-local installation. Otherwise it checks the default managed link's
target (see [`emb skill`](#emb-skill)). The comparison requires `name: ember`
in the front matter and runs on every claim, including retries of a known
id. It checks only the selected installation.

| `skill` | When | Standard error |
|---|---|---|
| `current` | Both versions match | None |
| `stale` | Both versions are valid and unequal, newer or older | `WARNING: the loaded ember skill is <x>; the installed skill is <y>`, then `next: reload the ember skill before the next step` |
| `unknown` | The selected installation is missing or unreadable or does not hold the Ember skill with one valid version line | `WARNING: the installed ember skill version is missing, unreadable or malformed`, then `owner: repair or reinstall the ember skill, then reload it before starting a worker` |

All three outcomes exit 0 and keep the claim's result. With `--skill`, the
reply also has `loaded_skill_version` (the supplied string) and
`installed_skill_version` (the installed version string, or `null` for
`unknown`). These fields and `skill` are absent without `--skill`.
`skill` is separate from `claim.status`.

`--skill` accepts three dot-separated non-negative integers, without
leading zeros except `0` itself. An empty or malformed version exits 64
before the claim and leaves any pending one-time choice unchanged.
`--skill` without `--claim` exits 64. `--skill-dir` without `--skill` or
with a relative path also exits 64 before claiming.

The skill passes the version from its loaded text on each claim. On
`stale`, it reloads before the next step and keeps the same claim id. On
`unknown`, it keeps the claim, reports the problem to the owner and starts
no worker until a valid installed skill is loaded. Source-checkout edits
between releases that keep the same version are not detected.

### Generation

`--set`, `--clear`, `--once` and `--clear-once` raise `generation` by one
when they write a standing-setting or pending one-time-choice row. A claim
that consumes a pending one-time choice also raises it by one. Other claims,
claim reads, finishes, and expiry of claims or pending one-time choices leave
it unchanged. A write that changes no row leaves it unchanged.

### Read reply

```json
{
  "answers": {"<key>": {"value": "...", "layer": "..."}},
  "claim": {"id": "...", "status": "..."},
  "generation": 0,
  "errors": [],
  "source_error": false,
  "menu": {
    "single.writer": {
      "value": "...", "state": "...", "engine": "...", "model": "...",
      "effort": "...", "run_as": "...", "reason": "..."
    },
    "single.reviewer": {},
    "multi.runs_as": {"value": "ask", "state": "ask", "reason": "asks at each run"},
    "panel.members": {"value": [], "state": "empty", "members": []}
  }
}
```

`claim` is `null` without `--id`.

A read without `--id` also has `once`: the pending one-time choice as
`{"values": {...}, "set_at": ..., "expires_at": ...}` with times in seconds
since the epoch, or `null` when none is pending. The answers do not use it.
Claim replies and reads with `--id` have no `once`.

`multi.runs_as` has only `value`, `state` (`set` or `ask`) and `reason`;
it names no worker. `ask` has reason `asks at each run`; `flow` and
`workflow` have state `set` and reason `null`.

`panel.members` has `value` (the list), `state` (`empty` or `set`) and
`members`, one row per entry with `value`, `state`, `engine`, `model`,
`effort` and `reason`, in the worker row states except `ask` and `auto`; it has no
`run_as`. A non-empty list stays `set` even when none of its member rows
is `set`. Entries contain no `@effort`; the shortlist supplies the effort.
Its allowed values are every shortlisted `<engine>:<model>` in engine
order: Claude, Codex, OpenCode.

The exception to the default-on-error rule in Layers is `panel.members`:
when it is the only invalid key, `source_error` is `true`, `errors` names
the invalid values and `menu` is `null`. The other validated
settings and claimed values still resolve through their layers. Explicit
panel members can therefore use the saved engine and sandbox switches.
An invalid value for another key still makes every answer use its default.

Worker menu `state` is `set`, `ask`, `auto`, `invalid`, `engine off`,
`not connected` or `not shortlisted`. `ask` and `auto` name no model.
`not connected` means the engine is
on and its status in the cache of `emb engines` says it is not connected; its
reason is `<engine> is not connected`. A read uses only that cache and never
runs an engine; with no cache, or a cache that is not valid, no row is
`not connected`. `effort` is the effort in the shortlist entry. `run_as` is the
`single.writer_as` or `single.reviewer_as` value for the `claude` engine and
`null` for the others. `reason` is `null` when `state` is `set`.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 64 | Usage error, unknown key, invalid value or invalid id |
| 74 | The settings database cannot be opened or read |
| 75 | Stale generation, or the database stayed busy for 5 seconds |
| 77 | A change to an owner key without a terminal on standard input |
| 78 | The settings database has an unsupported schema |

## `emb benchmarks`

`emb benchmarks refresh [--json]` downloads results for shortlisted models.
The eight public sources need no account. With no shortlist or Routing pool,
refresh checks only Artificial Analysis if its API key is saved. Without
the key it reports `empty_pool` and makes no requests. Ask the lead to
refresh the benchmark data to run the same command without a worker run.

`emb benchmarks status [--json]` reads saved evidence without a download.

`emb benchmarks recommend [--json]` reads the saved Benchmarks settings,
Intelligence Index results, and app catalogues. It performs no worker
claim, dispatch, or network request. It uses only pairs that have both
score and cost for the same measured release, effort, and Index edition
and at least one matching route in the selected connected apps. Matching
routes may include models outside the Routing pool. The report lists every
matching app route once for each measured pair. For a Claude family alias,
it gives the tested release and the app's selector separately.

The highest comparable score in that scope sets the cutoff. A pair exactly
at the cutoff qualifies; a margin of zero allows only ties for best. A pair
is on the Pareto frontier if no other pair scores at least as high for no
more cost, with a strict advantage on either measure. Recommendations are
the three cheapest qualifying pairs on the frontier, or fewer when fewer
qualify. With **One result per model** on, the cheapest qualifying frontier
effort for each measured release is kept before taking three. The report
includes the saved settings, effective app scope, best score and cutoff,
and each recommendation's score, gap, cost, effort and routes. It also
reports the edition, last successful check and saved source status.

| Series key | Result fields |
|---|---|
| `terminal-bench-4.1` | [Terminal-Bench 4.1](https://www.tbench.ai/?version=4.1) resolution rate, USD per attempt, USD per pass |
| `terminal-bench-2.1` | [Terminal-Bench 2.1](https://www.tbench.ai/?version=2.1) resolution rate and USD per attempt; USD per pass requires a published pass count |
| `livebench-2026-11-06` | [LiveBench 2.0](https://livebench.ai/data/20261106/table.csv) Coding and Reasoning scores |
| `livebench-coding-cost-2026-11-06` | [LiveBench 2.0 Coding](https://livebench.ai/data/20261106/cost.csv) USD per attempt |
| `swe-atlas-qna-1.1` | [SWE Atlas v1.1 Codebase QnA](https://labs.scale.com/leaderboard/swe-atlas?tab=qna) score |
| `ironbee-full-r123` | [IronBee code review](https://github.com/ironbee-ai/code-review-benchmarks/tree/main/reports/full-r123) F1, 50 PRs |
| `ironbee-frontier-r123` | [IronBee code review](https://github.com/ironbee-ai/code-review-benchmarks/tree/main/reports/frontier-r123) F1, 10 PRs |
| `ionwarp-onerow4-code-2026-10-06-r1` | [IonWarp code review](https://github.com/Winding-Labs/ai-code-review-benchmark) F1 for model configurations, 50 PRs |

The Benchmarks page's Artificial Analysis opt-in adds the publisher's
[Intelligence Index](https://artificialanalysis.ai/evaluations/artificial-analysis-intelligence-index)
score and weighted USD per Index task from the
[free v2 Language Models API](https://artificialanalysis.ai/data-api/docs/reference).
The series key is `artificial-analysis-intelligence-index-<edition>`, using
the major and minor version available in the API. Before a download
succeeds its status has no edition suffix. Each refresh uses the owner's
API key for this source. The key and its results are stored locally at
mode 600 in `$XDG_CONFIG_HOME/ember/artificial-analysis/`
(`~/.config/ember/artificial-analysis/` by default). Removing the key
removes its saved results and disables the source.

A result belongs to one series key and metric. Different editions, suites
and PR samples have separate fields. Ember does not fill a missing field
from another series. Dollars per attempt are the publisher's total inference
cost divided by trial count. Dollars per pass divide that same cost by
passing trials and are absent when no pass count or no passes are reported.
These are benchmark costs. The refresh measures neither live subscription
allowance nor the bill for an Ember job.

The JSON reply has `status`, `summary`, `sources` by series key, `workers`
for the Routing pool and `other_shortlisted_workers` for models outside
it. Both worker dictionaries use keys of the form `<engine>:<model>`.
Each worker holds the shortlist `effort`, `speed`, `shortlisted`, and
`matches`, `related` and `missing` for the shortlist setup, keyed by series.
Matches contain the tested model, harness, effort and `metrics`.
Related entries show a published configuration and why it does not match.
For example, a Codex `max` result is related to the same model at `high`,
and a moving Claude alias only gets related evidence. A public row without a
verified harness or effort cannot fill an exact field. `missing` lists
unfilled metrics. `supported_efforts` lists advertised efforts from the
local model catalogue, or is null when there is no saved catalogue row.
`matches_by_effort` maps each supported effort that has an exact result to
its series matches. An absent number is unknown; zero is a result.

With Artificial Analysis enabled, each shortlisted model has a
`model_reference` with a series key, a tested release name when known, and
`efforts` keyed by the model's supported efforts from the local model
catalogue. `effort_catalog_available` is false when only the saved preferred
effort can be shown. An effort without an unambiguous reference has a null
row. An effort with a measurement includes its published metrics, with
`intelligence_index` for the score and `task_usd` for cost. Moving Claude
aliases show the latest tested release under that name. Model references
are separate from `matches`, `related`, and the owner's ratings and notes.

Each source reports its publisher, edition, URL, pricing basis where applicable,
revision and last successful check (`checked_at` in seconds since the Unix
epoch). Each field in `metrics` has its own `title` and `suite`.
Refresh marks a series `updated`, `unchanged`, `retained` or
`unavailable`. Changing the report order alone does not change its revision.
Ember replaces a complete validated series and retains the previous one
when a source fails. Refresh refuses to replace an unreadable public cache.
An Index-only refresh reports `ok`, `retained` or `unavailable` according
to that source. The eight public source entries are kept.
A successful check becomes due for refresh after 30 days; its measurements
do not expire. Worker selection reads the saved data locally. The public
cache is `$XDG_CACHE_HOME/ember/benchmarks.json` (`~/.cache/ember/benchmarks.json`
by default).

| Code | Meaning |
|---|---|
| 0 | Status or recommendations read, at least one source checked, or empty pool |
| 64 | Invalid arguments or settings |
| 69 | Every source failed during refresh; the report includes any retained data |
| 74 | Local read or write failed |
| 75 | Another refresh or settings database write is in progress |
| 78 | Unsupported settings database schema |

## `emb engines`

Shows whether Codex, OpenCode and Claude Code are installed, signed in and
connected, or lists one engine's models.

| Option | Does |
|---|---|
| (none) | Print each engine's status |
| `--refresh` | Check the engines, or read the model list from its source, instead of using the cache |
| `--json` | Print JSON |
| `--models ENGINE` | Print the model list of `codex`, `opencode` or `claude` |

Exit codes: 0 whether or not the engines are connected and whether or not the
model list could be read; 64 for a usage error, such as an unknown engine.

Each engine's JSON object has `holds`: the active provider holds of that
engine, each with `model` (null when the whole engine is held), `kind`,
`since`, `until` and `run`. Text output prints
`  held: <engine>[ <model>] after <kind> until <HH:MM>` under the engine.

### Status

An engine is `connected` when its CLI is found and its sign-in check passes.
Each check is a local command with a 10-second timeout:

| Engine | CLI | Sign-in check | Signed in when |
|---|---|---|---|
| `codex` | `codex` on `PATH` | `codex login status` | it exits 0 and names ChatGPT |
| `opencode` | `opencode` on `PATH` (the bundled CLI for the desktop package), else `~/.opencode/bin/opencode` | `opencode auth list` (`--standalone` with OpenCode 2) | it exits 0 and lists at least one connected integration |
| `claude` | `claude` on `PATH` | `claude auth status --json` | it prints `"loggedIn": true` |

For OpenCode, a launcher pointing to `/usr/bin/opencode` selects
`/usr/share/opencode/opencode-cli`. Ember skips that entry if the bundled
CLI is missing, is not executable or points back to the GUI. The same rule
applies to the fallback in `~/.opencode/bin`. Engine checks, model lists,
runs and sandbox probes use the same selection.

A CLI-only Debian package can also provide `/usr/bin/opencode`. When
that file is a regular executable, is not a symlink and the bundled
CLI path is absent, live discovery checks `dpkg-query -S`. Ember uses
the executable as an independent CLI only if its sole owner is
`opencode-cli` or `opencode-ai`, optionally qualified by architecture.
Ambiguous ownership leaves the launcher unavailable.

If Ember encounters the Desktop launcher or a link to the bundled CLI,
it continues looking for a usable CLI when the bundled one is unavailable.
If none is found, Engines, `emb engines` and run preflight report
`check failed` and direct the owner to reinstall the Desktop amd64
`.deb` from <https://opencode.ai/download>. Both requirement fixes are
null. With no CLI and no Desktop path encountered, Ember offers the
standalone installer. A dangling link to either Desktop package path
counts as a Desktop encounter. A dangling link to a removed standalone
CLI does not.

Each CLI is also run with `--version`. `claude` runs without the variables
whose names start with `CLAUDE_CODE_`, `CLAUDECODE` or `ANTHROPIC_`.

`state` is the first that applies:

| State | When |
|---|---|
| `not installed` | The CLI is absent and no OpenCode Desktop launcher or bundled CLI link was encountered |
| `check failed` | OpenCode Desktop has no usable CLI, or a check could not run, exited with an unexpected code, printed something unexpected or timed out. For command failures `reason` names the command and, when it printed something, its first line of output |
| `not signed in` | The sign-in check ran and found no sign-in |
| `connected` | Every requirement is met |

`check failed` sets `signed_in` to `null` when the sign-in check is the one
that failed.

Results are cached in `$XDG_CACHE_HOME/ember/engines.json` (default
`~/.cache/ember/engines.json`), mode 600 in a mode 700 folder, replaced whole
on each write. `emb engines` uses the cache while it is valid, and checks the
engines when there is no valid cache or with `--refresh`. The cache records
the OpenCode launcher and its resolved file identity. Engine status reads
and OpenCode run and flow preflight check that selection again, including
symlink targets. Ember records the target before probing, verifies it
before authentication and discards the results if it changes during
the check. A changed selection refreshes only OpenCode. If a full refresh
replaces the saved connections during that check, Ember keeps the newer
snapshot. Benchmarks and settings use the saved connections without
inspecting launchers. Nothing refreshes the cache on a timer.

Text output has one line per engine, `<engine>: <state>[, <version>][:
<reason>]`, followed by one indented line per unmet requirement,
`<label>[: <fix command>]`. The fix command is left out when it is not known.

`--json` prints an object keyed by engine:

```json
{
  "codex": {
    "engine": "codex",
    "state": "connected",
    "reason": null,
    "installed": true,
    "binary": "/usr/bin/codex",
    "version": "codex-cli 1.2.3",
    "signed_in": true,
    "connected": true,
    "requirements": [{"label": "...", "met": true, "fix": null}],
    "checked_at": 1800000000.0
  }
}
```

The requirements are the engine's CLI, with its install command as the fix,
and its sign-in, with its sign-in command as the fix:

| Engine | Install | Sign in |
|---|---|---|
| `codex` | `npm install -g @openai/codex` | `codex login` |
| `opencode` | `curl -fsSL https://opencode.ai/install \| bash` | `opencode auth login` |
| `claude` | `curl -fsSL https://claude.ai/install.sh \| bash` | `claude auth login` |

A sign-in command names the CLI by its path when it is not found on `PATH`.
OpenCode's sign-in requirement reads "at least one integration connected
in OpenCode (use /connect)".

### Models

| Engine | Source | `source` |
|---|---|---|
| `codex` | `codex debug models`, models whose visibility is `list` | `cli` |
| `opencode` | `opencode models`, full `<integration>/<model>` ids, with details from `https://models.dev/api.json` | `cli` |
| `claude` | The aliases Claude Code's `--model` takes: `fable`, `opus`, `sonnet`, `haiku`, each with efforts `low` to `max` | `cli` |

The `codex` and `opencode` lists are cached in
`$XDG_CACHE_HOME/ember/models-<engine>.json`, mode 600, and read from their
source again when the cache is 6 hours old, not valid, or with `--refresh`.
A list served from the cache has `source` `cache`. When the source cannot be
read, the cached list is used however old, with `reason` set. With no cache,
`source` names the source that was tried, `fetched_at` is `null` and `reason`
is set. The list is empty except for the OpenCode auth-list and catalogue
failures described below. A failed read leaves the cache as it was.

For OpenCode, `opencode models` supplies the models of its connected
integrations, including its own `opencode` provider when listed. The
models.dev catalogue supplies each model's context length (`limit.context`),
input and output prices (`cost.input`, `cost.output`) and tool support
(`tool_call`). Missing details are unknown. Efforts come from the values of
`reasoning_options` entries whose type is `effort`. `default_effort` is
`null`; OpenCode's own default applies when no effort is selected. Saved
efforts are kept.

Integration names and login methods come from `opencode auth list`
(`--standalone` with OpenCode 2). Ember reads OpenCode 1's `●  <name>
<method>` lines and OpenCode 2's `<name>  <method>  <state>` columns. The
methods `oauth` and `OAuth` give the login method `oauth`; `api` and
`API key` give `api`; `wellknown` and `env` connect the integration with an
unknown login method. A name
matches an integration id or its catalogue name, ignoring case. An unmatched
or ambiguous name assigns no login method. An integration without a matched
auth entry uses its catalogue name, or its id when that name is absent.
The `integrations` list includes matched connected integrations with no
models as well as those in the model list.

A failed or unreadable model command, auth-list command or catalogue uses
the cached OpenCode list with a reason. With no cache, an auth-list failure
returns the discovered models with unknown login methods and a reason, and
a catalogue failure returns them with unknown details and a reason; a failed
or unreadable model command returns an empty list. A cache without `format_version` is
refreshed even when less than 6 hours old. Only if the refresh fails is that
old cache used, with full `openrouter/` ids, provider OpenRouter, unknown
login methods and no default effort. Connection metadata stays as cached
until the next refresh.

`--json` prints:

```json
{
  "models": [
    {
      "id": "openrouter/openai/gpt-4o", "label": "GPT-4o",
      "efforts": [], "default_effort": null,
      "context_length": 128000,
      "prompt_price": 0.0000025, "completion_price": 0.00001,
      "supports_tools": true,
      "provider": "openrouter", "provider_name": "OpenRouter", "login": "api"
    }
  ],
  "integrations": [{"id": "openrouter", "name": "OpenRouter", "login": "api"}],
  "source": "cli",
  "fetched_at": 1800000000.0,
  "reason": null
}
```

Prices are US dollars per token. `context_length`, the prices and
`supports_tools` are `null` for `codex` and `claude` and when the catalogue
does not report them. Catalogue prices per million tokens are converted
to per-token values in JSON. `provider` is the integration id,
`provider_name` its display name, and `login` is `oauth`, `api`, or `null`
when unknown. These three fields are `null` for other engines, whose
`integrations` list is empty. Each Codex model also has `speed`, either
`standard` or `fast`, from the current `fast.codex` setting.

Text output starts with `<engine> models from <source>, read <age> ago` (or
`never read`), then one line per model: its id, label, efforts, context
length, prices in US dollars per million tokens and `tools` when it takes tool
calls. A Codex model line includes ` · <speed>` after its efforts, or after
its name when it has no reported efforts. When the settings cannot be
read, the error goes to standard error and the models are listed without
`speed`. `reason` goes to standard error as `emb engines: <reason>`.

## `emb run`

Starts one worker in its own worktree and tmux session and waits for its
turn, or works with an existing run. The engine's driver is the `driver()`
factory of the module `ember.engines.<engine>`; an engine without one exits 69
with `owner: this Ember build has no driver for <engine>; update Ember`.

Data goes to standard output. Errors go to standard error as
`emb run: <message>`; each non-zero exit then prints its `next:` or `owner:`
line from the exit table below, subject to the owner wait described under
Status. Exits with a `report:` line print it on standard error after the
action lines.

After exit 0, a start, `--send`, `--recover`, `--close` (including
`--force`), `--answered` or `--status RUN` prints the run's derived next
line once on standard error when one applies. `--quiet` does not suppress
it. Dry runs and status lists print no derived next line. Runs with a
`parent` have no derived next line; status still prints the parent
warnings described below.

### Options

| Option | Does |
|---|---|
| `--engine ENGINE --dir DIR --task-file FILE` | Start a run of `codex`, `opencode` or `claude` on the git checkout holding `DIR`, with `FILE` as the brief |
| `--dry-run` | With a start: check inputs and print the resolved worker without starting a run |
| `--announce REASON` | With `--dry-run`, `--claim` and `--model`: publish an automatic worker's model, effort and task-specific reason in the lead's conversation |
| `--benchmark-cost SERIES:METRIC` | With `--announce`: cite a saved USD cost for the selected worker and effort |
| `--owner-choice` | With `--claim` and `--model`: use the model the owner directly chose for this job, including when the Team row is automatic |
| `--model MODEL` | With a start: the model |
| `--effort EFFORT` | With a start: the effort |
| `--read-only` | With a start: review a writable detached worktree at the source checkout's `HEAD`, with no branch or Ember commits |
| `--read PATH` | With a start: a path the run may read, in addition to `sandbox.read`; repeatable |
| `--trailer LINE` | With a start: a trailer line for each commit; repeatable; none by default |
| `--claim ID` | With a start: read the menu with this claim id |
| `--window` | With a start: also open a terminal window on the session |
| `--continue-run RUN` | With an editing start: cut the new run from the branch of this earlier editing run of the same repository and add a note about its work to the brief |
| `--fallback-from RUN` | With a start or its preview: replace a run that ended with a first-turn provider error using the current applicable Team fallback |
| `--retry-of RUN` | With a start or its preview: retry failed worktree preparation with the run's saved brief, checkout, claim and role |
| `--send RUN --message-file FILE` | Send `FILE` as the next message and wait for its turn |
| `--screen RUN` | Print the text of the session's pane |
| `--interrupt RUN` | Interrupt the current turn, as the engine's driver does it (see Engine drivers) |
| `--attach RUN` | Open a new terminal window on the session; prints `window <pid>` |
| `--close RUN` | End the session and record the run closed |
| `--force` | With `--close`: close even while a turn runs, another command waits on the run, or the session holds messages Ember did not send. With `--send`: send even when the session holds messages Ember did not send |
| `--recover RUN` | Collect and commit a turn that ended while no command waited, or wait for it |
| `--answered RUN` | After the owner's reply: record the answer time, end the owner wait and print the current derived next line when one applies |
| `--status [RUN]` | Print one run's record, or every run's |
| `--json` | With `--status` or `--dry-run`: print JSON |
| `--quiet` | Limit progress output to the run id, resolved worker and each turn's summary; retain the next line |
| `--stall MINUTES` | Minutes without a change on the session's screen before exit 124; default 10 |

A start needs `--engine`, `--dir` and `--task-file`. The start options cannot
be used with the other modes, and only one mode is given at a time.

An explicit OpenCode `--model` is a full `<integration>/<model>` id and is
used unchanged. For example, `--engine opencode --model anthropic/claude-sonnet-4`
selects Anthropic's integration; an OpenRouter model uses
`--model openrouter/anthropic/claude-sonnet-4`.

### Start

A start checks, in this order: every file and path exists (66); the brief has
a non-empty line (64); `git` and `tmux` are on `PATH` (69); `--dir` is in a git
checkout (65); the claim is `claimed` or `none` (64 for `unknown` or `gone`);
the engine is on (64, also when named by `--engine`); the engine is connected
in the status cache of `emb engines`, which is checked once first when there
is no cache (69, naming the fix command); the driver exists (69); the model
and effort (64); Codex trusts the repository root (69); the checkout has a
commit and, for an editing run, the repository has a main checkout (70);
for a sandboxed Codex run, room on the temporary volume, creation of the
run's temporary folder and no `sandbox_mode` key (69); and, for a sandboxed
run, a `bwrap` that runs `/bin/true` in a minimal sandbox
within 10 seconds (69, with `owner: install bubblewrap (the bwrap command)
or make it work, or set sandbox.<engine> to off`), and the workers' cache
folder created (69). For Codex the `bwrap` is the one on `PATH`, else the
one bundled with Codex. No run folder, worktree or branch is created before
these checks pass.

A failure after the run folder exists records `status: failed` with its
reason in `last_reason` and exits 69 for a sandbox or runtime folder problem,
70 for a worktree problem, 79 for failed worktree preparation, and 1
otherwise. The worktree and branch stay.

For editing and read-only runs, Ember appends a `## Sources to read`
section after the supplied brief in the first message. It lists each
distinct effective read path at its resolved absolute path: the standing
`sandbox.read` paths followed by the supplied `--read` paths, including
folders themselves. The section says the paths are readable as given and
that the worker uses the ones the brief names. Read files stay at those
paths; they are not copied into the worker's folder. With no read paths, or when the brief already
has a `## Sources to read` heading, Ember appends nothing. The run saves
the resulting brief. A new start using a saved brief, including a
preparation retry or a panel retry through `emb run`, applies the same
heading check and can append sources to an older brief lacking them.

Model and effort:

- `--model` wins. Otherwise the model comes from the menu row
  `single.writer`, or `single.reviewer` for `--read-only`. The row must be
  `set` and name the same engine; a `claude` row whose run-as is `subagent` is
  refused (64). With `--model`, a `claude` row whose run-as is `subagent` is
  not read at all. The lead passes an explicit model and any selected
  effort for `auto` or `ask`; the CLI does not select a model by the task.
- `--effort` wins. Otherwise the effort is the row's, when the row names the
  same engine and model, else the driver's default for the model, which may
  be none.

For an untrusted Codex repository, both a dry run and a start exit 69 with
`Codex does not trust <repo>; the owner trusts it by running codex there once and choosing to trust the folder`
and `owner: run codex in <repo> once and choose to trust the folder`.
Neither creates a run, worktree, branch or session, or prints a `next:` line.

A sandboxed Codex start exits 69 before creating its temporary folder,
worktree or branch if `/tmp` has fewer than 50,000 free inodes or less
than 256 MiB free. The diagnostic and owner action go to standard error.

```text
emb run: the temporary volume /tmp has <MiB> MiB free (<count> free inodes, minimum 50,000 inodes where reported and 256 MiB)
owner: free files or space on /tmp
```

If the volume reports no inode count, only free space is checked and the
message uses `free inode count unavailable`. If Ember cannot read the
volume statistics, the start proceeds to folder creation. `--dry-run`
skips the volume check.

With `--dry-run`, the start runs the input, repository, claim and
worker-selection checks, including Codex project trust, through the commit
and main-checkout checks. It creates no cache folder, worktree, branch, run
record or session and runs no sandbox probe. It exits 0 on success, or with
the exit code of the failed check. It prints one line on standard output:

```text
Team, Single tasks Writer: codex gpt-6.1-sol · high · standard (single.writer)
```

The row is `Single tasks Reviewer` with `--read-only`. Model and effort
sources are the Team row key, `--model` or `--effort`. An effort taken from
the driver's default has the model's source; an unset effort prints as
`default`. When sources differ, the line names each:

```text
Team, Single tasks Writer: codex gpt-6.1-sol · low · standard (model: single.writer, effort: --effort)
```

With `--json`, the dry run prints one object instead:

```json
{
  "screen": "Team",
  "row": "Single tasks Writer",
  "engine": "codex",
  "model": "gpt-6.1-sol",
  "effort": "high",
  "speed": "standard",
  "model_source": "single.writer",
  "effort_source": "single.writer"
}
```

An unset effort is `null` in JSON. The announce line places the Codex speed
after the effort. For other engines, the JSON `speed` is `null`. A dry run
reads the settings when it runs. A later start resolves them again.

An owner-chosen model or effort is announced in chat with the resolved
engine, model, effort and any speed in plain language. The CLI preview
keeps its option sources.

For a claimed single worker selected through **Let the lead choose**, the
model must be shortlisted, in the Routing pool and free of provider holds.
An effective effort must be supported by the exact model in its saved
catalogue. An OpenCode worker with no effort setting can omit effort when
its catalogue entry shows no supported efforts. Missing or unsupported
effort evidence exits 75; `emb engines --models <engine> --refresh`
checks the current catalogue.
Preview the exact start with `--dry-run --announce '<task-specific reason>'`.
When cost helped choose, `--benchmark-cost <series>:<metric>` looks up the
selected effort in saved results. The notice names the benchmark, edition
and unit (`task_usd`, `pass_usd` or `attempt_usd`). A missing or stale cost
refuses that preview. A successful preview with `--announce` adds an
`ember announcement:` line, or an `announcement` field with `--json`.

Claude Code publishes the notice through the Ember skill's `PostToolUse`
hook. Its Bash start supplies `CLAUDE_CODE_SESSION_ID`, which must match
the session that published the notice in its transcript. OpenCode V2 uses
its CLI to post to the current session on the shared server. Set
`EMBER_OPENCODE_SERVER` to the current server URL if running the OpenCode
lead on a separate server. The preview and the start are separate tool
calls. The start verifies publication in the active conversation and
consumes the notice before creating a run record, worktree or session.
The claim, resolved worker and speed, brief and checkout commit must match.
Publication needs no owner reply. A missing or mismatched notice refuses a
start with exit 75. Every new automatic start, including a retry, needs its
own notice. A provider fallback selected by the owner's fallback list uses
the provider-error workflow.

An editing run gets the branch `ember/<engine>/<id>`, cut from the named
checkout's `HEAD`, in a worktree at `worktrees/<id>` in Ember's data folder,
`$XDG_DATA_HOME/ember` (default `~/.local/share/ember`), outside every
repository. The `worktrees` folder and its Ember parent are mode 700 and
owned by the current user. A symlinked Ember data folder or worktrees
folder is accepted when its resolved target is a folder owned by the
current user with mode 700. Symlinks are resolved before these checks.
The run records the resolved worktree path, the main checkout and the
common git folder at start. A worktree folder inside any Git working tree,
or in a checkout or the common git folder of the source repository, exits
69; the message names the worktree folder, the repository folder and the
variable that placed it there (`XDG_DATA_HOME`, or `HOME` when no absolute
`XDG_DATA_HOME` is set). Ember does not add `.ember/` to `.git/info/exclude`.
A read-only run has no branch and gets its own detached worktree in the
same worktrees folder, at the named checkout's `HEAD`. It does not see
uncommitted edits or later changes in the source checkout. At start it
prints `WARNING: read-only run <id> does not see uncommitted <path> (reads <hash>)` on
standard error for each uncommitted path in that checkout; these warnings
do not change a successful exit. `<hash>` is the `git rev-parse --short`
form of the commit used to create the detached worktree. Ember resolves
the source `HEAD` once for both the worktree and these warnings.

Each run's sandbox follows the engine's switch, `sandbox.codex`,
`sandbox.opencode` or `sandbox.claude`. The run records who provides it in
`sandbox`: `codex` for Codex switched on (Codex's own sandbox with Ember's
permission profile), `bubblewrap` for OpenCode or Claude switched on
(Ember's `bwrap` command line), and `none` for a switch that is `off`. The
run also records `worker.network` in `network` and its read paths in
`read_effective`: the `sandbox.read` setting, then the `--read` paths. Every
turn uses the recorded values, whatever the settings say later.

A sandboxed worker sees the machine read-only. The home folder is hidden
except `~/.local/bin`, `~/.local/lib`, git's configuration, the worktree,
the repository's git folder, the read paths, the workers' cache folder and
the engine's own folders; `$XDG_RUNTIME_DIR` and Ember's configuration and
state folders are hidden. Ember walks its worktrees folder and denies each
entry other than this worker's own worktree by name, including through
symlinked read paths. Neither sandbox denies a parent folder and then
reopens a kept worktree inside it. The worktrees folder is created before
every sandbox starts, including a read-only worker's.
The worktree is writable for editing and read-only runs, including in the
Codex profile and bubblewrap. A detached review worktree permits builds and
tests to write project files while keeping the source checkout separate.
Legacy read-only records that name their source checkout keep that checkout
protected as read-only. The engine's own folders are:

| Engine | Writable | Read-only |
|---|---|---|
| `codex` | Those of Codex's `:workspace` profile | |
| `opencode` | `opencode` in `$XDG_DATA_HOME` and `$XDG_STATE_HOME` | `opencode` in `$XDG_CONFIG_HOME`; the folder of the `opencode` binary in the home folder |
| `claude` | `$CLAUDE_CONFIG_DIR` or `~/.claude`, `~/.claude.json`, `~/.claude.json.backup` | The folder the `claude` command resolves to, in the home folder |

The workers' cache folder is `worker` in Ember's cache folder,
`$XDG_CACHE_HOME/ember/worker` (default `~/.cache/ember/worker`), mode 700,
shared by every sandboxed run and kept between runs. A sandboxed run creates
it at the start; it is writable in every sandboxed run, read-only runs
included. Each sandboxed Codex run, editing or read-only, gets a temporary folder at
`/tmp/ember-<6 hex>`, using the six-hex suffix of the run id.
The folder has mode 700. Ember creates it before the session starts and
exits 69 if any entry already exists there, including a symlink, or creation
fails. The error names the folder. The Codex profile makes it writable and
sets `TMPDIR` to it through `shell_environment_policy.set`. The shared `/tmp`
stays writable. Codex walks `/tmp` and denies every other entry matching
`ember-<6 hex>` by name. A writer keeps its files between turns. When a
flow accepts a task, Ember cleans the sandboxed Codex writer's folder only
if the run is open and its turn is collected or committed. A writer whose
turn is still running keeps its files at acceptance. Cleanup keeps `config`,
`data`, `state`, the `.ember-run-owner` file containing the full run id,
and every top-level entry whose name starts with `codex-`.
It removes all other entries, unlinking symlinks without following them.
A removal error prints a warning and the flow continues. Ember removes the
whole folder on close, worktree removal or record pruning. Hand-merge
reconciliation and orphan acknowledgement keep the folder and report a
warning if its ownership marker is missing or does not match. An unscoped prune also removes matching
folders no record names, only when owned by the current user, not symlinks, and every record
could be read. It also sweeps unrecorded entries in
`$XDG_CACHE_HOME/ember/tmp` from 0.20.0 under the same record-readability rule.
Removal does not follow symlinks out of the folder. With `sandbox.codex` off,
Ember creates no temporary folder and sets no `TMPDIR`.

The commands a sandboxed Codex run executes also get their own XDG base
folders in that temporary folder. The Codex process keeps the owner's
environment, and `HOME` is unchanged:

| Variable | Value |
|---|---|
| `XDG_CONFIG_HOME` | `config` in the run's temporary folder |
| `XDG_DATA_HOME` | `data` in it |
| `XDG_STATE_HOME` | `state` in it |
| `XDG_DATA_DIRS` | The owner's entries outside the home folder, or `/usr/local/share/:/usr/share/` when none remain |

Ember creates the three folders at mode 700 before each launch. Each kept
path inside the owner's matching base gets a symlink at the same relative
place: git's configuration folder becomes `config/git`, and a read path
such as `~/.local/share/pipx` becomes `data/pipx`. A kept path inside
another linked one gets no link of its own, missing kept paths get none,
and existing entries are left as they are. Tools that write their own
configuration, data or state, such as Chrome's crash reporter in
`$XDG_CONFIG_HOME/google-chrome`, write there instead of a hidden folder.
The folders go with the temporary folder. Bubblewrap mounts a
private empty `/tmp` for each worker and gets no run temporary folder.
Every sandboxed worker, the engine itself for OpenCode and Claude
and the commands Codex runs, gets these variables, which replace any value
the owner set:

| Variable | Value |
|---|---|
| `XDG_CACHE_HOME` | The workers' cache folder |
| `UV_CACHE_DIR` | `uv` in it |
| `UV_PYTHON_INSTALL_DIR` | `uv-python` in it |
| `PIP_CACHE_DIR` | `pip` in it |
| `npm_config_cache` | `npm` in it |
| `GOMODCACHE` | `go/mod` in it |

OpenCode's and Claude Code's caches are therefore in the workers' cache
folder while they run sandboxed. Ember leaves `CARGO_HOME` and
`GRADLE_USER_HOME` unchanged: they hold configuration and credentials as
well as caches. `UV_PYTHON_INSTALL_DIR` is set because uv downloads Python
there on demand. A tool that needs an uncached download still needs
network access.

A tool searching parent folders can reach files above Ember's worktrees
folder. A denied file there, such as `~/pyproject.toml`, still returns
`Permission denied`.

After each attempt of a sandboxed turn, Ember checks the output and screen
for `Permission denied`, `Operation not permitted` or `EACCES` naming an
absolute or home-relative (`~/`) path. It matches the path against the
hidden paths saved at launch, including their given and resolved names;
later settings changes do not reclassify the turn. A failure without a
printed path, or with only a working-directory-relative path, is not detected.

A diagnostic the worker was given is not a denial. Ember collects the
lines that match those patterns and name an absolute or `~/` path, at
least 16 characters long, from the run's brief, every turn message, the
files under the run's `--read` paths and the tracked files of its
worktree. An output line that contains one of them, compared after
collapsing whitespace and ignoring case, is skipped. Read paths are
resolved and walked without following symlinks inside them, up to 2,000
files of at most 1 MiB each.

Each turn's `denied_paths` is a list of objects:

| Field | Value |
|---|---|
| `path` | The deepest matching hidden path in the launch inventory, or the hidden file itself; a startup file inside a hidden folder is reported under its resolved file path |
| `reason` | `hidden`, `startup file`, `secret location` or `protected` |
| `allow_path` | The folder Overview may offer for reading, or null |

`allow_path` is the deepest folder holding the denied path that contains
no secret or protected location. It is built from the path that matched
the hidden entry, using the resolved target when a symlink reaches a
hidden path. The offered folder contains that denied path after resolving
symlinks. Given and resolved paths are checked.
No folder inside `$XDG_CONFIG_HOME` is offered. A hidden file can have
`allow_path: null`. Reports are deduplicated by resolved hidden path
across every attempt of the turn, including capacity retries. A restricted
report keeps `allow_path: null`; reasons rank `protected`, `secret location`,
`startup file`, then `hidden`. No denial gives `[]` and no denial warning.
Detection leaves the turn's exit code unchanged.

Shell and line-editor startup files in the home folder are classified as
`startup file`: `.profile`, `.bashrc`, `.bash_profile`, `.bash_login`,
`.bash_logout`, `.zshrc`, `.zprofile`, `.zshenv`, `.zlogin`, `.zlogout`,
`.shrc`, `.kshrc`, `.mkshrc`, `.cshrc`, `.tcshrc`, `.login`, `.logout`,
`.yashrc`, `.yash_profile`, `.inputrc` and `.editrc`. Ember matches their
given and resolved names, including symlink aliases. Startup-file denials
have `allow_path: null`, no Overview notice, no Allow reading button and
no `sandbox.read` suggestion. They remain in `denied_paths` and
`emb run --status`, including when they are a turn's only denials. A tool
that needs a startup file's settings still reports the denial; the owner
can add the file by hand. Other startup files outside the home folder are
not classified by this list.

Stored reasons are retained. An older run, flow or panel record with a
`hidden` denial of a startup file still reports `hidden`; Overview shows
its notice with the current hidden-path wording.

For each path, standard error prints a warning once per turn. When reading
is offered, it also prints an owner command:

```text
WARNING: <run> was denied <path> (hidden)
owner: Settings, Sandbox read paths; emb choices --set 'sandbox.read=["<folder>"]'
```

The command preserves the current read list and adds `allow_path`, or an
addable secret location's matched path. When the final recorded turn exit
is 0, after retries and commit handling, the read-access `owner:` line says
the turn finished and read access is needed only if the worker's report
says the work needed the path.
A failed turn prints the unqualified line above. The `WARNING:` line and
`denied_paths` entry are unchanged by this qualification.
The `WARNING:` line ends with the reason: `(hidden)`, `(startup file)`,
`(secret location)` or `(protected)`. It is the reason at the first
detection; a later denial in the same folder can give the `denied_paths`
entry a stronger one.
Startup-file denials receive no `owner:` line. Nor does a denial whose
resolved path lies inside a folder in `sandbox.hidden_notices`: its
`WARNING:` line and `denied_paths` entry stay, and it records no owner
wait. A `hidden` denial with
`allow_path: null` receives `owner: <path> is hidden; no folder can be
offered because each folder that holds it also holds private files`, with no `sandbox.read`
suggestion. Protected runtime and other worker worktree paths also receive
no `sandbox.read` suggestion. A matched path inside Ember's own
configuration or state folder instead receives an owner line saying it
cannot be added.

A secret location's single `owner:` line starts with:

```text
owner: Overview offers no Allow reading for <path>; it can hold credentials; folders inside $XDG_CONFIG_HOME are never offered;
```

`$XDG_CONFIG_HOME` is printed literally. The line of a path inside Ember's
own folders leaves out `it can hold credentials;`. An addable
secret location keeps the Settings and `emb choices --set` instruction
after this prefix, including the exit-0 qualification when applicable.

Secret locations include `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.azure`,
`~/.config/gcloud`, `~/.config/gh`, `~/.docker/config.json`, `~/.netrc`,
`~/.kube`, `~/.password-store`, `~/.local/share/keyrings`, and Ember's
configuration and state folders. The inventory also includes Firefox,
Thunderbird, Chrome, Chromium, Brave, Edge, Vivaldi and Opera profiles in
the native, Flatpak and Snap locations listed in `sandbox.SECRET_HOME_PATHS`,
and configuration locations under a redirected `$XDG_CONFIG_HOME`.
Secret locations have no Allow reading button. The owner can add them by
hand except Ember's configuration and state folders: Settings and
`emb choices --set sandbox.read=...` refuse those paths, including symlink
aliases and descendants. Other workers' worktrees and `$XDG_RUNTIME_DIR`
are `protected` and have no Allow reading button.

Network: Codex has network only when `network` is true; its web search is
always on. OpenCode keeps network for its integrations. Claude keeps network
for its API, so its `Bash` commands keep network too; `network` controls only
its `WebSearch` and `WebFetch` tools.

A sandboxed run exits 69 when a kept path (the worktree, the repository's
git folder, a read path, or another path the sandbox keeps) is Ember's
configuration or state folder or lies inside one, as given or with symlinks
resolved, because the sandbox hides those folders. A kept path inside
Ember's worktrees folder outside the worker's own worktree is also refused.
The workers' cache folder is a kept path. The message names the kept path
and the folder; the `owner:` line names the variable or read path to change,
or `sandbox.<engine>` to switch off.

A sandboxed Codex run with a `sandbox_mode` key in a Codex configuration
file exits 69 naming the files. The check runs again on the new worktree
once it is created, for a tracked `.codex/config.toml`; a conflict there
records the run failed and exits 69, and the worktree and branch stay. With
`none`, a run of any engine prints the `WARNING:` line of the sandbox.

The desktop app's sandbox check of an engine keeps its last result per
engine in `$XDG_CACHE_HOME/ember/sandbox.json` (default
`~/.cache/ember/sandbox.json`), mode 600; writers hold `sandbox.lock` in the
same folder while they read, merge and write it.

The session is a tmux session named by the run id. It runs `launch.sh` in
the run folder, mode 600, which holds the engine's command, because tmux
refuses a command longer than about 16 KiB. Its first message is the
line `Brief from the lead for Ember run <id>.`, the run's git rule
and the brief, separated by blank lines, pasted once the engine is ready.
The git rule of an editing run allows git commands that only read and says
Ember commits the edits at the end of each turn. The git rule of a
read-only run says to change nothing in git. Both end with `This rule holds
over any git instruction in the brief below.`; a driver that puts the brief on the
engine's command line pastes nothing. The session runs with no window. With
`--window`, a window of the `terminal` setting also opens on the session; a
window that cannot open prints a `WARNING:` line and the run goes on.
`--attach` opens a window on a running session at any time.

When `systemd-run` and `systemctl` are on `PATH` and
`systemctl --user show-environment` succeeds, the pane command runs in its
own transient systemd user scope, `ember-run-<id>.scope`, through
`systemd-run --user --scope --quiet --collect --unit <unit> --`.
Each `$` in the command's arguments is passed as `$$`, so `systemd-run`'s
variable expansion leaves the arguments unchanged.
The command keeps its environment, working folder and pane process id.
This also applies to worker runs started by flows and panels.
If the tools or user manager are unavailable, the run uses process-tree
signalling only, and start prints one line on standard error, including
with `--quiet`:

```text
WARNING: no usable systemd user session; detached processes may outlive the run
```

If the availability check succeeds but the scope cannot start, the start
fails with exit 71. Failed-start cleanup attempts to end the scope by name;
cleanup errors leave the original start error as the reported error.

The first line on standard output is `run <id>`. At start, before the
first turn, the resolved worker line shown by `--dry-run` is printed on
standard error, including with `--quiet`.

### Worktree preparation

After `git worktree add` and before the first worker session, Ember runs
the repository's nonempty `worktree.prepare` command once in the new
worktree. This applies to editing and read-only runs, gap check reviewers,
flow writers and reviewers, and panel members. Flow worktrees also run it
before workers or the first flow check. A new worktree starts with tracked
files, without installed dependencies, generated files or ignored local
configuration. Without an entry or with an empty command, Ember performs
no preparation and adds no preparation record, output or exit code.

The command runs on the lead's machine outside any worker sandbox, through
`/bin/sh -c`, with the caller's environment and the worktree as its working
directory. It runs in its own process group with a 1800-second limit.
Standard output and standard error go to `prepare.log` beside the run or
flow record, mode 600. The record saves the command, state, exit, elapsed
seconds, log path, left-behind paths and message, and the process group's
pid and Linux start ticks.

A nonzero exit, timeout, failure to start, interruption, failure to inspect
`git status`, or any output from `git status --porcelain` fails preparation.
The failure names paths left behind. Ignored dependency and build files
are allowed; tracked changes and untracked non-ignored files are not.
Editing worker turns commit with `git add -A`.

On failure no worker session starts for that run. The record and worktree
are kept, the command exits 79, and the diagnostic names the log. A run's
`next:` line gives a new start with the saved brief and `--retry-of <run>`.
An older retry command can identify its run through the saved brief. A
claimed retry uses the recorded selection origin and the current Team
setting: automatic selection needs a fresh notice, **Ask each time**
needs an owner choice, and a fixed row supplies the current Team pair.
A recorded effort-only override still applies while Team names the same
model. An explicitly chosen model or still-applicable fallback keeps its
approval. Gap checks print the original `emb gapcheck` invocation; panels
print a fresh `emb panel` invocation; flows print `emb flow --resume <id>`.
`emb run --send` and `--recover` never run preparation. Closing an unstarted
run after a preparation failure removes its owned worktree and preparation
changes. An editing branch remains.

Timeout, cancellation, interruption and shutdown end the whole preparation
process group. A later resume, close or prune ends a recorded group left
behind while its pid and start ticks still match. Flow and panel admission
and retry rules are described under those commands.

### Turns

A command that waits for a turn observes it every second. It stops with exit
124 when the session's screen has not changed for `--stall` minutes and the
turn has not ended; the session keeps running. Each command, including each
`--recover`, starts its own count. The screen is compared without the timer
an engine shows while it waits for the provider, as described under
Provider waits in an open turn. The same comparison is used while a run
starts. Ctrl+C stops the waiting command with exit
74; the turn keeps running. During a capacity wait, Ctrl+C cancels the
pending resend; recovery collects the saved turn. Ctrl+C while a turn is
being collected or committed exits 74 with `next: emb run --recover <run> (finishes the saved
turn)`.

When the turn ends, its reply is written to `turn-<n>.md` and, for an editing
run, every change in the worktree is committed as one commit (`git add -A`).
The subject is the brief's first non-empty line, cut to 72 characters, with
` (turn <n>)` after turn 1, followed by the trailer lines. A turn with no
changes makes no commit.

When the engine's process ends during a turn or before it takes its brief,
Ember reads the dead pane and adds what the engine printed last to the
reason: `the engine of <run> exited before the turn ended: <words>`. The
words are the pane's last line above tmux's `Pane is dead` notice, cut to
300 characters, and none when a fresh capture of the pane holds no such
notice. For Codex they are its `Error:` line in the first column, and none
when the last line is not one. The driver classifies the words. A Codex
error is a provider `outage` when it names a failed request to the account
service (`account/... failed`), `request timed out`,
`failed to lookup address information`, `connection reset by peer`,
`error sending request` or `failed to connect to Responses`, and does not
match a sign-in failure. The turn or the start then ends at exit 73. Any
other end is exit 71. A turn whose engine reported a `capacity` or
`usage_limit` error before its pane died keeps that kind's lines.

A turn that fails (69, 71, 73), including an engine that exits during the
turn, or that ends with no reply (80) is committed the same way when the
worker changed files, with the subject
`<subject> (turn <n>, incomplete: <reason>)`, where `<subject>` is cut to 72
characters and `<reason>` is `sign-in failure` (69), `engine failure` (71),
`provider error` (73) or `no reply` (80). The turn's exit is unchanged. Nothing is committed when the worktree's branch or
`HEAD` is not where the run left it (76); a refused commit or failed
`git add` exits 77 and leaves the work uncommitted. A refused commit saves
its full stdout then stderr as UTF-8 with replacement for bad bytes in
`<run folder>/hook-refusal.txt`. A successful commit clears that file.

A read-only run has no commit step. Before and after each turn Ember reads
`git status --porcelain=v1 -z --untracked-files=all` and a SHA-256 hash of
each listed file in the run's own worktree, and prints
`WARNING: read-only run <id> changed <path>` for each path whose state
changed. The warning and `last_reason` name absolute paths in that
worktree. Tracked changes and untracked non-ignored files are reported;
ignored build and test files produce no change warning. Edits in the source
checkout produce no change warning. Ember never commits a read-only run's
worktree.

Each turn prints:

```text
<engine> <model> · <effort>[ · <speed>] · <secs>s · exit <code> · <n> files · turn <n>
run <id>
worktree <path>
branch <branch>
commit <commit>
window <pid>
reply <path>
--- reply ---
<reply text>
```

The summary includes speed when the run record has one.
A missing value prints as `-`, and an effort that is not set as `default`.
`window` is the terminal's process id of a start. `--quiet` prints the summary
line only.

`--send` refuses with 75 a turn that has not been collected. Without
`--force` it then asks the driver whether the session holds messages Ember
did not send, before it commits, saves a snapshot or changes the turn's
state; when it does, or when its history cannot be checked, the command
exits 75 with `emb run: the session of <run> holds messages Ember did not
send (<what the driver found>); the lead asks the owner before going on` and
`next: ask the owner about the messages in the session of <run>; with their
go-ahead, repeat the command with --force`. `--force` skips only this
check, and records the messages then in the session as accepted, so they do
not refuse later commands. `--send` then retries a collected turn's commit.
If it succeeds, the correction is sent as written. If `git commit` is
refused again, the stored hook output is refreshed and sent ahead of the
correction, under `The commit hook refused your last turn's commit:` in a
fenced block. Sent output is capped at its last 200 lines and last 64 KiB,
whichever is smaller, with a note when cut. The following turn makes one
commit with its normal subject and the files from both turns. A failed
`git add` still stops the send with exit 77 and points to `--recover`.
It sends only when the driver reports the session idle; a busy or unknown
session exits 75. The stored output is cleared after the driver confirms
delivery; a failed send keeps it. If an OpenCode 2 follow-up times out and
the delivery check cannot find its recorded message id, `--send` exits 71
with uncertain delivery, keeps the new turn recorded as `sent`, and prints
`next: emb run --status <run>`. It does not resend the message or restore
the previous turn. For other driver failures (71), or when Ctrl+C (74)
stops the command before the message is known to be delivered, the run's
previous turn state is restored and the line is
`next: emb run --send <run> --message-file <file>
(the message was not sent)`.

`--recover` finishes the current turn from its recorded state: it waits for a
turn that was sent, then collects and commits it, or commits a turn that was
collected. A commit made for the turn but not recorded is recorded rather than
made again.

`--close` refuses with 75 while a turn runs or another command waits on the
run, unless `--force`. Without `--force` it also refuses with 75 an editing
run whose turn is collected but not committed, with `next: emb run --recover
<run> (commits the collected turn), then emb run --close <run>`, and a live
session that holds messages Ember did not send or whose history cannot be
checked, with the line `--send` prints. It ends the
session and keeps an editing run's worktree and branch, except that a run
with preparation and no worker turn has its owned worktree removed,
including preparation changes. Its branch remains. An unstarted flow
reviewer whose preparation passed uses the detached worktree checks.
Close removes a clean detached worktree with `git worktree remove`. It
checks `HEAD` against `expected_head` when set, otherwise against `base`.
Tracked changes, untracked non-ignored files or a different `HEAD` keep
the worktree and its recorded path. After a forced close ends the
session, a clean detached worktree is removed even
when the turn is still recorded as sent or its delivery is uncertain.
Closing a run whose worktree is kept still succeeds and
prints a warning with the reason. For a changed worktree the warning names
`git worktree remove --force <path>` to discard it;
`--force` does not execute that command. Locked worktrees or removal
failures also produce warnings and retain the path. Ordinary cleanup
removes ignored build and dependency files with the checkout. If Ember
recorded protection for a flow review checkout, ignored files also keep
that checkout and its recorded path. Closing an already closed run tries
detached-worktree removal again. Read-only records without
`detached` keep their source checkouts. Before ending the session Ember
records every process under the session's pane; after, it sends SIGTERM to
each one still running, then SIGKILL after 2 seconds. For a scoped run,
close then signals all processes in `ember-run-<id>.scope`, including its
nested cgroups, with SIGTERM, then SIGKILL after the same 2-second wait.
Scope membership includes descendants that called `setsid`, double forked
or were reparented outside the pane's process tree. Both normal and forced
close do this. A process still running after SIGKILL is named on standard
error.

A scope that is already gone is not an error. If the scope cannot be
inspected or signalled, close prints a `WARNING:` naming the unit and
`systemctl --user kill <unit>`, and continues recording the run closed and
removing its temporary folder and eligible worktree. The process tree is
still signalled. Runs with `scoped: false`, including older records without
the field, use the process tree only and issue no scope commands on close.
A command waiting on a run that is
closed stops with 72, also when the driver fails or the session is missing
after the close.

`emb run` never pushes, merges, rebases or deletes a branch. Closing removes
an owned, clean detached worktree or an owned worktree with preparation
and no worker turn.

### Locks

Start, `--send`, `--recover` and `--close` without `--force` hold the run's
lock, `$XDG_RUNTIME_DIR/ember/locks/<id>.lock`; a second of them on the same
run exits 75. `--screen`, `--status`, `--interrupt` and `--attach` take no
lock. Changes to `run.json` are made under the run's record lock,
`run.lock` in the run's folder. Panel close, prune and cleanup hold both
run locks while checking and removing a run's worktree. A collected writing
turn or a live session keeps the worktree. A sent turn (including uncertain
retry delivery) also keeps it unless the run is closed, read-only and has a
detached worktree; the other removal checks still apply. Failed status
alone does not allow removal.
A read-only collected turn has no commit step.

Every Git worktree add, list, remove and prune uses
`ember.paths.worktree_lock`, keyed by the resolved common git folder in
`$XDG_RUNTIME_DIR/ember/locks/worktrees-<sha256>.lock`. Lock order is flow or
panel locks, run command locks, run record locks, then the repository worktree
lock. No run, flow or panel lock is acquired while holding the worktree lock.
The repository lock is not reentrant. Dry runs also take it for worktree
queries and may create its runtime folder and lock file. Forced close ends
the session before attempting the command lock for removal; a busy lock
keeps the worktree with a warning.

### Run records

Each run has a folder `$XDG_STATE_HOME/ember/runs/<id>/` (default
`~/.local/state/ember/runs/<id>/`), mode 700.
The runs folder also holds flow folders, `runs/<flow id>/` (see
`emb flow`), and panel folders, `runs/<panel id>/` (see `emb panel`);
`--status` lists runs only.

Each run folder holds:

| File | Holds |
|---|---|
| `run.json` | The record, mode 600, replaced atomically |
| `brief.md` | The brief |
| `prepare.log` | Preparation standard output and standard error, mode 600; present when preparation ran |
| `launch.sh` | The command the run's tmux session runs, mode 600 |
| `turn-<n>.md` | The reply of turn `n` |
| `turn-<n>.status.json` | For a read-only run: its working folder's state before turn `n` |
| `turn-<n>.outcome.json` | Turn `n`'s final result, provider kind, ordered attempts, pending retry times, seconds and `denied_paths` |
| `turn-<n>.prompt.md` | The original prompt for capacity resends |
| `turn-<n>.retry-cancelled` | Cancellation marker for a pending capacity resend |

A run id is `<engine>-<yyyymmdd>-<hhmmss>-<6 hex digits>`, with the time in
UTC. It is also the tmux session's name.

`run.json` fields:

| Field | Type | Value |
|---|---|---|
| `id` | string | The run id |
| `engine` | string | `codex`, `opencode` or `claude` |
| `model` | string | The model |
| `effort` | string or null | The effort; null when the engine's default applies |
| `speed` | string, optional | Codex tier at start, `standard` or `fast`. Absent for other engines and in older records. Send, recovery and capacity retries use the recorded tier. |
| `read_only` | boolean | Whether the run reviews without a branch or Ember commits |
| `detached` | boolean | Whether Ember owns a detached review worktree; false for a record without this field |
| `preserve_ignored` | boolean, optional | Whether close and prune keep this flow review checkout when ignored files are present |
| `scoped` | boolean | Whether the worker session uses its own systemd user scope, `ember-run-<id>.scope`; false for fallback runs and records without this field |
| `repo` | string | The top of the checkout `--dir` is in |
| `main` | string or null | The main checkout at start; null for a bare repository or a record without this field |
| `common` | string or null | The resolved common git folder at start; null for a record without this field |
| `worktree` | string | The worker's worktree path with symlinks resolved; older read-only records name the source checkout |
| `branch` | string or null | `ember/<engine>/<id>`; null for a read-only run |
| `base` | string or null | The commit the run started from |
| `base_branch` | string or null | The source branch at start; null for a detached checkout or a record without this field |
| `sandbox` | string | Who provides the sandbox: `codex`, `bubblewrap` or `none` |
| `sandbox_paths` | object | Launch-time hidden paths with given and resolved names, secret and protected locations, configuration folders, own worktree and home; `{}` for an older record without the field |
| `network` | boolean | Whether `worker.network` was `on` at the start |
| `capacity_retries` | integer | Capacity resend limit read at start; 2 when absent from an older record |
| `capacity_wait` | integer | Seconds before a capacity resend, read at start; 30 when absent from an older record |
| `read` | list of strings | The `--read` paths |
| `read_effective` | list of strings | Every path the run may read: the `sandbox.read` setting at the start, then the `--read` paths |
| `trailers` | list of strings | The `--trailer` lines |
| `claim` | string or null | The `--claim` id |
| `status` | string | `starting`; `running` while a turn is active, also after exit 124 or 74; `waiting` once a turn's reply is collected; `failed` when the launch or a turn failed; `closed` |
| `turn` | integer | The current turn; 0 before the first message |
| `turn_state` | string or null | `sent`, `collected` or `committed` for the current turn |
| `reply` | string or null | The current turn's reply file, once collected |
| `expected_head` | string or null | The branch tip before the current turn, then its commit. For a continued flow reviewer, the expected detached checkout tip. Otherwise null for a read-only run |
| `started_at` | number | Seconds since the epoch |
| `updated_at` | number | Seconds since the epoch |
| `ended_at` | number or null | When the session ended |
| `parent` | object or null | The Ember command that started the run: `command` (`gapcheck`, `panel` or `flow`), `id` (the panel or flow id, null for a gap check), and `pid` and `start` (the process id and its start time in clock ticks since boot); null for `emb run` and for an older record without the field |
| `last_screen_change_at` | number or null | Epoch seconds when a wait loop last observed a changed screen, not counting the timer of a provider wait; null before recorded activity or when absent from an older record |
| `last_exit` | integer or null | The exit code of the last turn or failure |
| `last_variant` | string or null | The exit variant used for action and report lines; null when absent from an older record |
| `last_start_failure` | boolean | Whether the last exit happened before the start completed; false when absent from an older record |
| `last_reason` | string or null | Its message, or the paths a read-only turn changed |
| `owner_wait` | list of strings | Pending `owner:` lines; empty when absent from an older record |
| `owner_read` | list of strings | Suggested `sandbox.read` values in owner-line order; an empty string for an action without one; empty when absent from an older record |
| `owner_denied` | list of strings | Resolved denied paths in owner-line order; an empty string for an action that is not a denial; empty when absent from an older record, which then clears only through `owner_read` or `--answered` |
| `answered_at` | number or null | Epoch seconds when `--answered` ended the wait; null before an answer or when absent from an older record |
| `commits` | list of strings | The run's commits, oldest first |
| `subject` | string | The brief's first non-empty line |
| `preparation` | object or null | Preparation command, `state` (`running`, `ok`, `failed`, `timeout`, `interrupted`, `not-started`), `log`, optional `pid` and `start`; a finished attempt also has `exit`, `seconds`, `left_behind` and `message`; omitted when no preparation ran |
| `start_argv` | list of strings | The start command with its saved brief, used by the preparation retry line; omitted when empty |
| `selection_origin` | string | How a single-worker launch selected its worker: `automatic`, `owner_choice`, `fallback`, or `direct`; omitted for an internal start or an older record without this field |
| `continues` | string | The earlier run whose branch this run was cut from with `--continue-run`; omitted without one |
| `fallback_from` | string | The run that a provider error ended and that this run replaces, from `--fallback-from`; omitted without one |

Paths are absolute.

### Status

`--status RUN --json` prints the record with `session_state`: `live`, `dead`
(the pane's command ended) or `missing` (no session), `orphaned`,
`waiting_for_flow` (the parent flow id when waiting for its lead answer,
otherwise null), `parent_state`, a `turns` array, `step` and `next`.
`--status --json` prints a list of these records, oldest first, each with
`turns`. A run with no recorded turns has `turns: []`; no runs gives `[]`.
A folder whose `run.json` cannot be read is skipped with a message on
standard error. Without `--json`, `--status RUN`
prints one `<field>: <value>` line per field except `next`, including
`step: <step>`. The `next` text goes to standard error when non-null.
`--status` prints one line per run:
`<id>  <status>  <session_state>  turn <n>  <subject>`. The line names no
speed; each object of `--status --json` holds its run's record fields,
`speed` among them.

`step` and `next` are derived from the existing run and claim records,
session and git history, and are not stored in `run.json`. `next` is the
complete `next:` or `owner:` line, or null. The first matching row applies:

| Condition | `step` | `next` |
|---|---|---|
| The run has a `parent` | `parent` | null |
| Pending owner actions recorded | `owner` | null |
| Closed and either read-only, without commits, with its last commit contained in its base branch, or with no branch left in its checkout; claim status is `gone` | `done` | null |
| Closed under the same conditions, with an open or unknown claim status, or no claim | `finish` | `next: emb choices --finish <claim>`; null without a claim; while another record under the claim is unfinished, that record's status command |
| Closed with uncontained editing commits on a branch that still exists | `merge` | Verify and merge line below |
| Status `failed`, or a turn not `sent` whose `last_exit` is nonzero | `failed` | The exit line for `last_exit` and its saved variant; older records fall back to the provider kind; null for 0 or null, and the exit-1 line for an unknown code |
| Status `starting`, or turn 0 | `starting` | `next: emb run --status <run>` |
| Turn `sent` and session `live` | `running` | `next: emb run --status <run>` |
| Turn `sent`, or result collection remains unfinished | `recover` | `next: emb run --recover <run>` |
| Editing run with commits whose last commit is not contained in its base branch | `merge` | Verify and merge line below |
| Otherwise | `close` | `next: emb run --close <run>` |

Another record under the claim is unfinished when it is a run without a
`parent` that is not closed, a flow with status `starting`, `running`,
`checking` or `stopped`, a `failed` flow whose check is pending, a `done`
flow whose branch still exists, or a running panel. The `next` line is then
`next: emb run --status <run>`, `next: emb flow --status <flow>` or
`next: emb panel --status <panel>` for the first such record.
`emb cleanup --claim` prints the same line in place of its finish line.

The `done` step appears in text and JSON status with no `next:` line.
`session_state` still reports the tmux session's state. Runs without claim
data keep `finish`.

A run without a parent records a wait for printed `owner:` actions,
including failures and denied paths that print an owner line. Denials
without an owner line do not create a wait. While it waits, Ember omits
the carry-on `next:` line. `--status` repeats the pending `owner:` lines
and any applicable `report:` line; JSON has `"step": "owner"` and
`"next": null`. An owner wait takes precedence over a failed or closed
run's step.

The lead runs `emb run --answered <run>` only after the owner's reply.
It records the answer time, clears the wait and prints the derived next
line again. For an answered failure whose action was an `owner:` line,
this is a new start if no turn started, otherwise a send. The command
also works on a closed run. With nothing pending or a parent run, it
exits 0 and prints the current status next line when one applies; an
unknown run exits 64 with `next: emb run --status`.

A denial-only wait also ends when the owner has decided every pending
denial: its suggested value (the `allow_path`, or the denied path when
that was suggested instead) is in `sandbox.read`, or its resolved denied
path lies inside a folder in `sandbox.hidden_notices` after resolving
symlinks. The second covers a denial with no suggested value. Other
actions need `--answered`.
Waiting does not refuse `--send`, `--recover`, `--close` or `emb merge`.
A later turn's result replaces the earlier turn's wait. Runs started by
flows, panels or gap checks do not record owner waits; their parent steps
and `waiting_for_flow` behavior apply.

For a `failed` or `owner` step, status prints the report line for the saved
exit and variant on standard error, including with `--json`. Older
records without a variant use the recorded provider kind when available.

Containment uses the same checks as cleanup, including `Ember-Task-Tip`
trailers, even after the worker branch is deleted. A missing base branch
or a failed containment check counts as not contained.

The verify and merge line is:

```text
next: python3 <skill source>/scripts/verify_branch.py --repo <main or repo> --base <base_branch> --branch <branch> --worktree <worktree> [--expect-files <count>], then emb merge <branch> --into <base_branch> --verdict keep --note '<verdict>' --subject '<subject>'
```

Ember uses the first verifier it finds in the source checkout's `skill/`
folder, `/usr/share/ember/skill`, the default skill link or the native
OpenCode skill link, in that order. If none has it, Ember prints the path
under the default skill link. Paths and branch names are shell-quoted.
`--expect-files` is included only
on turn 1 when the run has a base commit and git can count the changed
paths between that base and its last commit. Missing branch names use
`<branch>` and `<session branch>` placeholders. The lead fills in `--note`
and `--subject`. There is no separate verification or cleanup step value.
`--status RUN --json` includes `step` and `next` and prints the next line on
standard error, as text output does. The `--status --json` list includes
`step` and `next` in each record and prints no next line. `--dry-run --json` has neither field;
`--json` remains limited to status and dry runs.

`parent_state` says who holds a `starting`, `running` or `waiting` run
that records a `parent`. Its `state` is one of:

| State | Meaning |
|---|---|
| `none` | The run is not open, or `emb run` started it |
| `live` | A process of the parent command runs |
| `lead` | The parent flow is `stopped` for the lead and lists the run |
| `resume` | The parent flow or panel lists the run and can run again, and no process of it runs |
| `orphaned` | No running or resumable parent holds the run |
| `unknown` | The parent flow or panel record exists and cannot be read |

A gap check, and a parent with no id, holds its run only while the process
that started it runs, compared by process id and start time. A flow lists
a run as a task's `writer_run` or `reviewer_run`, or as the `run` or
`preparation_run` of a task's pending `answer_effect`. A panel lists the
`run` of each member that is `pending`, `starting`, `running`, `stalled`,
`timed out` or `interrupted`. A process of a flow or panel runs when the
process that started the run runs, or when the parent's lifetime lock is
held, read from `/proc/locks` without opening the lock. A `done` flow or
panel resumes nothing. A missing parent record, or an invalid parent id,
falls back to the starting-process check.

`parent_state` also holds `wait`, `next` and `error`, each a string or
null. `wait` is `waiting for the lead's answer to flow <id>` for `lead`,
and `waiting for flow <id> to resume (<status> <age> ago)` or
`waiting for panel <id> to recover (<status> <age> ago)` for `resume`.
The age counts from the parent's `ended_at`; a parent without one says
`last updated <age> ago`, counted from `updated_at`. An age is whole
minutes (at least 1) under an hour, whole hours under 48 hours, and whole
days after that. `next` is `emb flow --resume <id>` or
`emb panel --recover <id>` for `resume`, and `emb <command> --status <id>`
for `unknown`. `error` is the read failure for `unknown`.

`orphaned` is true when `parent_state.state` is `orphaned`. Each orphaned
run prints
`WARNING: run <id> is orphaned: emb <command> [<parent id>] ended without collecting it`
and `next: emb run --recover <id>, then emb run --close <id>` on standard
error. A run with a `wait` prints `WARNING: run <id> is <wait>`, and its
text status shows `<wait>` in place of `status`. A run whose parent is
`unknown` prints
`WARNING: run <id>: cannot read its parent <command> <id>: <error>`.
Either then prints `next: <next>` when `next` is not null; neither prints
the recover-and-close line. JSON retains the run's recorded `status`.
Derived fields remain `step: parent` and `next: null`; the parent lines
are separate. A run started by `emb run` has no parent and is never
orphaned.

`turns` has one entry for every recorded turn number, oldest first, read
from `turn-<n>.outcome.json`:

| Field | Type | Value |
|---|---|---|
| `turn` | integer | The turn number, starting at 1 |
| `exit` | integer or null | The final exit code after commit handling; null while unfinished or absent from an older record |
| `state` | string or null | `done` or `failed`; null before the engine result is collected |
| `reason` | string or null | The engine result's reason |
| `provider_error` | boolean or null | Whether the engine reported a provider limit or outage |
| `provider_kind` | string or null | `capacity`, `usage_limit` or `outage`; null without a provider failure; omitted when absent from an older outcome |
| `attempts` | list of objects | Ordered attempts with delivery state, provider kind, result and seconds; omitted when absent from an older outcome |
| `retry_at`, `retry_clock` | number or null | Pending resend deadline and elapsed-time checkpoint in epoch seconds; omitted when absent from an older outcome |
| `waiting` | object | The provider wait of an open turn: `kind` (`capacity`, `usage_limit` or `outage`), `message` (the engine's words), `since` (epoch seconds) and `interrupted` (true once Ember has interrupted the turn for the wait, otherwise absent); present only while the wait is recorded |
| `signed_out` | boolean or null | Whether the engine reported a sign-in failure |
| `incomplete` | string or null | `provider error`, `sign-in failure`, `engine failure` or `no reply`; null for a complete reply |
| `seconds` | number or null | Elapsed seconds accumulated across collection and recovery; null when absent from an older record |
| `denied_paths` | list of objects or null | `{path, reason, allow_path}` entries from every attempt; `[]` when none were detected or the field is absent from an older outcome; null for an unreadable outcome |

Each turn has one result, written as unfinished when collection starts and
completed after commit handling with the final exit code. Recovery updates
that same result and accumulates its seconds. An outcome recorded without
`exit` or `seconds` returns null for those fields. A missing, unreadable or
malformed outcome file leaves its numbered entry with all other fields
null; other turns are unaffected. `emb run --status <run>` prints a
per-file `WARNING: <run>: <file error>` on standard error, such as
`WARNING: <run>: cannot read <path>: <error>`. Without a run id, text and
JSON status print one counted warning on standard error:
`WARNING: <n> runs have a turn result that cannot be read; emb run --status <run> names the file`.
For one run it says `WARNING: 1 run has a turn result that cannot be read; emb run --status <run> names the file`.
A run with several broken outcomes counts once. No broken outcomes prints
no turn-result warning; valid outcomes with absent or null optional fields
do not count. Both JSON forms keep the numbered turn entries and null fields.

Count turn results from `turns`. `last_exit` and `last_reason` describe only
the latest turn or failure. A turn with `exit: 73` and
`provider_error: true` remains in `turns` after a later turn exits 0.
Null fields are unknown; they do not count as successful turns or as
evidence that no provider error occurred.

### Exit codes

| Code | Meaning | Line |
|---|---|---|
| 0 | Success | The derived next line when applicable (see Status) |
| 1 | Unexpected error, or the settings database cannot be read | `next: emb run --status`; for the database, `owner:` |
| 64 | Usage error, unanswerable menu row, switched-off engine or invalid claim | `next: emb run --help`, or `owner:` naming the setting |
| 65 | Not a git checkout | `next:` a start inside a checkout |
| 66 | Missing file or path | `next:` a start with existing paths |
| 69 | Engine, driver, `git` or `tmux` missing, engine not signed in, Codex does not trust the repository root (also with `--dry-run`), a sandboxed Codex start with fewer than 50,000 free inodes or less than 256 MiB free on `/tmp`, a sandbox conflict, a kept path inside Ember's hidden folders outside its own worktree, a worktree folder inside any Git working tree or the source repository's git folder, a switched-on sandbox without a working `bwrap`, or no usable runtime folder | `owner:` naming the fix |
| 70 | Worktree creation failed, or no main checkout or commit | `next: git -C <dir> worktree prune, then ...` |
| 71 | Engine or session failed, or OpenCode 2 message delivery is uncertain | `next: emb run --status <run>`, including an uncertain follow-up whose new turn stays `sent`; for other failed sends, `next: emb run --send <run> ...` |
| 72 | Session or window unavailable, or the run was closed | `next: emb run --status <run>`, or a new start |
| 73 | Capacity retries exhausted or disabled, usage limit or outage, including an engine that ended because it could not reach its provider | `next: emb run --send <run> ...` naming the kind; uncertain resend delivery asks the lead to inspect the session before sending again; for an engine that ended, `next: emb run --close <run>, then` a new start |
| 74 | Interrupted | `next: emb run --recover <run>`; a cancelled capacity resend collects the saved turn; uncertain delivery asks the lead to inspect the session before sending again; an interrupted send uses `next: emb run --send <run> ...` |
| 75 | Start refused because of the notice, Routing pool, effort, fallback or preparation retry; close refused while a turn runs or is collected but not committed; busy session; another command on the run; or a session holding messages Ember did not send | The `next:` line names the applicable preview, settings, or run status; `next: emb run --recover <run>` for an unfinished turn; for messages Ember did not send, `next: ask the owner ...` |
| 76 | Branch or `HEAD` moved; nothing committed | `next: git -C <worktree> log --oneline -3` |
| 77 | `git commit was refused`, or `git add failed` | `next: emb run --send <run> --message-file <file>` sends hook output with the correction for a refused commit; a failed `git add` points to `next: emb run --recover <run>` |
| 79 | Worktree preparation failed before a worker session started | Diagnostic names the log; `next:` gives a new start with the saved brief |
| 80 | The turn ended with no reply | `next: emb run --screen <run>, then emb run --send <run> ...` |
| 84 | A start, `--send` or `--recover` otherwise succeeded but ends with a pending owner wait | Each pending `owner:` line on standard error, once per invocation |
| 124 | Stall, or a turn that did not end within 30 seconds of the interrupt of its provider wait; the turn may still be running | `next: emb run --recover <run>` |

Exit 84 (`OWNER_WAIT`) also applies to `--recover` with nothing left to
collect when an owner wait remains. Other nonzero exits keep their codes
and take precedence. The turn's recorded result, including `last_exit` and
the turn result's `exit`, is unchanged. Internal run calls by flows, gap
checks and panels do not return 84.

These `emb run` exits also print the following exact report lines.
Placeholders name the run's branch or worktree. Other exits and variants
have no report line. Report lines are not translated or configurable.

| Exit and case | Report line |
|---|---|
| 69, no turn started | `report: no worker started; do not retry the start or start another engine before the owner answers` |
| 73, `capacity` | `report: capacity; automatic retries have stopped; offer only a retry with the same model and effort once capacity returns; offer no other model, engine, subagent or work by the lead` |
| 73, `capacity`, `provider.capacity_retries` is `0` | `report: capacity; automatic retries are off; offer only a retry with the same model and effort once capacity returns; offer no other model, engine, subagent or work by the lead` |
| 73, `outage` | `report: outage; offer only a retry with the same model and effort once it clears; offer no other model, engine, subagent or work by the lead` |
| 73, `usage_limit` | `report: usage_limit; a retry on the same worker needs no question; another worker or model needs the owner's answer; OpenCode may be offered` |
| 73, `usage_limit`, an `owner:` line waits for an answer | `report: usage_limit; wait for the answer to the owner: line before a retry; another worker or model needs the owner's answer; OpenCode may be offered` |
| 73, a fallback entry applies | `report: fallback; the owner's fallback list names the worker of the next: line; run that line without a question; tell the owner which model failed, with which error, which model runs now and, when a WARNING: line says it, until when the failed model is held` |
| 73, a fallback entry applies, an `owner:` line waits for an answer | `report: fallback; wait for the answer to the owner: line and start no worker before it; tell the owner which model failed, with which error and, when a WARNING: line says it, until when the failed model is held; once the answer is recorded, check emb run --status <run> for the next step` |
| 73, an engine that ended | `report: outage; the engine ended; offer only a new run with the same model and effort once it clears; offer no other model, engine, subagent or work by the lead` |
| 73 or 74, `uncertain` | `report: retry delivery is uncertain; do not send again before inspecting the session; then offer only a retry with the same model and effort; offer no other model, engine, subagent or work by the lead` |
| 74, default, `retry` or `complete`, editing run | `report: interrupted; partial edits may be committed on <branch>` |
| 76 | `report: branch or HEAD moved; nothing committed; recover only when the branch and HEAD are as recorded, otherwise leave the work to the owner` |
| 77, default (commit refused) | `report: the commit hook refused; the work is uncommitted in <worktree>` |
| 80 | `report: the turn ended with no reply` |

A sign-in failure during a turn prints its exit-69 owner line without the
no-worker-started report. Exit 74's `starting` and `send` variants print
no report; `uncertain` prints only the uncertain-delivery line. Read-only
runs omit the interrupted-partial-edits line. Exit 77's `add` variant
prints no report. These run report lines come from `emb run`, including
status, rather than from internal worker calls by other Ember commands.

### Provider errors and capacity retries

Provider errors have a `provider_kind`: `capacity`, `usage_limit` or
`outage`. Codex recognizes "Selected model is at capacity" as `capacity`
and "You've hit your usage limit" as `usage_limit`, ignoring case and
accepting curly apostrophes. Its other provider errors are `outage`.
Claude and both OpenCode drivers record provider errors as `outage`.
Sign-in failures are separate from provider errors.

On `capacity`, Ember resends the same turn with the same prompt, model and
effort after `provider.capacity_wait` seconds, up to
`provider.capacity_retries` times. The defaults are two resends, 30 seconds
apart; zero retries ends the turn at once. Before each retry, standard
error prints:

```text
WARNING: <engine> <model> at capacity; retry <n> of <max> in <secs>s
```

Success after a retry ends at exit 0. Exhausted capacity retries,
`usage_limit` and `outage` end at exit 73; the latter two are not retried.
The `next:` line names the kind. A run reads both settings once at start
and saves them for every turn and recovery. Changes apply to runs started
after the change.

The ordered `attempts` list in the turn outcome records each attempt's
`id`, `sent`, `sending`, `provider_kind`, `result` (`done`, `failed` or null)
and `seconds`. The retry budget and pending attempt are saved before a
resend. Recovery keeps that budget, observes a confirmed delivery and
continues a pending wait. When delivery cannot be confirmed, it stops
with a `next:` line to inspect the session and ask the lead before sending
again. `--interrupt` cancels a pending resend. Edits from earlier attempts
stay in the worktree; the turn commits once after its last attempt.
Uncertain delivery leaves edits uncommitted. Turn seconds include waits;
attempt seconds do not. Both totals persist across recovery.

### Provider holds and fallback models

A run that ends with a provider error at exit 73 starts a hold. `capacity`
holds the run's model. `usage_limit` and `outage` hold the run's engine. A
hold lasts `provider.hold_minutes` minutes; `0` records none. The holds of
the machine are in `provider-holds.json` in the state folder, replaced
atomically under `provider-holds.lock`. The run prints
`WARNING: <engine>[ <model>] is held after <kind> until <HH:MM>`. A
successful turn ends the holds of its model and of its engine. An
uncertain capacity resend starts no hold. A start that exits 73 before its
brief was taken starts an `outage` hold on its engine.

`provider.fallback` names the workers that take over, in order. The entry
that applies is the first one whose row is `set` under the engines' cached
connection states, that is not held, and that is not a worker that failed
on the job. Entries on the engine of a worker that failed with
`usage_limit` or `outage` are passed over too. The effort comes from the
entry's shortlist. The workers that failed on the job are the failed run
and the runs reached from it through `fallback_from`.

A start whose worker is held starts on the entry that applies and prints
`WARNING: <engine>[ <model>] is held after <kind> until <HH:MM>; starting <engine> <model> from the fallback list`.
With no entry that applies it starts on the held worker. A panel member
starts as named. A fresh flow reviewer uses the applicable fallback and
keeps the recorded writer commit. A start with `--fallback-from` counts
the workers of that run and of the runs it replaced as failed. When a hold
ends, the next start uses the first choice again. Ember starts no run of
its own to test the hold.

When an entry applies at exit 73 of a run's first turn, or of a start
whose brief was not taken, the `next:` line is
`next: emb run --close <run>, then emb run --engine <engine> --model <model> ...`
with the saved brief, `--fallback-from <run>`, the run's read paths,
trailers and claim, and `--read-only` for a read-only run. An editing run
that has commits or continues another run adds `--continue-run <run>`. The
`report:` line tells the lead to run that line without a question and to
tell the owner which model failed and which runs now. While an `owner:`
line waits for an answer, no `next:` line is printed, and the `report:`
line says to wait for that answer. An uncertain resend,
a later turn, and a run that a flow, a panel or a gap check started keep
the lines of their own exit. The run's `last_variant` keeps the failure's
own variant; `emb run --status` prints the fallback lines for an open
failed run while the list holds an entry that applies. The fallback start
checks its source run, claim, checkout, role, saved brief and continuation.
It verifies the current applicable fallback before creating the run and
again after preparation, before starting the session. A removed or changed
fallback refuses with exit 75.

`--continue-run RUN` cuts the new run's branch and worktree from the tip of
`RUN`'s branch and keeps `RUN`'s base branch. It appends a section
`## Work already done` to the brief, which names the earlier run and the
`git log` and `git diff` commands that show its work from the base of the
first run of the chain. A brief that already ends with that section gets
it replaced. It exits 64 for a read-only start, an unknown run, a
read-only `RUN` or a run of another repository. A run that continues
another run and made no commit is verified and merged from the tip it was
cut from, and its `--expect-files` count starts at the base of the first
run of the chain.

### Provider waits in an open turn

An engine can keep a turn open while it retries a request the provider
refused or dropped. The turn's record then holds no error. A driver reports
such a wait from the session's screen, with a `provider_kind` and the
engine's message. The Codex driver reads Codex's status line
`Reconnecting... <n>/<m> (<time> • esc to interrupt)`. The line counts only
directly above the live composer, the pane's last line that starts with
`›`, with one mark in its first column. The driver classifies the message
on the line under it by the same texts as a provider error; a status line
without a message is `outage`. The Claude
and OpenCode drivers report no wait.

While a command waits for a turn, it applies these rules to a wait:

- At each new wait or new message it prints
  `WARNING: <engine> <model> waits for the provider (<kind>): <message>`
  on standard error and saves the wait as `waiting` in the turn outcome,
  with the kind as the open attempt's `provider_kind`. When the wait ends
  and the turn goes on, both are cleared. A command that starts to wait
  for a turn clears a wait that an earlier command saved and that the
  screen no longer shows.
- A `capacity` wait ends the turn at once. Ember interrupts the turn and
  treats it as a `capacity` error: it resends within the limits above, or
  ends at exit 73.
- Any other wait ends the turn once it has lasted the `--stall` minutes
  without a break. Ember interrupts the turn, and it ends at exit 73 with
  the wait's kind.
- The reason of a turn ended this way is
  `<engine> waited for the provider: <message>`. A turn that fails by
  itself or replies before the interrupt reaches it keeps its own result.
- A turn that has not ended 30 seconds after the interrupt stops the
  command with exit 124 and
  `turn <n> of <run> did not end when interrupted during a provider wait; the session is left running`.
- The interrupt is saved with the wait before it is sent, and the saved
  wait stays until the resend is recorded or the turn is completed. When
  the command stops in between, `--recover` ends the turn by the same rule
  if the turn ends within 30 seconds of its start; otherwise it takes up a
  wait the screen still shows as a new one.
- `emb run --interrupt` during a saved `capacity` wait also cancels the
  resend.

The screen that the stall count compares has the timer of this status line
removed, so the time of a wait is not a screen change.

`emb run --status` prints
`WARNING: run <run> waits for the provider (<kind>): <message>` for each
running run whose open turn has a saved wait. The saved wait of a command
that was killed stays until the next command that waits for the turn.

### Engine drivers

| | Codex | OpenCode | Claude |
|---|---|---|---|
| Starts | Codex's interactive session in the pane: `codex -C <worktree> -m <model> -c check_for_update_on_startup=false [-c model_reasoning_effort=<effort>] [tier option] -a never --search`, with Ember's permission profile in `-c` options, or `--sandbox danger-full-access` when the sandbox is off | OpenCode's interactive view in the pane, with its built-in server on a free port of `127.0.0.1` protected by a password, the stored model id passed unchanged to `--model` and the agent `ember-worker`, inside `bwrap` when the sandbox is on | A program of Ember's in the pane that runs one `claude -p --output-format stream-json` per turn in the worktree, inside `bwrap` when the sandbox is on, and shows its progress; the program itself runs outside the sandbox |
| Brief | Pasted once Codex's composer shows `? for shortcuts` | Sent through the server's session API once the server answers and the view has drawn its screen | Written as turn 1's request before the pane starts; given to the CLI on standard input |
| Turn end and reply | Read from Codex's rollout file: `task_complete` with its last message, or `turn_aborted`; an `error` event during the turn fails it; a retry inside the open turn is read from the screen as a provider wait | Read from the session status and messages: the turn's last assistant message, once the session is idle; its text parts are the reply | The CLI's exit; the reply is the assistant text after the turn's last tool result |
| Later messages | Pasted | Sent through the session API | A new `claude -p` that resumes the previous turn's CLI session |
| Read-only run | Ember's profile extends Codex's `:workspace` profile for the writable detached worktree; legacy source checkouts use `:read-only` | The agent may not edit, write or patch files or reach folders outside the checkout other than the folders of its read paths; the detached worktree is mounted writable | The tools are `Read`, `Glob` and `Grep`, plus limited `Bash` for detached runs inside `bubblewrap` as described below; the detached worktree is mounted writable |
| Sandbox provider | `codex` | `bubblewrap` | `bubblewrap` |
| `--interrupt` | Presses Escape in the session | Aborts the turn through the session API | Sends `SIGINT` to the process group of the turn's CLI, as Ctrl+C in the pane does; the program takes the next turn |
| Messages Ember did not send | Each `user_message` in the rollout that does not match, in order, a message Ember pasted | Each user message whose id Ember did not send | None; the pane takes no typed messages |

Codex receives `-c features.fast_mode=false` for Standard and
`-c service_tier="fast"` for Fast. A run record without `speed` supplies
neither option.

Codex rollout discovery matches the run id in the first line of a user
message. It accepts both `Brief from the lead for Ember run <id>.` and
the earlier `Brief from Claude, the lead, for Ember run <id>.`.

OpenCode requests zero data retention through OpenRouter's provider options
only for `openrouter/` models. Other integrations receive no OpenRouter
options. The driver's payment-error note names the serving integration:
`(<Integration> credit is exhausted)`. The name comes from the model list's
integration metadata, with the integration id as fallback.

Both OpenCode drivers allow file reads, including `*.env` and `*.env.*`.
OpenCode 1 sets `read: allow`; OpenCode 2 sets ordered `read` allow rules
for `*`, `*.env` and `*.env.*` after OpenCode's defaults, with the last
matching rule winning. Both drivers deny the `ember` lead skill to their
worker agent. An OpenCode worker asks the owner nothing in its window.
Reading is limited by the sandbox, the read paths and
`external_directory`.

The OpenCode column describes OpenCode 1. When `opencode --version` reports
version 2 or later (`opencode v2.2.5`), Ember uses its OpenCode 2 driver. The
pane runs, inside the same sandbox, a shell script that starts a private
`opencode serve --hostname 127.0.0.1 --port <free port>` protected by
`OPENCODE_SERVER_PASSWORD`, waits with `python3` until Ember's session
answers, then runs `opencode --server <url> --session <id>`. Ember chooses
the session id (`ses_` and 26 hex characters) and, once the server answers,
creates the session through `/api/session` with the agent `ember-worker`
and the model as `{id, providerID, variant: <effort>}`, splitting the full
model id at its first slash into `providerID` and `id`. Messages
go to `/api/session/<id>/prompt`; a turn has ended when the session is not in
`/api/session/active` and an `idle` message follows Ember's message, with
outcome `succeeded` (the reply is the newest assistant text) or `failed`
(the reason is its error message). `--interrupt` posts
`/api/session/<id>/interrupt`. The agent's permissions deny `question` and
Ember's denied git commands for `shell`; a read-only run denies `edit` and
allows `external_directory` only for the folders of its read paths. The
sandbox keeps the folder of the `opencode` executable, which the script
starts. OpenCode 2 keeps its credentials in its own store; the sign-in check
runs `opencode auth list --standalone`, so it never starts OpenCode 2's
shared background service.

Every OpenCode 2 prompt POST has a 120-second timeout, including the first
message, follow-ups and capacity resends. Status requests keep their
2-second timeout. Ember records the message id before sending. If the
prompt request times out, a separate delivery check searches the session's
message history for that id for up to 10 seconds. Finding it continues the
turn. An absent id or unreadable history reports uncertain delivery without
automatically resending. A missing recorded message id is not inferred.
When a start is declared failed, Ember stops its OpenCode server and client
and retains the run record and worktree. `emb run --close` and
`emb panel --close` can then close the failed start without `--force`.

Claude's turns use `--restricted`, `--safe-mode` and `--strict-mcp-config`;
the run's read paths are added with `--add-dir` and edits to them are
refused. While a tool call or a model message runs, Claude's pane prints a
line such as `· running Bash for 3 min` at least once a minute.

A read-only Claude CLI run gets `Bash` only when its worktree is detached
and its recorded sandbox is `bubblewrap`. This includes task and
whole-flow reviewers, gap check reviewers, panel members and
`emb run --read-only` when those conditions hold. Legacy runs using the
source checkout and runs with the sandbox off keep only `Read`, `Glob`
and `Grep`.

The shell allows these command prefixes with arguments:

- `git diff`, `git log`, `git show`, `git status`, `git blame`, `git grep`,
  `git ls-files`, `git rev-parse`;
- `make check`, `make test`;
- `pytest`, `uv run pytest`.

`--tools` includes `Bash`; `--allowedTools` contains the read tools and
one `Bash(<command>:*)` rule per listed prefix. Other commands have no
allow rule, including `git -C <dir> ...`. Claude Code checks the commands
of a compound shell command separately. Permission prompts are disabled.
Claude Code runs its own read-only commands, such as `ls`, `cat` and
`echo`, without an allow rule. Commands that create or change a file,
such as `touch`, are refused.
The git write verbs remain refused as for editing runs: `add`, `commit`,
`push`, `merge`, `rebase`, `reset`, `checkout`, `switch`, `branch`,
`cherry-pick`, `tag`, `stash`, `restore`, `rm`, `mv`, `am`, `apply`, `pull`
and `fetch`.

Arguments after an allowed prefix are not filtered. This includes git
`--output`, `git grep -O` and `--open-files-in-pager`, make `-f`, `--file`,
`-C`, `--eval` and `NAME=value` arguments, and pytest `--junitxml`,
`--basetemp` and `-p`. Commands run inside Ember's sandbox in the writable
detached worktree; the read-only change warnings still apply.

For read-only turns, Ember sets `PYTHONDONTWRITEBYTECODE=1`, appends
`-p no:cacheprovider` to `PYTEST_ADDOPTS`, and sets `RUFF_CACHE_DIR` to
`$XDG_CACHE_HOME/ember/worker/claude/<run>/ruff`, outside the worktree.
It sets `UV_FROZEN=1` and leaves uv's project environment location
unchanged. These values travel with each turn's request to the Claude
host. Editing runs keep their existing tools and environment.

## `emb gapcheck`

Reviews a plan for undefined or contradictory behaviour in one read-only
`emb run` run. The run's folder keeps its record, brief and reply. After a
successful turn the command reads the reply and closes the run without
`--force`. A refused or failed close leaves it open and prints a warning.
The command creates and finishes no claim; `--claim` passes an existing
claim to the run.

### Options

| Option | Does |
|---|---|
| `--plan FILE` | Required except with `--answer`: the plan to review; an empty or blank file exits 64 |
| `--dir DIR` | A folder in the checkout; defaults to the current folder. The run reads its own detached worktree at that checkout's `HEAD` |
| `--engine ENGINE` | Use `codex`, `opencode` or `claude`; otherwise use the `gapcheck.reviewer` row |
| `--model MODEL` | Use this model, whether or not shortlisted; requires `--engine` |
| `--effort EFFORT` | Use this effort; requires `--engine` |
| `--claim ID` | Read choices with this claim and pass it to the run |
| `--read PATH` | Add a readable path to the run; repeatable; an empty or whitespace-only UTF-8 file exits 64. Also accepted with `--brief`, where it covers citations and lists sources. Citations in the plan that none of the plan's `read` paths, these options or the `sandbox.read` setting supply are warned about on standard error |
| `--window` | Open a terminal window on the run's session |
| `--stall MINUTES` | Stop waiting after this many minutes without a screen change; default 10 |
| `--json` | Print the result as JSON |
| `--brief` | Print the brief and start nothing; accepts `--dir` and `--read` |
| `--reply FILE` | Read a reply from another worker and start nothing; accepts `--json` |
| `--brief-file FILE` | Required with `--reply`: the saved brief printed by `--brief`, or the run's saved `brief.md` |
| `--previous FILE` | Read an earlier complete result; the reviewer gives a disposition for every active and settled gap and reviews the changes since that result |
| `--confirmed` | Run the check although `gapcheck.when` skips the plan or leaves it to the owner |
| `--answer FILE` | Validate a result and record an answer on its active or settled gap |
| `--id GAP`, `--text ANSWER` | With `--answer`: one active or settled gap id and a nonblank answer; cannot be combined with `--take-defaults` |
| `--take-defaults ID[,ID...]` | With `--answer`: record each listed active unanswered gap's own default; repeatable |
| `--help` | Print the command's options |

`--brief` and `--reply` cannot be combined. Neither accepts `--engine`,
`--model`, `--effort`, `--claim`, `--window` or `--stall`.
`--brief` accepts `--read` but no `--json`; `--reply` accepts neither
`--read` nor `--dir`. `--previous`
works on the direct run, on `--brief` and on `--reply`.

Every review brief contains a `Checked plan SHA-256:` line hashing the
plan text. `--reply` requires `--brief-file` and checks its hash against
the current plan. A missing or unreadable brief, a missing or duplicate
hash line, or a mismatch exits 64 with a `next:` line to run `--brief`
again. `--brief-file` without `--reply` is a usage error. Changing the
plan invalidates its saved brief for `--reply`.

For a flow plan, `--plan` supplies its own `read` paths; repeatable `--read`
options add to them. A JSON object with `dir` and `tasks` also supplies a
valid `read` list when other flow fields fail validation. Other plans
supply no read paths. Plan paths come first, then option paths. Paths are
made absolute, existing parent directories are resolved, and duplicates
are removed by resolved identity, keeping the first occurrence's filename.
This one list supplies the run's read grants, citation coverage, brief
sources and empty-file checks, including with `--brief`.

After option validation and the empty-plan check, each path in this list
that is a regular file (following symlinks) is read as UTF-8. Empty or
whitespace-only text (`str.strip()`) exits 64 before reading the previous
result or applying the skip or ask decision, including with `--brief`.
Standard error prints `emb gapcheck: the read file <path> is empty` for
each empty file in the combined path order, then one
`next: emb gapcheck --help`.
`--reply --read` is refused by option validation before this check;
`--answer` does not perform it. The check skips folders and their contents,
FIFOs, devices, missing paths and files that cannot be read or decoded.
Other path checks still apply. It does not check `sandbox.read` paths.

`--answer` requires either `--id` and `--text`, or `--take-defaults`, accepts
`--json`, and accepts no other mode or run options. It starts no run and
reads no settings. With `--json`, standard output holds the updated result.
It reloads and validates the result under an adjacent `<result>.lock` and
updates it atomically. The lock file remains in place.

The single-answer form accepts active and settled gaps and can overwrite
an existing answer. Closed and unknown ids are refused. Without `--json`,
it prints `recorded answer for <id> in <path>` on standard error.

`--take-defaults` accepts comma-separated ids, repeated options, or both,
with every id listed explicitly; there is no `all`. It records
`Default taken: <default>` using each gap's own default. The whole batch is
validated under the result lock before writing. An unknown, duplicate,
settled or already answered id refuses with exit 64 and leaves the result
unchanged. Without `--json`, it prints `recorded answers for <ids> in
<path>` on standard error. The lead checks each default's factual premise
before recording it, as `skill/references/gap-check.md` describes.

After these input checks, `gapcheck.when` decides the plan unless
`--confirmed` is given (with `--reply` it is not applied). A plan it skips
(`off`, or fewer steps than its number) starts no run: the command prints
`gap check skipped: <reason>`, or JSON `{"plan", "status": "skipped",
"reason"}`, and exits 0. With `ask` it prints the same with status `ask`,
adds `owner: ask whether to run a gap check on this plan; to run it: …
--confirmed` on standard error and exits 0. With `--brief`, either line
goes to standard error and no brief is printed. A checked plan's result
has `status` `run`, `ask` (the `gapcheck.ask` value) and, on every gap,
`ask_owner`: whether its harm is at or above `gapcheck.ask`. Without
readable settings every gap has `ask_owner` true and `ask` is `all`. In
text, a gap whose default is taken reads `<harm> (default taken): …`.

Without `--model`, the `gapcheck.reviewer` row must be `set` (while `same`,
the `single.reviewer` row); its model and effort are the run's. When
`--engine` is given it must match the row. A Claude row that runs as a subagent exits
64 with the `--brief` and `--reply` route. With `--engine` and `--model`,
the row may be `ask` or `auto`. The lead applies the policy to the plan
before supplying these options. The run checks that the engine is on and connected
and that its driver accepts the effort. A `gone` or `unknown` claim stops
before the reviewer row is inspected.

Checkout discovery and the run share an environment without `GIT_DIR`,
`GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`,
`GIT_NAMESPACE` or `GIT_PREFIX`.

The brief contains the whole plan with line numbers and tells the reviewer
to read the repository in its own working folder, without naming the source
checkout path. Uncommitted plan text is included in the brief; repository
files come from the detached worktree's commit. A successful close removes
the clean detached worktree. Its temporary brief file is
`$XDG_RUNTIME_DIR/ember/gapcheck-<pid>-<6 hex>.md`, mode 600, with the usual
Ember runtime fallback. It is removed after the start returns or fails;
the run keeps its own copy as `brief.md`.

The brief asks the reviewer to search for tests and callers outside each
task's declared files that reference what it changes, and to name one in a
gap when the task's change breaks it.
It asks for a gap only where the reviewer can state a case in which a
writer who follows the plan produces a wrong result or cannot finish, two
tasks change the same thing, or a test or caller outside a task's declared
files breaks, and for an empty list for a step with no such case. A
missing failure model is a gap of step 1 whatever that rule says.

On every route, Ember also parses the document with the flow plan parser.
A valid flow plan's brief includes `How this flow runs`, with the planner's
computed waves, overlap serialization including folder prefixes, isolated
task worktrees merging into the flow branch, and the plan check command
after each wave, or a statement that the plan has no check. It states that
waves assume full merges and are not dependencies: a later task sharing a
stopped task's file can run without its change, so a needed result still
requires `after`. It asks for ordering gaps only when a needed direction
is missing or wrong, and for shared-file overlap gaps when the shared
edits can be separated from the tasks' own checks, even if waves serialize
them. Other documents, including Workflow plans, receive no flow execution
section. A JSON object with both `dir` and `tasks` that fails flow validation
prints `WARNING: invalid flow plan: <problem>` for each problem and keeps
the generic review.

The reviewer's worktree runs the repository's `worktree.prepare` command
before its session, as described under `emb run`. Preparation failure
keeps the record and worktree, exits 79, names the log and prints a `next:`
line with the original gap check invocation. `--brief` and `--reply`
create no worktree and run no preparation.

### Plan steps

The gap check tries these splits in order:

1. A JSON object with a non-empty `tasks` array of objects gives one step
   per task. Its title is `task <id>: <summary>` when `id` is a string,
   otherwise `task <n>: <summary>`. The summary is the task's `task` value
   on one line; an empty summary leaves just `task <id>` or `task <n>`.
2. Two or more unindented numbered items (`1.` or `1)`, followed by
   whitespace and text) give one step per item.
3. Otherwise, sections at the shallowest heading level that occurs at
   least twice give one step per section. Headings start at the left margin
   with one to six `#` characters, whitespace and text. A section ends
   before the next heading of the same or a shallower level.
4. Otherwise, the whole file is one step titled `the whole plan`, with
   lines 1 to the line count (at least 1).

Numbered items and headings inside code fences are ignored. A fence starts
with three backticks or three tildes, with up to three spaces of indentation;
only the same marker closes it. Trailing blank lines are removed from
numbered-item and heading ranges. Each step has a consecutive number
starting at 1 and a one-line title cut to 100 characters in total. JSON
tasks have no line range; other ranges are one-based and inclusive. An
empty or blank file splits as a whole-file step; the command refuses it.

A JSON object has a failure model when its `failure_model` value is a
nonblank string, including when its tasks do not provide the step split.
A Markdown plan has one when a heading outside code fences contains
`failure model`, without regard to case. Body text alone does not count.
The brief asks the reviewer to report a missing failure model as the first
gap of step 1, with harm `high`.
For each high gap, it asks for the underlying cause and the other places
it affects in `why`, using the existing text fields.

### Reply

The reply schema is packaged as `ember/data/gapcheck-reply.schema.json`:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "ember/gapcheck-reply/1",
  "title": "Gap check reply",
  "description": "A read-only review of a plan, with one entry per step and a list of undefined or contradictory behaviours. A step with no gaps has an empty gaps list.",
  "type": "object",
  "additionalProperties": false,
  "required": ["steps"],
  "properties": {
    "steps": {
      "type": "array",
      "items": {"$ref": "#/$defs/step"}
    },
    "dispositions": {
      "type": "array",
      "items": {"$ref": "#/$defs/disposition"},
      "description": "With --previous, one entry for every active and settled earlier gap; closed history needs no entry."
    }
  },
  "$defs": {
    "step": {
      "type": "object",
      "additionalProperties": false,
      "required": ["step", "gaps"],
      "properties": {
        "step": {"type": "integer", "minimum": 1},
        "gaps": {
          "type": "array",
          "items": {"$ref": "#/$defs/gap"}
        }
      }
    },
    "gap": {
      "type": "object",
      "additionalProperties": false,
      "required": ["gap", "harm", "why", "default"],
      "properties": {
        "gap": {"type": "string", "minLength": 1},
        "harm": {"type": "string", "minLength": 1, "enum": ["high", "medium", "low"]},
        "why": {"type": "string", "minLength": 1},
        "default": {"type": "string", "minLength": 1},
        "earlier": {"type": "string", "minLength": 1, "description": "The id of the earlier gap this gap repeats or whose answer the plan change invalidates; left out for a new gap."}
      }
    },
    "disposition": {
      "type": "object",
      "additionalProperties": false,
      "required": ["id", "status", "reason"],
      "properties": {
        "id": {"type": "string", "minLength": 1, "pattern": "^g[1-9][0-9]*$"},
        "status": {"enum": ["settled", "reopened", "closed"]},
        "reason": {"type": "string", "minLength": 1}
      }
    }
  }
}
```

Each step entry names its step number and a list of gaps. Empty gap lists
and an empty `steps` list are valid for the schema. Every expected step
must still have a valid entry. Strings must contain at least one character;
whitespace counts as a character. Step numbers must be integers at least
1; JSON numbers such as `1.0` count as integers, and booleans do not.
No object may have keys beyond those in the schema. A gap's optional
`earlier` names the id of a gap in the `--previous` result that it repeats
or whose answer the plan change invalidates.

The reader tries the whole reply as JSON, then the last backtick code block
(unlabelled or labelled `json`), then the span from the
first `{` to the last `}`. The first candidate that parses as an object is
used. If it fails the schema, each independently valid step entry is kept;
an entry with an invalid gap is discarded in full.

Duplicate step entries are joined. Covered steps appear in plan order.
Gaps within each step and in `ranked` sort by `high`, `medium`, `low`,
keeping reply order within each harm. Each gap gets the id `g<n>`, numbered
in `steps` order from 1, or, with `--previous`, from the
previous result's `next_id`. Each result records the next unused number in
`next_id`, including when no new gaps are raised. `counts` counts only
gaps for known steps. `uncovered_steps` follows plan order; `unknown_steps`
lists unknown numbers once, in numeric order. Unknown steps are excluded from `steps`,
`ranked` and `counts`.

`parse_error` is null when the reply matches the schema and covers exactly
the expected steps and earlier-gap dispositions. Otherwise it uses these
message forms:

- `the reply is not a JSON object`
- `the reply does not match the schema at <path>: <message>`
- `the reply misses step <numbers>`
- `the reply names step <numbers>, which the plan does not have`
- `the run produced no reply` when a run has no reply file
- `the reply names earlier gap <ids>, which the previous result does not have as an active or settled gap`
- `the reply names earlier gap <ids>, but the check has no previous result`
- `the reply misses earlier gap <ids>`
- `<path>: unknown earlier id <id>`
- `<path>: duplicate disposition for <id>`
- `<path>: unanswered gap <id> cannot be settled`
- `reopened gap <id> needs exactly one new gap with earlier set to <id>`
- `gap <id> is <status> but a new gap names it as earlier`

A schema path starts at `$`, with fields and zero-based array indices,
for example `$.steps[2].gaps[0].harm`. Schema messages are `expected an
object`, `missing required key '<key>'`, `unexpected key '<key>'`,
`expected an array`, `expected an integer`, `expected an integer at least
1`, `expected a string`, `expected a non-empty string`, or `expected one
of high, medium, low` (or `settled, reopened, closed` for a disposition).
The first schema error is reported: object type,
required keys in schema order, extra keys in alphabetical order, then
fields and list entries in order. Step and gap fields follow their schema
order. Schema, missing-step, unknown-step and earlier-gap problems are joined
with `; ` in that order; number and id lists use `, `. A reply with no JSON object
reports only that error and leaves every step uncovered.

### Earlier results

`--previous FILE` reads an earlier complete `--json` result. The packaged
`ember/data/gapcheck-result.schema.json` defines the result. Validation checks
required fields, rejects unknown fields and checks that ids are unique
across `steps`, `settled` and `closed`, `ranked` refers to every active gap
once with its step and harm, `counts` counts active gaps, and `next_id`
exceeds every stored or referenced id. Incomplete checks cannot be reused
as gap-check history; `emb flow --dry-run --previous` can compare them.

A checked plan's result, including one collected with `--reply` or an
incomplete check, has `schema_version: 3` and a `checked_plan` snapshot with
`version: 1`. A `kind: flow` snapshot saves tasks in plan order with their `id`,
`subject`, `task`, `review`, `files` and `after`, plus the plan's `context`
and `failure_model`. Other plans save `kind: document` and their original
`text`; these are not flow structural baselines. Older results without a
saved plan still load. On the `--reply` route the verified brief hash ties
the snapshot to the plan text the reviewer saw.

Record owner answers and defaults with:

```bash
emb gapcheck --answer <result> --id <gap id> --text '<answer>'
emb gapcheck --answer <result> --take-defaults g1,g3 --take-defaults g5
```

An answer is stored once on its gap in `steps` or `settled`; `ranked` holds
only id, step and harm. Missing or null `answer` means unanswered. Results
without ids or answers are accepted: ids are assigned in file order and
missing answers remain unanswered. Legacy `ranked` copies must match
`steps`. Newly printed results use the id-reference shape.

The brief lists active and settled earlier gaps with their ids, original
step numbers and titles, gap text and answers, or `Unanswered.`. Answers
are identified context, not attached to new gaps by position or step.
With `--previous`, the reply supplies a `dispositions` entry
`{id, status, reason}` for every active and settled earlier gap:

- `settled`: the gap has an answer that remains valid. No new gap names it.
- `reopened`: the concern remains open or the change invalidates its answer.
  Exactly one new gap names its id in `earlier` and explains what reopens it.
- `closed`: the concern no longer applies. The reason is kept with the gap.

An unanswered gap must be reopened or closed. Missing, duplicate or unknown
dispositions and invalid reopened links leave the check incomplete (exit
81). Coverage of every current plan step remains required. Without
`--previous`, the brief asks for neither `earlier` nor `dispositions`.

With `--previous`, the brief also holds `## Changes since the earlier
check`, built from the plan saved in the earlier result. It lists, for a
flow plan, the added and removed lines of `context`, `failure_model` and of
each task's `subject`, `task` and `review`, each task's added and removed
`files` and `after`, added and removed tasks, and the earlier and current
waves when they differ; for another plan, a line diff of its text with
line numbers. A flow plan's `check`, `writer_check`, `read` and `dir` are
not saved in a result and are not compared; the brief says they are
outside the repeat. The brief asks for a new gap only when it
arises from a listed change, and for a plan with no listed change only to
reopen an earlier gap. On a repeat it asks for the missing-failure-model
gap only when no earlier gap names it, and for the search for outside
tests and callers only for the listed changes. The section is left out
when the earlier result holds no saved plan or a saved plan of another
kind. An incomplete earlier result is refused with exit 65.

Settled gaps carry into `settled` in each later result; closed gaps carry
with their reasons in `closed`. Neither is counted as active. Closed history
needs no disposition. A closed concern that matters again is raised as a
new gap without `earlier`.

When the earlier result's `plan` differs from the current plan path, Ember
prints a `WARNING:` naming both. The new result records `plan` and
`previous_plan`. The skill saves results as `gapcheck-<plan stem>-<n>.json`.

### Output

The default text has a block for each covered step:

```text
step 1: <title>
  g3 high: <gap>
    why: <reason>
    default: <proposed behaviour>
    earlier: g1, answered: <answer>
step 2: <title>
  no gaps
settled from <previous file>:
  g2 medium, earlier step 2: <gap>
    answer: <answer>
counts: high 1, medium 0, low 0
uncovered steps: none
unknown steps: none
```

The `earlier:` line appears for a gap that names an earlier gap, with
`unanswered` when that gap has no answer. The `settled from` block appears
with `--previous`, and reads `  none` when nothing is settled. A nonempty
`closed` list prints a `closed gaps:` block with each id, gap and reason.

`--json` prints an object with these fields:

| Field | Value |
|---|---|
| `schema_version` | `3` |
| `checked_plan` | Versioned snapshot of the checked flow tasks, context and failure model, or the original non-flow plan text |
| `plan` | Absolute plan path |
| `plan_steps` | `tasks`, `numbered`, `headings` or `whole` |
| `failure_model` | Whether the plan has a failure model |
| `previous` | Absolute path of the `--previous` result, or null |
| `previous_plan` | Plan path recorded in the earlier result, or null |
| `next_id` | Next unused gap number; repeat checks continue from this number |
| `dispositions` | Earlier active and settled gap ids, each with `status` and `reason` |
| `reviewer` | `engine`, `model`, `effort`, `speed` (null when absent from the run) and `source`; values come from the run record, and `source` is `fallback` when the run was on a worker of the fallback list, `option` when `--engine` was given, otherwise `menu` |
| `run` | `id`, `reply` (absolute path of the reply the result was read from, or null), `exit` (the start's exit), `closed`, `close_error` (null or a reason) and `correction` (null, or the correction turn's `turn`, null when it did not start, and `exit`) |
| `steps` | Covered steps, each with `step`, `title` and `gaps`; each gap has `id`, `gap`, `harm`, `why`, `default`, `earlier` (an earlier gap id or null), `answer` (null until the lead records one) and `ask_owner` |
| `settled` | Earlier gaps with a `settled` disposition, their original step and title, gap fields and answer |
| `closed` | Closed history with original gap fields, step, title, answer if present, and closure reason |
| `status`, `ask` | `run`, and the applied owner-question threshold (`high`, `medium` or `all`) |
| `ranked` | Each gap's `id`, `step` and `harm`, ranked high, medium, low |
| `counts` | Gap counts for `high`, `medium` and `low`, including zero |
| `uncovered_steps` | Plan step numbers with no valid reply entry |
| `unknown_steps` | Reply step numbers absent from the plan |
| `parse_error` | Null, or the reply's validation or reading error |

For `--reply`, `reviewer` and `run` are null. Once a run id exists, a result
prints even when the run fails. Before a run starts, a failure prints no
result. A run with no reply reports `the run produced no reply` and every
step uncovered.

Standard error first receives all the run's messages, action lines and
warnings, including those from a successful run. Then come the gap check's
`emb gapcheck:` problem, warnings for a missing failure model or an open
run, and at most one action line from the gap check. A failed close prints
`WARNING: the run <id> stays open: <reason>; close it with emb run --close <id>`.
When no failure model is present, the warning is
`WARNING: the plan has no failure model; the check reports that as a gap of step 1`.

A non-zero run exit keeps the run open. Its follow-up names
`emb gapcheck --plan <plan> --reply <run folder>/turn-1.md --brief-file <run folder>/brief.md` only when the
reply file exists; otherwise it names a new gap check. An unreadable
existing reply exits 66. A successful turn with no reply file exits 81.

When a successful turn's reply has a `parse_error`, the check sends the
open reviewer session one correction turn before closing it. The message
is `Ember cannot read your reply: <parse_error>.`, followed by a request
for the whole JSON object again. The result is then read from the
correction turn's reply. A valid corrected reply closes the run and
exits 0. The `next:` lines of a successful correction turn are not
printed; the gap check prints its own action.

When the corrected reply is still invalid, or the correction turn could
not be sent or failed, the run stays open and the check exits 81 or the
correction turn's exit. Re-reading the same reply gives the same result,
so the action names a new turn of the open run, where `<n>` is the run's
current turn:
`next: emb run --send <run> --message-file <a message naming each problem>, then emb gapcheck --plan <plan> --reply <run folder>/turn-<n+1>.md --brief-file <run folder>/brief.md`.
After a correction turn that failed or was refused, the line starts
`next: once the run's lines above are settled, `. A correction turn still
waiting to be collected gives
`next: emb run --recover <run>, then emb gapcheck --plan <plan> --reply <run folder>/turn-<n>.md --brief-file <run folder>/brief.md`.
With `--json`, the `emb gapcheck` part ends with `--json`. When the
correction message cannot be written (exit 69), the run stays open,
`parse_error` holds the reply's problems and then the write error, and
`WARNING: the run <run> stays open for a correction; once that is fixed: <action>`
names the same action.

A reviewer run that a provider error ends at exit 73 is closed, and the
check is repeated on the entry of `provider.fallback` that applies, with
`WARNING: the gap check reviewer <engine> <model> failed (<kind>); starting <engine> <model> from the fallback list`
on standard error. With no entry that applies, with an uncertain resend,
or when the run cannot be closed, the run's exit 73 is the check's exit.

### Exit codes

| Code | Meaning | Line |
|---|---|---|
| 0 | The reply covers every step and earlier gap, the brief was printed, an answer was recorded, or settings skip or ask | A failed close prints a warning |
| 1 | Settings database or run record cannot be read, or checkout discovery times out | `owner: repair or remove the settings database the message names`, `next: emb run --status <run>` or a new check |
| 64 | Usage error, invalid default-answer batch, empty or whitespace-only plan or `--read` file, invalid claim, reviewer row not `set`, Claude subagent row, missing or unreadable reply brief, missing or mismatched plan hash, or a run start check | `next: emb gapcheck --help` for usage, invalid batches or empty files, the claim's `emb choices` line, `owner: name the reviewer for this gap check, or set Gap check reviewer on the Team screen`, the `--brief`/`--reply` route, a new `--brief` for brief verification failures, or the run's line |
| 65 | `--dir` is not in a git checkout, or the `--previous`/`--answer` file is not a valid complete result | `next: emb gapcheck --plan <plan> --dir <a folder in the checkout>`, or `next: correct <file> to the emb gapcheck result format, with answers on their gaps in steps or settled` |
| 66 | Plan, reply, `--previous` or `--answer` file cannot be read, or `--dir` does not exist or is not a folder | `next: ls -l <path>` |
| 69 | Git is unavailable, the runtime folder cannot be used, or the run exits 69 | `owner: install git`, the run's runtime-folder instruction, or the run's line |
| 74 | Interrupted by `SIGINT`, `SIGTERM` or `SIGHUP`, or an answer cannot be written | The run's recovery line when a run exists, then a gap check action; `next: ls -l <result>` for an answer write failure |
| 79 | Reviewer worktree preparation failed before its session started | Diagnostic names the log; `next:` repeats the original gap check invocation |
| 81 | Invalid reply, incomplete earlier-gap dispositions or links, missing or unknown steps, or a successful run without a reply file | After a correction turn, `next: emb run --send <run> --message-file <a message naming each problem>, then emb gapcheck --plan <plan> --reply <run folder>/turn-<n+1>.md --brief-file <saved brief>`; otherwise `next: emb gapcheck --plan <plan> --reply <reply> --brief-file <saved brief>` after fixing the reply, or a new check |
| Other | The run's exit from the `emb run` table | The run's line, then a gap check action |

## `emb flow`

A flow runs a JSON plan of tasks in waves, in a runner's own session. Each
task has a writer run and read-only review runs with fix rounds. Accepted
tasks merge into `ember/flow/<id>`; the flow record's check runs after each wave's
merges. Tasks that need a decision produce lead stops. The lead answers the
stops, reviews the flow branch and merges it with `emb merge`.

### Options

```text
emb flow --plan FILE --dry-run [--previous FILE] [--writer W] [--reviewer W] [--claim ID] [--json]
emb flow --plan FILE --start [--check-base] [--writer W] [--reviewer W] [--claim ID] [--stall MINUTES]
emb flow --watch FLOW [--json]
emb flow --status [FLOW] [--json]
emb flow --lead FLOW TASK (--send FILE | --accept [--commit SHA] | --review [--reviewer W] | --worker W | --drop | --withdraw)
emb flow --lead FLOW --reviewer W
emb flow --resume FLOW [--check '<JSON argv list>' --reason TEXT]
emb flow --cancel FLOW [--reason TEXT] [--json]
```

| Option | Does |
|---|---|
| `--plan FILE` | Read the JSON plan; required with `--dry-run` or `--start` |
| `--dry-run` | Validate the plan and workers, then print waves and a gap check command |
| `--previous FILE` | With `--dry-run` only: compare this earlier result's saved plan and pass the result to the printed gap check command when complete |
| `--gapcheck-use-team` | With `--dry-run` only: keep the Team gap check reviewer policy when the flow reviewer is named |
| `--start` | Create the flow branch, worktree and records, then start the runner |
| `--check-base` | With `--start`: run the check in the prepared flow worktree before creating any task run; requires a plan check |
| `--writer W`, `--reviewer W` | Name a worker as `<engine>:<model>[@<effort>]`; override the plan and menu |
| `--claim ID` | Read choices with this claim; store it on the flow without creating or finishing a claim |
| `--stall MINUTES` | With `--start`: minutes without screen changes before a task stops waiting; default 10 |
| `--watch FLOW` | Wait for a lead stop or terminal outcome, using the shared watch cursor |
| `--status [FLOW]` | Read one full record, or summaries of every flow, oldest first |
| `--lead FLOW TASK` | Queue exactly one answer for a task; it replaces the task's unapplied answer |
| `--lead FLOW` | With `--reviewer W` and no answer: queue a change of the flow's saved reviewer |
| `--send FILE` | Copy a nonblank UTF-8 correction for the existing writer |
| `--accept` | Accept the current task branch tip without another review |
| `--commit SHA` | With `--accept`: use this commit instead; resolve it to a full commit hash before queueing |
| `--review` | Collect a running writer turn and request fresh reviews with a new fix budget |
| `--reviewer W` | Also accepted with `--lead ... --review`; change this task's reviewer. With `--lead FLOW` and no task, change the flow's saved reviewer for reviews that start later |
| `--worker W` | Replace this task's writer and run its pipeline from the flow tip |
| `--drop` | Drop the task; its dependants remain blocked |
| `--withdraw` | Remove the task's unapplied answer |
| `--resume FLOW` | Start another runner attempt for an idle, unfinished flow |
| `--check JSON` | With `--resume`: replace the check of a failed flow with a pending check |
| `--reason TEXT` | Required nonblank reason with `--resume --check`; also accepted with `--cancel` |
| `--json` | Print JSON with `--dry-run`, `--watch` or `--status` |
| `--help` | Print the options |

Exactly one mode is required. `--plan`, `--writer` and `--claim` are
accepted only with `--dry-run` or `--start`. Answer options require
`--lead`, which accepts exactly one of `--send`, `--accept`, `--review`,
`--worker`, `--drop` and `--withdraw` with a flow and a task, or
`--reviewer` alone with a flow and no task. `--previous` without `--dry-run` exits 64 with
`next: emb flow --help`. Other combinations exit 64 before reading files.

Validation reads the plan, checks its read files for empty text, then
checks that its directory exists and belongs to
a checkout, resolves the base commit, reads the claim and settings, then
resolves and checks both workers. All plan problems print together. A
`gone` or `unknown` claim exits 64 even with explicit workers. The command
resolves omitted effort from a matching set menu row, then the driver's
default. Stored workers include `effort_frozen: true`; `null` effort denotes
an engine default. Replacement-worker answers carry the same marker.

If an initial writer or reviewer uses Codex, both `--dry-run` and `--start`
check Codex's trust for the root identified by the common Git directory.
An untrusted root exits 69 and names the Codex roles and the owner action
before creating a flow record or starting the runner.

With `--dry-run` or `--start`, immediately after loading the plan and before
directory or git checks, each plan `read` path that is a regular file
(following symlinks) is read as UTF-8. Empty or whitespace-only text
(`str.strip()`) exits 64. Standard error prints
`emb flow: the read file <path> is empty` for each empty file in plan order,
then one `next: emb flow --help`. The check skips folders and their
contents, FIFOs, devices, missing paths and files that cannot be read or
decoded. Other path checks still apply. It does not check
`sandbox.read` paths. Loading saved plans and resuming flows do not perform
this check.

Dry runs create no flow record, branch, worktree or session. The gap check
command uses the resolved reviewer. Starting a flow does not run or require
a gap check. A start requires tmux and a usable private runtime folder.
A dirty source checkout is allowed; the flow starts from the base commit.

Startup commands serialize through `lifecycle.lock` in the flow folder.
`startup.json` records a timestamp and the last event sequence before the
attempt. A reservation allows 30 seconds for the runner to take its lifetime
lock. Concurrent starts of the same flow are refused during that interval.
A resume refuses a live runner or a completed flow, removes an existing
dead session, and starts a new session. A live session without a runner
lock gets up to 10 seconds to end. Once its pane dies or the session ends,
startup removes any dead session and launches the replacement. A session
still running after the wait is kept and reported with exit 75. Module
loading uses Python's `-I` mode and the absolute package root of the
invoking Ember installation.

With `--resume FLOW --check '<JSON argv list>' --reason TEXT`, the flow
must be `failed` with `check_pending: true`, at any wave including 0.
Other states, a live or starting runner, pending cancellation, a live
session that does not end, or indeterminate preparation are refused with
exit 75. A flow outside the required state reports
`emb flow: the flow <id> is <status>; replacing a check requires failed with a pending check`
and `next: emb flow --status <id>`. The replacement uses the plan check's validation: a non-empty
list of strings, a nonblank first argument and no NUL characters. Empty
later arguments are valid. Invalid JSON or argv, a missing or blank
`--reason`, `--check` without `--resume`, or `--reason` without `--cancel`
or `--resume --check` exits 64. Refusals leave the saved state unchanged.

One atomic save replaces the flow record's `check` and appends to
`check_changes` an object with `at` (epoch seconds), `old` (argv), `new`
(argv) and `reason`. A `check_replaced` event with those fields follows
the save. The saved `plan.json` stays unchanged. A runner launch failure
after the save leaves the replacement in place; plain `--resume` uses it.
The runner runs the pending check before scheduling further work and
continues only after it passes. `emb merge` names the flow record's check
in its next action when the flow tip lacks the target tip. Writer briefs,
fix messages and lead corrections use the current flow check in their
checks section. Replacing it leaves each task's saved `writer_check`
unchanged.

### Plan

A flow plan is a UTF-8 JSON object. The packaged schema is
`ember/data/flow-plan.schema.json`, with id `ember/flow-plan/1`.
Unknown keys are refused at every object level. Validation collects every
problem before returning code 64. A missing, unreadable or non-UTF-8 plan
file gives code 66; an empty or blank file gives 64. An empty `tasks` list
is refused with code 64.

| Field | Default | Rule |
|---|---|---|
| `schema_version` | Omitted | Integer `1` |
| `dir` | Required | String starting with `/`; existence and checkout checks belong to the command |
| `title` | Omitted | Non-blank one-line string of at most 100 characters. Saved in the flow record for Overview. |
| `base` | `HEAD` | Non-blank string |
| `trailers` | `[]` | List of non-blank strings without CR or LF |
| `writer`, `reviewer` | Menu row | Objects with required `engine` and `model`, optional `effort`, and no other keys |
| `rounds` | `flow.review_rounds` minus one | Integer from 0 to 3; fix rounds per task |
| `parallel` | `flow.parallel` (default `4`) | Integer from 1 to 8; maximum concurrent jobs within a wave |
| `check` | No check | Non-empty argv list of strings; first argument non-blank; no NUL in any argument |
| `writer_check` | Omitted | List of writer commands, each an argv list with the same validation as `check`. An empty list specifies no writer check commands. |
| `check_timeout` | `1800` | Integer seconds, at least 1 |
| `context`, `failure_model` | `""` | Strings |
| `read` | `[]` | List of strings starting with `/`, without duplicates |
| `tasks` | Required | Non-empty list of task objects, in execution and merge order |

Integers exclude booleans and JSON numbers written with a decimal point.
Worker `engine` is `codex`, `opencode` or `claude`. The model is non-blank,
contains no whitespace or `@`, and need not be shortlisted. Effort matches
`[a-z]+`; its driver checks whether it accepts that effort.

| Task field | Default | Rule |
|---|---|---|
| `id` | Required | Unique string matching `[a-z0-9][a-z0-9-]{0,39}` |
| `subject` | Required | Non-blank string without CR or LF, at most 72 characters; the task squash commit subject and the writer brief's first line |
| `task` | Required | Non-blank string |
| `files` | Required | Non-empty list of unique relative POSIX paths; no leading slash, empty component, `.` component, `..` component or NUL |
| `after` | `[]` | List of ids of other tasks; every id exists, no self dependency and no cycle |
| `review` | `""` | String |
| `writer_check` | Plan's `writer_check`, if set | List of writer commands with the same rules as the plan field. An empty list overrides any plan value. |

Recorded flows retain their resolved task subjects when loading their saved
plans. New plans require an explicit subject for every task.

Cycle diagnostics name the path, such as `cycle: a -> b -> a`.
A wave takes eligible tasks greedily in plan order: all their dependencies
have merged, and none of their declared files overlaps an already selected
file. Equal paths and folder prefixes overlap; `src` overlaps `src/a.py`,
but `src/a` does not overlap `src/ab.py`. The dry-run waves assume every
preceding task merges. A wave can contain more than `parallel` tasks.

Warnings do not refuse a plan:

- `no failure_model; every unsettled case is a gap`
- `no check; waves are merged without a check`
- `<id>: writer_check runs the plan's check`, when the plan has a check and
  the task's resolved `writer_check` contains its argv
- `<id>: <path> is a folder; list the files the task changes`, when the path
  is a tree at `base`, read with `git cat-file -t`
- `<id>: no test file in its files`, when no file is under `test`, `tests`
  or `__tests__`, starts with `test_`, or has a name matching `*_test.*`,
  `*.test.*` or `*.spec.*`, unless every file ends in `.md` or has `docs`
  as its first path component. A task with any other file still gets the
  warning when it lists no test file.
- `<where> cites <reference>, which no read path supplies`, once per
  reference at its first citation, where `<where>` is `the context`, `the
  failure model` or `task <id>` (its subject, task text and review focus).
  A reference is a URL, `#<n>` or `<owner>/<repo>#<n>`. The read paths are
  the `sandbox.read` setting and the plan's `read`. A read path that is a
  file, or a file directly inside a read folder, supplies a reference when
  its first 20 lines hold the same whole reference (`#930` does not supply
  `#93`, and a longer URL does not supply its prefix), or, for `#<n>` and
  `<owner>/<repo>#<n>`, when its file name holds the number as its own
  token, such as `issue-93.md`. The warning applies whatever the engines'
  sandbox switches say. The printed gap check command uses `--plan`;
  `emb gapcheck` reads the plan's paths without repeated `--read` options.

A failed or timed-out folder probe emits no folder warning. It does not
change plan validation. Git probes omit checkout override variables and
`EMBER_FLOW_RUNNER` from their environment.

### Workers

Each role resolves in this order: its `--writer` or `--reviewer` option,
its plan object, then the `flow.writer` or `flow.reviewer` row in the
choices reply, which is the `single.writer` or `single.reviewer` row while
`same`. Options use `<engine>:<model>[@<effort>]`; model names may contain
colons and slashes. The result records `engine`, `model`, `effort` and
`source` (`option`, `plan`, `menu`, `answer` for a lead answer, or
`fallback` for a worker of the fallback list).

Menu resolution requires a readable settings source and a row in state
`set`. A Claude row set to run as a subagent is refused: a flow runs CLI
workers. These refusals give code 64. For `auto`, the next line asks
the lead to resolve that role and pass its option; other unresolved rows
print an `owner:` line. Explicit options and plan workers take precedence
over `ask` and `auto` and do not require a shortlist entry.

The worker check requires its engine switch to be `on` (64), a connected
engine (69), an available driver (69), and an accepted explicit effort
(64). Connection status comes from the engine cache, or a status read
when no usable cache exists. The connection error names the unmet
requirement's fix when present.

The flow record stores the selected workers. The runner passes model and
effort to each run. A claim used to read choices is recorded on the flow;
individual runs receive no claim. Worker resolution preserves an omitted
effort as `null`; callers must freeze the effective effort before starting
runs that could otherwise reread menu effort.

### Worktree preparation

The owner's standing `worktree.prepare` command runs in the new flow
worktree after creation and before the runner starts workers or checks.
It also runs before the first session in every writer and reviewer
worktree. The execution, log and failure checks are those under `emb run`;
without a command, no preparation runs.

A flow-worktree preparation failure at `--start` leaves the flow failed
and keeps its record and worktree. The command exits 79, names the log and
prints `next: emb flow --resume <id>`. A task-run preparation failure halts
new runs in that flow. Running workers finish; prepared runs recheck the
halt at admission, immediately before session creation, and do not launch.
The preparation halt ends the attempt with exit 79.

Resume retries unsuccessful preparation with the current setting and
retains earlier attempts and logs. A successful preparation in an existing
worktree is never repeated. Replacement runs are created only for children
blocked by preparation, preserving completed writer work; unrelated lead
stops still need their answers. Indeterminate preparation state refuses
automatic continuation and names the log and worktree to inspect. Resume,
close and prune end recorded preparation groups left behind.

### Runner

The runner runs in a tmux session named `<flow id>` on Ember's private
server. Attach with `tmux -S <socket> attach -t <flow id>`, using the same
socket as `emb run`. It holds an exclusive lock at
`$XDG_RUNTIME_DIR/ember/locks/<flow id>.lock` for its lifetime. A second
runner exits 75. The runner releases the lock before ending its session;
a crashed session remains available for inspection until resume replaces it.

The runner shares `<flow folder>/lifecycle.lock` with command startup,
resume and lead-answer enqueueing. It holds that lock from its final answer
read until after releasing its lifetime lock. Every attempt outcome uses
this handoff: completion, lead stops, provider halts, failed checks or
merges, signals and unexpected errors. When that read finds unread answers,
the runner takes them and continues before deciding whether to end. Valid
answers clear a provider halt; pending checks run before further work.
An answer queued during this handoff either reaches the runner before its
final read or sees no live
runner after acquiring the lifecycle lock. The runner releases the lifecycle
lock before continuing when that read finds more answers, and never holds
it during a wave. The command owns the `startup.json` reservation; the
runner leaves that file unchanged.

At each start the runner reloads the stored `plan.json`, refreshes the flow
branch tip, clears the previous end time and provider halt, and records a
new attempt. Events carry the attempt number. Worker effort is frozen
before starting runs: the stored effort, otherwise the driver's default
for the model. A driver without a default keeps `null`; runs do not fall
back to the current menu's effort. Every writer and reviewer receives the
stored model and effort, the plan's read paths, and no claim.

Between waves the runner takes queued answers, recomputes dependency
blocking, merges accepted tasks in plan order and runs the check when a
merge is pending. During a wave it reads the answer queue at every poll.
It then applies a `reviewer` answer at once, and a `review` answer when a
job slot is free, new runs are not halted, the task has no running job and
its declared files overlap no running task's files; that review starts in
the running wave. Every other answer waits for the end of the wave. A fix
that such a review decides is a writer turn and waits for the next wave:
the task becomes `pending` with the fix decision saved.

The runner then selects the next wave of pending tasks with
merged dependencies or an operation scheduled by a lead answer. File
declarations select disjoint tasks in plan order. At most `parallel` jobs
run at once; each job has its own Core and output streams. Every task
state change is saved under the runner's record mutex. Dependencies are
recomputed transitively after merges and before the runner ends.

Each job starts a writer in a new editing run from the flow tip, checks its
committed changes, and starts a read-only review of the writer's commit.
The run id is saved as soon as Core prints it. Must findings within the
round budget go back to the same writer as a fix message. The automatic
review after the fix uses the same reviewer session when it can continue.
Immediately before sending a correction the
runner reads and saves the branch's actual tip, message file and target
turn. It compares the resulting tip against that saved tip, including on
recovery, and supplies it as the next review's fix base. Lead corrections
start a fresh round budget. Brief artifact numbers increase per task across
fresh budgets and replacement writers.

An unchanged first turn stops with `the writer made no change`; an
unchanged correction stops with `the fix made no change`. Changed paths
include both sides of renames. Paths outside the task's declarations are
recorded and sent to the reviewer. A change to another task's declaration
in the same wave does not stop the task; the review brief names the file
with that task. A failed run stops with Core's diagnostic and action line. An
unlaunched captured writer stops with a worker-replacement instruction.
Unreadable reviews, exhausted fix rounds, lead findings and fix verdicts
without blocking findings stop as described under Reviews. Each stop
emits a lead event with the available answer commands.

Accepted heads squash one at a time through `emb merge`'s implementation,
one commit per task under its plan `subject`. The commit records the
accepted review's verdict in `Ember-Verdict` (`keep` when there is no review)
and the approved worker tip in `Ember-Task-Tip`. Distinct non-Ember worker
trailers are kept as described under `emb merge`.
The branch tip must still equal the accepted or reviewed commit. A changed
tip stops with `the branch moved from <commit> to <tip>`. Merge conflicts
stop that task and leave the flow branch unchanged; other tasks continue.
Other merge failures fail the flow. A completed merge is recorded even when
its cleanup fails, with cleanup details kept separately. Equivalent changes
already contained in the flow can have a null `merge_commit`. Cleanup
closes writer runs without force and removes their merged branches and
worktrees when allowed. A refused close retains the branch and worktree
with the cleanup reason. Dropped and replaced branches stay in `abandoned`.

With `--start --check-base`, the record starts at `wave: 0` with
`check_pending: true`. After preparation, the runner runs the check in the
flow worktree before creating any task run. The attempt is recorded in
`checks` and its `check` event with `wave: 0`. `check_pending` clears only
after a passing check is saved. Interruption or cancellation leaves it
pending, so resume reruns it before tasks; a saved passing base check is
not repeated on later resumes. Resume keeps committed corrections on the
flow branch rather than resetting it to the original base.

A nonzero base-check exit or timeout ends the flow `failed`, with no task
run and reason `the check failed on the base: exit <code>, see <log>`.
Watch exits 82, shows the log tail and prints the base-specific report and
next lines described below. `--check-base` without `--start`, or with a
plan without `check`, exits 64 with `emb flow: --check-base needs --start`
or `emb flow: --check-base needs a plan with a check`, respectively, and
`next: emb flow --help`. Plain `--start` requests no base check;
`--dry-run` runs no check.

The check also runs once after a wave's merges in the flow worktree, in
its own process group. Git, runs and checks receive the flow environment
without
`GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_INDEX_FILE`,
`GIT_OBJECT_DIRECTORY`, `GIT_NAMESPACE`, `GIT_PREFIX` or
`EMBER_FLOW_RUNNER`. For each base or wave check, the runner sets
`TMPDIR` to `/tmp/ember-<flow id>`, using the full flow id. It replaces
any stale check folder with an empty one before the attempt. A stale
folder is a real directory of that name owned by the current user. Any
other entry of that name stays, and the attempt fails with a reason that
names the path. When the check passes, fails, times out or is cancelled,
the runner removes the folder and keeps the log. When a directory inside
the folder denies the removal, each removal gives the current user read,
write and search permission on the directories that user owns in the
folder, without following symlinks, and tries once more. If the removal
fails, the
runner prints `WARNING: cannot remove check folder <path>: <error>` on
standard error and the check's result stays. `emb prune` of a flow record
removes that flow's check folder. Each attempt writes a private
`check-<wave>-<attempt>.log`; its check entry names that file, and its event
contains the last 4000 characters. A timeout kills the process group and
records exit 124; failure to start records 127. After a check, the runner
resets and cleans the flow worktree. A failed check or cleanup fails the
flow with `check_pending` retained. Resume reconciles any recorded check
process, retries cleanup, and runs the check before further work. With no
check command the runner clears `check_pending` and returns to `running`.

A writer or reviewer start that ends at exit 73 is repeated on the entry
of `provider.fallback` that applies, as described under Provider holds and
fallback models. A review does not take the model of the task's writer, of
its writer run, or of an earlier writer whose branch that run continues.
The runner closes the failed run first; a run that cannot be closed, or
whose resend is uncertain, is not repeated and stops the task. The task's
`fallbacks` list gains an entry with `role`, `from`, `to`, `cause` (the
provider kind), `run` and `at`, and the flow logs a `fallback` event with
the same fields. The task's `fallback_pending` holds the `role`, the
`worker`, the `failed_run` and the `continue_run` of the repeat until it
has run, and `fallback_failed` holds the `[engine, model, kind]` of each
worker that failed on that start. A runner that stops before the repeat
makes it after a resume. The task's saved `writer` or `reviewer` does not
change: a later start of the role uses the first choice again. A lead
answer `send`, `review` or `worker` clears `fallback_pending` and
`fallback_failed`. A writer whose failed run has commits, or continues
another run, is continued with `--continue-run`; the earlier branch
lands with the task's branch, and the task's `task_base` stays the base of
the first writer. The branch of a failed writer run without work is added
to `abandoned`. A start that a hold sends to another worker is recorded in
`fallbacks` with the cause `held`. A correction or fix sent to a running
writer is not repeated on another worker.

A task's capacity error uses its run's saved retry settings; other tasks
keep running. A capacity exit 73 that no fallback entry covers stops that
task without halting new runs. A `usage_limit` or `outage` exit 73 that no
entry covers stops the task and halts new runs, as does a provider error
without a recorded kind. Active jobs finish; queued
writers remain pending. The flow stops with
`provider error on <engine>; new runs halted`. Resume clears that halt and
continues pending work; the task that failed still needs a lead answer.
Exit 124 stops with `stalled; the turn keeps running in <run>`;
a lead review answer collects that turn before reviewing it. An explicit
review answer reviews the branch's current tip against the task base even
when the writer's last turn failed or left no reply. The tip must differ
from the task base, and the usual changed-file checks still apply. The
explicit request is persisted for recovery; automatic recovery of a failed
writer turn still stops the task.

SIGHUP and SIGTERM request shutdown without writing from the signal
handler. The runner terminates an active check group, records `cancelled`
when a cancel request is pending, or `failed` with a resume instruction
otherwise. It appends an end event with exit 82 and releases its lock. Worker sessions remain. Each start aborts a recorded unfinished
merge, resets and cleans the flow worktree, and reconciles merging tasks
using the same containment rules as `emb merge`. A reachable commit's
`Ember-Task-Tip` identifies the task squash commit. Recovered merges set
`check_pending`. Writer metadata comes from its run record; recovered
turns receive the same change checks as uninterrupted turns. A completed
review is read from its saved reply, including after its run closes.
Scheduled corrections and automatic reviews reconcile their target turn
before another send. Answer effects and their consumption marker are saved
together, and pending closes can be repeated after a crash.

A flow waiting on stopped or conflicting tasks ends `stopped`, with no
end event. Otherwise it ends `done`, with end exit 0 when every task
merged or 82 when some were dropped or remain blocked. Failed and cancelled flows also
emit end exit 82, except preparation failures, which use exit 79.
Flow folders, check logs and briefs remain on disk.

### Reviews

The first review and each explicit `--review` start a fresh read-only run
in a detached worktree at the recorded writer commit. Uncommitted writer
edits produce start warnings and are absent from the review tree. After an
automatic writer fix, Ember checks that the reviewer is idle and owns the
registered detached checkout at its expected commit, with a clean index
and worktree. It advances that checkout to the fixed commit without
overwriting ignored files. It then sends the next review brief in the
same session. Each round records its own verdict, reviewer turn and commit.

Before delivery, an ended reviewer session or a checkout that cannot be
advanced safely can be replaced with a fresh review of the same fixed
commit. A turn awaiting an owner decision, foreign input, a refused close
or uncertain delivery leaves the task stopped for the lead. On resume,
Ember collects a recorded follow-up turn or sends it if the previous turn
is still current and the checkout can be verified. Cancellation leaves
the recorded worker sessions available for inspection or resume.

Ember closes the reviewer without force when the review is terminal or
the writer fix stops the task. A clean checkout is removed at the run's
expected `HEAD`, including ignored build and dependency files. The run's
`base` remains the first commit it reviewed. Ember records protection for
ignored files before advancing a checkout or retiring the reviewer. This
keeps local evidence if an advance fails, the reviewer exits before it can
advance, or the runner stops before retirement finishes. A verified advance
clears the protection. A protected checkout with ignored files keeps its
recorded path on close and prune. A refused close leaves the run open and
is reported by the runner.

The writer brief starts with the task's commit subject and preserves the
task text as written. It lists the task's files, the other tasks' files in
the wave, a `## Sources to read` section listing the read files of the
`sandbox.read` setting and the plan's `read` when there are any, context and failure model when present, limits, checks
and closing report headings. The run's first message carries the git rule
above the brief. Lead corrections also
preserve their text as written.

Writer briefs, fix-round messages and lead `--send` corrections use the
task's saved `writer_check`. They list its commands as shell words, one
command per line, and ask the writer to run them or say why it could not
run one. An empty list tells the writer to run no writer check command.
When the flow has a check whose argv is absent from the writer check list,
the section tells the writer to leave that command to the flow, which runs
it on the merged result after the wave. A matching command appears only in
the writer check list.
With no resolved `writer_check`, the brief asks the writer to run the
flow record's current check or say why it could not. With neither check,
it asks for tests for the changed files and quick static checks.
They also ask the writer to search for tests and callers, including outside
the declared files, to fix breaks caused by the change where the limits
allow, and to list other needed fixes under
`Not done`. Failures from unavailable services or the environment are
named without trying to fix them.

The limits permit needed changes to files outside the task's list when no
other task in the wave changes them, with a check of their callers and an
`Outside files` report explaining each change. Files another task in the
wave changes remain forbidden unless the task text names the file as the
task's to change. The review brief repeats these writer
limits and asks the reviewer to judge whether each outside edit was needed,
using `must` or `should` for findings about its need. An allowed outside
edit is not a `lead` finding merely for being outside the declared files.
When the writer changed a file another task in the wave declares, the
review brief lists each such file with that task's id. The reviewer judges
it as an outside edit; one the task needed or the task text allows is not
a `lead` finding for being in another task's files.
The review brief also asks for findings on changes to behaviour or
user-facing wording that the task text does not ask for, in any file.
The review bar's severity rules also apply.

The review brief starts with `Review of task <id>, round <n>, in flow
<flow id>: a read-only review; change no file.` It includes the task and
subject, declared files and the other tasks' files, the `## Sources to read`
section when the setting or plan has read files, review focus, context,
failure model, the base and head for `git diff` and `git log`, changed and
outside files, and up to 20,000 characters of the writer's last report.
When the task has a saved `writer_check`, the review brief lists the checks
the writer was told to run, or says the writer was told to run none. It says
which check the flow runs on the merged result after the wave, if any.
The `Changed outside the declared files` section lists Ember's recorded
`outside_files`, independently of the writer's report. When nonempty, it
asks for exactly one `outside_files` reply entry per listed path, whether
the task needed the edit, and a one-line reason. An edit the task did not
need is raised as a `must` or `should` finding. Ember validates the entries;
it does not judge whether an edit was needed.

After a lead send answer is applied, later reviewer briefs for that task
include its correction text under `Lead corrections`, in answer order,
labelled `Answer <n>`. They describe these as settled decisions that the
reviewer does not reopen. Any file a correction names counts as in scope
for that review, even when it remains in `outside_files`. Ember does not
parse correction text or remove paths from `outside_files`. This history
is included only in that task's reviewer briefs, not in whole-flow review
briefs or replacement writer briefs.

The brief lists merged sibling tasks whose recorded squash commits are not
ancestors of the task's reviewed head, with each task's id, subject and
commit. It says their changes are on the flow branch and absent from the
task branch. With no such siblings, it omits the list. The brief names no
worktree path.
It includes the review bar from `skill/SKILL.md` and the whole reply schema
from `ember/data/review-reply.schema.json` (`ember/review-reply/1`). For each
`must`, it asks for the underlying cause and the other places it affects in
`problem`, using the existing text fields. Pasted
text in review briefs and generated fix messages is indented so it starts
no line with `@`.

The reviewer replies with one JSON object, no prose or code fence:

```json
{
  "verdict": "fix",
  "findings": [
    {
      "severity": "must",
      "file": "src/parser.py",
      "line": 12,
      "problem": "An empty input raises an exception.",
      "fix": "Return the empty result.",
      "scenario": "An empty input file crashes the command.",
      "earlier": null
    }
  ]
}
```

The reply also accepts `outside_files`, an array of objects with `file`
(the listed path), `needed` (boolean) and `reason` (nonblank string).
For example: `{"file": "src/shared.py", "needed": true, "reason": "The caller uses the changed argument."}`.
The reader validates these entries separately from finding normalization.
Omitting a listed file, repeating it, or giving it an invalid `needed` or
`reason` makes the reply unreadable and stops the task. Entries for paths
not in the task's outside list are ignored. With no outside paths, no
entries are required. Validated entries are kept in the task's outside-path
order and saved on the review's `outside_files` field.

The schema requires `verdict` (`pass` or `fix`) and a `findings` array,
which may be empty. Each finding requires `severity` (`must`, `should` or
`lead`), `file` (a non-empty string or null), `line` (an integer or null),
`problem`, `fix` and `scenario` (strings), and `earlier` (an integer at least
1 or null). `note` is an optional string set by normalization. The schema
allows no other keys. The verdict is `fix` when a finding is `must` or
`lead`.

The reader tries the whole reply as JSON, the last backtick code block
(unlabelled or labelled `json`), then the span from the first `{` to the
last `}`. It uses the first candidate that parses as an object. A missing
object, a verdict other than `pass` or `fix`, or findings other than an
array makes the review unreadable. Extra keys are ignored by the reader.
Findings are normalized individually:

- A non-object becomes a finding whose problem is its JSON text.
- An unknown severity becomes `must`.
- `file` is kept only when it is a non-empty string. `line` is kept only
  when it is an integer, excluding booleans; otherwise each is null.
- `problem`, `fix` and `scenario` keep strings, use empty text for null,
  and use JSON text for other values.
- `earlier` is kept only when it is an integer from 1 through the number
  of earlier must findings; otherwise it is null. Booleans do not count.
- A `must` with no nonblank scenario becomes `should`, with
  `note: "demoted: no scenario"`. A `lead` with no nonblank problem becomes
  `should`, with `note: "demoted: no decision named"`. Other notes are empty.

The decision uses normalized findings in this order: an unreadable review
stops the task; any `must` with rounds left sends a fix turn to the same
writer; any `must` without rounds left stops with a reason naming the
budget and its source; any `lead` stops with `needs the lead`; verdict
`pass` accepts; otherwise the task stops with `the review says fix but names no must or
lead finding`. The fix-round budget is the plan's `rounds`, including zero.
When omitted, `flow.review_rounds` counts reviews per task and gives one
fewer fix rounds. Exhaustion is described in the unit that set the budget:
for example, `unresolved after 1 review (flow.review_rounds 1 allows no fix
round)` or `unresolved after 2 fix rounds (plan rounds 2)`. No automatic
extra fix round is added.

The budget's value, unit and source are persisted at flow start and shown
by `emb flow --status`, including the list form. JSON `review_budget` is
`{"value": <integer>, "unit": "reviews" | "fix_rounds", "source":
"flow.review_rounds" | "plan.rounds" | "default" | "unknown"}`. Records
without that field use their saved fix-round count and source `unknown`,
unless the saved plan explicitly names the matching `rounds`, when the
source is `plan.rounds`. Current settings are not used to infer the source.

A fix message starts with `Fix round <n> of task <id> in flow <flow id>.`
It numbers only must findings, with location, problem, scenario and fix,
and asks the writer to fix each or explain it under `Disputed`. It repeats
the Git rule and closing report. Review rounds after the first include
that earlier numbered must list and the fix diff; they check those
findings and the fix only. A new must or lead must be caused by the fix.

After a writer or fix turn, changed files outside the task's declarations
are recorded in `outside_files` and included in the review brief for the
reviewer to judge. A changed file declared by another task in the same
wave is one of them; the review brief names it with that task. Two tasks' edits to one file meet at the
merge, where a conflict stops the later task as `conflict`.

### Lead stops

A failed writer or review, an unresolved review, a lead finding or a merge
conflict stops the task. Other tasks may continue. The lead reports each stop
to the owner with its findings and every available choice.

| Task state | Accepted answers |
|---|---|
| `stopped`, with a branch | `send`, `accept`, `review`, `worker`, `drop` |
| `stopped`, without a branch | `worker`, `drop` |
| `conflict` | `accept`, `worker`, `drop` |
| `pending`, `blocked` | `drop` |
| Other | None |

An answer is unapplied until the runner takes it. A new answer for a task
replaces that task's unapplied answer, and the command prints
`(replaces answer <n>)`, with every replaced number. `--withdraw` queues a
`withdraw` line that removes the task's unapplied answer; it exits 75 with
`task <task> has no queued answer` when there is none. The command checks
an answer against the task's saved status; the runner checks it again when
it takes it and refuses it with a lead stop when the status has changed.

`--lead FLOW --reviewer W` queues a `reviewer` line with no task. The
runner sets the flow's saved reviewer when it takes the line; reviews that
start later use it, and a task's own reviewer stays. A later `reviewer`
line replaces an unapplied one. The command starts no runner for a
`reviewer` or `withdraw` line.

`--send` copies the correction to `answers/<n>.md` under the same lock
that allocates its number and appends its answer. Intentional commands in
the correction remain as written. The writer receives it, then gets a
fresh review and fix budget. After `git commit was refused` (exit 77), the
send retries the commit and, if refused again, delivers the refreshed hook
output ahead of the correction as `emb run --send` does. This send counts
as a fix round in the existing budget, even when all rounds are used; it
does not raise the limit. An unreadable correction exits 66; a blank
correction exits 64.

`--accept` records the task branch's tip at queue time, or the full commit
resolved from `--commit`. Invalid or ambiguous commits exit 64 before an
answer is appended. The runner checks the tip again before applying the
answer and preserves that approved commit through merging; a moved tip is
refused.

A merge conflict leaves the task `conflict` with its approved tip in
`merge_tip`. Its reason names the hand merge and how it is recorded. After
the lead merges that tip into the flow branch, the runner records the task
as `merged` whenever it runs (start and resume, before a pending check,
after each answer and before each wave), with `merge_commit` the squash
commit that records the tip, else the oldest flow branch commit that holds
it. `--accept` on a `conflict` task takes only `merge_tip`: `--commit` with
another commit exits 64. It exits 75 with a `next:` line naming the hand
merge when the flow branch does not hold `merge_tip`, and the runner
refuses it again for either reason. "Holds" is the
containment test cleanup uses: the commit is an ancestor of the flow branch,
or merging it changes nothing.

After a hand merge, the runner saves the landing commit and schedules the
flow check before attempting cleanup. It closes the writer without force
when the writer still matches the approved turn and tip and the turn is
settled. A missing session alone does not qualify a writer for closure.
If the approved turn was not recorded, the writer stays open. A closed
writer's dirty or locked checkout stays in place. Cleanup removes only
this writer's eligible checkout and branch. The task's cleanup report
shows the run status, what remains and the reason for a `kept` result.

`--review` collects any running writer turn before a fresh review budget.
An optional reviewer applies to this task from then on. `--worker` closes
the old writer without force, retains its branch, and starts a new writer
from the flow tip. `--drop` closes the writer without force and retains its
branch. A pending task that has not started is dropped without starting a
writer. Dropped tasks leave their dependants blocked. Retained branches
are listed in the flow's `abandoned` field.

Answers are queued, then taken between waves, except for the `reviewer`
and `review` answers the runner takes during a wave. The command and the
runner hold the flow's `answers.lock` while one reads the queue and
appends and the other checks that an answer is still in effect and saves
its marker, so an answer reported as replaced or withdrawn is not applied
afterwards. The runner checks each answer again against the task's current
state. A refused answer produces a lead stop naming its number and reason.
An answer refused at queue time exits 75 and lists the allowed answers.
Unknown flows or tasks exit 64; completed flows refuse answers with 75.
With no live runner or pending startup, `--lead` starts a runner after
queueing a task answer other than `--withdraw`; for a `withdraw` or
`reviewer` line it prints
`no runner is live; the next runner takes this line`. A launch
failure leaves the queued answer available for `--resume`.

### Cancellation

`--cancel FLOW [--reason TEXT]` cancels a flow that is `starting`, `running`,
`checking` or `stopped`. It stops the runner and waits up to 60 seconds from
writing `cancel.json` for its lifetime lock to be released, then exits 75
if the deadline passes. A running flow check ends through the runner's
signal stop path. Writer and reviewer turns keep running. Cancellation
closes no task run and deletes no branch or worktree.

Under `lifecycle.lock`, cancellation clears the startup reservation and
writes `cancel.json` with `at` (epoch seconds) and `reason` (text or null)
before signalling the runner. The runner reads that request when finishing
and records `status=cancelled`, `reason` and `ended_at`, then appends an
`end` event with the reason and exit 82. A runner that finds a pending
request at startup finishes without running a wave. If the runner releases
its lock without recording cancellation, the cancel command records it.

A `done`, `failed` or `cancelled` flow is refused with exit 75 and its record
is unchanged. A flow that ends before cancellation takes the lifecycle lock
is also refused. An unknown flow exits 65 for `--cancel`; other flow modes
return 64 for an unknown flow. Invalid flow id syntax returns 64 in every
mode. Cancellation exits 75 if the 60-second deadline passes, leaves
`cancel.json` in place, and prints `emb flow: the runner for <id> is still
running after 60 seconds` and `next: emb flow --status <id>` on standard
error with nothing on standard output. A later `--cancel` waits again with
the same request.

`--resume` restarts a cancelled flow from its recorded task states. Startup
clears the cancel request; the runner clears `reason` and `ended_at` when
it begins. `--lead` is refused with exit 75 on a cancelled flow, with
`next: emb flow --resume <id>`. Cancelled flows count as ended.

Cancellation output contains the flow id, `cancelled`, the reason, the flow
branch, each retained task branch and each open run's task, role and id.
Text prints one line per item; the `reason` line is left out when no reason
was supplied. `--json` prints:

| Field | Value |
|---|---|
| `flow`, `status`, `reason` | Flow id, `cancelled`, and the supplied reason or null |
| `branch` | The flow branch |
| `task_branches` | Objects with `task` and `branch`; includes abandoned branches, with a null task when the record no longer identifies it |
| `open_runs` | Objects with `task`, `role` (`writer` or `reviewer`) and `run` |

Run ids come from the flow record's current writers and reviewers, previous
reviews, cleanup entries and pending writer replacement or drop effects. Each run's stored
record is read; `starting`, `running` and `waiting` count as open. A run
whose record does not load is left out of the listing, and a `WARNING:` line
on standard error names its task, role and id. Successful
cancellation exits 0 and prints `next: emb flow --resume <id>` on standard
error. A cancelled watch exits 82 with the same action. Status shows
`cancelled`; its separate `reason` field is null when no reason was supplied.
The text listing adds `: <reason>` after `cancelled` only when a reason is
present.

### Flow records

Flow folders share `$XDG_STATE_HOME/ember/runs/` with run folders. A flow id
is `flow-<yyyymmdd>-<hhmmss>-<6 hex digits>`, with a UTC timestamp. Its folder
is mode 700 and its record files are mode 600. Run listings skip flow ids;
flow listings skip run ids and report unreadable flow records separately.
Both listings sort oldest first.

| File | Holds |
|---|---|
| `flow.json` | The flow record, replaced atomically; written at creation, by the runner, or by cancellation after the runner releases its lock |
| `plan.json` | The plan's original source text |
| `cancel.json` | Pending cancellation time and reason; cleared when a runner is restarted |
| `lifecycle.lock` | Serializes startup, answers, cancellation and runner shutdown |
| `events.jsonl` | Numbered event objects, one per line |
| `answers.jsonl` | Numbered answer objects, one per line |
| `answers/<n>.md` | Private copy of the correction for answer `n` |
| `briefs/<task>-write-<n>.md`, `briefs/<task>-review-<n>.md`, `briefs/<task>-fix-<n>.md` | Writer briefs, review briefs and fix messages; artifact numbers increase across replacement writers and fresh round budgets |
| Check logs | Each check attempt's output in a distinct file named by its `checks` entry |
| Preparation logs | `prepare.log` for the first flow-worktree attempt; `prepare-<n>.log` for later attempts; mode 600 |
| `watch.json` | `{"seq": <last reported event>}` |
| `watch.lock` | The watch command's lock across event selection, output and cursor advancement |
| `cursor.lock` | Serializes cursor writes and prevents regression |
| `events.jsonl.incomplete-<timestamp>`, `answers.jsonl.incomplete-<timestamp>` | Preserved incomplete tails removed before another append |

The runner's lifetime lock is
`$XDG_RUNTIME_DIR/ember/locks/<flow id>.lock`. Record saving does not acquire
it; the runner serializes its writes. Creating an existing flow folder is
refused. `save` updates `updated_at` and atomically replaces `flow.json`.

| Flow field | Value |
|---|---|
| `id`, `plan` | Flow id and absolute source plan path |
| `title` | Plan title, when supplied |
| `dir`, `main` | Checkout top and main checkout |
| `common` | Resolved common git folder at start; null for a record without this field |
| `base`, `tip` | Resolved base commit and current flow branch tip |
| `base_branch` | The local base branch at start, or null for a commit base or a record without this field |
| `branch`, `worktree` | `ember/flow/<id>` and `worktrees/<id>` in Ember's data folder, with symlinks resolved; the flow branch is created at this path. A record made before Ember 0.13.0 names `<main>/.ember/worktrees/<id>` |
| `writer`, `reviewer` | Stored worker objects: `engine`, `model`, `effort`, `source` |
| `rounds`, `parallel`, `check_timeout` | Plan limits; `parallel` is `flow.parallel` when the plan sets none |
| `review_budget` | `value`, `unit` and `source` of the saved review budget, as described under Reviews |
| `preparation`, `preparation_history` | Current flow-worktree preparation and earlier attempts; same attempt fields as a run; absent without preparation |
| `preparation_halt` | Preparation failure halting admission of new runs, or null; absent without a preparation halt |
| `check` | Current check argv; initialized from the plan and replaceable on resume |
| `check_changes` | Replacement history: `at`, `old`, `new`, `reason`; defaults to `[]` when absent |
| `trailers`, `read` | Plan commit trailers and readable paths; lists |
| `stall_minutes` | Stall interval: `--stall`, else `flow.stall` (default 10) |
| `whole_review` | Whether `flow.whole_review` was on at start; the skill then runs one whole-flow review before merging |
| `claim` | Claim id or null; information for the flow |
| `status` | `starting`, `running`, `checking`, `stopped`, `failed`, `done` or `cancelled` |
| `reason` | Stop, failure or cancellation reason, or null |
| `wave` | Last wave started; initially 0 |
| `check_pending` | Whether a base or wave check is owed; set at wave 0 by `--check-base` and after merges; cleared after saving a passing check |
| `check_base` | Whether start requested the base check; defaults to false when absent; only `check_pending` controls whether a check runs |
| `checks` | Entries with `wave`, `exit`, `log`, `at`; one per attempt; wave 0 is the base |
| `answers_seen` | Complete answer lines already consumed in order; initially 0 |
| `answers_taken` | Indexes of answer lines at or after `answers_seen` that the runner applied during a wave; absent in a record written before 0.27.0 |
| `halted` | Reason new runs are halted, or null |
| `abandoned` | Retained branches from dropped or replaced writers |
| `runner` | Last runner's `pid`, `started_at`, process start ticks (`start`) and `exiting` flag, or null; older records may omit the latter two fields |
| `started_at`, `updated_at`, `ended_at` | Epoch seconds; `ended_at` is null until an end |
| `tasks` | Task records in plan order |

| Task field | Value |
|---|---|
| `id`, `subject` | Plan values |
| `writer_check` | Resolved list of writer command argv lists at flow creation. Null when unset or absent from the record. |
| `status` | `pending`, `writing`, `reviewing`, `fixing`, `accepted`, `merging`, `merged`, `stopped`, `conflict`, `blocked` or `dropped` |
| `reason` | Stop, conflict, blocking or drop reason, or null |
| `wave` | Last wave used, or null |
| `writer`, `reviewer` | Task-specific worker override, or null for the flow's worker |
| `writer_run`, `reviewer_run` | Current writer and review run ids, or null |
| `branch`, `worktree` | Writer branch and worktree, or null |
| `task_base`, `head` | Starting flow tip and latest reviewed task head, or null |
| `round` | Fix rounds in the current budget; initially 0 |
| `reviews` | Entries with `round` (fix rounds), `review_round` (one-based round from the review brief), `run`, `turn`, `head`, `verdict`, `must`, `should`, `lead`, `at` and `outside_files` (validated reply entries). Verdict is `pass`, `fix` or `unreadable`. Older entries may omit `review_round`, `turn`, `head` or `outside_files` |
| `review_send` | When present, the pending follow-up review's `file`, `previous_turn`, `previous_head` and target `head` |
| `findings` | Latest findings and retained earlier `should` and `lead` findings; each records `round` (one-based round from the review brief) and `run` (reviewer run id); older findings may omit them |
| `changed_files`, `outside_files` | Last turn's changed paths and paths outside its declarations |
| `entry` | Next operation: `write`, `send`, `review` or null |
| `answer` | Answer number being applied, or null |
| `corrections` | Private paths of applied send corrections in answer order; defaults to `[]` when missing |
| `merge_tip`, `merge_commit` | Approved worker tip and resulting squash commit, or null; containment may succeed without a new commit |
| `cleanup` | Cleanup result objects from the merge |
| `warnings` | Merge warnings when present, including a worker breaking change without `!` in the task subject |
| `denied_paths` | Union of worker denials, each with `path`, `reason`, `allow_path`, `run` and `turn`; empty when none |

Record loading checks required field types and status values. Additional
fields are retained for runner recovery metadata. Each task starts with
independent empty lists.

Events have `seq` starting at 1, `at` in epoch seconds, and `kind`:

| Kind | Fields |
|---|---|
| `flow` | `status`, `reason` |
| `task` | `task`, `status`, `reason`; a merged task also records `cleanup` and `warnings` |
| `lead_stop` | `task` or null, `status`, `reason`, `choices`; `provider_kind` from the run's last outcome when present |
| `denied_paths` | `task`, `role`, `denied_paths`; each new denial includes `path`, `reason`, `allow_path`, `run` and `turn` |
| `check` | `wave`, `exit`, `log`, `output` |
| `check_replaced` | `at`, `old`, `new`, `reason`, matching the saved `check_changes` entry |
| `reviewer` | `answer`, `worker`: the flow's saved reviewer changed |
| `fallback` | `task`, `role`, `from`, `to`, `cause`, `run`, `at`: a start went to a fallback worker |
| `end` | `status`, `reason`, `exit` |

Creation writes event 1 with kind `flow` and status `starting`. Event reads
can start after a sequence number and skip unreadable complete lines.

An answer has `n`, `at`, `task`, `kind`, `file`, `commit`, `worker`. Kinds are
`send`, `accept`, `review`, `worker`, `drop`, `withdraw` and `reviewer`;
optional values are null. A `reviewer` answer has a null `task`.
`worker` uses the worker option syntax. The answer append function takes
`flock` on `answers.jsonl`, allocates the number, copies a send source file
to `answers/<n>.md`, and appends the object with that path, all under the
same lock. Callers supply the source filename and do not allocate `n`.
A missing or empty correction is not appended.

Both logs use a single append write per complete line, followed by `fsync`.
Readers ignore incomplete last lines. Before appending, a writer preserves
any incomplete bytes in a private timestamped file and removes them from
the log while holding its lock. An unreadable complete answer line returns
`None` and still occupies a line number. Number allocation is greater than
the complete line count and every stored valid number. Answer numbers also
exceed every existing `answers/<n>.md` number, including copies left by an
interrupted append. Correction copies are created exclusively and never
replace an existing file. Cursor writes
cannot decrease `seq`; a missing cursor reads as 0, a malformed cursor is
an error.

### Output

Data goes to standard output; diagnostics and action lines go to standard
error. `--dry-run` text prints one announce line for the writer and one
for the reviewer on standard output; `--start` prints the same lines on
standard error, in the `emb run --dry-run` form:

```text
Team, Flow writer: codex gpt-6.1-sol · high · standard (flow.writer)
Team, Flow reviewer: claude opus · high (flow.reviewer)
```

A Codex worker's line names the speed that a start of its model gets from
`fast.codex` when the line is printed. In the dry run's JSON, `writer` and
`reviewer` each have `speed`, null for another engine.

A flow row set to Same as names `Single tasks Writer` or `Single tasks
Reviewer` and the corresponding `single.writer` or `single.reviewer`
source. Explicit worker options and plan workers use their source label
in place of the screen and `writer` or `reviewer` as the row, for example
`option, writer: claude opus · high (option)` or
`plan, reviewer: claude opus · default (plan)`. Unset effort prints as
`default`; differing model and effort sources are labelled separately as
in single-run announcements. JSON retains the `writer` and `reviewer`
objects with `engine`, `model`, `effort` and `source`; it includes no
announce lines. When engine and model match, text dry run and start add
`same model: writer and reviewer both resolve to <engine> <model>` on the
same stream as their worker lines. Different efforts still count as the
same model. This is a plain line, with no warning or report prefix; no
setting changes or refusal follows. Dry-run JSON has `same_model`, true
when engine and model match and false otherwise.

The text then prints the base commit, `rounds <n> fix rounds, at most <n+1> reviews
per task (<source>)`, the check as shell words (or `none`), numbered waves
with each task's declared files, `parallel <n> (<source>), stall <n> min,
whole-flow review on|off`, and the gap check line: `gap check: <command>`,
`gap check: skipped, <reason>`, or `gap check: ask the owner, then
<command>`. The rounds
source is `plan` when the plan sets `rounds`, otherwise `setting` (the
owner's `flow.review_rounds` minus one). When the plan or a task sets
`writer_check`, a `writer check` line follows the `check` line. It lists each
task with a resolved writer check and its commands as shell words, or `none`
for an empty list. Warnings print as `WARNING: <text>`. If the plan has a
check, the dry run adds `<task id>: writer_check runs the plan's check` once
per task whose resolved `writer_check` contains the plan's check argv, in
plan order. JSON has `plan`, `dir`, `base`, `writer`, `reviewer`,
`same_model`, `check`, `writer_check` (the plan value, or null when omitted),
`tasks` (objects in plan order with `id` and the resolved `writer_check`, or
null when unset), `rounds`, `rounds_source`, `parallel`, `parallel_source` (`plan`
or `setting`), `stall_minutes`, `whole_review`, `waves` (arrays of task
ids), `warnings`, `gapcheck` (the shell command, or null when skipped),
`gapcheck_status` (`run`, `skipped` or `ask`), `gapcheck_reason` and
`gapcheck_comparison` (null without `--previous`). The
decision follows `gapcheck.when` and the plan's task count. The command
names the flow's reviewer with `--engine`, `--model` and any `--effort`
when that reviewer came from `--reviewer` or the plan. With
`--gapcheck-use-team`, or when the flow reviewer comes from Team, the
command has no worker options and the Gap check reviewer row applies.
The lead uses `--gapcheck-use-team` when `--reviewer` supplies a model
chosen under the flow's policy. With `ask` for the gap check it carries
`--confirmed`. It always carries `--json`, and carries `--previous FILE`
when the dry run receives a complete result. In text and JSON the command
omits `--read` for the plan's own paths; `--plan` supplies them. Empty lists
and zero finding counts remain in JSON.

With `--previous`, the dry run compares the current plan with the earlier
result's saved flow snapshot. It prints `gap check repeat needed:` for
each structural change: added or removed tasks, changed `files` or `after`,
or changed waves. Files and dependencies compare by membership; waves are
recomputed with tasks in their saved or current order and compare by task
membership within each wave. It prints `gap check lead judgement:` for
tasks whose task text, subject or review focus changed, and for context or
failure-model changes, naming all affected tasks. Text compares exactly.
The lead judges these text changes under `skill/references/gap-check.md`;
a repeat check covers the whole plan. Workflow plans keep the lead's
judgement.

An incomplete earlier check, a result without a saved plan, or a saved
non-flow plan also prints `gap check repeat needed:`. Incomplete means a
parse error, uncovered steps or unknown steps. The dry run still validates
the result's history. For an incomplete result it prints a recovery action:
complete that check, or run a whole-plan check without passing it as
`--previous`. The printed gap check command omits the incomplete result.
Comparison findings print independently of `gapcheck.when`; skip and ask
behaviour still applies, and a repeat recommendation grants no permission
to run a check. No output says that no repeat is needed.

JSON `gapcheck_comparison` has `previous` (the absolute earlier result
path), `repeat_needed` (true when there are repeat reasons, otherwise
null), `reasons`, `judge` and `recovery` (the incomplete-check action, or
null). These carry the same findings as the text lines.

`--start` prints:

```text
flow <id>
branch ember/flow/<id>
worktree <path>
```

The resolved worker lines and any same-model line follow on standard
error. Its action line is `next: emb flow --watch <id> --json`. `--resume` prints
`flow <id>`. `--lead` prints `queued answer <n>: <kind> for <task>`, with
` (replaces answer <m>)` or ` (withdraws answer <m>)` when an unapplied
answer is replaced or withdrawn, then `flow <id>` when it starts a runner.
A reviewer change prints
`queued answer <n>: reviewer <worker> for the flow's later reviews`. Both end with the same watch action.

`--watch` polls files once a second. It returns on an unread lead stop or
the current attempt's terminal outcome. A missing runner in a nonterminal
flow gives `runner_lost` after the startup grace period. A stopped flow
without a runner returns immediately, including when its stop events were
already read. A completed flow returns its current terminal outcome even
when its end event was already read. Events before the latest startup or
`flow running` event remain history and do not end a resumed watch.
After a startup reservation, the stored status applies only when
`runner.started_at` is at or after the reservation timestamp. If the new
runner never writes its record and the reservation expires, watch reports
`runner_lost` with exit 72, even if the previous attempt failed or stopped.

Watchers share `watch.json`. A separate `watch.lock` serializes event
selection, reporting and cursor advancement; the cursor advances only
after output is flushed. An interrupted watch exits 74 without advancing
its cursor. Repeated reports of an idle stopped flow describe current task
states and choices without delivering the same event again.

The JSON watch report contains:

| Field | Value |
|---|---|
| `event` | `lead_stop`, `end` or `runner_lost` |
| `flow`, `status`, `reason` | Flow id and current state |
| `check_output` | Last 20 lines of the latest check's stored log tail if that check failed; null if the tail is empty or whitespace-only, the latest check passed, or no check has run |
| `exit` | Null at a lead stop, 0, 79 or 82 at the end, 72 when the runner is lost |
| `branch`, `worktree`, `tip`, `dir` | Flow branch, worktree, tip and source checkout |
| `tasks` | Task reports in plan order |
| `stops` | Unread lead-stop events with their sequence, task, reason and available choices |
| `abandoned` | Retained branches of dropped or replaced writers |
| `next` | The action line, also printed on standard error |
| `report` | List of report lines, also printed on standard error after `next`; empty when none apply |

Each task report has `id`, `status`, `reason`, `round`, `writer_run`,
`branch`, `worktree`, `merge_commit`, `outside_files`, `denied_paths`, `cleanup` and
`choices` (the available `emb flow --lead` command forms). `findings`
counts `must`, `should` and `lead` across latest and retained findings;
`finding_details` holds the finding objects, including each finding's
one-based review `round` and reviewer `run`. Missing round or run values
are null, not inferred. `latest_review` holds `round`, `run`, `verdict` and
`findings` (severity counts from that review alone), or null with no review.
Missing fields in older review entries are null.
Cleanup results retain the branch and reason when cleanup keeps
work; the task report includes its worktree.

Text reports print the flow state, one line per task with its reason,
latest review, finding objects, choices, retained cleanup details and stop events.
Each task's non-empty `outside_files` prints directly under its task line,
one indented `outside file: <path>` line per path. An empty list prints nothing.
These paths print at the existing watch stops and end reports.
Retained abandoned branches print separately.
A failed latest check's non-empty log tail prints under `check log output:`,
with each line indented. At most the last 20 lines of the runner's stored
4,000-character tail print, without parsing test output. The log path stays
in the failure reason. An empty or whitespace-only tail, a passing latest
check or no check prints no log output.

At a lead stop the action says to report every stop and choice to the
owner, then watch again if a runner is live; otherwise an answer starts
the runner. At a successful end it says to review the flow branch and run
`emb merge <flow branch> --into <your branch> --verdict keep --note '<verdict line>' --dir <dir>`.
An end with unmerged tasks first says to report them to the owner. A failed
pending wave check says to fix the flow branch with an `emb run` and
merge, then resume. At wave 0 the line is
`next: correct the check <shell argv> or commit a correction to the flow branch <branch> (an emb run on <worktree>, then emb merge <its branch> --into <branch> --verdict keep --note '<verdict line>'), then emb flow --resume <id>`.
Other failures name `--status`; runner loss names `--resume`.

The following report lines follow the action line on standard error,
including with `--watch --json`:

| Case | Report line |
|---|---|
| Lead stop, no live runner | `report: lead stop on <task>; no runner is live and the owner's answer starts it; give the reason as printed, list every printed choice by its option with what it does, and recommend one` |
| Lead stop, live runner | `report: lead stop on <task>; the runner is still live for the other tasks; give the reason as printed, list every printed choice by its option with what it does, and recommend one` |
| Lead stop after capacity | `report: capacity on <task>; recommend only the same-worker retry` |
| Done with latest or retained `lead` or `should` task findings | `report: <lead count> lead and <should count> should findings remain on merged tasks; inspect each before merging` |
| Done with merged tasks that have outside files | `report: <count> merged tasks changed files outside their declared files: <task> (<file count>), <task> (<file count>); inspect each before merging` (singular `task` for one) |
| Exit 82, status `failed` with `check_pending` set, wave 0 | `report: the check failed on the base; correct the check or the flow branch, then resume; when the check command is wrong, replace it with emb flow --resume <id> --check '<JSON argv list>' --reason '<text>'` |
| Exit 82, status `failed` with `check_pending` set, wave greater than 0 | `report: the check failed after wave <n>; fix the flow branch, then resume; when the check command is wrong, replace it with emb flow --resume <id> --check '<JSON argv list>' --reason '<text>'` |
| Exit 82, every other case | `report: tasks unmerged; report every task's status and reason; leave the unmerged work and the flow branch to the owner` |
| Exit 72 | `report: the runner is gone; work may still be running` |

Watch prints one report line per delivered stop event. With no new stop
events, it prints one per task currently `stopped` or `conflict`. A
flow-level stop uses the flow id in place of `<task>`. A stop with saved
`provider_kind: capacity` prints only the capacity line for that stop.
The done report counts all latest and retained task findings and prints both
counts. Zero `lead` and zero `should` findings print no findings report.
The outside-files report lists merged tasks in plan order with each count,
once per done report; no outside files prints no outside-files report.
Every user-facing flow command that exits 82 or 72 prints the corresponding
report line after its action line. `<n>` is the flow's recorded wave. When
the flow record cannot be read, exit 82 prints the unmerged-tasks line.
Flow `next:` lines remain in place when workers have pending owner actions;
the single-run owner wait does not suppress them.

`--status FLOW --json` prints the status fields from `flow.json` plus `runner_live`, `check_output`
and `reports` (the done report lines, or `[]`). Text status prints those
report lines on standard output. JSON includes the full `check_changes`
history. Text status with replacements prints
`latest check replacement: <JSON object>` for the last entry, including
`at`, `old`, `new` and `reason`; no replacement prints no such line.
`check_output` has the same string-or-null value as the watch report, including
after a resume: a passing check replaces an earlier failed check's output
with null. Text status prints the same bounded tail under `check log output:`
when present, and omits it otherwise. Each JSON task entry has its saved
`writer_check`, with null for an unset or absent value. Each task has
`latest_review` as in watch reports, and its `findings` objects include
`round` and `run`, with null for missing values. Text status prints the
latest review's counts separately and each finding with its round and run.
Each task's non-empty `outside_files` prints directly under its task line,
one indented `outside file: <path>` line per path; an empty list prints nothing.
`queued_answers` lists the unapplied answers in effect, oldest first, each
with `n`, `task`, `kind`, `worker` and `replaces` (the numbers of the
answers it replaces). Text status prints one
`queued answer <n>: <kind>[ for <task>][ <worker>]` line for each.
Text status prints one
`fallback: <role> <from> -> <to> (<cause>) run <run>` line under a task for
each entry of its `fallbacks`.
Each task has `provider_wait`: null, or the `run`, `kind`, `message` and
`since` of the provider wait saved for the open turn of its running writer
or reviewer run. A task with a wait and no stored reason shows
`<run> waits for the provider (<kind>): <message>` as its `reason`.
Each task's `denied_paths` combines retained and current writer and reviewer
denials, with the run and turn for each entry. Top-level `denied_paths` is their
union with a `task` id on each entry; flow listings include this union too.
No denials gives `[]`. Watch task reports include retained `denied_paths`.
Text status names each denied path, reason, run and turn. The saved plan
title is for Overview. Text status prints the top-level status fields,
formats `check_output`, `reports` and `check_changes` separately, and follows
them with each task's state and reason.
`--status` alone lists flows oldest first as
`<id>  <status>  <n>/<m> merged  <dir>`, or as JSON objects containing `id`,
`status`, `reason`, `dir`, `branch`, `runner_live`, `merged`, `tasks`
(the task count), `review_budget` and `denied_paths`. Text status prints
the review budget in its saved unit with its source. An unreadable flow is
skipped with `emb flow: skipped <error>` on standard error.

### Exit codes

| Code | Meaning | Action line |
|---|---|---|
| 0 | Dry run printed, flow started, answer queued, runner resumed, flow cancelled, lead stop reported, or every task merged | Watch reports give their next action |
| 1 | Unexpected error or unreadable settings database | `next: emb flow --status`; database errors name an owner action |
| 64 | Invalid option combination, plan, replacement check or reason, flow, task, worker, commit or claim, or an empty or whitespace-only plan `read` file on `--dry-run` or `--start` | `next: emb flow --help` for invalid options, plans or empty read files, a worker's owner action, the claim action or `--status` |
| 65 | The plan directory is not in a checkout, or `--cancel` names an unknown flow | Repeat `--dry-run` with `dir` inside a checkout, or `next: emb flow --status` |
| 66 | Unreadable plan or correction, or missing plan directory | `next: ls -l <path>` |
| 69 | Missing git, tmux, engine or driver, disconnected engine, unusable runtime folder, or a worktree folder inside any Git working tree or the source repository's git folder | `owner:` naming the fix |
| 70 | Flow branch or worktree creation failed | Prune worktrees, then repeat the start |
| 71 | Runner session failed to start | `next: emb flow --resume <id>` |
| 72 | Runner lost before the flow ended | `next: emb flow --resume <id>` |
| 74 | Interrupted watch; cursor unchanged | `next: emb flow --watch <id> --json` |
| 75 | Runner live or starting, replacement check without a failed flow and pending check, answer not allowed, flow already done, indeterminate preparation on resume, cancellation pending, cancellation of an ended flow, the 60-second cancellation deadline passed, or a lead answer on a cancelled flow | `--status` for indeterminate preparation or the cancellation deadline, `--status`, `--watch`, or `--resume` for a cancelled lead answer |
| 79 | Flow-worktree or task-run preparation failed | Inspect the named log, then `emb flow --resume <id>` |
| 82 | Flow failed, was cancelled, or ended with tasks unmerged | The watch report's next action |

Every nonzero exit prints an `emb flow:` diagnostic or watch report and
one `next:` or `owner:` line. Flow folders, queued answers and unmerged
work remain after a startup failure.

## `emb panel`

Asks members the same question in parallel read-only `emb run` runs.
Each run is closed after its answer is read. Ember writes `summary.md`
with the question, member outcomes and every available answer.
`--recover` collects unfinished turns without asking the question again.
`--retry` asks one failed or not-started member again, or continues all
known unstarted members in one command. `--close` closes open member runs
without force.

### Options

| Option | Does |
|---|---|
| `--question-file FILE` | Start a panel with the UTF-8 question in `FILE`; it must contain a non-empty line |
| `--dir DIR` | A folder in the checkout members read; defaults to the current folder; the panel records the checkout top |
| `--question-only` | Use Ember's empty checkout for a self-contained question |
| `--member W` | A member as `<engine>:<model>[@<effort>]`; repeatable, replaces the saved member list |
| `--claim ID` | Resolve saved members with this claim's choices; member runs receive no claim |
| `--read PATH` | An additional path members may read; repeatable; each path must exist |
| `--stall MINUTES` | Positive minutes without a member's screen changing before a stall; default 10 |
| `--timeout MINUTES` | Positive minutes from the first start, recovery or retry until the panel stops waiting; default 30 |
| `--dry-run` | Validate inputs and members, print their resolved efforts and sources, and start nothing |
| `--status [PANEL]` | Print one panel record, or list panels oldest first |
| `--recover PANEL` | Collect unfinished members under the panel's lifetime lock |
| `--retry PANEL MEMBER` | Retry a member by its printed number, or pass `unstarted` to start only members that never launched |
| `--close PANEL` | Close every open current or retained member run without force |
| `--json` | Print JSON in every mode |

Exactly one mode is required: `--question-file`, `--status`, `--recover`,
`--retry` or `--close`.
`--dir`, `--member`, `--claim`, `--read`, `--dry-run` and `--question-only`
require `--question-file`. `--question-only` cannot be used with `--dir` or
`--read`. `--stall` and `--timeout` apply to a start without
`--dry-run`, or to `--recover` or `--retry`. Minutes must be finite and greater than zero.
Invalid combinations exit 64 with `next: emb panel --help`.

Preview and start read the question, resolve the source checkout, check
that each `--read` path exists, read choices and the claim, and validate
the selected members and source commit. Access failures encountered later
are reported by the member. Git location variables are removed from the
environment used by these checks and runs. An invalid, gone or unknown
claim exits 64 before any member starts.

If any selected member uses Codex, preview and start both check trust for
the exact root identified by the common Git directory, including when
`--dir` names a linked checkout. A failed check exits 69, names the affected
members and prints one `owner:` action. No panel record, member run or
session is created. To explicitly choose a different set, name it with
`--member`.

Dry run stops after these checks. It does not check tmux, runtime locking,
record storage, sandbox readiness or member launch. A start requires tmux,
acquires its new panel's lock, creates the record and publishes its id. The
lock remains held through execution and finalization.

### Question-only panels

```bash
emb panel --question-only --question-file question.md
```

The first start creates `$XDG_DATA_HOME/ember/panel-input` (default
`~/.local/share/ember/panel-input`), a private Git checkout with an empty
commit. Preview can show the planned path before the checkout exists and
does not create it. The question and replies are in the panel's state folder;
`--question-only` supplies no `--read` or standing `sandbox.read` paths.

If the panel selects Codex and the checkout is not trusted, the first start
stops after creating the checkout. Open Codex in the path named by the
`owner:` line and choose to trust it, then repeat the start. Later questions
use the same checkout and trust entry. Other repositories still require
their own trust.

### Members

Panel members use repeatable `--member <engine>:<model>[@<effort>]`
options. Engines are `codex`, `opencode` and `claude`; models contain no
whitespace or `@`, and efforts contain lowercase letters. Model names
may contain slashes and colons. OpenCode members use full ids, such as
`--member opencode:openrouter/deepseek/deepseek-v4.1-flash-1017` or
`--member opencode:anthropic/claude-sonnet-4`. A panel has one to eight
members. The same `<engine>:<model>` twice is refused, even with different efforts.
Malformed, repeated or ninth members exit 64 with `next: emb panel --help`.

When any `--member` is given, those members are used in option order.
They do not require shortlist entries, and the saved `panel.members`
value is not used. Otherwise members come from `panel.members`, resolved
with `--claim` when supplied: request, claimed one-time choice, standing
setting, then the empty default. A saved row must be `set`. Each other
row is left out with its reason, as is a saved member that fails an
engine or effort check. Each exclusion is recorded in `left_out` and
reported on standard error as `emb panel: left out <value>: <reason>`.

Every explicit member is checked before any run starts: engine on (64),
connected (69), driver present (69), effort accepted (64). The first
failure stops selection. The connection uses the engine status cache,
or checks the engine when no usable cache exists. No member left exits
64; when every saved member was excluded, the diagnostic says
`no panel member to run: every saved member was left out`. Exclusions
are printed before the action line:
`owner: name the members with --member <engine>:<model>[@<effort>], or set Panel on the Team screen`.

Effort comes from an explicit `@effort`, then a saved member's shortlist
entry, then the driver's default for the model. A null default leaves
the choice to the engine; only non-null efforts are validated. The
resolved effort and source (`option`, `request`, `one-time` or `setting`)
are recorded for each member. The single-worker reviewer row does not
supply a panel member's effort.

Claude members run through the Claude CLI. `single.writer_as` and
`single.reviewer_as` are not read; panels have no subagent members.

### Brief

Every panel member receives the same `brief.md`. Its first line is
`Panel <panel id>: <first non-empty question line, stripped>`. The run's
subject is that line, cut to 72 characters. A blank line separates it from
these rules:

```text
You are one of several models answering the same question on your own.
Someone else will compare the answers, so answer fully, in your own words.

Rules for this answer:
- Put your whole answer in your final message, in Markdown. Nothing you write to a file is read.
- Create, edit or delete no file, and change nothing in git.
- Read the repository in your own working folder. Use the web only if your tools offer it.
- Name your sources: a file path, or a URL you opened.
- Say plainly where you are unsure or where the evidence is thin.
```

A blank line, `The question:`, another blank line and the question follow.
The brief ends with one newline. Members are not told the other members'
models.

Each member's `emb run` start appends its effective read paths under
`## Sources to read` when that heading is absent, as described under
`emb run`. The shared panel brief is kept separately from those saved run
briefs. A question-only brief says no repository files are supplied.

### Running

With a nonempty `worktree.prepare` command for the repository, every
member's detached worktree is prepared before any member session starts.
Preparation uses the execution and failure rules under `emb run` and
writes each member run's `prepare.log`. The panel deadline begins when
members start, after preparation. With no command, preparation adds no
record, output or exit code.

A preparation failure, preparation timeout or cancellation during
preparation permanently stops admission. No member session starts;
failing members are `failed`, unlaunched members are `not started`, and the
panel is `incomplete` with exit 79. Records and worktrees stay. The
diagnostic names preparation logs and the `next:` line gives a fresh
panel invocation. A single-member retry of this batch is refused (75).
Closing its runs removes owned worktrees with no worker turn, including
changes left by preparation. Recovery starts no new member.

Ember rechecks Codex trust after preparation, before releasing the first
member. If trust is lost during preparation or at this check, no member
session starts. Ember names the trust refusal and gives the owner action
and the batch retry command. A refusal after release is a member failure;
completed answers remain in the panel.

Each member runs through its own Core instance in a daemon thread, with
its own output buffers. Threads start in member order, one second apart
(`START_SPACING`). Before any member starts, the panel records the source
checkout's `HEAD` as `base`. Every member reads that commit in its own
detached worktree, with the panel's `read` paths, no claim, no trailers and
no terminal window. Uncommitted source paths produce read-only start
warnings; source edits during a turn do not appear in the member's tree.
For a repository panel, the shared brief tells members to read their own
working folders. The member's model and resolved effort are passed
explicitly; single-run menu rows do not supply the effort.

The coordinator observes stop requests and the deadline at intervals of at
most one second. `--stall` defaults to 10 minutes per member attempt. A
start that exits 124 is collected once with `Core.recover`; another 124
leaves the member `stalled` and its run open. No recovery sends another
question. `--timeout` defaults to 30 minutes from the first member start,
after preparation when configured. At the deadline active jobs become
`timed out`; member turns keep running.

SIGINT, SIGTERM and SIGHUP request a stop. Active members become
`interrupted`, pending members become `not started`, and the panel exits
74, except during preparation as described above. A stop or deadline
writes the record and summary, flushes captured member diagnostics, then
accepts no further panel-file or output writes
from member threads. Member runs are not interrupted or force-closed.

Member statuses:

| Status | Meaning |
|---|---|
| `pending` | The member thread has not begun |
| `starting` | The thread began; no run id has been saved |
| `running` | The run id has been saved |
| `answered` | Exit 0 with a nonblank reply |
| `failed` | Another exit, an unreadable run record or reply, a missing or blank successful reply, or an unexpected exception |
| `stalled` | The collection attempt exited 124 |
| `timed out` | The panel deadline ended the wait for this job |
| `interrupted` | A stop request or exit 74 ended the wait |
| `not started` | The panel stopped before the member began |

Every readable reply is retained and displayed, including replies from
failed members. A failed member's reason comes from its failed attempt;
recovery progress messages are excluded. An empty string from Core exits
80 with its no-reply diagnostic. A successful whitespace-only reply has
reason `empty answer`.

An answered or failed member's run is closed without `--force`, removing
its clean detached worktree. Changed worktrees are kept with a warning
naming the explicit discard command. A refused close sets `close_error` and emits a warning naming `emb run --close <run>`;
it does not change the member outcome. Closes admitted before the cutoff
may finish afterward. Such a member remains unfinished in the panel until
recovery reads its run's final state. No close is admitted after the cutoff.

Changed paths remain warnings: the member stays `answered`, its `changed`
list holds absolute paths in its own worktree, and the panel exits 83.
Uncommitted-path start warnings do not populate `changed` or cause exit 83.
Every member warning is prefixed `WARNING: member <n> (<engine>:<model>): `. Core standard output
and standard error are appended to `members/<n>.log`; member action lines
stay in those logs. The panel also reports Codex trust refusals and their
owner action in the result. A persistence failure stops scheduling, preserves
existing artifacts and raises a panel error naming the panel; the command
reports exit 1 with the panel status action.

### Panel records

Panel folders share `$XDG_STATE_HOME/ember/runs/` with runs and flows. Their
ids are `panel-<yyyymmdd>-<hhmmss>-<6 hex digits>`, with a UTC timestamp.
Each panel folder and its `members/` folder are mode 700; files are mode
600. Creating an existing panel folder is refused.

| File | Holds |
|---|---|
| `panel.json` | The panel record, replaced atomically |
| `question.md` | The original question text |
| `brief.md` | The shared member brief |
| `summary.md` | The question, outcomes and full available replies, in member order |
| `members/<n>.log` | Member `n`'s captured Core output and diagnostics across attempts |

The caller holds an exclusive nonblocking `flock` on
`$XDG_RUNTIME_DIR/ember/locks/<panel id>.lock` before creating the panel
and throughout execution and finalization. A second holder is refused.
`live` probes this lock on a new open file description; the kernel drops
the lock when the process ends. Within the process, one mutex serializes
record, summary, log and warning writes. `save` validates the record,
updates `updated_at` and atomically replaces `panel.json`.

| Panel field | Value |
|---|---|
| `schema_version` | Integer 1 |
| `id` | Panel id |
| `status` | `running`, `done` or `incomplete`; a stopped preparation batch is incomplete; retry requires every member to be answered for `done`, other start and recovery outcomes require no unfinished members |
| `admission` | Optional preparation admission state: `preparing`, `admitted` or `stopped`; absent when preparation is not configured |
| `admission_members` | Member numbers in a `preparing` or `stopped` batch, when recorded |
| `dir` | Absolute checkout top |
| `base` | Commit every member reads, including retries; null before pinning or in a record without this field |
| `question_only` | Present and true for a question-only panel |
| `question_file` | Absolute source question path |
| `read` | Absolute additional read paths |
| `claim` | Claim used to select members, or null; not passed to runs |
| `stall_minutes`, `timeout_minutes` | Limits of the latest start, recovery or retry |
| `started_at`, `updated_at`, `ended_at` | Epoch seconds; `ended_at` is null until finalization |
| `exit` | Null while running, then 0, 79, 83 or 74 |
| `members` | Member records in start order |
| `left_out` | Saved members excluded from selection, each with `value` and `reason` |

| Member field | Value |
|---|---|
| `n` | One-based position |
| `engine`, `model`, `effort`, `source` | Selected member; effort may be null for the engine default |
| `status` | One of the member statuses above |
| `run` | Run id, saved when Core prints it, or null |
| `speed` | Speed from the member's run record, or null when absent or before the run starts. Panel status JSON includes this field. |
| `exit`, `reason` | Last attempt's exit and failure reason, or null |
| `trust_root` | Exact folder Codex refused before launch, when applicable |
| `unstarted` | True when no attempt has reached session launch; false when a session launch was attempted or launch is uncertain; absent in older records and before the first attempt |
| `reply`, `bytes` | Reply path or null, and its UTF-8 byte count, initially 0 |
| `changed` | Changed paths without duplicates, initially empty |
| `denied_paths` | Retained denials with `path`, `reason`, `allow_path`, `run` and `turn`; absent in older records or empty when none |
| `seconds` | Elapsed time across member jobs for the current run, including collection and closing; reset on retry, null before a job begins |
| `closed`, `close_error` | Whether the run was closed, and any close refusal reason; panel close tracks remaining open current and retained runs |
| `attempts` | Attempts with `kind` (`start`, `stall`, `recover`, `retry`), epoch `at` and `exit`; optional `run` holds a retained run id or null |

Loading defaults a missing `base` to null and rejects other missing required or
unknown fields, wrong types and unknown status values. Panel listing returns
panels oldest first by `started_at`, then id, with unreadable panel folders reported separately. `emb run --status`
and Overview skip panel folders and list member runs as ordinary runs.
`emb flow --status` lists flows only.

Ember writes the summary; it does not ask another model to summarize. The
header contains the panel id, checkout, local ISO 8601 start time to the
second, member count, answered count and panel status. The question comes
next. Each member section contains its number, engine, model and effort
(`default` for null), followed by ` · <speed>` when recorded, then status,
exit, elapsed seconds rounded to the nearest integer, run id and byte
count. Null exit, elapsed time and run id
are shown as `-`. Changed paths and a reason appear when present, followed
by the whole reply or `(no answer)`. An unreadable reply is shown as
`(the reply file cannot be read: <error>)`. A final `Left out` section
lists exclusions when present. The summary is replaced atomically after
every completed member, at finalization and after recovery.

### Recovery

Recovery requires the panel's lifetime lock. It collects members in
`starting`, `running`, `stalled`, `timed out` or `interrupted`, in parallel
without start spacing. When there is no saved run id, members known to
have never launched become `not started`; other pending or unfinished
members become `failed` with reason `the panel ended without saving this
member's run id`. Recovery starts no new run. Runs retained only in retry
attempts are not recovered.

An already closed run is read without calling `Core.recover`. Its stored
terminal exit classifies the outcome: a successful nonblank reply is
answered; a stored failure or missing answer remains a failure. Other runs
receive one `Core.recover` call. A previously collected turn with a readable,
nonblank reply is answered even when its stored exit still describes an
earlier wait. When recovery collects nothing and there is no such answer,
the run's stored nonzero exit and reason are retained, including a launch
failure before any turn started. Readable replies and change evidence are
retained from the member record, run
record and original diagnostics. Missing new warnings do not erase earlier
changed paths.

Each attempt is saved with `exit: null` before it runs and filled afterward.
A start's exit 124 is saved before the `stall` attempt begins. Recovery
updates the stall and deadline limits and adds a `recover` attempt. An
active recovery job becomes `interrupted` or `timed out` when the current
stop condition ends its wait, regardless of its earlier status.

When there is nothing to collect, recovery still saves no-run failures,
reconciles the panel's terminal status and exit, and rebuilds the summary
before reporting that nothing remains to recover (75).

### Retry

`emb panel --retry PANEL MEMBER` holds the panel's lifetime lock for the
whole operation. `MEMBER` is the one-based number printed on member lines.
A failed, stalled, timed-out, interrupted or not-started member can be
retried. Answered, pending, starting and running members are refused (75).
An unknown panel or member number exits 65.

A batch whose preparation stopped admission normally requires a fresh
panel invocation. If Codex trust stopped admission, eligible members can
be retried from the saved panel by number or with `unstarted`.

`emb panel --retry PANEL unstarted` starts only members known to have
never launched a session across all attempts. It keeps existing replies,
uses the saved question and commit, and leaves already started sessions
to `--recover`. A missing run id or a later pre-launch refusal does not
resolve an earlier uncertain launch. It exits 75 when there are no eligible
members. If Codex is still untrusted, retry exits 69 before closing or
replacing any run.

Before launching, retry closes the member's old run without force, even
when its record is failed or closed. A refused close exits 75 and names
that run; no new run starts. Each close result updates `closed` and
`close_error` and saves the panel. A successful close is followed by a
`retry` attempt with `at`, `exit` initially null and `run` (the old id, or
null when no id was saved). Its exit is filled when the new start returns.
Existing attempts remain. Records without the optional attempt `run`
field still load.

Retry starts a read-only run per selected member using the saved brief,
checkout, engine, model, effort and read paths, in a new detached worktree
at the panel's saved `base`, even if the source checkout's `HEAD` moved. A panel without
`base` first takes a retained member run's base when available, otherwise
the checkout's current `HEAD`. It waits as a panel start does, including
stall recovery and the panel deadline. `--stall` and `--timeout` have the
same defaults as start and recovery. While it runs, the panel is `running`
with `ended_at` and `exit` null. The member's previous outcome, reply,
changed paths and elapsed time are replaced; other members are not retried.

Afterward, retry sets `ended_at` to the current time and rewrites
`summary.md`. Its panel is `done` only when every member answered,
otherwise `incomplete`. Start and recovery retain their rule: `done` when
no member is unfinished, even when a member failed or never started.
Retry returns the recomputed panel exit: 79 for stopped preparation, 74
if interrupted, 0 if every member answered without changed paths,
otherwise 83.

### Close

`emb panel --close PANEL` holds the panel's lifetime lock for the whole
operation. It inspects the current run and ids retained in `retry`
attempts. Runs whose record status is neither `closed` nor `failed`, and
failed runs with a sent turn, need session closure; the saved member
`closed` flag does not determine this.
Each such run is closed as `emb run --close RUN`, without force. The
command also retries detached-worktree removal for closed and failed runs,
including retained attempts. It reloads each run under its command and record
locks. A sent turn, uncertain delivery, a collected writing turn or a live
session refuses removal and leaves the member open with the reason.
A closed read-only run with a detached worktree is exempt from the
sent-turn refusal: after `emb run --close RUN --force`, panel close removes
its clean detached worktree if still present and does not refuse because
the turn remains recorded as sent.
Clean detached worktrees are removed; changed ones and their recorded paths are kept with a warning naming
`git worktree remove --force <path>`. These warnings do not make the close
fail. A refusal does not stop attempts to close other runs. Duplicate ids within a member
are closed once. After each close, the member's `closed` flag reflects
whether any current or retained run remains open, `close_error` holds
refusal reasons or null, and the panel is saved. A missing or unreadable
run record is reported as a refusal. Member outcomes and the panel's
status and result exit are unchanged.

Text output has one line for each close or detached-worktree cleanup,
with the member number, run id and `closed` or the refusal reason:

```text
member 1 · run codex-20261102-101500-a1b2c3 · closed
```

JSON contains `panel`, the close command's `exit`, `members` and `next`.
Each `members` entry has `n`, `run`, `closed` and `close_error`. A member
with multiple affected runs has multiple entries. Closed and failed runs
appear when their detached worktrees are removed or kept with a warning.
When no run needs closing or worktree cleanup, there are no result lines,
or an empty `members` list.
The command exits 0 when every open run closed or none was open, and 75
when any close was refused. An unknown panel exits 65. The next action is
`next: emb panel --status PANEL`, also printed on standard error.

Retry and close refuse a held panel lock with 75 and
`next: emb panel --status PANEL`.

### Output

Data goes to standard output. Diagnostics go to standard error as
`emb panel: <message>`. Saved members left out are named there before a
start or dry-run result. Each failed command prints one `next:` or `owner:`
line. Member diagnostics stay in their logs except the warnings described
under Running and the grouped trust refusal.

A start, recovery or retry in text mode first prints `panel <id>` and
flushes it. In both text and JSON modes, each member's line is printed and
flushed on standard error when that member ends:

```text
member <n> <engine>:<model> · <effort or default>[ · <speed>] · <status> · <seconds>s · exit <exit or -> · <bytes> bytes · run <run or ->
```

Seconds are rounded to the nearest integer. Unknown elapsed time is `-`
without a seconds suffix. Exit zero is printed as `0`. After waiting, text
mode prints `left out <value>: <reason>` for each excluded member and
`summary <absolute path to summary.md>` on standard output.

With `--json`, a start, recovery or retry prints one object, without an id
announcement before it:

```json
{
  "panel": "panel-20261102-101500-a1b2c3",
  "status": "done",
  "exit": 0,
  "dir": "/abs/checkout",
  "folder": "/abs/state/ember/runs/panel-20261102-101500-a1b2c3",
  "summary": "/abs/state/ember/runs/panel-20261102-101500-a1b2c3/summary.md",
  "members": [],
  "left_out": [],
  "next": "next: read <summary>, then compare the answers"
}
```

`members` contains each panel record member dictionary except `attempts`;
the empty list above stands for those dictionaries. `left_out` contains
`{"value", "reason"}` entries. `next` contains the same complete action
line printed on standard error.

An initial trust refusal in preview, start or retry with `--json` prints
`status: "blocked"`, `exit: 69`, `dir`, `blockers` and `next`, plus `panel`
for a retry. Each `blockers` entry has `kind: "codex_trust"`, the trust
folder `dir`, a `message` and the affected `members` (`n`, `engine`,
`model`). Results and status for an existing panel include `blockers`
when member attempts recorded trust refusals.

A text dry run prints `checkout <dir>`, then
`member <n> <engine>:<model> · <effort or default>[ · <speed>] · <source>`
per member, then the left-out lines. Its JSON object has `dir`, `members`
and `left_out`. Each member has `n`, `engine`, `model`, `effort`, `speed`
and `source`. `speed` is the one a start of a Codex member gets from
`fast.codex` when the dry run is made, and null for another engine.
A successful dry run prints no next action.

`--status PANEL` prints each top-level record field except `members` and
`left_out` as `<field>: <value>`, adds `live: true` or `live: false`, then
prints the member lines above with ` · last screen change <epoch or ->`
appended. Its JSON object is the complete panel record plus `live`, which
reports whether the lifetime lock is held, and `last_screen_change_at` on
each member. This activity time comes from the member's current run record,
and is null (`-` in text) when no activity is recorded or the run record
cannot be read. Zero is a recorded timestamp, not an absent value.

For a `starting` or `running` member while the panel is `running`, status
adds the current collection interval to the member's stored `seconds`.
Elapsed time accumulates across recovery; a retry's replacement run starts
its own timing. Status snapshots do not write these values to `panel.json`.

Member diagnostics retain `denied_paths` across attempts. Status combines
them with denials from current and retained runs, each with `path`, `reason`,
`allow_path`, `run` and `turn`. Top-level `denied_paths` is the union with
`member` set to the member number; panel listings include this union too.
No denials gives `[]`. Text status includes denial lines for members with
reported paths, including ended members. Panels add no denial event stream.

`--status` lists readable panels oldest first, by start time then id:

```text
<id>  <status>  <answered>/<n> answered  <dir>  <subject>
```

Each panel line is followed by status member lines for its `starting` and
`running` members and members with denied paths, with elapsed seconds and
last screen-change time.
The subject is `Panel <id>: <first non-empty question line>`, cut to 60
characters. If the question file cannot be read, the listing names that
file on standard error and uses `(question unavailable)` as the question.
An unreadable panel record is skipped with `emb panel: skipped <error>`.
No panels prints no text, or `[]` with `--json`. The JSON list contains
objects with `id`, `status`, `live`, `dir`, `answered`, `member_count` (an
integer), `running_members`, `denied_paths`, `exit` and `started_at`; there is no `members`
key in this list form. `running_members` contains `n`, `seconds` and
`last_screen_change_at` for each `starting` or `running` member, or `[]`
when there are none. In one-panel status, `members` remains the array of
member records. Status prints no next action on success.

The result's next action is printed on standard error, including exit zero:

| Case | Line |
|---|---|
| Exit 0 | `next: read <summary>, then compare the answers` |
| Codex trust refused during launch | `owner:` names the trust folder; when members can be continued, the same line gives `emb panel --retry <id> unstarted` |
| Exit 83, no unfinished member | `next: read <summary>; report each member that is not answered or changed paths to the owner` |
| Exit 83 or 74, an unfinished member has a run id | `next: emb panel --recover <id> (collects <k> unfinished members), or read <summary> now and close each open run with emb run --close <run> --force` |
| Exit 74 without a known unfinished run, or exit 83 with unfinished members but no run ids | `next: emb panel --status <id> and emb run --status; panel recovery cannot collect a member without a saved run id` |

`k` counts unfinished members with saved run ids. A persistence failure
exits 1 naming the panel id and `next: emb panel --status <id>`; existing
artifacts remain available.

### Exit codes

| Code | Meaning | Line |
|---|---|---|
| 0 | Every member answered and changed nothing, a dry run or status printed, or close left no open runs | The result's next action; none for dry run or status |
| 1 | Unexpected error, broken panel record, persistence failure, or unreadable settings database | `next: emb panel --status [<id>]`; for the database, `owner: repair or remove the settings database the message names` |
| 64 | Usage error, empty question, invalid or repeated or ninth member, no member to run, explicit engine off or effort refused, invalid or gone or unknown claim, or unknown panel in status or recovery | `next: emb panel --help`, the member or engine owner action, the claim action, or `next: emb panel --status` |
| 65 | The source is outside a git checkout, or retry/close names an unknown panel or retry names an unknown member | `next:` gives the checkout and question-only options, or `emb panel --status [<id>]` |
| 66 | Unreadable question, missing or non-directory `--dir`, or nonexistent `--read` path | `next: ls -l <path>` |
| 69 | Codex trust refusal before launch, unavailable question-only checkout, explicit engine disconnected or without a driver, git or tmux missing, unusable runtime folder, or panel creation fails with an operating-system error | `owner:` naming the fix |
| 70 | The source checkout has no commit | `next:` gives the checkout and question-only options |
| 74 | Ctrl+C, SIGTERM or SIGHUP while members ran; member turns keep running | The recovery action, or panel and run status when no run id is known |
| 75 | Recovery, retry or close while the panel lock is held; no unfinished member to collect; member cannot be retried; or a close was refused | `next: emb panel --status <id>` |
| 79 | Member worktree preparation failed, timed out or was cancelled before admission | Inspect the named logs, then use the printed fresh panel invocation |
| 83 | A member did not answer or changed paths | The result's next action above |

## `emb ground`

Prints the machine and the state of one folder before the lead chooses a
worker. It changes nothing. `surface` and `worktree_base` are metadata for
Claude Code's native modes; neither identifies the lead's model or gates
Ember CLI runs.

| Option | Does |
|---|---|
| `--dir DIR` | The folder to read; default the current folder |
| `--json` | Print one JSON object, indented by two spaces |

Without `--json` it prints one `<item>: <value>` line per item on standard
output, in the order of the table below; a value that cannot be read prints
as `null (<reason>)`.

| Item | Value |
|---|---|
| `machine` | The host name |
| `surface` | `entrypoint`: the value of `CLAUDE_CODE_ENTRYPOINT`, or null when it is unset or empty; `desktop`: true when it is `claude-desktop` |
| `worktree_base` | `value`: Claude Code's `worktree.baseRef` setting; `file`: the settings file it came from |
| `directory.path` | The folder, as an absolute path |
| `directory.git` | Whether the folder is in a git checkout |
| `directory.top` | The top of the checkout |
| `directory.branch` | `name`: the checked-out branch, null on a detached `HEAD`; `commit`: the full commit id of `HEAD`, null before the first commit |
| `directory.dirty` | `value`: whether `git status --porcelain` lists any path; `paths`: how many paths it lists. Ignored files are not counted, nor are the checkout's other worktrees inside its top, as `git worktree list` lists them, so an untracked folder such as `.claude/worktrees` that holds only worktrees is not counted |
| `directory.remote` | `name`: `origin`, or else the first remote `git remote` lists; `url`: its URL; `kind`: `github` when the URL's host is `github.com`, otherwise `other` |
| `directory.files` | Whether `CLAUDE.md` and `AGENTS.md` are files at the top of the checkout |
| `directory.prepare` | `state`: `set`, `none` or `unset`; `command`: the saved nonempty command, empty string or null respectively; `repository`: the resolved absolute main checkout path |

A value that cannot be read is null, and in JSON a sibling key
`<field>_reason` holds the reason: for example `"remote": null` with
`"remote_reason": "the repository has no remote"`. Outside a git checkout
`git` is false and `top`, `branch`, `dirty`, `remote`, `files` and `prepare`
are null with the reason `not a git checkout`. When git cannot run, `git`
is null as well.

Git runs with `LC_ALL=C` and without the variables that point it at another
repository (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_COMMON_DIR`,
`GIT_OBJECT_DIRECTORY`, `GIT_NAMESPACE` and `GIT_PREFIX`). It runs with
`GIT_OPTIONAL_LOCKS=0`, so `git status` takes no `index.lock` and does not
rewrite the index.

Preparation is read from the owner's standing `worktree.prepare` setting,
matched by common git folder, including when `--dir` is in a linked
worktree. It is not read from repository files. Lookup or main-checkout
inspection failure gives `prepare: null` and `prepare_reason`. Text prints
`prepare: <state> for <repository>`, adding `: <command>` when set. Ground
runs no preparation command.

`worktree.baseRef` is read from the user settings file, then, in a
checkout, from the top's `.claude/settings.json` and
`.claude/settings.local.json`; a later file wins. A missing file, or a file
without the key, is skipped. When no file sets it, or a file cannot be read,
is not a JSON object, has a `worktree` that is not an object or a `baseRef`
that is not a non-empty string, `worktree_base` is null with the reason. The
user settings file is `$CLAUDE_CONFIG_DIR/settings.json` when
`CLAUDE_CONFIG_DIR` is set and not empty, otherwise `~/.claude/settings.json`.
Managed settings are not read.

### Exit codes

| Code | Meaning | Line |
|---|---|---|
| 0 | Printed, whatever could not be read | |
| 64 | Usage error | |
| 66 | `--dir` does not exist or is not a folder, or, without `--dir`, the current folder cannot be read | `next: emb ground --dir <an existing folder>` |

## `emb merge`

```
emb merge BRANCH --into TARGET --verdict keep --note TEXT [--subject TEXT] [--dir DIR] [--json]
```

Merges a reviewed branch into a local branch, then cleans it up as
`emb cleanup --merged-into TARGET --branch BRANCH` does. `DIR` is a folder in
the git checkout; the default is the current folder. `DIR` may be inside
`BRANCH`'s own worktree: `emb merge` and `emb cleanup` run their git commands
from the repository's main checkout, which cleanup never removes.

- `--note TEXT` is the lead's verdict line, such as `Keep, with a docstring
  fix`. It is required, and it must be one non-blank line (64 otherwise).
  The output starts with `Verdict: TEXT`, before the merge line, also when
  the branch is already contained. The landed commit carries it as the trailer
  `Ember-Verdict: TEXT`, and `--json` gives it as `note`.
- `--subject TEXT` is required for an Ember run branch, including a flow
  task branch. It must be one nonblank line without CR, LF or NUL (64 with
  a `next:` line otherwise). The lead writes it in the repository's commit
  convention. A completed `ember/flow/<id>` branch and other branches get
  merge commits; `--subject` does not change their messages.
- Without `--verdict keep` it changes nothing and exits 64.
- `BRANCH` and `TARGET` must be existing local branches (65), and different
  (64).
- The merge happens in the worktree that has `TARGET` checked out, from
  `git worktree list`. It exits 75 when no worktree has it checked out.
- A branch already contained in `TARGET` (see `emb cleanup`) is not merged
  again; the first line is `already contained: BRANCH at <commit> in TARGET at
  <commit>`.
- For a completed `ember/flow/<id>` branch with a matching flow record
  whose status is `done`, the flow tip must contain the local `--into`
  target tip. Ember checks `git merge-base --is-ancestor <target tip>
  <flow tip>` before containment or merging. A failure exits 75 and merges
  nothing. Its `next:` line names merging the target into the flow branch
  in the recorded worktree, the flow record's check argv to run again there
  (or that no check is configured), and `emb merge` again. An unreadable
  or mismatched flow record also refuses with exit 75 and a flow status
  action. Run branches, non-completed flows and flow branches with no
  record have no such target-tip check.
- Otherwise the target's worktree must have no unfinished merge, rebase,
  cherry-pick or revert (`MERGE_HEAD`, `REBASE_HEAD`, `rebase-merge`,
  `rebase-apply`, `CHERRY_PICK_HEAD` or `REVERT_HEAD` in its git folder) (75),
  and its tree must have no changes to tracked files and no untracked files
  that are not ignored (75); other worktrees of the repository inside it are
  not counted.
- For an Ember run branch, `git merge-tree --write-tree` computes the
  squash tree without changing the target's index or worktree.
  `git commit-tree` writes one commit whose parent is the target tip, with
  the supplied subject. Ember then fast-forwards the target in its checked
  out worktree. The worker's turn commits do not become target ancestors.
- The squash message keeps every distinct Git trailer from the worker
  commits since the common base, oldest first. Identical key/value pairs
  appear once; keys are compared without case. Git's trailer grammar and
  configured `trailer.separators` apply. Keys starting with `Ember-` are
  excluded without regard to case. Ember writes `Ember-Verdict: TEXT` and
  `Ember-Task-Tip: <worker tip>` once with the actual verdict and tip.
- For a run started with `--continue-run`, the squash message also holds
  one `Ember-Task-Tip` line for the tip of each earlier run of the chain,
  before the line of the merged branch. Those branches are then contained
  in the target, and `emb merge` cleans them up after the merged branch.
- The target repository's `commit-msg` hook runs on the squash message and
  may edit it. `commit.gpgsign` enables `git commit-tree -S`. A hook or
  commit-writing refusal exits 77 and moves nothing. Worker `pre-commit`
  hooks are not run again. If either branch moves while the squash is built,
  Ember exits 76 before advancing the target.
- A squash conflict exits 75 naming the conflicting files, leaving the
  target unchanged with no merge to abort. Resolve on the worker branch,
  review, then repeat `emb merge` with `--subject`.
- For completed flow branches with a matching record, Ember builds the
  merge tree and a two-parent merge commit before advancing the target.
  It runs `pre-merge-commit`, then the target's `commit-msg` hook, and
  honours `commit.gpgsign`. A hook or commit-writing refusal exits 77.
  Before fast-forwarding the checked-out target, it checks both tips and
  that the target is still checked out there. A moved tip or changed
  checkout exits 76 without merging. The merge message follows the title
  rules below and carries `Ember-Verdict`.
- For other branches, Ember runs
  `git merge --no-ff --no-edit -m <message> refs/heads/BRANCH` in the target
  worktree. `<message>` comes from `git fmt-merge-msg --no-log`:
  `Merge branch 'BRANCH' into TARGET`, without ` into TARGET` when
  `merge.suppressDest` covers the target (`main` and `master` by default).
  A conflict runs `git merge --abort`, leaves the target unchanged and
  exits 75. Other Git failures exit 70.
- Both paths print `merged BRANCH at <worker tip> into TARGET: <landed commit>`.
  They resolve `BRANCH` as a local branch even when a tag has the same name.
- When worker history has a breaking Conventional Commit subject or a
  `BREAKING CHANGE:` or `BREAKING-CHANGE:` footer, and the squash subject has
  no `!` before its colon, standard error includes
  `WARNING: BRANCH holds a breaking change; the subject has no !`.
- It never pushes.

The cleanup's lines follow the first line. A branch that is not an Ember run
branch is kept with `not an Ember run branch; next: git branch -d BRANCH`.

At exit 0, `emb merge` prints one report line on standard error with the
full hashes. The line also appears with `--json` and when cleanup keeps the
worktree.

```text
report: the worker branch tip is <tip>; the landed commit is <landed>; name the tip, not the landed commit, and each kept line with its reason
```

After successful cleanup, the command derives the next line from the
newest matching run without a parent and prints it once on standard error
when non-null, using the rules in `emb run` Status. Cleanup normally closes
the run, so a contained, closed run with an unfinished claim gives its
`finish` line as the Status table of `emb run` defines it.

When `TARGET` is `ember/flow/<id>` and its flow record matches the target
branch and repository identity, a status other than `done` replaces the
run's next line with the flow's next step:

| Flow state | Next line |
|---|---|
| `failed` with `check_pending` set | `next: emb flow --resume <id>` |
| Every other state except `done` | `next: emb flow --status <id>` |

This flow line also prints when there is no readable matching run without
a parent. A missing, unreadable or mismatched target flow record, a `done`
flow or a non-flow target leaves the run's next line in effect. A kept
branch or a cleanup failure suppresses both the run's and the flow's next
line. Text and `--json` output use the same next line.

When the newest matching run without a parent has a pending owner wait,
the command prints each complete pending `owner:` line in recorded order
on standard error, including with `--json`. It prints no derived `next:`
line for that run; the unfinished target flow's next line still prints
after successful cleanup. The wait does not refuse the merge or change a
successful exit from 0, including when cleanup keeps the branch.

A flow branch `ember/flow/<flow id>` follows the run-branch cleanup path
without a run record, with the worktree its flow record names. Cleanup keeps it while the flow's runner is live, with
`the flow <id> is running` and `next: emb flow --status <id>`. A task branch
merged into a flow branch is merged in the flow worktree and cleaned up by
the same rules.

`emb merge` already cleans up the branch it merged and its worktree when
cleanup checks allow removal. An empty `emb cleanup` afterwards is expected.

`--json` prints one object:

| Field | Value |
|---|---|
| `branch` | `BRANCH` |
| `target` | `TARGET` |
| `note` | `TEXT` from `--note` |
| `tip` | The worker branch's tip commit |
| `merge_commit` | The squash or merge commit; null when the branch was already contained |
| `landed_commit` | The commit that already holds the branch's changes; present only when `merge_commit` is null |
| `warnings` | List of warning strings, also printed on standard error |
| `contained_before` | Whether the branch was already contained |
| `cleanup` | The cleanup's list, as `emb cleanup --json` prints it |
| `next` | The derived next line printed on standard error, or null |
| `owner_wait` | Ordered array of complete pending `owner:` lines, also printed on standard error; present only when nonempty |

The merge JSON object has no `step` field.

## `emb prune`

```
emb prune --older-than DAYS [--dry-run] [--json]
emb prune --claim ID [--older-than DAYS] [--dry-run] [--json]
```

Removes ended run, flow and panel folders under `runs_dir()`, including
logs inside those folders, clean owned detached read-only worktrees, and
orphaned worktrees in Ember's worktrees folder. `--older-than` is required
without `--claim` and accepts a whole number of days, zero or greater.
Age is measured from `ended_at`, or `updated_at` when there is no end time. A record qualifies at an age of at
least `DAYS × 86400` seconds; zero includes every ended record.

`--claim ID` selects ended run, flow and panel records with that exact
claim, then includes each selected flow's or panel's child runs through
the explicit-id selection path. Child runs need not carry the claim and
are included regardless of their age. Records of other claims are kept
unless included as those children. Lock, ended, unreadable-record and
shared-parent guards still apply. `--older-than` optionally filters the
claim's records before child expansion; omitting it selects every ended
record of the claim. Unfinished records, including unlocked `starting`
records, stay unchanged. Claim-scoped pruning runs no orphan sweep.
`--dry-run` and `--json` work with `--claim`; a claim with no records
removes nothing and exits 0.

Ended runs are `closed` or `failed`, with no sent turn, no collected writing
turn and no live session. A closed read-only run with a detached worktree
may still have a sent turn. Uncertain retry delivery on a failed run leaves
the turn sent and keeps the worktree and record with the reason. Ended flows
are `done`, `failed` or `cancelled`. Panels must be `done` or `incomplete`.
A flow or panel is kept
when any current or former task or member run is open (`starting`,
`running` or `waiting`), has a sent or uncommitted writing turn or a live
session, is busy or is unreadable; the same closed read-only exception
applies to sent turns. The parent is reported as
skipped with the run id and reason. Missing child records do not count as
open. This guard includes cancelled flows with running writers or reviewers.

A flow or panel includes its ended task or member run records, regardless
of those runs' ages. Flow run ids are collected from the record and every
event with a `run` field, including check, fix and previous review runs.
Panel retry history is included. A run named by any parent record is
removed only together with all its parents, and only when those parents
qualify. For a parent that does not load, prune scans the files inside its
folder for run ids, including malformed records, events and logs. Those
runs are kept with the broken parent; unrelated runs are still pruned.
Symlinks are not followed when scanning these files.

Before removal, prune takes each record's lock without waiting and reloads
it. Flows use both `lifecycle.lock` and the lifetime lock; panels use their
panel lock; runs use their command lock, then their record lock. Busy records and records that no
longer qualify are skipped. Parent and child locks stay held through child
removal, including child records shared with a parent that is being kept.
Unreadable records are kept and reported on standard error. Folders outside
the timestamped record id format that contain a run, flow or panel record
are reported as invalid ids; other folder names are ignored. Record-folder
symlinks are refused. Files named by a record outside its folder are kept.

`--dry-run` lists the same record and orphaned-worktree candidates and
removes nothing.
Text output has `removed <kind> <id>` lines (`would remove` for a dry run),
`skipped <id>: <reason>` lines, and kept branch and worktree lines with
removal commands. Text output lists every remaining worktree of a removed
record unless an open run uses it. Each worktree appears under its branch
line with its removal command, including when the branch is merged or
already deleted. When an open run uses the worktree, an unmerged branch's
deletion command is still listed, without a worktree-removal step.
Prune deletes no branch or tmux session. Editing worktrees whose git
folder still exists are retained. An ended read-only run's owned detached
worktree is removed when clean, including its git registration and ignored
build, test and dependency files. Tracked changes, untracked non-ignored
files or a `HEAD` different from `expected_head` when set, otherwise from
`base`, keep both worktree and record. Ignored files also keep both when
the flow review checkout has recorded protection. The error for changes
names `git worktree remove --force <path>` as the explicit discard
command. A locked detached worktree is also kept.

For other worktrees, when removing a record, prune also removes a worktree
it names if no open
run uses it, it is a real folder inside Ember's resolved worktrees folder,
and its regular, non-symlink `.git` file is valid and names a git folder
that no longer exists. A worktree outside Ember's worktrees folder is
kept, including one in a removed clone's old layout.

An unscoped `emb prune` also inspects folders in Ember's worktrees folder
that no record names, including flow task paths. It removes one only when
every record could be read, the folder and its `.git` file pass the same
checks, and the folder's modification time is at least `DAYS × 86400`
seconds old. Other folders are kept and reported with the reason. A prune
with `--claim` or explicit record ids, including Clear in the app, does
not run this sweep.

Prune lists branch-deletion commands only for branches that exist and are
unmerged. A branch is unmerged
when it is not an ancestor of its target. Task branches are checked against
their flow branch. Run and flow records save
`base_branch` at creation and use it even if the source checkout switches
branches. If the target branch has been deleted, prune checks against the
owning flow's `base_branch`. If that branch is also absent, or the record
has no base branch, the branch is listed as unmerged. Missing target refs
are not errors and do not change the exit code. Saved commits are not used
as targets. This check does not treat a squash merge as ancestry.

Every listed unmerged run, task and flow branch gets
`git -C <dir> branch -D <branch>`. Records with a null or missing
`base_branch` list their existing branches as unmerged using this command.
When the worktree exists and no open run uses it,
`git -C <dir> worktree remove <path>` precedes branch deletion with `&&`.
Paths and branch names are shell-quoted. Merged and absent branches have
no branch-deletion command; their remaining worktrees still have worktree
removal commands. Prune never prints `emb cleanup`.

Each worktree is the path its record names, wherever it is, including
worktrees at `.ember/worktrees/<id>` from before Ember 0.13.0.
For a run or flow record with `common`, `<dir>` is its recorded `main` when that folder
exists, otherwise its recorded common git folder. Records without these
fields use the first existing source checkout, main checkout or parent
flow or panel checkout; if none exists, they use the main checkout from
`git worktree list` in the recorded worktree. When no folder is found,
the recorded source folder is used and its git error is reported.

`--json` prints an object with four arrays:

| Field | Entries |
|---|---|
| `removed` | `{id, kind}`, where kind is `run`, `flow`, `panel` or `worktree`; a worktree's id is its absolute folder path; dry runs list candidates here |
| `skipped` | `{id, reason}` |
| `branches` | `{branch, command}`; a branch command already includes its worktree removal when listed in `worktrees` |
| `worktrees` | `{branch, worktree, command}` for every worktree listed in text output, including merged and deleted branches; empty when there are none |

Read, lock, repository-query and removal failures are reported as
`emb prune: <message>` on standard error. Processing continues after each
failure. Exit 0 means processing completed without failures, including an
empty runs folder, no matches or busy skips. Exit 1 means one or more
operations failed; the output includes completed removals. A negative or
non-whole `--older-than` value, or omitting both `--older-than` and
`--claim`, exits 64.

`ember.prune.select(older_than, record_ids=None, *, env=None, now=None, keep_starting=False)`
selects records without changing files.
`ember.prune.remove(older_than, record_ids=None, *, claim=None, dry_run=False, env=None, now=None)`
selects and removes them with the lock checks above. Explicit ids ignore
age but still require ended records and qualifying selected parents.
Missing, unreadable and unfinished explicit ids are returned in `skipped`
with reasons. Supplying an empty id list selects nothing. `claim` and
`record_ids` cannot be combined.

No pruning happens automatically. Settings and the app's state file are
not pruned.

## `emb cleanup`

```
emb cleanup --merged-into TARGET [--branch BRANCH] [--claim ID] [--dir DIR] [--dry-run] [--json]
emb cleanup --claim ID [--branch BRANCH] [--dir DIR] [--dry-run] [--json]
```

Removes the Ember run and flow branches contained in their selected merge
target, with their worktree and session. `DIR` is a folder in the git checkout;
the default is the current folder.

A run branch is `ember/<engine>/<run id>`; its worktree is the path its run
record names: `worktrees/<run id>` in Ember's data folder, or
`.ember/worktrees/<run id>` in the main checkout for a run started before
Ember 0.13.0. A run branch with no record has the worktree `git worktree
list` shows holding it in a folder named by its run id, other than the main
checkout, or none. Records with `common` identify their repository by that
recorded git folder; older records query their checkout or worktree. Git
commands run from the main checkout (the first entry of `git worktree list`),
also when `DIR` is in a linked worktree. No other branch is ever removed.
Without `--branch` or `--claim` every run branch is handled, along with owned
detached worktrees of closed or failed read-only runs in the selected repository.
Removal checks the reloaded record under the run command and record locks.
Sent turns, uncertain delivery, collected writing turns and live sessions
keep the worktree with the reason, except that a closed read-only run's
detached worktree can be removed despite a recorded sent turn.
Cleanup uses the same detached `HEAD` and file checks as close, including
recorded protection for ignored files. It removes clean worktrees and
keeps changed or locked ones. The reason for a changed worktree names
`git worktree remove --force <path>` as the explicit discard command.
Records retain their worktree paths.
With `--branch`, cleanup handles only `BRANCH`. Older read-only records
without `detached` keep their source checkouts.

`--claim ID` handles only branches whose run or flow record has exactly
that claim id, and applies the same filter to detached read-only worktrees.
It needs no live claim. Records with no claim do not match; an unmatched id
handles nothing. With both `--branch` and `--claim`, the named branch is
handled only if its recorded claim matches. Without `--claim`, cleanup
remains repository-wide unless narrowed by `--branch`.

With `--claim` and no `--merged-into`, each matching run or flow branch is
tested against its record's own `base_branch`. If that branch no longer
exists, cleanup follows its flow record to the flow's base, continuing
until it finds a surviving branch. A record with no recorded base, or no
surviving base, is kept with that reason while other records continue.
Branches cut from a flow branch are processed before that flow branch.
Containment checks, target-tip rechecks and action lines use each record's
resolved target. Explicit `--merged-into TARGET` uses that one target for
all selected branches. Without `--claim`, `--merged-into` is required;
omitting it exits 64 with `next: emb cleanup --help`.

`TARGET` is a local branch or, when no local branch has that name, a
remote-tracking ref named without `refs/remotes/`, such as `origin/main`.
A remote-tracking target is only tested for containment and rechecked
before each removal; it is never merged into, and cleanup does not fetch
it, so it is as current as the last fetch. A `TARGET` that is neither
exits 65 with `emb cleanup: no local branch or remote-tracking ref TARGET`
and `next: git -C <top> fetch, then name a local branch or a
remote-tracking ref such as origin/main`.

An empty result prints `emb cleanup: no Ember run or flow branch left
against <target>` on standard error, adding `for claim <id>` when a claim
filter was given. JSON remains an empty list. A successful `emb merge`
already performs cleanup of its merged branch, so this can be the result
of a subsequent cleanup.
Without an explicit target, the empty message says `against each record's
base branch for claim <id>`.

A flow branch `ember/flow/<flow id>` is a run branch with no run record;
its worktree is the path its flow record names, or, with no flow record,
the one `git worktree list` shows as for a run branch with no record.
Cleanup checks the flow's runner lock and keeps the branch when it is held
or cannot be checked. A flow record that cannot be read, names another
branch, names a worktree not named by the flow id or the main checkout, or
names a main checkout in another repository keeps the branch. With no live
runner, the ordinary containment and worktree checks apply; `--dry-run`
reports `would remove` when they pass. Flow records are kept.

A branch is contained in `TARGET` when it is an ancestor of `TARGET`, a
reachable commit records its tip in an `Ember-Task-Tip` trailer, or merging
it into `TARGET` gives no conflict and `TARGET`'s own tree. The trailer
recognizes an Ember squash even after later target edits. The check changes
no index, worktree or ref; with `--dry-run`
the objects of the trial merge go to a temporary folder.

When a local `TARGET` does not contain a branch and has a configured
upstream with commits `TARGET` lacks, the kept reason adds `TARGET is
behind <upstream>`. Only refs already in the repository are compared;
cleanup fetches nothing and moves no branch.

For each contained run branch, in order:

1. The run record must belong to the branch: same engine, same branch, its
   worktree is a folder named by the run id other than the main checkout,
   and its recorded common git folder identifies this repository. Older
   records check their checkout or worktree when one still exists.
2. The branch must not be checked out in a worktree other than its run's, and
   the run's worktree, when it exists, must have the branch checked out, be
   unlocked, and have no changes to tracked files and no untracked files that
   are not ignored. Ignored files do not count.
3. A run that is not closed is closed through `emb run --close` without
   `--force`; the close's messages go to standard error.
4. Both tips are read again and containment is checked again.
5. The run's worktree is removed with `git worktree remove` (without
   `--force`), then `git worktree prune` runs, which also clears a worktree
   whose folder was deleted by hand.
6. The branch is deleted at the commit checked in step 4
   (`git update-ref -d refs/heads/BRANCH <commit>`).

A branch with no run record follows the same steps without a session to
close. Run records are kept. `--dry-run` reports what each branch would get
and changes nothing; it does not ask the run's session whether it would close.
It reports a branch as kept, with the reason and line a close would give,
when the run record shows a turn that is sent (`turn <n> of <run> is
running`) or, on a run that writes, collected (`turn <n> of <run> is collected
but not committed`).

Everything else is kept, with a reason and an action when available:

| Kept | Reason | Then |
|---|---|---|
| `TARGET` itself | `the merge target` | `next: emb cleanup --merged-into <the branch it was merged into>` |
| A branch that is not a run branch (with `--branch`) | `not an Ember run branch` | `next: git branch -d BRANCH` |
| A branch not contained, `TARGET` a local branch behind its upstream | `not contained in TARGET; TARGET is behind <upstream>` | `next: git -C <top> fetch, fast-forward TARGET to <upstream>, then <the cleanup>` |
| A branch not contained | `not contained in TARGET` | With `--claim` matching its recorded claim and a local `TARGET`: `next: emb merge BRANCH --into TARGET --verdict keep --note '<verdict line>' --subject '<commit subject>' (after a Keep verdict)`; without `--claim` or with a remote-tracking `TARGET`, no merge suggestion |
| A flow branch whose runner is live | `the flow <id> is running` | `next: emb flow --status <id>` |
| A flow branch whose runner lock cannot be checked | The lock error | `next: emb flow --status <id>` |
| A run record that is not this branch's | `the run record <run> is not this branch's: ...` | `next: emb run --status <run>` |
| A run record that cannot be read | `cannot read the run record: ...` | `owner: repair or remove <the run.json file>` |
| A branch checked out in another worktree | `checked out in <path>` | `next: git -C <path> switch --detach, then <the cleanup>` |
| A run worktree with another branch checked out | `the run's worktree <path> has <branch> checked out` | `next: git -C <path> status` |
| A locked run worktree | `the worktree <path> is locked` | `next: git worktree unlock <path>, then <the cleanup>` |
| A run worktree with changes | `the worktree <path> has changes` | `next: git -C <path> status --short` |
| A run whose close is refused | The close's message: a running or collected turn, a busy session, another command on the run, or messages Ember did not send | The close's `next:` line |
| A run whose close fails otherwise | The close's message | The close's `owner:` line, or `owner: repair what the message names (emb run --status <run>), then <the cleanup>` |
| A branch or target that moved | `<branch> moved` | `next: <the cleanup>` |

Each act and keep is one line on standard output:
`removed BRANCH: <what was done>`, `would remove BRANCH: <what would be done>`,
or `kept BRANCH: <reason>; claim <id>`, followed by `; next: <command>` or
`; owner: <step>` when there is an action. Every kept line names the recorded
claim, or says `no claim is recorded`. Without `--claim`, no kept line
suggests a merge. A detached worktree uses its run id in place of
`BRANCH`. With nothing to handle it prints nothing on standard
output and a message on standard error.

After exit 0 with `--claim ID`, unless `--dry-run`, the command prints
`next: emb choices --finish <id>` once on standard error if no kept result
has that claim and its status is not `gone`, including when there are no
results. A missing or unreadable claim is treated as open. Without
`--claim`, it prints no claim-finish line. The command does not finish the claim itself.

`--json` prints a list of objects:

| Field | Value |
|---|---|
| `branch` | The branch, or null for a detached read-only worktree |
| `run` | The run id, or null for a branch without a run id |
| `claim` | Recorded run or flow claim id, or null when none is recorded |
| `action` | `removed`, `kept` or `would remove` |
| `reason` | What was done, or why it was kept |
| `next` | For a keep with an action, `next: <command>` or `owner: <step>`, the same text as the printed line ends with; null otherwise, including an uncontained branch without `--claim` |

Cleanup JSON has no `step` field or top-level `next` field. Its per-result
`next` fields do not contain the claim-finish line printed on standard error.

A git command that fails (worktree removal, `git worktree prune`, branch
deletion, or a git command that reads the repository) stops the cleanup at
once with exit 70. Everything done before it is already printed, or with
`--json` is in the list. The branch it failed on follows as kept; its reason
lists the steps already done to that branch (for example `closed <run>`,
`removed worktree <path>`) and the failed step with git's message, and its
`next` is the line printed on standard error. With `emb merge`, a merge
already made stays.

A git command that changes the repository (writing or signing a commit,
running a hook, the merge, `git merge --abort`, worktree removal,
`git worktree prune`, branch deletion) runs without a time limit. Every other git command may take 120 seconds; one that takes
longer fails.

### Exit codes of `emb merge` and `emb cleanup`

Messages go to standard error as `emb merge: <message>` or
`emb cleanup: <message>`; each non-zero exit then prints one `next:` or
`owner:` line.

For an exit-75 merge conflict, the action is
`owner: resolve the conflict on <branch>, or ask for a new run cut from the updated target`
in place of a `next:` line. It is followed on standard error by
`report: merge conflict; do not retry or force it; ask the owner: a new run cut from the updated target, or the owner resolves it`.
Other merge and cleanup exits, including 76 and 77, print no report line.

| Code | Meaning |
|---|---|
| 0 | Done, whatever was kept |
| 64 | Usage error, no Keep verdict, or missing or invalid `--subject` for an Ember run branch |
| 65 | The folder is not in a git checkout, or a named branch or target does not exist |
| 70 | A git command failed: the merge, making the merge message, finding the target's git folder, listing worktrees, `git status`, worktree removal, prune or branch deletion |
| 75 | Refused: the target is checked out nowhere, its worktree has an unfinished merge, rebase, cherry-pick or revert, its tree is not clean, a merge conflict, an unreadable or mismatched flow record, or a completed flow tip that does not contain the target tip |
| 76 | The target or worker branch moved while building a squash or completed-flow merge, or the checked-out target changed before that flow merge; target not advanced |
| 77 | The target's `commit-msg` hook, commit identity or signing configuration refused a squash or completed-flow merge, or `pre-merge-commit` refused that flow merge; nothing moved |

## `emb deps`

```
emb deps [--refresh] [--json]
```

Reports Ember and its dependencies. For each component it shows the
installed and newest versions, its status, and any update or install
command. It reads installed versions every time and newest versions when
due. The `ember` skill link shows its state in place of a version. The
command installs and updates nothing.

| Option | Does |
|---|---|
| `--refresh` | Read every newest version now, even when the cached one is recent |
| `--json` | Print JSON |

Exit codes: 0 whatever the statuses; 64 for a usage error; 70 when the
packaged component list cannot be read or is not valid, with the reason on
standard error as `emb deps: <reason>`.

### Components

The list is `ember/data/components.toml` in the package:

| id | Label | Group | Installed version | Newest version | Update | Install |
|---|---|---|---|---|---|---|
| `codex` | Codex | `apps` | `codex --version`, `codex-cli (\S+)` | `version` of `https://registry.npmjs.org/@openai/codex/latest` | Detected install method | `npm install -g @openai/codex` |
| `opencode` | OpenCode (independent CLI) | `apps` | `opencode --version`, `1.19.5` or `opencode v2.2.5` | the highest non-draft, non-prerelease tag of `https://api.github.com/repos/anomalyco/opencode/releases?per_page=100` | `opencode upgrade --major` with OpenCode 1 installed; with OpenCode 2, the detected install method, else `opencode upgrade` | `curl -fsSL https://opencode.ai/v2/install \| bash` |
| `claude` | Claude Code | `apps` | `claude --version`, `^(\S+) \(Claude Code\)$` | the text of `https://downloads.claude.ai/claude-code-releases/<channel>`, where `<channel>` is `autoUpdatesChannel` from Claude Code's `settings.json` (in `CLAUDE_CONFIG_DIR`, else `~/.claude`): `stable`, or `latest` when it is unset or anything else; a version cached from another channel is read again | Detected install method | `curl -fsSL https://claude.ai/install.sh \| bash` |
| `claude-desktop` | Claude Desktop | `apps` | apt `claude-desktop` | apt | `sudo apt install --only-upgrade claude-desktop` | none; note "Not installed." |
| `ember` | Ember | `apps` | apt `ember` | `apt-index` for `ember` at `https://rearwindowvertigo.github.io/ember/apt/dists/stable/main/binary-amd64/Packages` | none. The note is "Update Ember in the app or with apt." | none |
| `ember-skill` | ember skill | `apps` | `emb skill status` link state | none | none | By link state, below |
| `tmux` | tmux | `system` | apt `tmux` | apt | `sudo apt install --only-upgrade tmux` | `sudo apt install tmux` |
| `bubblewrap` | bubblewrap | `system` | apt `bubblewrap` | apt | `sudo apt install --only-upgrade bubblewrap` | `sudo apt install bubblewrap` |
| `git` | git | `system` | apt `git` | apt | `sudo apt install --only-upgrade git` | `sudo apt install git` |
| `python3` | Python | `system` | apt `python3` | apt | `sudo apt install --only-upgrade python3` | `sudo apt install python3` |
| `xdg-terminal-exec` | xdg-terminal-exec | `system` | apt `xdg-terminal-exec` | apt | `sudo apt install --only-upgrade xdg-terminal-exec` | `sudo apt install xdg-terminal-exec` |
| `pyside6` | PySide6 | `libraries` | Python package `PySide6-Essentials` | PyPI `PySide6-Essentials` | through Ember releases | none; note "Reinstall Ember." |

The groups are `apps` (engines and apps), `system` (system tools) and
`libraries` (Ember's libraries).

Each entry is a `[[components]]` table with these fields; any other field,
a missing required field, an unknown kind or a repeated `id` makes the list
not valid:

| Field | Holds |
|---|---|
| `id` | Unique, `[a-z0-9-]+` |
| `label` | The shown name |
| `group` | `apps`, `system` or `libraries` |
| `installed` | `kind = "apt"` with `package`; `kind = "command"` with `pattern`, a regular expression whose group 1 is the version, and either `engine` (the engine's CLI run with `--version`) or `argv`; `kind = "python"` with `package`; or `kind = "skill"` with an optional `commands` map from link states to install commands |
| `newest` | `kind = "apt"` with `package`; `kind = "apt-index"` with `url` and `package`; `kind = "json"` with `url` and `field`; `kind = "text"` with `url`; `kind = "pypi"` with `package`; `kind = "github"` with `repo` (`owner/repository`); or `kind = "none"` for no newest version (required for `skill`). Every `url` starts with `https://`. The `apt` and `apt-index` kinds require an apt `installed` source. |
| `update` | Optional: the command shown while an update is available |
| `methods` | Optional: ordered `[[components.methods]]` tables with `path` and `update`, or `kind = "dpkg"` and `update`; replaces `update` for engines |
| `updater` | Required with engine methods: `codex update`, `opencode upgrade` or `claude update`, used when no method matches |
| `install` | Optional: the command shown while the component is missing |
| `update_note` | Optional: shown for `update available` or `newer upstream` when there is no update command |
| `install_note` | Optional: shown while the component is missing and there is no `install` |

### Skill link

The `ember-skill` component uses the source candidates and link paths of
`emb skill status`. Either managed link pointing to the source is
`installed`. If neither does, the component reports the default link's
state and repair command. Its installed source kind is `skill`; its newest
source kind is `none`.

| Link state | Status | Command or note |
|---|---|---|
| `installed` | `current` | none |
| `missing` | `missing` | `emb skill install` |
| `broken link` | `check failed` | `emb skill install` |
| `other link` | `check failed` | `emb skill install --force` |
| `folder` | `check failed` | Move the link path, then run `emb skill install`; no command button |
| `file` | `check failed` | Move the link path, then run `emb skill install`; no command button |

When no source is found, every link state shows `Reinstall Ember.` with no
command. For `check failed`, `error` is the link state. The installed source's
`commands` map supplies commands for `missing`, `broken link` and `other link`
before status-based command selection.

The CLI and Dependencies screen show the link state in place of versions.
JSON includes `link_state`, with null `installed` and `newest` versions. Every
skill status except `current` counts in `counts` and the sidebar badge;
other components count only when missing or when an update is available.
Components with newest kind `none` are skipped in every newest mode,
including `--refresh`, and excluded from newest-read summaries.

### OpenCode Desktop + CLI

On each installed-version read Ember queries `dpkg-query -W` for
`opencode`, regardless of which CLI wins on `PATH`. The Desktop package
has status `installed`, architecture `amd64` and a dotted version of 2.6
or later. Each of `/usr/bin/opencode` and
`/usr/share/opencode/opencode-cli` must have a single owner reported by
`dpkg-query -S`, either `opencode` or `opencode:amd64`.

The package supplies one **OpenCode Desktop + CLI** row with its package
version. When an independent CLI is selected, its row keeps `opencode`
and the package row uses `opencode-desktop`. Otherwise the package row
uses `opencode`. Both use the same GitHub release read. The active row
shows “active CLI” and the resolved path. JSON marks it with
`"active_cli": true`.

The Desktop row has no shell command or CLI update method. Its note directs the
owner to the amd64 Desktop `.deb` at <https://opencode.ai/download>.
A missing or unusable launcher or CLI, a failed CLI version check or a
CLI version different from the package gives `check failed` with a
reinstall note. When the selected path indicates Desktop but the package
cannot be verified, Ember withholds install and update commands.

For a healthy Desktop package with an available three-part version update,
Dependencies shows **Download and verify…**. Only that row has
`"download_available": true` in `emb deps --json`. The CLI prints the
manual guidance. Neither checking versions nor reading the cache downloads
a package.

The button checks the installed bundle and the highest stable `vX.Y.Z`
among the 100 releases returned by GitHub for `anomalyco/opencode`.
Both versions must match the row and `dpkg --compare-versions` must
place the installed version before the release. Ember shows both versions,
the GitHub URL, filename, byte count and SHA-256 for confirmation.
It checks the offer again after confirmation and before saving the result.
A changed offer requires a new confirmation. After Ember rejects a stale
offer, the next **Check now** refreshes the shared OpenCode release even if
the cached version is less than six hours old. For the download checks,
Ember looks for `dpkg` and `dpkg-deb` on `PATH` and then in `/usr/bin`.

Ember accepts one uploaded `opencode-desktop-linux-amd64.deb` of up to
512 MiB. The download uses HTTPS on `github.com` and
`release-assets.githubusercontent.com`. Ember checks the byte count and
SHA-256 against GitHub metadata, then reads the package fields with
`dpkg-deb --field`. They must identify `opencode`, the offered version
and `amd64`. Ember performs no signature check.

One download can run at a time. Quitting Ember cancels a pending check or
download. Switching screens or hiding Ember in the tray leaves it running.
Ember checks for cancellation one last time just before publishing the
verified file. Cancellation by that point or a failure removes the staged
files. A later click on Cancel leaves a completed download in place.
Dependencies shows the verified file's path in a private folder under
`$XDG_CACHE_HOME/ember/opencode-desktop/` (default
`~/.cache/ember/opencode-desktop/`). The file remains there for manual
installation. Only a successful download in the running app offers
**Install verified update…**. Declining installation keeps the offer and
path available. Dependencies clears both when the offer changes or is
withdrawn, including during confirmation, or when a confirmed request
ends, even if verification fails. Clearing the path leaves the cached
file untouched. Ember never installs automatically.

Installation requires separate confirmation. The dialog shows both
versions, the official GitHub asset URL, size and SHA-256. The local
package is not authenticated by apt. Save work and quit OpenCode Desktop
before confirming. Ember never quits or starts Desktop.

Ember checks the release metadata again and requires the same intact,
strictly older installed bundle. It checks the saved file's identity,
ownership, private permissions, size and SHA-256, and makes a new private
copy. PackageKit receives only that copy. Ember checks the Debian package
fields and requests a noninteractive `InstallFiles` simulation (flags 4).
The plan must contain exactly one install or update of `opencode` at the
confirmed version for `amd64`. Every package ID must match
`opencode;<version>;amd64;local` exactly. PackageKit may also report that
ID as untrusted or finished. Empty plans, repository origins, other
packages and other changes stop the request.

Before dispatch Ember rechecks the copy and the installed bundle. It
requests local `InstallFiles` (flags 0) once. Polkit handles system
authentication. Ember holds its own installation and restart actions
during the request. Quitting prevents further dispatch. A request already
sent to PackageKit can continue. The saved download remains separate.

After installation, Dependencies refreshes. On PackageKit success, Ember
checks the installed package, launcher and bundled CLI against the target.
It reports a failed verification separately or reminds the owner to
restart Desktop. An unavailable service, denied authorization, cancellation
or failed operation shows the reason. Ember does not retry automatically.

### Update methods

For Codex, independent OpenCode CLIs and Claude Code, Ember finds the
launcher on `PATH` or at an engine's known location outside `PATH`
(`~/.opencode/bin/opencode` for OpenCode), and follows its symlinks.
Ember matches the resolved CLI path against `[[components.methods]]` in
order. The first matching path supplies the update command. The dpkg
method is tried after all path methods.

For a regular script of at most 64 KiB whose first line starts with `#!`,
Ember reads the first quoted `$basedir/<relative path>` containing
`/node_modules/`. It makes that path absolute against the script's folder
and normalizes it without following symlinks for path-method matching.
The fully resolved target supplies `resolved_path`, dpkg's ownership lookup,
and the permission check outside npm. This covers
pnpm's global shell shims, such as a launcher in `$PNPM_HOME` pointing to
`$basedir/global/5/node_modules/@openai/codex/bin/codex.js`. ELF binaries
are not read as scripts. A read or resolution failure, or no such quoted
path, leaves the launcher as the path to match. Updater commands keep the
original launcher name.

| Path pattern | Update template |
|---|---|
| `{prefix}/lib/node_modules/{package}` | `npm install -g --prefix {prefix} {package}@latest` |
| `{prefix}/global/*/node_modules/{package}` | `pnpm add -g {package}@latest` |
| `{prefix}/install/global/node_modules/{package}` | `bun add -g {package}@latest` |
| `{prefix}/Cellar/{formula}` | `brew upgrade {formula}` |
| `~/.local/share/claude/versions/*` (Claude Code) | `{launcher} update` |
| `~/.opencode/bin/opencode` (OpenCode) | `{launcher} upgrade` |
| `kind = "dpkg"`, no path | `sudo apt install --only-upgrade {package}` |

A pattern starts at the beginning of the candidate path and matches either
the whole path or a leading part ending at a `/` boundary. `{prefix}`
captures any path, `{package}` captures a name or exactly two segments for
an `@scope/name`, `{formula}` captures one segment, and `*` stays within one
segment. Package names cannot start with `.`, so `.pnpm` store folders do
not match as packages. `~` uses the owner's home folder after resolving its
symlinks. Captured values are shell-quoted in the command. `{launcher}` is the full unresolved launcher path.

The dpkg method runs `dpkg-query -S <resolved path>` with the shared command
deadline. One package owning that path supplies `{package}`; a failed,
timed-out, malformed or ambiguous lookup is no match. This lookup runs only
when installed versions are being read, including `emb deps` and the
Dependencies screen's Check now action.

Ember tests `os.access(folder, W_OK)` on `{prefix}/lib/node_modules` for npm,
and on the resolved file's parent otherwise. If that folder is not writable,
it prefixes the command with `sudo`, unless it already starts with `sudo`.
Ember itself runs no `sudo`; the command runs in the owner's terminal.

With no match, an available update keeps status `update available` and
`command_kind` `update`. Its command is the full unresolved launcher path
with the `updater` arguments. The CLI and Dependencies screen show the
resolved path and, with that update command, "Ember could not tell how the
tool was installed." Codex has no vendor path method. When no executable
is found, the component shows its existing install command and both
`resolved_path` and `method` are null.

Ember resolves launchers and matches path methods again on cached reads.
For Codex and Claude Code the dpkg method remains null on those reads.
For OpenCode the installed read includes the launcher, resolved target,
file identities, package ownership and any Desktop version and error.
Cached display checks those files locally without running a command or
fetching releases. When the active CLI changes, an unchanged verified
Desktop package retains its version, update count and manual guidance.
A newly selected independent CLI needs a live check before Ember offers
an update. With no cached observation, no usable CLI and no Desktop
evidence, Ember shows the missing CLI and its install command. Unrelated
stale launcher files do not trigger Desktop repair.

Dependencies and Engines check the selected OpenCode files before opening
the confirmation dialog and again immediately before starting the terminal.
If the target changes, Ember cancels the command. Dependencies reloads the
cached report and asks the owner to use Check now. Engines requests a new
engine check.

### Reads

| Kind | Read |
|---|---|
| `apt` installed | `dpkg-query -W -f='${db:Status-Status}\t${Version}' <package>`; exit 1, or a status other than `installed`, means missing |
| `command` installed | The engine's CLI as `emb engines` finds it, or `argv` with its program found on `PATH`, matched against `pattern`; a program that is not found means missing. `claude` runs without the variables whose names start with `CLAUDE_CODE_`, `CLAUDECODE` or `ANTHROPIC_` |
| `python` installed | The package's version in the Python that runs Ember; a package that is not installed means missing |
| `apt` newest | The `Candidate:` line of `apt-cache policy <package>`; `(none)` or no such line is a check failure |
| `apt-index` newest | The highest `Version` in Debian version order among stanzas for the exact `package` in the apt `Packages` index at `url`. A failed fetch, no matching stanza, or a missing or invalid version in a matching stanza is a check failure. |
| `json` newest | The string at `field` in the JSON object at `url` |
| `text` newest | The body at `url`, stripped; it must be one word |
| `pypi` newest | `info.version` of `https://pypi.org/pypi/<package>/json` |

Every command runs with `LC_ALL=C`, standard input from `/dev/null` and a
10-second deadline, in its own process group; at the deadline the whole group
is killed. Every network read has a 10-second timeout. Version checks,
OpenCode Desktop downloads and the models.dev catalogue send
`User-Agent: ember/<version>`.

Versions from `apt` and `apt-index` sources are compared with
`dpkg --compare-versions`, including the epoch and revision. Every other
version is compared as dotted numbers. A leading `v` is removed and
trailing `.0` parts are ignored, so `v1.2.0` equals `1.2`. Other formats
give a check failure.

### Status

`status` is the first that applies:

| Status | When |
|---|---|
| `missing` | The installed read found nothing; the newest version is not read |
| `check failed` | A read failed, a needed version was neither read nor cached, or the versions cannot be compared; `error` names each read that failed (`installed version`, `newest version` or `comparison`) and why. The installed version is kept when it was read |
| `newer upstream` | An Ember library has a newer upstream version and no separate updater |
| `update available` | The installed version is older than the newest |
| `current` | Otherwise |

The Dependencies screen shows `newer upstream` as an informational badge
with both versions. It does not count in the update summary or sidebar
badge. Ember upgrades its bundled libraries through the Ember package.

When the source reports a version older than the installed one, such as apt
lists read before a newer package was installed, `newest` is the installed
version.

`command` is the update command while an update is available and the install
command while missing, with `command_kind` `update` or `install`; otherwise
both are null, except for skill commands and notes described above. `note`
is `update_note` for `update available` or `newer upstream`, or `install_note`
for `missing`, when there is no command for that status. It can also be
the could-not-tell note alongside an update command when no install method
matched. OpenCode Desktop notes also appear for current and failed checks.

### Cache

The last reads are cached in `$XDG_CACHE_HOME/ember/dependencies.json`
(default `~/.cache/ember/dependencies.json`), mode 600 in a mode 700 folder,
replaced whole on each write. Per component it holds the last installed read
with its `read_at` and the last newest version read with its `read_at`, in
seconds since the epoch. A newest version is read again when its cached read
is missing or six hours old or more; `--refresh` reads it now. A newest read
that fails is reported and not cached, so the next run reads it again. A cache
that cannot be read is treated as empty; one that cannot be written is left as
it was. The skill installed read caches its link state and note.

### Output

Text output has one line per component, in the order of the list:
`<label>: <status>[, installed <version>][, newest <version>][: <error>]`,
then an indented `update: <command>` or `install: <command>` line when there
is a command. An engine shows `resolved path: <path>` with an update
command and for the active OpenCode CLI. Manual update and repair notes
appear on an indented line. JSON
keeps `resolved_path` and `method` for every component. Skill rows show the
link state and any move-path or reinstall note.

`--json` prints one object:

```json
{
  "components": [
    {
      "id": "tmux",
      "label": "tmux",
      "group": "system",
      "status": "update available",
      "installed": "3.6a-2ubuntu0.1",
      "newest": "3.6a-2ubuntu0.2",
      "error": null,
      "command": "sudo apt install --only-upgrade tmux",
      "command_kind": "update",
      "note": null,
      "resolved_path": null,
      "method": null
    }
  ],
  "installed_read_at": {"tmux": 1800000000.0},
  "newest_read_at": {"tmux": 1800000000.0},
  "counts": 1,
  "newest_read_oldest": 1800000000.0,
  "newest_read_complete": true
}
```

| Key | Holds |
|---|---|
| `components[].resolved_path` | Engine launcher target after following symlinks; null when no executable is found or for other components |
| `components[].method` | Matched method table (`path` and `update`, or `kind = "dpkg"` and `update`); null when none matched |
| `installed_read_at` | When each component's installed version was read, by id; null when it was never read |
| `newest_read_at` | When each component's reported newest version was read, by id; null when none is reported |
| `counts` | Non-current skill components, plus other components that are `update available` or `missing` |
| `newest_read_oldest` | The oldest `newest_read_at` among components that are not missing and have a newest source other than `none`; null when there is none |
| `newest_read_complete` | Whether every component that is not missing and has a newest source other than `none` has a newest version read |

## `emb skill`

```
emb skill install [--harness {claude,opencode}] [--force] [--json]
emb skill uninstall [--harness {claude,opencode}] [--json]
emb skill status [--harness {claude,opencode}] [--json]
```

Installs, removes or shows a symbolic link to the `ember` lead skill.
The harness loads this skill independently of the lead's model.

- The default link (`--harness claude`) is `$CLAUDE_CONFIG_DIR/skills/ember`
  when `CLAUDE_CONFIG_DIR` is set and not empty, otherwise
  `~/.claude/skills/ember`. OpenCode V2 also discovers `~/.claude/skills/ember`,
  including when Claude Code is absent.
- `--harness opencode` uses `$XDG_CONFIG_HOME/opencode/skills/ember`,
  defaulting to `~/.config/opencode/skills/ember` when `XDG_CONFIG_HOME`
  is unset, empty or relative. It manages only the native OpenCode link.
- The source is the first of the source checkout's `skill/` folder (two
  folders above the `ember` package), used when `emb` runs from a checkout,
  and `/usr/share/ember/skill`. A folder is a source when its `SKILL.md` has
  `name: ember` in its front matter.

Ember creates, replaces and removes only links; it never removes a folder or
a file at the link path.

| Option | Does |
|---|---|
| `install` | Create the link to the source |
| `--force` | With `install`: replace a link to another folder |
| `uninstall` | Remove the link |
| `status` | Print the link, its state, its target and the source |
| `--harness` | Select the link for this action |
| `--json` | Print JSON |

`state` is one of:

| State | When |
|---|---|
| `installed` | A link whose resolved target is the source |
| `missing` | Nothing at the link path |
| `other link` | A link to another path that exists |
| `broken link` | A link whose target does not exist |
| `folder` | A folder |
| `file` | Any other file |

`target` is the absolute resolved destination of a link, and null for
anything that is not a link. `status` prints one `<field>: <value>` line each
for `link`, `state`, `target` (`null` when there is none) and `source`
(`null (<reason>)` when none is found); with `--json` it prints
`{"link", "state", "target", "source", "source_reason"}`, where
`source_reason` is null when a source is found.

`install` needs a source. It creates the missing parent folders at mode 755,
then the link with the source's absolute path as its target, through a
temporary link in the same folder renamed over the link path.

| State | `install` | `uninstall` |
|---|---|---|
| `installed` | Changes nothing; `already installed: <link> -> <source>` | Removes the link; `removed: <link>` |
| `missing` | Creates the link; `installed: <link> -> <source>` | Changes nothing; `not installed: <link>` |
| `broken link` | Replaces the link | Removes the link |
| `other link` | Refused (75); with `--force`, replaces the link | Removes the link when its target holds a `SKILL.md` with `name: ember`; otherwise refused (75) |
| `folder`, `file` | Refused (75) | Refused (75) |

`uninstall` needs no source. With `--json`, `install` and `uninstall` print
`{"link", "action", "target"}`: `action` is `installed`, `already installed`,
`removed` or `not installed`; `target` is the source for an install, the
link's resolved destination read before removal for an uninstall, and null
for `not installed`.

The package does not create the link; the owner runs `emb skill install`
or `emb skill install --harness opencode` once.

`SKILL.md` carries `Skill version: <x.y.z>`, updated by Release Please.
An upgrade changes the link's target content; a session retains its loaded
copy until it reloads. `emb choices --claim --skill <x.y.z>` compares that
loaded version with the default link's installed version on each claim.
Pass `--skill-dir` with the installation actually loaded when it is elsewhere.

### Exit codes

Messages go to standard error as `emb skill: <message>`; each non-zero exit
then prints one `next:` or `owner:` line.

| Code | Meaning | Line |
|---|---|---|
| 0 | Done, or nothing to do | |
| 64 | Usage error | |
| 66 | `install` found no skill source | `owner: reinstall Ember; the skill is missing from <paths tried>` |
| 73 | The link cannot be created or removed | `owner: check <folder>: <error>` |
| 75 | Refused: a link to another folder without `--force`, a folder or file at the link path, or, for `uninstall`, a link to a folder that is not an Ember skill | `next: emb skill install --force` for another link; otherwise `owner: move or remove <path>, then emb skill install`. The command includes `--harness opencode` for the native OpenCode link. |

## `emb app`

```
emb app [--hidden]
```

Starts the desktop app, or brings the running one forward. One instance runs
at a time. A start that finds a running app passes its `XDG_ACTIVATION_TOKEN`
on the single-instance socket (`show <token>`), and the running app uses it
when it raises its window, so the desktop's busy cursor for the launch ends.

| Option | Does |
|---|---|
| `--hidden` | Start in the tray with the window hidden; without a tray the window shows. Given to a running app, it changes nothing |

Without `WAYLAND_DISPLAY`, `DISPLAY` and `QT_QPA_PLATFORM` it prints
`emb app: no graphical session (WAYLAND_DISPLAY and DISPLAY are unset)` to
standard error.

| Code | Meaning |
|---|---|
| 0 | Quit Ember was chosen, or the running app took over |
| 64 | Usage error |
| 69 | No graphical session, or no runtime folder for the single-instance socket |

`emb` imports Qt only for `emb app`.

## Desktop app

### Start

The app listens on `$XDG_RUNTIME_DIR/ember/app.sock`. A second start
connects to it, sends `show` (nothing with `--hidden`) and exits 0; the
running app then shows, raises and activates its window. A socket file with
no app listening is removed and the start goes on.

At start the app:

- shows the window, unless `--hidden` was given and a tray is available;
- applies the Fusion style with the colours of the desktop's light or dark
  scheme;
- reads the settings, the engine status (checking every engine), the
  dependency report (installed versions now, newest versions when due) and
  the run, flow and panel records, each off the window's thread;
- once the settings are read, applies `app.theme` and writes or removes the
  autostart entry to match `app.autostart`; it does so again each time
  either setting changes.

Until the settings are read the content area shows "Reading settings"; when
they cannot be read it shows the reason and Try again.

### Ember updates

With `updates.check` on, the app checks for updates at startup, every
24 hours while it runs, and when Check now is clicked in Dependencies.
Each check reads a fresh copy of the signed Ember apt repository's
`Packages` index over HTTPS. The app uses
the `apt-index` source listed under `emb deps` and shares the background
read with the Ember row in Dependencies. The index read needs no password
and leaves apt's local package lists alone. With the switch off, the app
clears the update notice and skips the Ember row and index request,
including on Check now. `emb deps` follows its own cache and refresh rules.

When a newer release is available, `Ember update available` appears above
the current screen with `Installed version <installed>. Available version
<newest>.` and a Dismiss button. If the running app belongs to the `ember`
Debian package, the notice also offers Update. A running development copy
that receives an offer shows the manual install commands.

Update sends requests through QtDBus to PackageKit on the system bus.
`Preparing Ember update` with `Refreshing package information.` appears
while PackageKit refreshes apt's package information and resolves
`ember:amd64`. Ember selects an available version from its archive. If
the offered version is unavailable and a different version is newer than
the installed one, `The available Ember version changed` shows the
installed, found and previously offered versions. Update must be chosen
again to install the changed version.
During installation, `Updating Ember` shows `Installing Ember <version>.`
For Ember updates, PackageKit installs only trusted packages and can prompt
for authorization through polkit. Ember runs no `sudo` for the update.

When a focused update notice is replaced, focus follows its action or
progress notice. Background changes to the notice preserve focus elsewhere.

A failed check shows `Ember could not check for updates`. If PackageKit is
unavailable, authorization is declined, or installation fails, the notice
says `Ember could not install the update`. Ember stays open and either
notice shows the reason, Dismiss and commands to run in an empty folder.
The commands fill in the release number when it is known in `X.Y.Z` form.

```sh
version=X.Y.Z
curl -fLO "https://github.com/rearwindowvertigo/ember/releases/download/v${version}/ember_${version}_amd64.deb"
sudo apt install "./ember_${version}_amd64.deb"
```

After PackageKit reports success, Ember restarts automatically. For a
package change made outside the app, Ember checks the version on every
second-launch socket connection and 2 seconds after the folder holding
`ember_app-<version>.dist-info` last changed. If the version on disk differs
from the running one, the full sidebar shows `Ember <version> is installed.`
above the version line with a Restart button. In the collapsed sidebar,
a round 32-pixel button with `refresh-cw` in `text-accent` on `bg-accent`
has the tooltip `Ember <version> is installed. Restart`. The offer stays
until Ember restarts and shows the latest installed version. Ember hides
the offer while it handles an update through PackageKit.

Both restart paths close the single-instance socket, start the installed
app with the running interpreter (`python -I -m ember.cli app`) and quit
the old instance. Runs keep running in their tmux sessions. An installed
`ember` skill link to `/usr/share/ember/skill` uses the upgraded skill
files automatically.

### Window

The window opens at 1100 by 720 pixels and is never smaller than 640 by 480.
Its size, last screen and whether the sidebar is hidden are kept between
starts. Each screen's content is at most 960 pixels wide, padding excluded,
centred in the space beside the sidebar; narrower windows fill the available
space. No screen scrolls sideways; a table on Engines may scroll sideways
inside its own frame.

At window widths of 960 pixels and above, the sidebar is 220 pixels wide
and shows the Ember mark and name, one row per screen (Overview, Team,
Engines, Dependencies, Settings) and `Ember <version>` at the bottom.
The mark is three interlocking rings without a tile, drawn at 24 pixels:
`#ededed` in dark mode and `#0d0d0d` in light mode. The window's icon is
the same rings on a charcoal tile; a bolder drawing serves 16, 24 and 32
pixels.
A row's count appears as a pill in `type-caption` with `on-accent` text
(`#ffffff` in both themes) on `accent`. The pill is 18 pixels tall and at
least 18 pixels wide; a wider count makes it wider. A 2-pixel ring matches
the row's current background: sidebar, hover or selected. Inside the ring,
2 pixels of padding on the left and right keep the count clear of the ring.
In the full sidebar the pill sits at the right end of the row, centred
vertically.

Overview's row counts
top-level live items: standalone live runs plus every flow and panel in
Live, including stopped flows waiting for the lead and gone runners or panel
processes. Workers nested under a Live parent add nothing. A live worker
whose parent is not in Live counts as a top-level run, including a running
writer under a cancelled flow in Finished, as in the tray. The accessible
description is `<n> live`; the count and description are hidden at zero.
The count updates from the shared run, flow and panel models on every screen.

Dependencies' row shows the number of components with an update available
or missing, only above zero. A screen is created the first time it is shown.

Below a window width of 960 pixels, the sidebar collapses to 64 pixels wide:
the Ember mark without its name, followed by centred 40 by 36 pixel rows
showing only each screen's icon. Each row's tooltip and accessible name are
the screen's name. A count above zero appears as the same pill, in the
row's top-right corner over the icon's top right; a wider count extends it
to the left. The count is added to the tooltip, such as
`Overview · 2 live`, and keeps the row's accessible description. The
version line is hidden and the mark's tooltip is `Ember <version>`.

A ghost button with the `panel-left` icon and tooltip `Hide sidebar` sits
at the top right of the full sidebar, on the line of the mark and name, or
under the mark when collapsed. Clicking it hides the whole sidebar. A button
with the same icon and tooltip `Show sidebar` then appears before the current
screen's title, on the same line; clicking it shows the sidebar. Tab reaches
both buttons. The hidden state is saved with the window size as
`sidebar_hidden` in `app.json`; a missing field means shown. A shown sidebar
still collapses below 960 pixels. Until settings load and a screen is
created, the sidebar stays shown and its hide button is disabled.

The app watches the settings database, its write-ahead log and their folder.
When another program changes a setting, such as `emb choices`, the app reads
the settings again and every screen shows the new values. It reads once more
a second after the last change, and every sixty seconds for a change the
watch missed. A read redraws the screens only when the settings generation
differs, or after a read that failed. A claim that takes no one-time choice
redraws nothing.

Saves run one at a time: a change made while a save is in flight is sent
after it, with the settings generation that save produced. Choosing the
value already saved saves nothing. A save refused because the settings
changed elsewhere drops the changes waiting behind it, reloads the settings
and shows "Settings changed elsewhere. This screen now shows the new values.
Make your change again." above the screen. Other failures of a save or
command show what happened and what to do there, with Dismiss, and the next
waiting change is sent.

With `app.theme` set to `system`, the app follows the desktop when it
switches between light and dark.

Screens show times in local time as `Today 10:42`, `Yesterday 17:03` or
`30 Oct 14:05`, with English month abbreviations in every locale, and
durations as `18 min`, `1 h 5 min` or `2 h`.

### Keyboard

| Keys | Do |
|---|---|
| Ctrl+1 to Ctrl+5 | Open Overview, Team, Engines, Dependencies, Settings |
| Ctrl+6 | Open Benchmarks |
| Ctrl+W | Hide the window to the tray; quit when there is no tray |
| Ctrl+Q | Quit |

A control shows the blue focus ring only when it took focus from the
keyboard: Tab, Shift+Tab or a shortcut. A control focused by a mouse
click shows no ring. When the app moves focus itself, the ring follows the
last input: a key press shows it, a mouse press does not.

Tooltips draw in `fill-primary` with `on-primary`, 6-pixel corners and
12-pixel text. A tooltip wider than 320 pixels wraps at 320 pixels, keeps
its line breaks and may break a path after each `/`; a shorter one shows on
one line. An info icon is a 20-pixel button that sits 8 pixels after its
label, including setting names and card titles. Every setting row on Team and Settings has an info
icon and no line under the name. The icon's tooltip describes what the
setting does. Hovering the icon, focusing it from the keyboard or
clicking it shows the tooltip under it, in Ember's own window with 6-pixel
rounded corners; it hides when the pointer leaves an unfocused icon, focus
moves on, or Escape is pressed. The collapsed sidebar's rows, mark and
restart button, and the hide and show sidebar buttons, also use Ember's
tooltip window on hover or keyboard focus. Benchmarks uses the same window
for chart-point details. Other controls, cut-off text,
model names, file buttons and picker items do not open tooltips. Qt's own
tooltip window is never used. The tray icon's tooltip is drawn by the desktop.

While the widest visible setting row fits, a screen's setting controls
share one column as wide as its widest control, at least 280 pixels:
pickers fill it, and segmented controls, switches and buttons sit at its
right edge. When a card cannot fit a name, its info icon and the column,
the column narrows: pickers shrink to a minimum of 200 pixels, and a closed
picker that cannot show its whole value ends it with `…`, without a tooltip.
Segmented controls, switches and buttons never shrink. When the column
cannot narrow further, every setting row on that screen stacks together:
the name and info icon on the first line, the control 8 pixels below at the
left edge. A stacked picker keeps the column's last width, limited to the
available width inside its card. The rows return to one shared column when
the window widens enough.

A picker's list opens with the chosen row in view. It shows at most 10
rows, including group headers, and scrolls for the rest. The list can
extend past the Ember window and stays on screen. The open list has
transparent rounded corners, as does the Copy menu opened by right-clicking
the command in the “Run this command?” dialog.

### Tray

The tray icon shows whether any run, flow or panel is live, always in the
drawings for a dark top bar. Its tooltip prefixes the menu's status line
with `Ember · `. The menu holds:

- a status line counting top-level items in run, flow, panel order, with
  non-zero parts only: `1 run, 1 flow live`, `2 panels live`, or
  `No runs live` when there are none;
- one line per top-level live run, `<Engine> · <repository folder> · <HH:MM>`
  with the local start time, which opens a terminal window on the run as
  `emb run --attach` does;
- one line per live flow or panel, `<Flow|Panel> · <record id> · <HH:MM>`,
  with the id elided to 40 characters including an ellipsis and the local
  start time, which shows the window on Overview;
- each flow or panel's live worker runs immediately below it, indented,
  each opening its own terminal, without repeating or counting those runs
  at the top level;
- Open Ember and Quit Ember.

Flows and panels follow Overview's Live states, including gone runners and
panel processes. Top-level items and each parent's workers are oldest first
by start time and then id. A run named by multiple parents belongs to the
oldest parent by start time and then id. A live run whose parent is in
Finished appears and counts as a top-level run in the tray.

Clicking the icon also shows the window. Closing the window hides it to the
tray. When the desktop has no tray, the window shows at start and closing it
quits. A menu click gives Ember an activation token; Quit Ember uses it on
the window before quitting when the window is shown. With the window hidden,
a separate invisible 1×1 helper window opens without the token in the
environment, Quit waits up to one second for the desktop to show it, then
puts the token back, uses it on the helper, waits 100 ms and hides the
helper before quitting; the main window stays hidden.

A run, flow or panel change updates the icon and tooltip at once. The menu
keeps its lines until it next opens, when it rebuilds them. A click from a
stale menu still triggers its action after the menu closes. When a run's
line cannot open its terminal, such as for a run closed while the menu was
open, the window shows with the error in its alert. Quit Ember hides
the window and the tray icon at once, then waits up to 12 seconds for running
background tasks to end before the app exits.

### Run records

The app reads every run record off the window's thread. It watches the runs
folder (created at mode 700 when missing), each run's folder and each run's
`run.json`, and reads again after a change; it also reads every sixty
seconds, while the window is hidden too. At most one read runs at a time and
one more follows it when a change came in meanwhile. Live runs are those
`starting`, `running` or `waiting`, oldest first; finished runs are the last
twenty `closed` or `failed`, newest `ended_at` first. A record that cannot be
read is skipped and counted. When the runs folder itself cannot be read, the
app keeps the records it read last and Overview shows the reason with Try
again, which reads the folder again at once. A run whose turn failed since
the last read makes the app check the engines again.

The app also reads `flow.json`, each flow's `events.jsonl` and `panel.json`
off the window's thread and watches their folders and record files, with
the same sixty-second backstop and coalesced reads. It takes no lock and
reads lifetime lock ownership from `/proc/locks`. One shared flow and panel
model stays active until the app stops, including while Overview or the
window is hidden.

### Commands

An update, install or sign-in command runs only after the "Run this
command?" dialog and Run in terminal. It starts detached in a new window of
the `terminal` setting's terminal:

```
<terminal> sh -c 'sh -c "$1"; code=$?; printf "\nExit code %s. Press Enter to close.\n" "$code"; read -r _' ember-command <command>
```

The command is passed as an argument, never written into the script. When
the terminal cannot start, the app names the terminal command and says to
pick another terminal in Settings.

Known terminals, in the order Settings offers them; Other command takes any
command line:

| Terminal | `terminal` value |
|---|---|
| System default | `xdg-terminal-exec` |
| GNOME Terminal | `gnome-terminal --` |
| Ptyxis | `ptyxis --new-window --` |
| Console | `kgx --` |
| kitty | `kitty` |
| Alacritty | `alacritty -e` |
| foot | `foot` |
| WezTerm | `wezterm start --` |
| Ghostty | `ghostty -e` |
| Konsole | `konsole -e` |
| Xfce Terminal | `xfce4-terminal -x` |
| XTerm | `xterm -e` |

### Overview

Overview shows Live and Finished. Live lists starting, running and waiting
records, oldest first by start time and then id. A live run whose flow or
panel has ended appears at the top level in Live. Its details name the
parent. Finished lists ended records, newest first by end time, update
time and id, with update time used when end time is absent. Its cap of
twenty applies to top-level rows across runs, flows and panels. Each empty
section shows its empty state.

An Orphaned row offers **Move to Finished…**. The confirmation names the
parent, last turn and commit, session state, and what closing will keep
or remove. **Acknowledge and close** rechecks the parent, owner decisions,
turn collection and session before closing. If the parent has resumed or
the work is unsettled, the run stays open and Overview shows the reason.
Closing keeps an editing run's branch, checkout, local changes and turn
history. Ember removes its temporary directory when it can verify the
directory belongs to that run. If file cleanup fails after close, Overview
shows the retained path and offers **Retry file cleanup**.

An acknowledged run appears once at the top level of Finished, ordered
by acknowledgement time even if its parent is absent or outside the newest
twenty. Its details show the parent reference, acknowledgement time and
reason, and recorded worker outcome. Its Time column shows the last
turn's recorded duration, or `Unknown` when unavailable.

When run records refresh, Overview shows one warning if `/tmp` has fewer
than 50,000 free inodes or less than 256 MiB free.

```text
/tmp is nearly full: <count> free files, <MiB> MiB free. Ember refuses new Codex runs until files or space are freed.
```

When the volume reports no inode count, the warning uses
`free file count unavailable` and follows the free-space threshold alone.
The warning disappears when the volume meets the applicable minimums or
its statistics are unavailable.

Live comes first. Finished starts as a preview of its three newest
top-level rows and a `Show all <n>` button in its header, where `<n>`
is the number of rows the full list shows. The
button reads `Newest 20` once Finished holds twenty rows, the most it
reads, and is hidden when the preview already holds every row. It opens
the full list with the Type, Status and Engine pickers and Clear; `Show
fewer` returns to the preview. The pickers and Clear show only while the
full list is open; with twenty rows, `Filters cover the newest 20 records.`
shows beside the pickers. Whether it is open is kept in `app.json` as
`finished_open` and restored when the app starts.

Finished filters this capped list with three pickers: Type (All types, Run,
Flow, Panel), Status (All statuses, Done, Closed · acknowledged, Incomplete,
Failed) and Engine (All engines, Codex, OpenCode, Claude).
The filters combine and test top-level rows: Run selects top-level runs,
Status matches the parent's own chip, and a flow or panel matches Engine
when any of its readable runs, nested or shown in Live, used that engine.
A parent without readable runs matches only Engine=all. Filters start at
all when the app starts and keep their values across reloads for the app
session.

Clear is a red outline button with a trash icon. Its accessible
description is `Remove shown records`. Clear is hidden when no records are
shown, where the list's empty line says so, and disabled while a clear is
pending. It
captures the shown top-level ids and calls `prune.remove` with
`older_than=0` and those ids, first as a dry run and then, after confirmation,
for removal. Both calls run off the GUI thread. The confirmation lists the
dry run's records, including nested runs, skipped ids with their reasons,
and retained branches with removal commands. Worktree commands appear under
their branches. Remove confirms; Cancel is the default and Escape cancels.
Clear removes records and logs, clean owned detached read-only worktrees,
and orphaned worktrees under Ember's worktrees folder. It retains branches
and editing worktrees whose git folder still exists. Detached worktrees
with changes or locks keep their records. Clear does not sweep unrecorded
worktrees. Prune rechecks records and skips those that are busy or no
longer ended.

A dry run with no removable records shows its report without confirmation.
A dry-run error shows a warning naming the error and removes nothing.
After removal a message lists removed records, skipped ids with reasons,
and errors. Closing the message reloads both record models and reapplies
the filters. Confirmation and result lists scroll within the available
screen height.

Both cards align the same columns for runs, flows, panels and child runs.
Each table has a 1-pixel divider beneath its column headings in the card
border colour. The divider spans the table and appears with the headings.
The chevron and type columns are 8 pixels apart. The other columns are
14 pixels apart. Expand, Type, Status and Button are sized to the chevron
button, the widest type label, the widest status chip and the Terminal button.
The chevron is a round secondary button, 32 pixels wide and high. Name takes
the remaining space. The table reserves 160 pixels for Name while Worker,
Progress, Effort and Time shrink in that order to their heading widths. If
the table still needs room, it hides Effort, then Worker, then Progress,
removing each heading and its cells together. Name can shrink once all three
are hidden. The table fits the card without horizontal scrolling and
restores columns as space allows. Long text ends with an ellipsis.
Expanded details show Progress, the run's Engine or flow's Writer with
its model and effort, and the panel's member count, overall effort and
individual member models and efforts.

| Column | Heading | Run | Flow | Panel |
|---|---|---|---|---|
| Expand | | Chevron button | Chevron button | Chevron button |
| Type | | One-person icon with `Run` beneath it | Two-person icon with `Flow` beneath it | Three-person icon with `Panel` beneath it |
| Status | Status | Run status chip | Flow status chip | Panel status chip |
| Name | Name | Run subject or the flow worker's role, task and round | Saved plan title, or the first task's subject with ` and <n> more` when more tasks exist | First non-blank question line, or `Panel question unavailable` |
| Progress | Progress | `turn <n>` or `read-only` | `<m>/<n> merged` | `<m>/<n> answered` |
| Worker | Worker | Model | Writer model | `1 member` or `<n> members` |
| Effort | Effort | Recorded effort or `default` | Writer effort or `default` | Shared effort, `mixed` when efforts differ, or `default` when none are recorded |
| Time | Time | Elapsed time | Elapsed time | Elapsed time |
| Button | | Secondary `Terminal` button with the terminal icon while live | Empty | Empty |

The Name column's second line gives the main checkout's folder name. A
run without a recorded main checkout uses its repository folder. A panel
looks up its main checkout in the background and uses its recorded folder
when git cannot resolve the checkout. The repository line and the type
caption use secondary text. The type icons have accessible names `Run`,
`Flow` and `Panel`.

Flow worker names include `Writer: <task>, round 1` or `Review: <task>,
round 2`. A review without a recorded round uses the run's subject if
present. A run without a subject uses its engine and model, followed by
recorded effort and speed, separated by ` · `. Elapsed times for live and
finished records include seconds under an hour, for example `4 min 12 s`,
and show hours and minutes from an hour on, for example `1 h 30 min`.

| Chip | States | Colour |
|---|---|---|
| Starting | A run or flow's `starting` | Grey |
| Running | `running`, a flow's `checking` | Blue |
| Waiting for the lead | A run's `waiting`, a flow's `stopped`, or a starting, running or waiting run whose parent state is `lead` or `resume` | Amber |
| Orphaned | A run whose parent state is `orphaned` in `emb run --status` | Amber |
| At capacity, At usage limit, Waiting for provider | A running run whose sent turn has a saved provider wait of kind `capacity`, `usage_limit` or `outage` | Amber |
| Done | A run's `closed` without an acknowledgement, a flow or panel's `done` | Green |
| Closed · acknowledged | A closed run with a recorded acknowledgement | Grey |
| Incomplete | A panel's `incomplete`, a flow's `cancelled` | Purple |
| Failed | `failed`, a gone flow runner or panel process | Red |

A starting, running or checking flow whose lifetime lock is free and whose
record has been idle for more than sixty seconds stays in Live with Failed
and shows `Runner gone` in its details. A running panel under the same
conditions shows Failed and `Panel process gone` in its details. A stopped
flow needs no runner. An unreadable lock table or runtime folder leaves the
stored status on screen.

A collapsed flow or panel occupies one row and hides its child runs. An
expanded body shows these parts in order.

1. **Details grid.** Every row starts with Id, Repository, Started and
   Ended. Ended shows `Not yet` for a live record without an end time and
   `Not recorded` for an ended record without one. Id, Repository and Branch
   use the code font. Values preserve their line breaks and wrap within
   the visible table width. A token wider than its space wraps across lines.

   | Row type | Further details |
   |---|---|
   | Run | Branch, Turns and commits, Last exit, Last reason, Subject, Engine and Sandbox. Engine shows the engine, model and recorded effort and speed. Parent and Wait appear when applicable. Flow worker details include the task, role and recorded round, plus applicable task status, reason, review verdict and findings. |
   | Flow | Branch, Wave and Passes, plus recorded reasons and runner state when applicable. Task and latest review details appear on their readable worker runs. The flow grid shows earlier rounds of a reused reviewer and details whose worker records are unavailable. |
   | Panel | Question, member rows with worker, status, duration and any reason or changed paths, and Left out rows for omitted members. |

   Wait can show `Waiting for the lead's answer to flow <id>` or a message
   about the flow resuming or the panel recovering.

2. **Action bar.** A live run has Open terminal, which opens a terminal on
   the run as `emb run --attach` does. A flow has Briefs for `briefs/` and
   Check logs. A panel has Summary for `summary.md`.
3. **Child runs.** Flows and panels show their readable child runs after
   the action bar, oldest first by start time and then id. Each child
   lines up with the same columns and opens its own details. A run named
   by several parents belongs to the oldest parent by start time and then
   id.

Each card can have one top-level row expanded at a time, and each
expanded parent can have one child expanded. Collapsing the parent
closes its child's details. A run's details close when it moves to
another card or parent. Rows and text selection in expanded details
survive unrelated reloads. Tab follows the visible controls in reading
order. The chevron has the accessible name `Show details of <type> <id>`
or `Hide details of <type> <id>`. Both terminal controls are named
`Open terminal for run <id>`. The row button has the accessible description
`Open this run in a terminal.`

Check logs considers only files matching `check-*.log` directly in the flow
folder. It selects the highest integer `(wave, attempt)` from
`check-<wave>-<attempt>.log`; if no name parses, it selects the newest file
by modification time. The buttons stay enabled; one whose file or folder is
absent says why on a line under the buttons, such as `Summary: the panel
writes summary.md when it ends.` Targets are checked when details expand,
on every click and on every model reload
while those details are drawn. Collapsed rows do not check targets.
Buttons pass a file URL to `QDesktopServices.openUrl` for the desktop's
default viewer. If it returns false, the line under the buttons reads
`No viewer opened <path>.`

Overview has no subtitle. Above the sections, an alert names each enabled
engine whose sandbox setting gives it no sandbox, with Open Engines.

A notice says `A worker could not read <path>` for each reported hidden
path, grouped by resolved folder, except entries with reason `startup file`.
Before checking coverage by `sandbox.read` or merging reports, the app
validates each recorded `allow_path`: after resolving symlinks, it must
equal, contain or lie inside the recorded hidden path. An unresolvable
symlink or an unrelated offer is treated as no offer. A turn outcome whose
`allow_path` is relative is not read, so it adds no report.
A report is omitted when its valid offered folder, or its matched path
when none is offered, is already covered by `sandbox.read`.

Each notice has one summary line: the report count, distinct flows, panels
and standalone runs, the first report date and the latest report date and
time in local time. One report uses the same summary with `1 report`.
Show runs starts collapsed and lists one report per line, newest first,
with its local time, kind, claim when present, flow or panel when present,
run and turn. A report is one resolved folder, run and turn. Times come
from each turn outcome file's modification time. Missing times show as
`time unknown` and sort last; ties sort by run id and turn. Show runs keeps
its expanded or collapsed state across refreshes of a visible notice.
Paths wrap and actions sit below the text; the notice fits a 640-pixel
window with the report list open or closed.

Allow reading appears only for a non-null `allow_path`. A separate line
says `Allow reading <folder> for future workers.` Its confirmation says
`Every future worker can read <folder>. No worker
can change it.` Confirming adds that folder to `sandbox.read`; newly
started runs use it. The app checks the folder's eligibility again on
confirmation.

A secret location's notice says the folder holds credentials; a protected
location's says it is protected from workers. A `hidden` notice without an
offered folder says `No folder can be offered for automatic read permission.`
These notices have no Allow reading button. Older records that classify a
startup file as `hidden` still show this notice.
Dismiss hides the path until a later run or turn reports it again.
Don't show again adds that resolved folder to `sandbox.hidden_notices`.
It hides notices for the folder and every folder inside it, compared
after resolving symlinks, including every later report, until Show
again in Settings, Hidden notices removes it. A later denial inside that
folder prints no `owner:` line and records no owner wait. Dismiss persists
in the app's state file. Folders hidden in the state file's `denied_hidden`
list move into `sandbox.hidden_notices` when Overview next checks denials,
and the list is emptied after the save. Hiding notices leaves run status, flow
status and `WARNING:` lines reporting denials. Hidden folders add no
Overview notice and nothing to the sidebar count, which counts live runs,
flows and panels only.

In the dark theme, warning alerts use the neutral card fill with a solid
1-pixel amber border (`#f2a600`) and an amber icon. Warning badges use the
neutral subtle fill with amber text. In the light theme, warning alerts
and badges use a pale amber fill.

Live has one line naming the non-zero counts of unreadable runs, flows and
panels; the line is hidden when every count is zero.

When the runs folder cannot be read, the screen shows the reason and Try
again in place of the sections. A failed flow and panel read shows an alert
with Try again and keeps the previous records. The initial loading state
waits for both record models.

### Team

Team shows the standing worker menu: Single tasks, Routing pool, Planning,
Work of several tasks, Flows, Claude Workflows, Provider capacity,
Fallback models and Panel.
Single tasks holds the Writer and Reviewer pickers
(`single.writer`, `single.reviewer`). Each lists Ask each time (`ask`),
Let the lead choose (`auto`) and, for Codex, OpenCode and Claude in that
order, each engine that is on and has
shortlisted models, under the engine's name, with its models as
`<model> · <effort>` (OpenCode entries without an effort show the model
alone). The engine names are headers and cannot be chosen. The closed
picker names the engine: `Codex · gpt-6-astra · high`. While a picker
holds a Claude model, a row under it picks how it runs, CLI or Subagent
(`single.writer_as`, `single.reviewer_as`). Subagent and Claude Workflow
require a Claude Code lead with the respective native tool. A lead without
the tool asks before substituting another mode.

A saved value that the picker no longer offers stays chosen and shows as
`<engine>:<model> (not on the shortlist)` or `<engine>:<model> (<Engine> is
off)`, with a warning line giving that reason. A saved model whose engine was
not connected at its last check shows a warning line too; the check is the
app's last engine status read, or before the first read the status cache the
settings snapshot reports. When no engine
offers a model, the pickers hold the two policies and the screen shows
"Shortlist models in Engines to offer them here." with Open Engines.

Routing pool lists the approved models. Add model offers shortlisted models
of engines that are on. Each row shows the engine, model, preferred effort
and Edit and Remove actions. Edit holds the optional owner ratings and notes.
A saved model that becomes unavailable stays in the list with a reason
under its row. View benchmarks opens the Benchmarks page.

Let the lead choose can start a suitable shortlisted Routing pool model
at any effort the model supports. Among suitable pairs, the lead prefers
a lower comparable benchmark cost. If no approved pair fits, it asks and
waits. Ask each time can recommend any shortlisted model and supported
effort, and waits for the owner's choice. Fixed Team selections use their
shortlisted effort; an explicit choice for the job takes precedence.
Codex Fast is approved separately on Engines. A panel uses its member list.

Planning holds Gap check reviewer (`gapcheck.reviewer`), a picker of Same
as Reviewer (`same`) and the same models as Reviewer; closed on Same as
Reviewer it shows what that resolves to, such as `Same as Reviewer · Codex ·
gpt-6-astra · high`, as Flow writer and Flow reviewer do. An inherited
policy is evaluated for the gap check plan, separately from a code review.
Run the gap check
(`gapcheck.when`) is a picker of Off, Always, 2+ tasks to 10+ tasks and Ask
each time; in its open list each option has a hint line with its effect,
such as "Plans of 1 to 4 tasks start without one." under 5+ tasks; and
Gaps to ask you about (`gapcheck.ask`): High only, High and medium,
All.

Work of several tasks holds Multi-task work (`multi.runs_as`): Ask each time
(`ask`), Flow (`flow`) or Claude Workflow (`workflow`). With Ask each time,
the lead offers a Claude Workflow only when its tool is available and the
owner has already opted in. Flows shows unless Multi-task work is Claude
Workflow, and Claude Workflows unless it is Flow.

Flows holds Flow writer and Flow reviewer (`flow.writer`, `flow.reviewer`),
pickers that start with Same as Writer and Same as Reviewer. The lead
resolves and announces one writer and one reviewer for the flow, using
the plan to evaluate any inherited policy. Flows also holds Max review
rounds (`flow.review_rounds`): 1, 2, 3 or 4, the most times a reviewer
can check one flow task; Max tasks at once (`flow.parallel`): 1, 2, 4, 6,
the most flow tasks that run at the same time; Stall
after (`flow.stall`): 5, 10, 20 min; and Review the whole flow
(`flow.whole_review`), a switch. Claude Workflows holds Max agents
at once (`workflow.agents`): 4, 8, 16, the most agents that run at the
same time; and When an agent runs late
(`workflow.late`): Ask me, Wait once more, Stop. These are available even
when no engine offers a model.

Provider capacity holds Capacity retries (`provider.capacity_retries`):
Off (`0`) or Up to 1 through Up to 10, default Up to 2. Wait before a
retry (`provider.capacity_wait`) offers 5s, 15s, 30s, 60s, 2 min, 5 min
and 10 min, with 30s as the default. The retries row names the limit on
resends of one turn. A change applies to runs
started after it; existing runs keep both settings for later turns and
recovery. The model and effort stay the same on a retry. The card also
holds Try the first choice again after (`provider.hold_minutes`): Every job
(`0`), 5 min, 15 min, 30 min or 60 min, default 15 min.

Fallback models lists `provider.fallback` in saved order, numbered from 1.
An entry shows its engine, model and effort, and a warning line with the
reason when its row is not `set`. Each entry has a Remove control, and
every entry but the first a Move up control. A picker adds one shortlisted
model of a switched-on engine that the list does not hold; it is disabled
at eight entries. Remove and Move up save the list while it holds entries
whose model left its shortlist. An empty list shows "No fallback models. A provider error
then stops the run for the lead." The card's description is the tooltip of an
info icon after its title.

The Panel card's description is the tooltip of an info icon after its
title.

Panel lists `panel.members` in saved order. A member shows
`<Engine> · <model> · <effort>`, omitting effort when none is set. A member
whose engine is off, was not connected at its last check, or whose model is
not shortlisted shows its saved `<engine>:<model>` value and a warning
explaining how to change it. An invalid value also shows a removal warning.
Each member has a Remove button. Add member lists shortlisted models of
engines that are on, grouped by engine, excluding saved members. Choosing
one appends it and returns the picker to Add member. With no members the
card says "No members. The lead asks for members, or uses the ones named
in the request." At eight members Add member is hidden and the card says
"A panel has at most eight members."

A member missing from its shortlist hides Add member, even when its
engine is off or not connected. The warning asks the owner to remove those
members or shortlist them in Engines. Remove saves only when every remaining
member is shortlisted. Otherwise it sends no save, names the first remaining
member to shortlist, and shows Remove all, which saves an empty list. An
engine being off or not connected alone does not block saving. Add member
is also hidden when no unused shortlisted model is offered: with no
shortlist the screen says to shortlist models in Engines, and with every
shortlisted model already a member the card says "Every shortlisted model is
a member. Shortlist more in Engines to add one."

One-time choices are not shown. Each change saves at once with the settings
generation check; choosing an already saved multi-task value saves nothing.
Panel mutation controls stay disabled until the save resolves and the screen
refreshes. A stale save reloads the settings and shows the app's stale alert.

### Engines

Engines shows each engine's connection status, Use and Sandbox switches,
active provider holds, requirements and model list. A hold of the whole
engine reads "Held after <kind> until <HH:MM>" and a hold of one model
"<model>: held after <kind> until <HH:MM>", in local time. Try again now
under a hold ends that hold. Refresh list reads models from their source.
Model switches save shortlist entries; OpenCode entries keep the full
integration-prefixed id and any selected effort. Each shortlisted Codex
model has a Speed picker beside its effort. The Speed column's heading has
an info icon whose tooltip says what Fast and Standard do; the picker has
no tooltip. Fast adds the model to `fast.codex` and Standard removes it. A Speed change made while another is
being saved is added to it. Switching a model off the shortlist, or
removing it there, also removes it from `fast.codex`.

The OpenCode table has Model, Provider, Context, Input $/M and Output $/M
columns, alongside effort and shortlist controls. Provider is the serving
integration's name in plain text. Both price cells show "Subscription" for
models whose integration's login method is OAuth. Other prices are shown
per million tokens; unknown figures show a dash.

The Model column is as wide as the longest id when the other columns leave
room; otherwise it takes the room they leave, down to 140 logical pixels,
and longer ids end in an ellipsis. Provider fits the longest integration
name, up to 130 pixels; Context and the price columns fit their longest
values and headers. A window too narrow for the table at that width scrolls
the table sideways inside its own area; the screen never widens past the
window.

Search models matches the model id or label, ignoring case. The filter row
has two lines: Provider and Tools, with the model count at the end, then
Max price and Min context. Each label is followed by an info icon.
Provider offers All providers followed by each integration by name, including
integrations with no models. Each option has its total model count as a hint
line, before other filters. After a refresh, the selection is kept by
integration id; if it is absent, the picker returns to All providers.
Provider filters the serving integration; a model served through OpenRouter
has provider OpenRouter regardless of its maker.

The info icons read:

| Filter | Tooltip |
|---|---|
| Provider | "The OpenCode integration that serves the model. Ember lists the integrations you connected with /connect in OpenCode." |
| Tools | "Shows only models that take tool calls. A worker needs tool calls to read and change files." |
| Max price | "No more than this input price per million tokens. Models that show Subscription always pass." |
| Min context | "At least this many tokens of context: how much text the model takes in at once." |

Tools starts on and keeps models that report tool support. Switching it off
removes that restriction. The price and context pickers start at Any. Filters
combine; a model with an unknown detail passes Any and fails a restriction
on that detail. OAuth models always pass the price filter. Other filters
still apply to them.

### Settings

Settings has three groups. Each change saves at once.

| Group | Row | Key | Control |
|---|---|---|---|
| General | Start at login | `app.autostart` | Switch |
| General | Check for updates | `updates.check` | Switch, on by default |
| General | Theme | `app.theme` | System, Light, Dark; applies at once |
| General | Hidden notices | `sandbox.hidden_notices` | One row per hidden folder with Show again |
| Workers | Worker network | `worker.network` | Switch |
| Workers | Terminal | `terminal` | Picker; Other command shows a text field |
| Workers | Sandbox read paths | `sandbox.read` | One row per folder with a remove button; Add folder |
| Worktree preparation | Repositories and commands | `worktree.prepare` | Add repository; Edit and Remove on each row |

After Start at login changes, the app writes or removes the autostart entry
and shows the reason under the switch when it could not.

Check for updates controls the Ember release check. Switching it on starts
a check. Its info tooltip reads `Check for a new Ember release at startup
and once a day.`

Terminal lists System default first, marked "(not installed)" when
`xdg-terminal-exec` is not on `PATH`, then each other known terminal found on
`PATH`, then Other command. A saved known terminal that is not installed
shows as an unavailable entry, marked "(not installed)", until another value
is chosen. A saved value that matches no known terminal shows as Other
command with that value. Other command's text is saved on Enter or when the
field loses focus; empty text or text that is not a valid command line is not
saved, and the line under the field says why. Leaving the field with such
text returns the picker to the saved value.

Add folder opens the desktop's folder chooser. A folder already in the list
is not added again. These paths are readable by future sandboxed workers.
Secret and configuration folders can be added by hand, except Ember's
configuration and state folders. Adding either of those, a descendant or
a symlink alias is refused with the reason. The same restriction applies
to `emb choices --set sandbox.read=...`.

Hidden notices has an info tooltip and lists folders hidden with Don't
show again. It says `No folders hidden.` when the list is empty. Show again
removes both the permanent hiding and any Dismiss entry for that folder;
its reports can then show notices under the Overview rules above.

Worktree preparation has a Repositories row with an info tooltip and Add
repository on the right. Add repository and Add folder use the folder-plus
icon. Add repository opens a folder chooser for the repository's main
checkout, then a Worktree preparation dialog with a title heading, wrapped
repository path and Command field. The field's info
tooltip explains that the command runs in each new worktree outside the
worker sandbox before any worker or check starts, and empty means no
preparation. Cancel is the default button; Cancel and Escape save nothing.
Cancelling the folder chooser opens no command dialog. Save accepts an
empty command. Each repository shows its command, or No preparation for an
empty command. Edit opens the dialog with the saved command prefilled;
Remove deletes the entry. The card is disabled while a save is pending.
An empty command explicitly means no preparation; no entry leaves the
repository unset. Invalid or duplicate paths are refused with the reason.
Preparation runs as described under `emb run`.

### Benchmarks

Benchmarks uses the same saved choices as `emb benchmarks recommend`.
**Points below the best score** starts at 5 and accepts whole points.
**Lead apps** starts at **All connected apps**, which follows changes in
connected apps. An explicit subset stays saved until changed; disconnected
apps in that subset contribute no routes. **One result per model** starts
off. Each choice saves as it changes.

The chart plots benchmark USD per Index task horizontally and Intelligence
Index score vertically, with evenly spaced whole-point ticks. The cost
axis is linear through $0.25 and logarithmic above it, with whole-dollar
ticks. The chart connects the Pareto frontier and shades the range at or
above the cutoff. The info icon beside **Score and cost** explains these
features. Hovering a point shows its tested model, effort, configuration,
score, gap to best, cost, release date and app routes when known. The first
popup takes 300 ms; moving between points in the chart adds no delay.
Empty space hides the popup; leaving the chart resets the delay. Points
painted in the same place share a popup. Escape dismisses it.

Numbers on recommended points match the table, which includes the measured
pair, score, gap and cost. Each recommendation's app and provider routes
are collapsed initially and can be expanded independently.
The **Highest score** reference below the chart names the best-scoring pair
in the selected apps and shows its score and cost, even when it is outside
the recommendations. When pairs tie for best, the cheapest is the
reference. Each recommendation shows its score and cost as percentages
of that pair. Gap to best stays in Index points. A zero-cost reference
shows a dollar difference, and a reference score of zero or less has no
score percentage.

The page also shows the benchmark sources, the last successful check, and
whether a refresh is due or saved data was retained. Refresh explicitly
checks the sources. **Public sources** and **Worker evidence** start
expanded and can be collapsed independently. Each keeps its state across
refreshes. Worker evidence shows **Exact matches** first and keeps
**Related results** collapsed initially. It identifies the tested model,
effort and harness when known. The Artificial Analysis **Model reference**
is shown separately.

**Add API key** opens a masked field for an Artificial Analysis free API
key. **View effort matrix** opens a heatmap with one row per shortlisted
model in each app and one column per advertised effort. **Index score**
starts selected; **USD per Index task** switches to cost. Stronger shading
means a higher score or a lower cost. Each scale uses all the measurements
in the dialog and stays fixed across filters. Missing values show `—`, and
the saved Engines effort is marked preferred.

Search by app, model selector or tested release, choose an app, or limit
the view to the Routing pool. **More filters** adds minimum score and
maximum cost; a measurement must meet both active limits. The heatmap
omits models with no qualifying effort and leaves excluded values unshaded
in the remaining rows. **Table** shows only the qualifying rows, including
the tested release and configuration, with numeric sorting for score and
cost. Both views show a result count and share **Clear filters**.

### Files

| File | Holds |
|---|---|
| `$XDG_STATE_HOME/ember/app.json` | The window's `width`, `height`, last `screen` and `sidebar_hidden` (defaults to `false`), and Overview's `finished_open`, `denied_dismissals` (resolved paths to dismissed run-and-turn occurrences) and `denied_hidden` (resolved folders hidden with Don't show again), mode 600; content that cannot be read gives the defaults |
| `$XDG_RUNTIME_DIR/ember/app.sock` | The single-instance socket |
| `$XDG_CONFIG_HOME/autostart/io.github.rearwindowvertigo.Ember.desktop` | The autostart entry while `app.autostart` is on, mode 600: `Exec=<absolute path of emb> app --hidden`. When `emb` is not on `PATH` nothing is written, and the app prints the reason to standard error and shows it in Settings |

## Installed files

The `.deb` package (`ember_<version>_amd64.deb`) installs these files and
has no maintainer scripts:

| Path | Holds |
|---|---|
| `/usr/bin/emb` | The `emb` command, mode 755 |
| `/usr/lib/ember/` | A virtual environment on `/usr/bin/python3.14` with Ember and PySide6-Essentials |
| `/usr/lib/ember/lib/python3.14/site-packages/ember/` | Ember |
| `/usr/share/ember/skill/` | The `ember` skill, without its eval cases |
| `/usr/share/applications/io.github.rearwindowvertigo.Ember.desktop` | The desktop entry: `Exec=emb app` |
| `/usr/share/icons/hicolor/scalable/apps/io.github.rearwindowvertigo.Ember.svg` | The icon, drawn as filled outlines without SVG masks or clip paths |
| `/usr/share/keyrings/ember-archive-keyring.asc` | The armored public key for the Ember apt archive, mode 644 |
| `/etc/apt/sources.list.d/ember.sources` | A deb822 apt source for `https://rearwindowvertigo.github.io/ember/apt/`, suite `stable`, component `main` and architecture `amd64`. It uses the archive keyring in `Signed-By` and is a Debian conffile, mode 644. |
| `/usr/share/doc/ember/copyright` | The copyright file |
| `/usr/share/doc/ember/icu-LICENSE` | The licence of the ICU libraries Qt bundles |
| `/usr/share/doc/ember/changelog.gz` | The changelog, when the build had `CHANGELOG.md` |

`/usr/bin/emb`:

```sh
#!/bin/sh
exec /usr/lib/ember/bin/python -I -m ember.cli "$@"
```

`-I` keeps the caller's `PYTHONPATH` and user site folder out of Ember's
interpreter. The package installs no autostart entry; the app writes the
user's own (see Files under Desktop app). The package does not link the
skill into a lead harness; `emb skill install` does.

## Exit codes

These are the exit codes of `emb choices` and `emb engines`; `emb run`,
`emb gapcheck`, `emb flow`, `emb panel`, `emb ground`, `emb merge`, `emb cleanup`, `emb prune`, `emb deps`, `emb skill` and
`emb app` have their own tables above.

| Code | Meaning |
|---|---|
| 0 | Success |
| 64 | Usage error or invalid value; `emb` with no command prints help to standard error and exits 64 |
| 74 | The settings database cannot be opened or read |
| 75 | Stale generation or busy database |
| 77 | A change to an owner key without a terminal |
| 78 | Unsupported settings database schema |

### Errors with `--json`

Every command given `--json` that exits non-zero without printing anything
on standard output prints one error object there, indented by two spaces.
This covers usage errors, and an exception that escapes the command
(exit 1, or 130 after an interrupt), which still ends with its traceback.
Standard error is unchanged. A command that
printed its own JSON before failing, such as `emb gapcheck` at exit 81,
keeps that output and prints no error object. `--json` counts only before
a `--` argument.

```json
{
  "error": {
    "exit": 64,
    "messages": ["plan.tasks[1].subject: at most 72 characters"],
    "actions": ["next: emb flow --help"],
    "warnings": []
  }
}
```

| Field | Value |
|---|---|
| `exit` | The exit code |
| `messages` | Each `emb <command>: <message>` line of standard error, without the prefix, then `<type>: <message>` of an escaped exception |
| `actions` | Each `next:`, `owner:` and `report:` line of standard error, as printed |
| `warnings` | Each `WARNING:` line of standard error, without the prefix |

Lists keep the order of standard error. Other standard error lines, such
as argparse's usage line, are left out.
