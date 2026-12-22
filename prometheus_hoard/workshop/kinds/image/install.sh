say 0.02 "Los pesos (16 GB)" "The weights (16 GB)"
"$PY" - "$T/models/image/flux2-klein-4b" <<'P'
import sys
from huggingface_hub import snapshot_download
snapshot_download("black-forest-labs/FLUX.2-klein-4B", revision="e7b7dc27f91deacad38e78976d1f2b499d76a294", local_dir=sys.argv[1], ignore_patterns=["*.jpg", "flux-2-klein-4b.safetensors"])
P
