# OrcaSlicer's own build for this processor and, from the same version, the profiles as readable files.
set -e
D=$T/kinds/slice; V=2.5.4; mkdir -p "$D"; cd "$D"
case "$(uname -m)" in aarch64|arm64) A=_aarch64;; *) A=;; esac
if [ ! -x "orca-$V/AppRun" ]; then
  curl -fsSL --retry 4 -o orca.AppImage "https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v$V/OrcaSlicer_Linux_AppImage_Ubuntu2404${A}_V$V.AppImage"
  chmod +x orca.AppImage; ./orca.AppImage --appimage-extract >/dev/null; mv squashfs-root "orca-$V"; unlink orca.AppImage
fi
if [ ! -d "profiles-$V/Creality" ]; then
  say 0.02 "Los perfiles de las impresoras" "The printers' profiles"
  mkdir -p "repo-$V"; cd "repo-$V"; [ -d .git ] || git init -q .
  git remote get-url origin >/dev/null 2>&1 || git remote add origin https://github.com/OrcaSlicer/OrcaSlicer.git
  git config core.sparseCheckout true; echo '/resources/profiles/**/*.json' > .git/info/sparse-checkout
  git fetch -q --depth 1 --filter=blob:none origin "refs/tags/v$V"; git checkout -q FETCH_HEAD; cd ..
  mv "repo-$V/resources/profiles" "profiles-$V"
fi
ln -sfn "orca-$V" orca; ln -sfn "profiles-$V" profiles
orca/AppRun --help | head -1; find -L profiles -name '*.json' | wc -l
