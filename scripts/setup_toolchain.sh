#!/usr/bin/env bash
# Idempotent setup script for SDC Game Engine local pinned toolchain.
# Runs strictly without sudo; writes only into gitignored repos/, tools/,
# and (when --with-godot-templates is passed) ~/.local/share/godot/export_templates/.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCK="$ROOT/toolchain.lock.json"
REPOS="$ROOT/repos"
BIN="$ROOT/tools/bin"
JOBS="${CARGO_BUILD_JOBS:-4}"

WITH_GDCLI=0
WITH_SKILLS=0
WITH_TEMPLATES=0
SKIP_BUILD=0

for arg in "$@"; do
  case "$arg" in
    --with-gdcli) WITH_GDCLI=1 ;;
    --with-skills) WITH_SKILLS=1 ;;
    --with-godot-templates) WITH_TEMPLATES=1 ;;
    --skip-build) SKIP_BUILD=1 ;;
    --jobs=*) JOBS="${arg#*=}" ;;
    -h|--help)
      cat <<'EOF'
Usage: scripts/setup_toolchain.sh [options]
  --jobs=N                 Cargo parallel build jobs (default: 4)
  --skip-build             Fetch/verify pinned repos only, skip cargo build
  --with-gdcli             Clone/install spardanviro/GodotCli locally into tools/node
  --with-skills            Clone pinned awesome-gamedev-agent-skills into repos/
  --with-godot-templates   Download Godot 4.7.2-stable export templates (~1.28 GB)
EOF
      exit 0
      ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "$REPOS" "$BIN"

read_lock() {
  python3 - "$LOCK" "$@" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
for k in sys.argv[2:]:
    d = d[k]
print(d if isinstance(d, str) else " ".join(d))
PY
}

sync_repo() {
  local key="$1"
  local dir_name="${2:-$key}"
  local url sha target
  url="$(read_lock repos "$key" url)"
  sha="$(read_lock repos "$key" commit)"
  target="$REPOS/$dir_name"

  if [ ! -d "$target/.git" ]; then
    echo "[sync] cloning $key -> $target"
    git clone --depth 1 "$url" "$target"
  fi
  local cur
  cur="$(git -C "$target" rev-parse HEAD)"
  if [ "$cur" != "$sha" ]; then
    echo "[sync] fetching pinned commit $sha for $key (current: $cur)"
    git -C "$target" fetch --depth 1 origin "$sha"
    git -C "$target" checkout --detach "$sha"
  else
    echo "[sync] $key already pinned at ${sha:0:8}"
  fi
}

for r in sculta hullyeah bonedry jolteon; do
  sync_repo "$r" "$r"
  if [ "$SKIP_BUILD" -eq 0 ]; then
    bins="$(read_lock repos "$r" cargo_bins)"
    flags=()
    for b in $bins; do
      flags+=(--bin "$b")
    done
    echo "[build] $r ($bins) with -j $JOBS"
    cargo build --manifest-path "$REPOS/$r/Cargo.toml" --release -j "$JOBS" "${flags[@]}"
    for b in $bins; do
      ln -sfn "$REPOS/$r/target/release/$b" "$BIN/$b"
    done
  fi
done

if [ "$WITH_SKILLS" -eq 1 ]; then
  sync_repo awesome_gamedev_agent_skills awesome-gamedev-agent-skills
  echo "[skills] syncing 16 pinned Apache-2.0 Godot domain skills into skills/"
  mkdir -p "$ROOT/skills"
  for sdir in "$REPOS/awesome-gamedev-agent-skills/skills/godot"/godot-*; do
    [ -d "$sdir" ] || continue
    sname="$(basename "$sdir")"
    cp -a "$sdir" "$ROOT/skills/"
  done
  cp -f "$REPOS/awesome-gamedev-agent-skills/LICENSE" "$ROOT/skills/LICENSE-AWESOME-GAMEDEV-APACHE-2.0"
  cp -f "$REPOS/awesome-gamedev-agent-skills/NOTICE" "$ROOT/skills/NOTICE-AWESOME-GAMEDEV"
  mkdir -p "$ROOT/.agents" "$ROOT/.claude"
  ln -sfn ../skills "$ROOT/.agents/skills"
  ln -sfn ../skills "$ROOT/.claude/skills"
fi

if [ "$WITH_GDCLI" -eq 1 ]; then
  sync_repo godot_cli GodotCli
  echo "[gdcli] building @spardanviro/gdcli workspace (no sudo, --ignore-scripts on install)"
  npm --prefix "$REPOS/GodotCli" ci --ignore-scripts
  npm --prefix "$REPOS/GodotCli" run build
  chmod +x "$REPOS/GodotCli/cli/dist/main.js"
  ln -sfn "$REPOS/GodotCli/cli/dist/main.js" "$BIN/gd"
  ln -sfn "$REPOS/GodotCli/cli/dist/main.js" "$BIN/gdcli"
fi

if [ "$WITH_TEMPLATES" -eq 1 ]; then
  ver_dir="$(read_lock godot export_templates version_dir)"
  url="$(read_lock godot export_templates url)"
  dest="$HOME/.local/share/godot/export_templates/$ver_dir"
  if [ -d "$dest" ] && [ "$(ls -A "$dest" 2>/dev/null | wc -l)" -gt 0 ]; then
    echo "[godot] export templates already installed at $dest"
  else
    tmp_tpz="$ROOT/tools/Godot_v4.7.2-stable_export_templates.tpz"
    echo "[godot] downloading export templates (~1.28 GB) -> $tmp_tpz"
    curl -fL --retry 3 -o "$tmp_tpz" "$url"
    tmp_unzip="$ROOT/tools/_tpz_extract"
    mkdir -p "$tmp_unzip" "$dest"
    unzip -q -o "$tmp_tpz" -d "$tmp_unzip"
    mv "$tmp_unzip"/templates/* "$dest/"
    rmdir "$tmp_unzip/templates" "$tmp_unzip" 2>/dev/null || true
    echo "[godot] installed templates into $dest (archive kept in gitignored tools/)"
  fi
fi

echo "[done] binaries in $BIN:"
ls -lh "$BIN"
