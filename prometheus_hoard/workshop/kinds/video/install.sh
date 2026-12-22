# A build of ffmpeg that speaks to the video encoder of the driver the Sparks have (newer builds ask for a newer driver).
set -e
D=$T/kinds/video; mkdir -p "$D"; case "$(uname -m)" in aarch64|arm64) A=linuxarm64;; *) A=linux64;; esac
F=ffmpeg-n8.0.1-17-g27a297f186-$A-gpl-8.0
if "$T/bin/ffmpeg" -version 2>/dev/null | head -1 | grep -q 'n8.0.1-17-g27a297f186'; then
  ln -sfn "$T/bin/ffmpeg" "$D/ffmpeg"           # the workshop already brings that same one
else
  curl -fsSL -C - --retry 6 --retry-all-errors --connect-timeout 20 -o "$D/ffmpeg.tar.xz" "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2025-11-30-12-53/$F.tar.xz"
  tar xJf "$D/ffmpeg.tar.xz" -C "$D" --strip-components=2 "$F/bin/ffmpeg"; unlink "$D/ffmpeg.tar.xz"
fi
"$D/ffmpeg" -version | head -1
