# HLS output formats

OpenAver uses an optional local stream copy for HLS video-on-demand
tasks. MP4, Matroska and MPEG-TS are output containers. Auto preserves MPEG-TS
or fragmented MP4 as supplied. The Android client selects MP4 for new tasks
initially and remembers the user's selection. A direct media file keeps its
detected format.

The Python queue owns the files, handles pause/cancel, and only publishes the
converted file after a successful trailer, sync and format check. It retains
the completed source for a local retry if conversion fails. Both source and
output need space until publication. For TS to MP4 on a removable volume, the
queue can keep resumable source data in app-private storage while writing a
hidden MP4 to the destination volume. It reserves 1 GiB internally, budgets
space across active slots and checks free space as the file grows. When space
is tight it uses the destination volume for both files. A resumed checkpoint
can switch volumes after a successful copy, sync and journal update.

The library borrows two local file descriptors and copies audio/video packets.
It has no URL handlers or encoders. It is loaded separately from the playback
library and exports two functions.

* `openaver_remux` reads a complete seekable source and accepts a progress
  callback. It also handles a local retry when a stream needs seeking.
* `openaver_remux_live` reads a growing TS source with `pread`, leaving the
  writer's file offset untouched. A blocking callback supplies the next limit
  after a complete segment has been validated and flushed. Zero signals EOF,
  a negative value cancels the read. A retry can truncate the uncommitted
  tail without feeding any of it to the muxer. On pause, the partial output
  is discarded and the ordered input prefix remains available for resume.

Track changes, subtitle/data tracks, live capture and DRM are outside this
module.

## Rebuild the two Android libraries

The checked-in binaries under `app/src/main/jniLibs` allow the existing
offline Gradle build to work without fetching additional code. These libraries
use unmodified FFmpeg 9.1 sources with the LGPL 2.1 or later configuration.
See `app/src/main/assets/licenses/FFmpeg-NOTICE.txt` and
`FFmpeg-LGPL-2.1.txt`. The companion source archive contains the upstream
tarball and signature, local source, script and these instructions.

Use a Linux host with Bash, make, native C compiler, tar, xz, Perl, standard
build utilities and the Android NDK r28c (28.2.13676358). The script targets
API 29. No repository keystore is required. From the project root run

```sh
export ANDROID_NDK_HOME=/path/to/ndk/28.2.13676358
archive=/path/to/ffmpeg-9.1.tar.xz
for abi in arm64-v8a x86_64
do
    bash app/remux/build.sh "$abi" "$archive" "$PWD/build/remux/$abi"
    cp "build/remux/$abi/libopenaver_remux.so" "app/src/main/jniLibs/$abi/"
done
```

The script checks the release SHA-256 before compiling. Use a new build
directory for each ABI and each source/configuration change. `LINK_ONLY=1`
relinks a previously compiled set of archives with a new copy of `remux.c`.
The wrapper is MIT-licensed under the project's root LICENSE. You may modify
the sources, rebuild the library, replace it and build/sign the app again.
The original archive is [available from FFmpeg](https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz)
with a [detached signature](https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz.asc).
See [release verification](https://ffmpeg.org/download.html#verify).

For the included binaries the host was Ubuntu 24.04 on WSL with Ubuntu
Clang/LLD/LLVM 18.1.3, Android NDK r28c sysroot, Clang 19 resource headers and
Android compiler-rt builtins from the same NDK. Reproduce that variant by
setting `NDK_TOOLCHAIN` to the LLVM directory containing `bin/clang` and
`NDK_SYSROOT` to that NDK's sysroot. Set `EXTRA_CLANG_FLAGS` to
`-resource-dir=/path/to/ndk/llvm/lib/clang/19 --rtlib=compiler-rt --unwindlib=none`.
Otherwise the script uses the official Linux NDK tools directly.
The complete configure and link options are in `build.sh`. The shared object
has private FFmpeg symbols and a maximum page size of 16384. Only system libc,
libm and libdl are required. Each APK contains only its selected ABI.

## Verify

Run `python -m pytest tests/test_mobile_download.py -q` for queue behavior and
`flutter test test/library_download_test.dart` from `flutter_ui` for the UI.
Run `tools/verify_apk_alignment.py` on the assembled APK with Python.
For a device smoke test use locally generated AVC/AAC segments, one set as
MPEG-TS and one as fragmented MP4. Check MP4, MKV, TS and Auto. Verify the
result with an independent demuxer, compare decoded frames and compressed
audio, and test playback, interruption and a local format change with the
origin offline. Do not put signed URLs, original key files or private media in
test logs or fixtures.

The included streaming test runs against a host build of the same wrapper
linked to compatible FFmpeg archives. Use a generated 188-byte TS fixture and
a new output path. It exercises cancellation, uncommitted trailing bytes and
the shared writer offset. Compare the output with a conventional stream copy
from the same build.

```sh
python3 app/remux/test_stream.py /path/to/host.so input.ts streamed.mp4
cmp streamed.mp4 completed.mp4
```
