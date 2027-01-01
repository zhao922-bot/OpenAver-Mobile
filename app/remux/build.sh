#!/usr/bin/env bash
# Build the local, file-descriptor-only HLS remuxer. See README.md.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
abi=${1:?expected arm64-v8a or x86_64}
archive=${2:?expected the original FFmpeg source archive}
out=${3:?expected a private build directory}
mkdir -p "$out"
out="$(cd "$out" && pwd)"
archive="$(realpath "$archive")"
printf '%s  %s\n' 1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433 "$archive" | sha256sum -c -
case "$abi" in
  arm64-v8a) arch=aarch64; target=aarch64-linux-android29 ;;
  x86_64) arch=x86_64; target=x86_64-linux-android29 ;;
  *) echo 'Unsupported target ABI' >&2; exit 1 ;;
esac
ndk="${NDK_TOOLCHAIN:-${ANDROID_NDK_HOME:-}/toolchains/llvm/prebuilt/linux-x86_64}"
sys="${NDK_SYSROOT:-$ndk/sysroot}"
test -f "$sys/usr/include/jni.h"
export PATH="$ndk/bin:$PATH"
cc="${CC:-clang} --target=$target --sysroot=$sys ${EXTRA_CLANG_FLAGS:-}"
src="$out/ffmpeg-9.1"
if [ ! -f "$src/configure" ]; then
  tar -xJf "$archive" -C "$out"
fi
cd "$src"
if [ "${LINK_ONLY:-0}" != 1 ]; then
  ./configure --target-os=android --arch="$arch" --enable-cross-compile \
    --cc="$cc" --ld="$cc" --ar=llvm-ar --ranlib=llvm-ranlib --strip=llvm-strip --nm=llvm-nm \
    --extra-cflags="-Oz -fPIC -ffunction-sections -fdata-sections -fvisibility=hidden -fno-ident" \
    --extra-ldflags="-fuse-ld=lld -Wl,-z,max-page-size=16384" \
    --disable-autodetect --disable-doc --disable-programs --disable-debug --disable-asm \
    --disable-avdevice --disable-avfilter --disable-swscale --disable-swresample \
    --disable-network --disable-everything --disable-gpl --disable-nonfree \
    --enable-small --enable-pic --enable-static --disable-shared \
    --enable-demuxer=mov,mpegts --enable-muxer=mp4,matroska,mpegts \
    --enable-parser=h264,hevc,aac,aac_latm,ac3,mpegaudio,mpeg4video,mpegvideo,av1,vp9,opus \
    --enable-decoder=aac,aac_latm,ac3,eac3,mp3 \
    --enable-bsf=aac_adtstoasc,extract_extradata,h264_mp4toannexb,hevc_mp4toannexb
  grep -q '^#define CONFIG_NETWORK 0' config.h
  grep -q '^#define CONFIG_GPL 0' config.h
  grep -q '^#define CONFIG_NONFREE 0' config.h
  make -j"${JOBS:-6}" libavformat/libavformat.a libavcodec/libavcodec.a libavutil/libavutil.a
fi
if [ "${BUILD_ONLY:-0}" = 1 ]; then exit 0; fi
# Do not expose libav* names to other Android libraries in the same process.
$cc -std=c11 -D_FILE_OFFSET_BITS=64 -fuse-ld=lld -Os -fPIC -shared -fvisibility=hidden \
  -Wall -Wextra -Werror -I. "$here/remux.c" -o "$out/libopenaver_remux.so" \
  -Wl,-soname,libopenaver_remux.so,-z,max-page-size=16384,-z,relro,-z,now,-z,defs \
  -Wl,--build-id=sha1,--gc-sections,--exclude-libs,ALL,-Bsymbolic \
  -Wl,--start-group libavformat/libavformat.a libavcodec/libavcodec.a libavutil/libavutil.a \
  -Wl,--end-group -lm -ldl
llvm-strip --strip-unneeded "$out/libopenaver_remux.so"
llvm-nm -D --defined-only "$out/libopenaver_remux.so" | grep ' T openaver_remux$'
llvm-nm -D --defined-only "$out/libopenaver_remux.so" | grep ' T openaver_remux_live$'
llvm-nm -D --defined-only "$out/libopenaver_remux.so" | grep ' T openaver_remux_stream$'
sha256sum "$out/libopenaver_remux.so"
