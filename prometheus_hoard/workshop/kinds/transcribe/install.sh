say 0.02 "Los pesos (1,6 GB)" "The weights (1.6 GB)"
"$PY" - "$T/models/transcribe/whisper-large-v3-turbo" <<'P'
import sys
from huggingface_hub import snapshot_download
snapshot_download("openai/whisper-large-v3-turbo", revision="41f01f3fe87f28c78e2fbf8b568835947dd65ed9", local_dir=sys.argv[1], allow_patterns=["*.json", "*.txt", "model.safetensors"])
P
