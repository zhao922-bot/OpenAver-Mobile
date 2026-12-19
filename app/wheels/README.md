# Vendored Android wheels

## pydantic_core 2.41.5

Prebuilt `pydantic-core` wheels for the Android Python 3.13 build.

- Source: Termux User Repository (TUR) pypi index
  https://termux-user-repository.github.io/pypi/pydantic-core/
- Build system: termux-user-repository/pypi-wheel-builder (maturin 1.12.6)
- Release asset:
  `pydantic_core-2.41.5-cp313-cp313-android_24_arm64_v8a.whl`
- SHA-256:
  `1c6ad3f171f8078102e7f345b5d53c3d79a5a5cfb953a4789f9f7e7f8149ff8c`
- Emulator test asset:
  `pydantic_core-2.41.5-cp313-cp313-android_24_x86_64.whl`
- SHA-256:
  `8178c1bbcf04f8876bb187dd2c3afd628d8196d7500673df5bad1d5a2c32c601c`
- License: MIT (embedded in the wheel)

The filenames and the internal WHEEL tags match, so no renaming is required.

Verified properties (see docs/tur-pydantic-core-2.41.5-plan.md):

- LOAD segments are 16 KB aligned (0x4000), usable on Android 15+ 16 KB page
  devices.
- NEEDED: libpython3.13.so, libdl.so, libc.so. All 208 undefined symbols
  resolve against Chaquopy's libpython3.13.so plus bionic.
- RUNPATH references Termux, but `$ORIGIN/../pydantic_core-libs` comes first and
  `libpython3.13.so` is matched by SONAME against the already-loaded Chaquopy
  runtime.
- Python sources are byte-identical to the official 2.41.5 release (LF vs CRLF
  only).

Known limitations:

- Python 3.13 is required.
- arm64-v8a is the release target. The x86_64 wheel is vendored only so the
  Android emulator can exercise the same Python dependency stack during
  validation.
- pydantic-core is pinned by pydantic's exact requirement: pydantic 2.12.5
  requires pydantic-core 2.41.5. Upgrading pydantic requires a matching core
  wheel.

Do not replace this artifact without rebuilding the APK, running the full test
suite, and verifying native loading on an Android arm64 device or emulator.

## FreeType 2.14.1 for Pillow

Portions of this software are copyright © 1996-2025 The FreeType Project
(www.freetype.org). All rights reserved. The FreeType License is included
in each wheel. The binaries use Android system zlib. No third-party font
shaping, PNG, Brotli or bzip2 libraries are required.

Build from the unmodified FreeType `VER-2-14-1` tag at commit
`526ec5c47b9ebccc4754c85ac0c0cdf7c85a5e9b` with Android NDK 28.2.13676358
and SDK CMake 3.22.1 under `ANDROID_HOME`.

```sh
git clone --depth 1 --branch VER-2-14-1 https://github.com/freetype/freetype.git ../freetype-2.14.1
python tools/build_freetype.py ../freetype-2.14.1
```

| ABI | SHA-256 of the vendored wheel |
| --- | --- |
| arm64-v8a | `4068846736bfc19740d8bdf24f7418c2aa58a54d96983dcc2d6f6556ef01f3a8` |
| x86_64 | `bf8bd5a5c7c9a574f8f4f6ed3653a91cdd38bbdc1d0a2ed78b14a289e49d31ea` |

Run `python tools/verify_apk_alignment.py <apk>` on the assembled APK.
The emulator instrumentation also checks that Pillow renders TrueType glyphs.

## JPEG support on the x86_64 emulator

This software is based in part on the work of the Independent JPEG Group.
The emulator wheel uses libjpeg-turbo 3.1.3 with the libjpeg 6.2 ABI and
Chaquopy's SONAME. It includes LICENSE.md and README.ijg. SIMD is disabled
for this emulator-only build. The ARM64 release retains its existing JPEG
library. To rebuild from commit `af9c1c268520a29adf98cad5138dafe612b3d318`
use the same SDK tools as above.

```sh
git clone --depth 1 --branch 3.1.3 https://github.com/libjpeg-turbo/libjpeg-turbo.git ../jpeg-3.1.3
python tools/build_freetype.py --jpeg ../jpeg-3.1.3
```

The SHA-256 of the x86_64 JPEG wheel is `9f58c7e08387bf438412f0260c5313f16cfb639635ab4af23ef3a031004ea4fd`.
