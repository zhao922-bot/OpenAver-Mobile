from io import BytesIO
import struct
from zipfile import ZipFile

import pytest

from tools.verify_apk_alignment import check_elf, verify


def elf(align=16384, address=0):
    data = bytearray(120)
    data[:6] = b'\x7fELF\x02\x01'
    struct.pack_into('<Q', data, 32, 64)
    struct.pack_into('<HH', data, 54, 56, 1)
    struct.pack_into('<II6Q', data, 64, 1, 0, 0, address, 0, 120, 120, align)
    return data


@pytest.mark.parametrize('data', [b'', elf()[:-1], elf(4096), elf(24576), elf(address=4096)])
def test_bad_segments(data):
    with pytest.raises(ValueError):
        check_elf(data)


@pytest.mark.parametrize('alignment', [4096, 16384, 65536])
def test_nested_freetype(tmp_path, alignment):
    apk = tmp_path / 'test.apk'
    buf = BytesIO()
    with ZipFile(buf, 'w') as inner:
        inner.writestr('chaquopy/lib/libfreetype.so', elf(alignment))
        inner.writestr('PIL/_imagingft.so', elf())
    with ZipFile(apk, 'w') as outer:
        outer.writestr('assets/requirements.imy', buf.getvalue())
        outer.writestr('lib/arm64-v8a/libapp.so', elf())
    if alignment < 16384:
        with pytest.raises(ValueError, match='libfreetype.so'):
            verify(apk)
    else:
        assert verify(apk) == 3
