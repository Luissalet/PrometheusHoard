# Vulcan's own engine (the same one the PC uses) and its weights, which are public.
set -e
D=$T/kinds/mesh; URL=$(sed -n 1p "$K/engine.txt"); REF=$(sed -n 2p "$K/engine.txt")
if [ ! -f "$D/engine/.ready-$REF" ]; then
  say 0.02 "El motor de Vulcan" "Vulcan's engine"
  rm -rf "${D:?}/engine"; git init -q "$D/engine"; cd "$D/engine"
  git remote add origin "$URL"; git config core.sparseCheckout true
  printf '/vulcan/studio_native/daedalus/daedalus/\n/LICENSE\n' > .git/info/sparse-checkout
  git fetch -q --depth 1 --filter=blob:none origin "$REF"; git checkout -q FETCH_HEAD
  touch ".ready-$REF"
fi
say 0.03 "Los pesos (13,6 GB)" "The weights (13.6 GB)"
"$PY" - "$T/models/mesh/generator" <<'P'
import sys
from huggingface_hub import snapshot_download
snapshot_download("Comfy-Org/TRELLIS.2", revision="430a9d09b2416687018c8fe8edced2ad4858a439", local_dir=sys.argv[1],
                  allow_patterns=["clip_vision/*", "diffusion_models/trellis_2_bf16.safetensors", "vae/*", "README.md"])
snapshot_download("microsoft/TRELLIS.2-4B", revision="af44b45f2e35a493886929c6d786e563ec68364d", local_dir=sys.argv[1], allow_patterns=["pipeline.json", "LICENSE"])
P
