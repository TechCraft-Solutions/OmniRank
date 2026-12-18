#!/usr/bin/env bash
#
# check-release-repo.sh - static checks for the publishable OmniRank tree.
#
# Verifies, without building anything:
#   * every shell script parses (bash -n);
#   * every workflow YAML parses (when PyYAML is available);
#   * workflows reference only declared Actions secrets (workflow_call
#     declarations, plus the organization-level secrets used by the Discord
#     notification workflow);
#   * every repository path a workflow mentions exists;
#   * ci/pinned-refs.env pins full commit ids;
#   * the packaged content parses and every content module the manifest
#     declares (transitively) is present in the packaged catalogue.
#
# Usage: scripts/tests/check-release-repo.sh

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
workflows=$repo_root/.github/workflows
fail=0

ok() { printf 'ok    %s\n' "$1"; }
bad() {
  printf 'FAIL  %s\n' "$1" >&2
  fail=1
}

# --- shell scripts ----------------------------------------------------------

while IFS= read -r script; do
  if bash -n "$script" 2>/dev/null; then
    ok "bash -n ${script#"$repo_root"/}"
  else
    bad "bash -n ${script#"$repo_root"/}"
  fi
done < <(find "$repo_root/scripts" "$repo_root/packaging" -type f -name '*.sh' | sort)

# --- workflows: YAML, secrets, paths ----------------------------------------

if python3 -c 'import yaml' 2>/dev/null; then
  for workflow in "$workflows"/*.yml; do
    name=${workflow#"$repo_root"/}
    if python3 - "$workflow" <<'PY'
import sys
import yaml

path = sys.argv[1]
with open(path, encoding="utf-8") as handle:
    doc = yaml.safe_load(handle)
# PyYAML's YAML 1.1 turns the `on:` key into the boolean True.
assert isinstance(doc, dict), "not a mapping"
triggers = doc.get("on", doc.get(True))
assert triggers is not None, "no on: trigger"
assert "jobs" in doc, "no jobs"
for job in doc["jobs"].values():
    assert "steps" in job or "uses" in job, f"job {job} has neither steps nor uses"
PY
    then
      ok "YAML ${name}"
    else
      bad "YAML ${name}"
    fi
  done

  if python3 - "$workflows" <<'PY'
import pathlib
import re
import sys
import yaml

workflows = pathlib.Path(sys.argv[1])
# Organization-level secrets, not repository secrets: the Discord
# notification reads them from the organization.
org_secrets = {"DISCORD_BOT_TOKEN", "WEBHOOK_URL"}
declared = set()
referenced = {}
for path in sorted(workflows.glob("*.yml")):
    text = path.read_text(encoding="utf-8")
    doc = yaml.safe_load(text) or {}
    triggers = doc.get("on") or doc.get(True) or {}
    if isinstance(triggers, dict):
        call = triggers.get("workflow_call") or {}
        declared.update((call.get("secrets") or {}).keys())
    # A caller hands repository secrets to the shared reusable workflow.
    for job in (doc.get("jobs") or {}).values():
        declared.update((job.get("secrets") or {}).keys())
    for name in re.findall(r"secrets\.([A-Za-z0-9_]+)", text):
        referenced.setdefault(name, set()).add(path.name)

missing = []
for name in sorted(referenced):
    where = ", ".join(sorted(referenced[name]))
    if name in declared:
        print(f"  declared      {name}  ({where})")
    elif name in org_secrets:
        print(f"  organization  {name}  ({where})")
    else:
        print(f"  UNDECLARED    {name}  ({where})")
        missing.append(name)
if missing:
    print("undeclared secrets: " + ", ".join(missing), file=sys.stderr)
    sys.exit(1)
PY
  then
    ok "workflow secrets are declared"
  else
    bad "workflow secrets"
  fi

  if python3 - "$repo_root" <<'PY'
import pathlib
import re
import sys

root = pathlib.Path(sys.argv[1])
missing = []
found = set()
for path in sorted((root / ".github" / "workflows").glob("*.yml")):
    text = path.read_text(encoding="utf-8")
    # A path token, not the tail of a longer path: mobile/scripts/x is not
    # a path of this repository.
    for match in re.finditer(r"(?<![\w./-])((?:scripts|packaging|ci)/[\w./-]+)", text):
        found.add(match.group(1).rstrip(".:,;"))
for token in sorted(found):
    if (root / token).exists():
        print(f"  ok       {token}")
    else:
        print(f"  MISSING  {token}")
        missing.append(token)
sys.exit(1 if missing else 0)
PY
  then
    ok "workflow paths exist"
  else
    bad "workflow paths"
  fi
else
  echo "skip  YAML parse (PyYAML not installed)"
fi

# --- pinned refs ------------------------------------------------------------

pinned=$repo_root/ci/pinned-refs.env
for key in FORGE_REF NOSQL_REF; do
  value=$(sed -n "s/^$key=//p" "$pinned" | tail -n 1)
  if [[ $value =~ ^[0-9a-f]{40}$ ]]; then
    ok "$key is a full commit id"
  else
    bad "$key is not a 40-hex commit id: '$value'"
  fi
done

# --- packaged content -------------------------------------------------------

if python3 - "$repo_root/schemas_db" <<'PY'
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
app = root / "omnirank"
manifest = json.loads((app / "manifest.json").read_text())
for path in sorted(root.rglob("*.json")):
    json.loads(path.read_text())
catalogue = root / "forge" / "modules"
needed = {ref["id"] if isinstance(ref, dict) else ref for ref in
          (manifest.get("settings", {}).get("content_modules") or [])}
queue = list(needed)
while queue:
    module_id = queue.pop()
    module = catalogue / module_id / "module.json"
    if not module.is_file():
        sys.exit(f"content module {module_id} is declared but missing from {catalogue}")
    requires = json.loads(module.read_text()).get("requires", {}).get("modules", [])
    queue.extend(m for m in requires if m not in needed)
    needed.update(requires)
PY
then
  ok "content JSON parses and the declared module closure is packaged"
else
  bad "content JSON or the declared module closure"
fi

if ((fail)); then
  echo "check-release-repo: FAILED" >&2
  exit 1
fi
echo "check-release-repo: PASS"
