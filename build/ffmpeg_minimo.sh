#!/usr/bin/env bash
# FFmpeg enxuto pra Windows (só o que o app usa: áudio do YouTube -> MP3/M4A).
# O FFmpeg completo tem ~170 MB; este fica com poucos MB.
# Compilado pra VELOCIDADE (-O3, sem --enable-small): a conversão pra MP3 é o gargalo de CPU.
set -euo pipefail
FFVER="${FFVER:-n7.1.1}"
LAMEVER=3.100
RAIZ="$PWD/ffbuild"
OUT="$RAIZ/out"
mkdir -p "$RAIZ" "$OUT"
cd "$RAIZ"

curl -fsSL "http://deb.debian.org/debian/pool/main/l/lame/lame_${LAMEVER}.orig.tar.gz" -o lame.tgz || \
  curl -fsSL "https://downloads.sourceforge.net/project/lame/lame/${LAMEVER}/lame-${LAMEVER}.tar.gz" -o lame.tgz
tar xzf lame.tgz
(cd "lame-${LAMEVER}" && \
  CFLAGS="-O3 -fomit-frame-pointer -ffast-math" ./configure --host=x86_64-w64-mingw32 --prefix="$OUT" \
     --disable-shared --enable-static \
     --disable-frontend --disable-decoder --disable-gtktest -q && \
  make -j"$(nproc)" -s && make install -s)

curl -fsSL "https://github.com/FFmpeg/FFmpeg/archive/refs/tags/${FFVER}.tar.gz" -o ff.tgz
tar xzf ff.tgz
cd "FFmpeg-${FFVER}"
./configure \
  --target-os=mingw32 --arch=x86_64 --cross-prefix=x86_64-w64-mingw32- \
  --prefix="$OUT" --pkg-config=false \
  --enable-static --disable-shared \
  --disable-debug --disable-doc --disable-autodetect --disable-network \
  --disable-ffplay --disable-ffprobe --disable-avdevice \
  --disable-everything \
  --enable-libmp3lame \
  --enable-protocol=file,pipe \
  --enable-demuxer=matroska,mov,mp3,ogg,aac,wav,flac \
  --enable-muxer=mp3,ipod,mp4,adts,matroska,webm,ogg,opus,wav,null \
  --enable-decoder=opus,vorbis,aac,aac_latm,mp3,mp3float,flac,pcm_s16le,pcm_f32le \
  --enable-encoder=libmp3lame,aac,pcm_s16le \
  --enable-parser=opus,vorbis,aac,aac_latm,mpegaudio,flac \
  --enable-bsf=aac_adtstoasc \
  --enable-filter=aresample,aformat,anull,atrim,volume,abuffer,abuffersink,acopy,asetnsamples,format,null,amix,apad \
  --extra-cflags="-I$OUT/include -O3" \
  --extra-ldflags="-L$OUT/lib -static -static-libgcc" \
  --extra-libs="-lmp3lame"
make -j"$(nproc)" -s
x86_64-w64-mingw32-strip ffmpeg.exe
cp ffmpeg.exe "$RAIZ/ffmpeg.exe"
ls -la "$RAIZ/ffmpeg.exe"
