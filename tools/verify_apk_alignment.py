"""Check 64-bit Android LOAD segments, including Chaquopy's nested archives."""
import argparse
from io import BytesIO
from pathlib import Path
import struct
from zipfile import ZipFile

PAGE = 16384


def check_elf(data: bytes) -> None:
    if len(data) < 64 or data[:6] != b'\x7fELF\x02\x01':
        raise ValueError('expected little-endian ELF64')
    offset, = struct.unpack_from('<Q', data, 32)
    size, count = struct.unpack_from('<HH', data, 54)
    if size < 56 or offset + count * size > len(data):
        raise ValueError('invalid program header table')
    loads = 0
    for i in range(count):
        kind, _, file_off, addr, _, _, _, align = struct.unpack_from('<II6Q', data, offset + i * size)
        if kind == 1:  # PT_LOAD
            loads += 1
            if align < PAGE or align & (align - 1) or (addr - file_off) % align:
                raise ValueError(f'LOAD {i} offset={file_off:#x} vaddr={addr:#x} align={align:#x}')
    if not loads:
        raise ValueError('missing LOAD segments')


def libraries(archive, prefix=''):
    for info in archive.infolist():
        name = prefix + info.filename
        if name.endswith(('.imy', '.zip', '.whl')):
            with ZipFile(BytesIO(archive.read(info))) as inner:
                yield from libraries(inner, name + '!/')
        elif not info.is_dir():
            with archive.open(info) as entry:
                magic = entry.read(4)
                if magic == b'\x7fELF' or name.endswith('.so'):
                    yield name, magic + entry.read()


def verify(apk):
    failures = []
    names = []
    with ZipFile(apk) as archive:
        for name, data in libraries(archive):
            names.append(name)
            try:
                check_elf(data)
            except ValueError as error:
                failures.append(f'{name}: {error}')
    for suffix in ('/libfreetype.so', '/_imagingft.so'):
        if not any('!/' in name and name.endswith(suffix) for name in names):
            failures.append(f'missing embedded {suffix[1:]}')
    if failures:
        raise ValueError('\n'.join(failures))
    return len(names)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('apk', type=Path, nargs='+')
    for path in parser.parse_args().apk:
        try:
            print(f'{path}: {verify(path)} ELF files passed 16 KB alignment checks')
        except ValueError as exc:
            raise SystemExit(f'{path}: {exc}') from exc
