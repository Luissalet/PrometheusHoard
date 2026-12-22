# Pygmalion's own trainer (the same one the PC uses) and the library of adapters.
set -e
D=$T/kinds/train; URL=$(sed -n 1p "$K/engine.txt"); REF=$(sed -n 2p "$K/engine.txt")
if [ ! -f "$D/engine/.ready-$REF" ]; then
  say 0.02 "El entrenador de Pygmalion" "Pygmalion's trainer"
  rm -rf "${D:?}/engine"; git init -q "$D/engine"; cd "$D/engine"
  git remote add origin "$URL"; git config core.sparseCheckout true
  printf '/pygmalion_hoard/*.py\n/pygmalion_hoard/workers/\n/pygmalion_hoard/hoard_link/atomic.py\n/LICENSE\n' > .git/info/sparse-checkout
  git fetch -q --depth 1 --filter=blob:none origin "$REF"; git checkout -q FETCH_HEAD
  touch ".ready-$REF"
fi
say 0.02 "La biblioteca de adaptadores" "The library of adapters"
uv pip install -q -p "$PY" --target "$D/site" --no-deps --upgrade "peft>=0.19,<1"
