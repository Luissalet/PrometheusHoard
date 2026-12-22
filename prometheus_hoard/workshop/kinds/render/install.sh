# Blender from Ubuntu's own archive, unpacked in a folder: no root and nothing added to the system.
set -e
D=$T/kinds/render; mkdir -p "$D/root" "$D/debs"; cd "$D/debs"
P=$(apt-get install -s --no-install-recommends blender 2>/dev/null | awk '/^Inst/{print $2}')
[ -n "$P" ] && P=$(printf '%s\n' $P python3-numpy | sort -u)      # it comes even if the system already has its own
[ -n "$P" ] || { echo "ERROR: Ubuntu does not offer blender here"; exit 1; }
N=$(echo "$P" | wc -w); I=0
for p in $P; do
  I=$((I + 1)); [ $((I % 25)) -eq 0 ] && say 0.02 "Blender: $I de $N paquetes" "Blender: $I of $N packages"
  ls "${p}"_*.deb >/dev/null 2>&1 && continue
  apt-get download "$p" >/dev/null 2>&1 && continue
  v=$(apt-cache madison "$p" | grep -v esm | head -1 | awk -F'|' '{gsub(/ /,"",$2);print $2}')     # the version anyone can download
  apt-get download "$p=$v" >/dev/null 2>&1 || { echo "ERROR: $p was not downloaded"; exit 1; }
done
for d in *.deb; do dpkg-deb -x "$d" "$D/root"; done
cd "$D"; find "$D/debs" -maxdepth 1 -name '*.deb' -delete
cat > blender <<X
#!/bin/bash
R=$D/root; L=\$R/usr/lib/$(uname -m)-linux-gnu
export LD_LIBRARY_PATH=\$L:\$L/blas:\$L/lapack:\$L/pulseaudio:\$R/usr/lib BLENDER_SYSTEM_SCRIPTS=\$R/usr/share/blender/scripts BLENDER_SYSTEM_DATAFILES=\$R/usr/share/blender/datafiles
export TALLER_BLENDER_PY=\$R/usr/lib/python3/dist-packages      # its numpy: the importers need it and Blender does not look there
exec \$R/usr/bin/blender "\$@"
X
chmod +x blender; ./blender -b --version | head -1
