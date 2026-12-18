#!/bin/bash
set -euo pipefail
test "$(id -u)" = 1000
test "$HOME" = /home/adp-m8
cd /home/adp-m8
ADP_GENERATION="$(/home/adp-m8/.local/bin/python3.12 -I - <<'PY'
import json
from pathlib import Path
root=Path('/home/adp-m8/.local/share/adp-codex-install')
state=json.loads((root/'state.json').read_text())
generation=(root/'current').resolve().name
assert state['codex_home']=='/home/adp-m8/.codex'
assert state['generations'][generation]['revision']=='2ea6aad2496ab78124e95ee4d8b82c3df54d5aac'
print(generation)
PY
)"
ADP_SKILL_PATH="/home/adp-m8/.codex/plugins/cache/$ADP_GENERATION/adp-codex/0.1.0/skills/adp-codex/SKILL.md"
test "$(sha256sum "$ADP_SKILL_PATH" | cut -d ' ' -f 1)" = 931c864ce4ca85f2ef16403b5e131b678a3efe503fd6b10ef18e5a24b68f93bd
exec /usr/bin/codex --no-daemon --no-alt-screen --sandbox danger-full-access --ask-for-approval on-request --strict-config -c "skills.config=[{name=\"adp-codex\",enabled=false},{name=\"adp-codex:adp-codex\",enabled=false},{path=\"$ADP_SKILL_PATH\",enabled=true}]" -C /home/adp-m8
