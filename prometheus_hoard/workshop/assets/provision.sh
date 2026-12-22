#!/bin/bash
# Prepares a Spark as a workshop inside one folder ($W, ~/work by default): Python, Node, search, video tools and a browser for tests.
# Everything it installs lives in that folder, without root: deleting the folder undoes it. Run it again at any time, each step looks
# before it works. Lines that start with @@ are the progress the app shows.
set -u
W=${TALLER_ROOT:-$HOME/work}; T=$W/tools
say() { printf '@@{"progress":%s,"es":"%s","en":"%s"}\n' "$1" "$2" "$3"; }
fail() { echo "ERROR: $1" >&2; exit "${2:-1}"; }
get() { curl -fsSL --retry 4 --retry-delay 3 --connect-timeout 20 "$@"; }
fetch() {   # fetch URL FILE: a big file, going on where it was when the line breaks or stalls
  local i
  for i in 1 2 3 4 5 6 7 8; do curl -fsSL -C - --connect-timeout 20 --speed-limit 4000 --speed-time 45 -o "$2.part" "$1" && mv "$2.part" "$2" && return 0; sleep 3; done
  return 1
}
mkdir -p "$T/bin" "$T/hf" "$T/envs" "$W/src" "$W/tmp" "$W/jobs" || fail "cannot write in $W"
export PATH=$T/bin:$PATH UV_PYTHON_INSTALL_DIR=$T/python UV_CACHE_DIR=$T/uvcache PLAYWRIGHT_BROWSERS_PATH=$T/browsers TMPDIR=$W/tmp npm_config_cache=$T/npm
ARCH=$(uname -m); case "$ARCH" in aarch64|arm64) NODE=arm64; FF=linuxarm64; RG=aarch64;; *) NODE=x64; FF=linux64; RG=x86_64;; esac

say 0.03 "Python" "Python"
[ -x "$T/bin/uv" ] || get https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$T/bin" INSTALLER_NO_MODIFY_PATH=1 sh >/dev/null 2>&1
[ -x "$T/bin/uv" ] || fail "uv was not installed"
uv python find 3.13 >/dev/null 2>&1 || uv python install 3.13 >/dev/null 2>&1 || fail "Python 3.13 was not installed"

say 0.15 "Node" "Node"
if ! "$T/bin/node" -v >/dev/null 2>&1; then
  V=$(get https://nodejs.org/dist/index.json | python3 -c "import json,sys;print(next(x['version'] for x in json.load(sys.stdin) if x['lts']))") || fail "nodejs.org did not answer"
  (cd "$T" && fetch "https://nodejs.org/dist/$V/node-$V-linux-$NODE.tar.xz" "$W/tmp/node.tar.xz" && tar xJf "$W/tmp/node.tar.xz" && unlink "$W/tmp/node.tar.xz") || fail "Node was not downloaded"
  for b in node npm npx corepack; do ln -sfn "../node-$V-linux-$NODE/bin/$b" "$T/bin/$b"; done
fi

say 0.30 "Búsqueda" "Search"
if ! "$T/bin/rg" --version >/dev/null 2>&1; then
  U=$(get https://api.github.com/repos/BurntSushi/ripgrep/releases/latest | python3 -c "import json,sys;print(next(a['browser_download_url'] for a in json.load(sys.stdin)['assets'] if '$RG' in a['name'] and 'linux' in a['name'] and a['name'].endswith('.tar.gz')))") \
    && (cd "$T" && get "$U" | tar xz && cp ripgrep-*/rg bin/) || echo "ripgrep not installed: grep is still there"
fi

say 0.40 "Vídeo" "Video"
if ! "$T/bin/ffmpeg" -version >/dev/null 2>&1; then
  # This build speaks to the video encoder of the driver the Sparks have; newer ones ask for a newer driver.
  F=ffmpeg-n8.0.1-17-g27a297f186-$FF-gpl-8.0
  (cd "$T" && fetch "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2025-11-30-12-53/$F.tar.xz" "$W/tmp/$F.tar.xz" && tar xJf "$W/tmp/$F.tar.xz" -C bin --strip-components=2 "$F/bin/ffmpeg" "$F/bin/ffprobe" \
    && unlink "$W/tmp/$F.tar.xz") \
    || fail "ffmpeg was not downloaded"
fi

say 0.60 "Navegador de pruebas" "Test browser"
[ -x "$T/qa/bin/python" ] || uv venv -q -p 3.13 "$T/qa" || fail "the test environment was not created"
"$T/qa/bin/python" -c "import playwright, pytest, httpx, PIL, numpy" 2>/dev/null || uv pip install -q -p "$T/qa/bin/python" playwright pytest httpx pillow numpy || fail "the test tools were not installed"
"$T/qa/bin/playwright" install chromium >/dev/null 2>&1 || fail "the test browser was not downloaded"

cat > "$T/bin/.pesado.new" <<'X'
#!/bin/bash
# pesado COMMAND...  waits its turn (a few at once on each machine) and runs it: builds, type checks, long test runs, installs.
N=${PESADO_N:-4}; D=${TMPDIR:-/tmp}/../tools/.pesado; mkdir -p "$D"; D=$(cd "$D" && pwd)
[ $# -eq 0 ] && { for i in $(seq "$N"); do printf '%s: ' "$i"; cat "$D/$i.who" 2>/dev/null || echo; done; exit; }
t=$SECONDS
while :; do
  for i in $(seq "$N"); do
    exec 9>"$D/$i"
    if flock -n 9; then
      echo "$(date +%H:%M) $(basename "$PWD") ${*:1:4}" > "$D/$i.who"
      w=$((SECONDS - t)); [ $w -gt 5 ] && echo "[pesado: waited $w s]" >&2
      nice -n 5 "$@" 9>&-; r=$?; echo > "$D/$i.who"; exit $r
    fi
    exec 9>&-
  done
  sleep 1
done
X
# In one step, because somebody may be running it; and one that was made by hand stays.
if [ ! -f "$T/bin/pesado" ] || grep -q 'waits its turn (a few at once on each machine)' "$T/bin/pesado"; then chmod +x "$T/bin/.pesado.new" && mv "$T/bin/.pesado.new" "$T/bin/pesado"; else rm -f "$T/bin/.pesado.new"; fi

say 0.90 "Entorno" "Environment"
cat > "$W/.env.sh.new" <<X
# Written by Prometheus (workshop). Your own additions go in env.local.sh, which this file reads at the end.
export W=$W PATH=$T/bin:\$PATH UV_PYTHON_INSTALL_DIR=$T/python UV_CACHE_DIR=$T/uvcache PLAYWRIGHT_BROWSERS_PATH=$T/browsers TMPDIR=$W/tmp npm_config_cache=$T/npm HF_HOME=$T/hf
# Apps started here for a test must not talk to the real Faustus or Hub: whoever needs one starts their own and sets its address.
export HOARD_FAUSTUS_URL=http://127.0.0.1:9 HOARD_HUB_URL=http://127.0.0.1:9
[ -f $W/env.local.sh ] && . $W/env.local.sh
true
X
if [ -f "$W/env.sh" ] && ! grep -q 'Written by Prometheus' "$W/env.sh" && [ ! -f "$W/env.local.sh" ]; then
  grep -v '^export W=' "$W/env.sh" > "$W/env.local.sh" || rm -f "$W/env.local.sh"         # what a hand-made workshop had set goes on as it was for whoever is working there
fi
mv "$W/.env.sh.new" "$W/env.sh"
. "$W/env.sh"
"$T/qa/bin/python" - <<'P' || fail "the test browser does not start"
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(); g = b.new_page(); g.set_content("<h1>ok</h1>"); assert len(g.screenshot()) > 100; b.close()
P
python3 - "$W" "${TALLER_VERSION:-0}" <<'P'
import json, os, subprocess, sys, time
w, version = sys.argv[1:3]
def first(*cmd):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.splitlines()[0]
    except Exception: return ""
path = os.path.join(w, ".taller.json")
old = {}
try: old = json.load(open(path))
except Exception: pass
state = {"version": version, "installed": old.get("installed") or time.time(), "updated": time.time(),
         "tools": {"uv": first("uv", "--version"), "node": first("node", "-v"), "python": first(w + "/tools/qa/bin/python", "-V"),
                   "rg": first("rg", "--version"), "ffmpeg": first("ffmpeg", "-version")[:40]}}
with open(path + ".tmp", "w") as fh: json.dump(state, fh, indent=1)
os.replace(path + ".tmp", path)
print(json.dumps(state["tools"]))
P
say 1 "Lista" "Ready"
