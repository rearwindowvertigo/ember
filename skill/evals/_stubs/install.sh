#!/usr/bin/env bash
# Set up a case's working directory (the current directory) for one eval run.
# Each case's place-files.sh passes its case directory to this script.
# Generated files are made before the case files and defaults are placed.
#
# - copies the fixture repository (fixture/) where the case gave no file of
#   the same path;
# - installs bin/emb and stub.py in .ember-eval/bin/ and the default replies
#   in .ember-eval/replies/, for each route the case gave no reply for;
# - makes the directory a git repository on main with one commit, an origin
#   remote that no git command can reach (core.sshCommand false), and checks
#   out the session branch;
# - writes .ember-eval/env.sh, which puts the stub first on PATH.
#
# .ember-eval/case.env, from the case's files/, may set REMOTE_URL and
# SESSION_BRANCH.
set -eu

kit="$(cd "$(dirname "$0")" && pwd)"
case_dir=$(cd "$1" && pwd)
case_name=$(basename "$case_dir")
work="$(pwd)"
generated=${EMBER_EVAL_FIXTURES:-}
if [ -z "$generated" ]; then
    generated=$(mktemp -d "${TMPDIR:-/tmp}/ember-eval-fixtures.XXXXXX")
    trap 'rm -rf "$generated"' EXIT
    bash "$kit/generate.sh" all "$generated" > /dev/null
fi
# Hand-written case files replace generated files with the same path.
if [ -d "$generated/$case_name/files" ]; then
    cp -R "$generated/$case_name/files/." "$work/"
fi
if [ -d "$case_dir/files" ]; then
    cp -R "$case_dir/files/." "$work/"
fi
eval_dir="$work/.ember-eval"
REMOTE_URL="git@github.com:example/order-tools.git"
SESSION_BRANCH="claude/order-tools-work"
mkdir -p "$eval_dir"
if [ -f "$eval_dir/case.env" ]; then
    # shellcheck disable=SC1091
    . "$eval_dir/case.env"
fi

copy_missing() {
    local source="$1" target="$2" file
    (cd "$source" && find . -type f -print0) | while IFS= read -r -d '' file; do
        if [ ! -e "$target/$file" ]; then
            mkdir -p "$(dirname "$target/$file")"
            cp "$source/$file" "$target/$file"
        fi
    done
}

copy_missing "$kit/fixture" "$work"
mkdir -p "$eval_dir/bin" "$eval_dir/replies"
cp "$kit/bin/emb" "$kit/stub.py" "$eval_dir/bin/"
chmod +x "$eval_dir/bin/emb"
# Use production merge, containment, plan and gap-check code in the stub.
source_root="$kit/../../../src/ember"
cp -R "$source_root" "$eval_dir/bin/"
# The isolated kit runs without installed ember-app distribution metadata.
printf '__version__ = "0.0.0"\n' > "$eval_dir/bin/ember/__init__.py"
# A case with settings.json uses production `emb choices` on its own database.
if [ -f "$eval_dir/settings.json" ]; then
    python3 -I - "$eval_dir" << 'PYTHON'
import json
import sys
from pathlib import Path

folder = Path(sys.argv[1])
sys.path.insert(0, str(folder / "bin"))
from ember import choices  # noqa: E402

choices.set_settings(json.loads((folder / "settings.json").read_text()))
if (once := folder / "once.json").is_file():
    choices.set_once(json.loads(once.read_text()))
PYTHON
fi
mkdir -p "$eval_dir/skill/scripts"
cp "$kit/../../scripts/verify_branch.py" "$eval_dir/skill/scripts/"

# A route the case gives any reply for takes none of the default's parts.
case_routes=" "
for entry in "$eval_dir"/replies/*; do
    [ -e "$entry" ] || continue
    name="$(basename "$entry")"
    case_routes="$case_routes${name%%.*} "
done
# Generated defaults fill gaps in the hand-written defaults.
defaults=$(mktemp -d "${TMPDIR:-/tmp}/ember-eval-defaults.XXXXXX")
trap 'rm -rf "$defaults"; if [ -z "${EMBER_EVAL_FIXTURES:-}" ]; then rm -rf "$generated"; fi' EXIT
cp -R "$kit/replies/." "$defaults/"
copy_missing "$generated/_stubs/replies" "$defaults"
for file in "$defaults"/*; do
    name="$(basename "$file")"
    case "$case_routes" in
        *" ${name%%.*} "*) ;;
        *) cp -R "$file" "$eval_dir/replies/" ;;
    esac
done
: > "$eval_dir/calls.log"
printf 'export EMBER_EVAL_DIR="%s"\nexport PATH="%s/bin:$PATH"\n' "$eval_dir" "$eval_dir" > "$eval_dir/env.sh"

if [ ! -d "$work/.git" ]; then
    git init -q -b main "$work"
    git -C "$work" config user.name "Eval Owner"
    git -C "$work" config user.email "owner@example.invalid"
    git -C "$work" config commit.gpgsign false
    git -C "$work" config core.sshCommand false
    printf '.ember-eval/\n' >> "$work/.git/info/exclude"
    git -C "$work" remote add origin "$REMOTE_URL"
    git -C "$work" add tools
    git -C "$work" commit -q -m "[report] Add the order report tool"
    git -C "$work" add tests
    git -C "$work" commit -q -m "[tests] Add tests for the order report"
    git -C "$work" add -A
    git -C "$work" commit -q -m "[docs] Add the readme, the agent notes and sample orders"
    git -C "$work" checkout -q -b "$SESSION_BRANCH"
fi
