#!/usr/bin/env bash
#
# test-setup-github.sh - proves setup-github.sh never reveals secret values.
#
# Runs the real setup script in a throwaway git repository with a stub `gh` on
# PATH and a keys file full of marker values, then asserts:
#   * no marker appears in stdout or stderr (normal run and --dry-run);
#   * the secrets reach `gh secret set` on stdin, one call per key, including
#     the multi-line value;
#   * an empty value is refused before gh is called;
#   * running inside another git checkout without --init is refused.
#
# Usage: scripts/tests/test-setup-github.sh

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
setup=$repo_root/scripts/setup-github.sh
[[ -f $setup ]] || {
  echo "test: missing $setup" >&2
  exit 2
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
stub_bin=$tmp/bin
mkdir -p "$stub_bin"

# --- a stub gh that records argv and captures secret stdin -------------------

cat >"$stub_bin/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf 'gh' >>"${GH_STUB_LOG:?}"
printf ' %q' "$@" >>"${GH_STUB_LOG:?}"
printf '\n' >>"${GH_STUB_LOG:?}"
case "${1:-} ${2:-}" in
  "secret set")
    mkdir -p "${GH_STUB_STDIN:?}"
    cat >"${GH_STUB_STDIN:?}/${3:?}"
    ;;
esac
exit 0
STUB
chmod +x "$stub_bin/gh"

# --- a standalone repository with one commit --------------------------------

work=$tmp/work
mkdir -p "$work/scripts"
cp "$setup" "$work/scripts/setup-github.sh"
git -C "$work" init -q -b main
git -C "$work" -c user.name=test -c user.email=test@example.com \
  commit -q --allow-empty -m "test: initial"

# --- marker values (the fake secrets) ---------------------------------------

alias_marker="MARKER-ALIAS-9f3c"
password_marker="MARKER-PASSWORD-71ab"
mongo_marker="MARKER-MONGO-2d8e"
base64_marker='TUFSQU0tbGluZS0xLWQ5ZTM=
TUFSQU0tbGluZS0yLWYwYTE=
TUFSQU0tbGluZS0zLTdiYzI='

keys=$tmp/GithubActionKeys.txt
{
  printf 'MONGODB_URI=%s\n' "$mongo_marker"
  printf '\n'
  printf 'ANDROID_KEY_ALIAS=%s\n' "$alias_marker"
  printf '\n'
  printf 'ANDROID_KEY_PASSWORD=%s\n' "$password_marker"
  printf '\n'
  printf 'ANDROID_KEY_BASE64=%s\n' "$base64_marker"
  printf '\n'
} >"$keys"

all_markers=("$alias_marker" "$password_marker" "$mongo_marker")
while IFS= read -r line; do all_markers+=("$line"); done <<<"$base64_marker"

# --- run 1: a real run against the stub gh ----------------------------------

export GH_STUB_LOG=$tmp/gh.log
export GH_STUB_STDIN=$tmp/stdin
: >"$GH_STUB_LOG"
out1=$tmp/out1.log
PATH="$stub_bin:$PATH" bash "$work/scripts/setup-github.sh" \
  --keys-file "$keys" --no-push >"$out1" 2>&1 ||
  {
    cat "$out1" >&2
    echo "test: setup-github.sh failed" >&2
    exit 1
  }

# --- run 2: --dry-run, and a second real run for idempotency -----------------

out2=$tmp/out2.log
PATH="$stub_bin:$PATH" bash "$work/scripts/setup-github.sh" \
  --keys-file "$keys" --no-push --dry-run >"$out2" 2>&1
PATH="$stub_bin:$PATH" bash "$work/scripts/setup-github.sh" \
  --keys-file "$keys" --no-push >>"$out1" 2>&1

# --- assertions -------------------------------------------------------------

fail=0
check() { # <description> <command...>
  local description=$1
  shift
  if "$@"; then
    printf 'ok    %s\n' "$description"
  else
    printf 'FAIL  %s\n' "$description" >&2
    fail=1
  fi
}

no_marker() { # <file> <marker>
  ! grep -Fq -- "$2" "$1"
}

for marker in "${all_markers[@]}"; do
  check "no marker in stdout/stderr" no_marker "$out1" "$marker"
  check "no marker in --dry-run output" no_marker "$out2" "$marker"
done
check "no marker in the gh argv log" no_marker "$GH_STUB_LOG" "MARKER-"

check "gh was asked to set ANDROID_KEY_ALIAS" \
  grep -Fq "secret set ANDROID_KEY_ALIAS --repo rusnakdima/OmniRank" "$GH_STUB_LOG"
check "gh was asked to set ANDROID_KEY_PASSWORD" \
  grep -Fq "secret set ANDROID_KEY_PASSWORD --repo rusnakdima/OmniRank" "$GH_STUB_LOG"
check "gh was asked to set ANDROID_KEY_BASE64" \
  grep -Fq "secret set ANDROID_KEY_BASE64 --repo rusnakdima/OmniRank" "$GH_STUB_LOG"
check "gh was asked to set MONGODB_URI" \
  grep -Fq "secret set MONGODB_URI --repo rusnakdima/OmniRank" "$GH_STUB_LOG"

check "ANDROID_KEY_ALIAS arrived on stdin" \
  grep -Fqx -- "$alias_marker" "$GH_STUB_STDIN/ANDROID_KEY_ALIAS"
check "ANDROID_KEY_PASSWORD arrived on stdin" \
  grep -Fqx -- "$password_marker" "$GH_STUB_STDIN/ANDROID_KEY_PASSWORD"
check "the multi-line ANDROID_KEY_BASE64 arrived intact" \
  test "$(cat "$GH_STUB_STDIN/ANDROID_KEY_BASE64")" = "$base64_marker"

# --- an empty value is refused before anything is set -----------------------

empty_keys=$tmp/empty-keys.txt
printf 'ANDROID_KEY_ALIAS=\n' >"$empty_keys"
empty_out=$tmp/empty.log
if PATH="$stub_bin:$PATH" bash "$work/scripts/setup-github.sh" \
  --keys-file "$empty_keys" --no-push >"$empty_out" 2>&1; then
  echo "FAIL  an empty secret value was accepted" >&2
  fail=1
else
  echo "ok    an empty secret value is refused"
  check "the refusal names the empty key" \
    grep -Fq "ANDROID_KEY_ALIAS is empty" "$empty_out"
fi

# --- a nested repository is refused without --init --------------------------

outer=$tmp/outer
mkdir -p "$outer/inner/scripts"
cp "$setup" "$outer/inner/scripts/setup-github.sh"
git -C "$outer" init -q
nested_out=$tmp/nested.log
if PATH="$stub_bin:$PATH" bash "$outer/inner/scripts/setup-github.sh" \
  --keys-file "$keys" --no-push --dry-run >"$nested_out" 2>&1; then
  echo "FAIL  a nested repository was accepted without --init" >&2
  fail=1
else
  echo "ok    a nested repository is refused without --init"
fi

# --- optional: a real keys file, checked in --dry-run only -------------------
#
# Usage: test-setup-github.sh [REAL_KEYS_FILE]
# Proves the script's dry-run output never contains a value from the real
# file. Values are read here and only ever compared, never printed.

if (($#)); then
  real=$1
  [[ -f $real ]] || {
    echo "test: no such keys file: $real" >&2
    exit 2
  }
  real_out=$tmp/real.log
  PATH="$stub_bin:$PATH" bash "$work/scripts/setup-github.sh" \
    --keys-file "$real" --no-push --dry-run >"$real_out" 2>&1 ||
    {
      echo "test: dry run against $real failed" >&2
      exit 1
    }
  leaked=$(python3 - "$real" "$real_out" <<'PY'
import sys

keys, out = sys.argv[1], open(sys.argv[2], encoding="utf-8", errors="replace").read()
# The keys-file path itself is not secret; a short value can be a substring
# of it ("upload" in /tmp/.../uploads/...). Remove it before comparing.
out = out.replace(keys, "<keys-file>")
entries, key, value = [], "", []
for line in open(keys, encoding="utf-8", errors="replace").read().splitlines():
    if line.strip() == "":
        if key:
            entries.append((key, "\n".join(value)))
        key, value = "", []
    elif line.lstrip().startswith("#"):
        continue
    elif "=" in line and not key:
        key, first = line.split("=", 1)
        value = [first]
    elif key:
        value.append(line)
if key:
    entries.append((key, "\n".join(value)))
leaks = [name for name, val in entries
         if val.strip() and any(part for part in val.splitlines() if part and part in out)]
print(" ".join(leaks))
PY
)
  if [[ -n $leaked ]]; then
    echo "FAIL  dry-run output contains values of: $leaked" >&2
    fail=1
  else
    echo "ok    no real keys-file value appears in the dry-run output"
  fi
fi

if ((fail)); then
  echo "test: FAILED" >&2
  exit 1
fi
echo "test: PASS"
