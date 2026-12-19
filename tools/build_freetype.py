"""Build FreeType wheels or the emulator JPEG wheel from a clean checkout."""
import argparse
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

COMMIT = '526ec5c47b9ebccc4754c85ac0c0cdf7c85a5e9b'
JPEG_COMMIT = 'af9c1c268520a29adf98cad5138dafe612b3d318'


def package(source, abi, library, output, jpeg):
    tag = 'py3-none-android_24_' + abi.replace('-', '_')
    project, version, license_id, url = (
        ('chaquopy-libjpeg', '3.1.3', 'IJG AND BSD-3-Clause', 'https://libjpeg-turbo.org/') if jpeg else
        ('chaquopy-freetype', '2.14.1', 'FTL', 'https://freetype.org/'))
    stem = project.replace('-', '_') + '-' + version
    dist = stem + '.dist-info/'
    files = {
        'chaquopy/lib/' + library.name: library.read_bytes(),
        dist + 'METADATA': (f'Metadata-Version: 2.1\nName: {project}\nVersion: {version}\n'
                            f'License: {license_id}\nHome-page: {url}\n').encode(),
        dist + 'WHEEL': ('Wheel-Version: 1.0\nGenerator: OpenAver\nRoot-Is-Purelib: false\n'
                         f'Tag: {tag}\n').encode(),
    }
    licenses = {'LICENSE.md': 'LICENSE.md', 'README.ijg': 'README.ijg'} if jpeg else {'LICENSE.txt': 'docs/FTL.TXT'}
    for filename, path in licenses.items():
        files[dist + filename] = (source / path).read_bytes().replace(b'\r\n', b'\n')
    if not jpeg:
        # Preserve the original FreeType wheel member and RECORD order.
        for suffix in ('METADATA', 'WHEEL'):
            files[dist + suffix] = files.pop(dist + suffix)
    record = ''
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
        record += f'{name},sha256={digest},{len(data)}\n'
    files[dist + 'RECORD'] = (record + dist + 'RECORD,,\n').encode()
    path = output / f'{stem}-{tag}.whl'
    with zipfile.ZipFile(path, 'w') as wheel:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            wheel.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    print(path, hashlib.sha256(path.read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] / 'app/wheels')
    parser.add_argument('--jpeg', action='store_true', help='build libjpeg-turbo for x86_64 instead')
    args = parser.parse_args()
    expected = JPEG_COMMIT if args.jpeg else COMMIT
    source = args.source.resolve()
    git = ['git', '-C', str(source)]
    if (subprocess.check_output(git + ['rev-parse', 'HEAD'], text=True).strip() != expected
            or subprocess.check_output(git + ['status', '--porcelain'])):
        parser.error(f'expected clean checkout at {expected}')
    sdk = Path(os.environ['ANDROID_HOME'])
    ndk = sdk / 'ndk/28.2.13676358'
    tools = sdk / 'cmake/3.22.1/bin'
    ext = '.exe' if os.name == 'nt' else ''
    cmake = tools / ('cmake' + ext)
    args.output.mkdir(exist_ok=True, parents=True)
    abis = ('x86_64',) if args.jpeg else ('arm64-v8a', 'x86_64')
    for abi in abis:
        with tempfile.TemporaryDirectory() as build:
            if args.jpeg:
                override = Path(build) / 'name.cmake'
                override.write_text('cmake_language(DEFER CALL set_target_properties jpeg PROPERTIES '
                                    'OUTPUT_NAME jpeg_chaquopy)\n', encoding='utf-8')
                options = [f'-DCMAKE_PROJECT_INCLUDE={override.as_posix()}', '-DENABLE_STATIC=OFF',
                           '-DWITH_SIMD=OFF', '-DWITH_TURBOJPEG=OFF', '-DWITH_TOOLS=OFF']
                target, library = 'jpeg', 'libjpeg_chaquopy.so'
            else:
                options = ['-DBUILD_SHARED_LIBS=ON', '-DFT_REQUIRE_ZLIB=ON', '-DFT_DISABLE_BZIP2=ON',
                           '-DFT_DISABLE_HARFBUZZ=ON', '-DFT_DISABLE_PNG=ON', '-DFT_DISABLE_BROTLI=ON']
                target, library = 'freetype', 'libfreetype.so'
            subprocess.run([
                cmake, '-G', 'Ninja', '-S', source, '-B', build,
                f'-DCMAKE_MAKE_PROGRAM={tools / ("ninja" + ext)}',
                f'-DCMAKE_TOOLCHAIN_FILE={ndk / "build/cmake/android.toolchain.cmake"}',
                f'-DANDROID_ABI={abi}', '-DANDROID_PLATFORM=android-24',
                '-DANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES=ON', '-DCMAKE_BUILD_TYPE=Release',
                '-DCMAKE_SHARED_LINKER_FLAGS=-Wl,-s,-z,max-page-size=16384',
                *options,
            ], check=True)
            subprocess.run([cmake, '--build', build, '--target', target, '--parallel', '4'], check=True)
            package(source, abi, Path(build) / library, args.output, args.jpeg)


if __name__ == '__main__':
    main()
