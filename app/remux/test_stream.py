"""Integration checks with generated files only. See README.md for invocation."""

from pathlib import Path
import ctypes as c
import sys
import tempfile


def test_stream(library, source, output):
    fd, cb = c.c_int, c.CFUNCTYPE(c.c_int64, c.c_int64)
    fn = getattr(c.CDLL(str(library)), 'openaver_remux_live', None)
    assert fn is not None, 'No progressive TS reader'
    fn.argtypes = [fd, fd, cb]
    fn.restype = fd
    total = source.stat().st_size
    assert total % 188 == 0
    for stop in (True, False):
        cursor = 0
        positions = []
        with tempfile.TemporaryFile() as raw, source.open('rb') as original, output.open('w+b') as dst:

            def advance(pos):
                nonlocal cursor
                positions.append(pos)
                if pos != cursor:
                    return -1
                if stop and cursor > total // 2:
                    return -1
                if cursor == total:
                    return 0
                # Write ahead (a currently incomplete segment) then replace it.
                # The reader may use only the committed prefix and must not
                # disturb the writer's offset on the same descriptor.
                if raw.tell() != cursor:
                    return -1
                chunk = original.read(188 * max(1, min(4096, total // 188 // 5)))
                raw.write(chunk)
                cursor += len(chunk)
                if cursor < total:
                    raw.write(b'x' * 188)
                    raw.seek(cursor)
                raw.flush()
                return cursor

            rc = fn(raw.fileno(), dst.fileno(), cb(advance))
            assert positions and not dst.closed and not raw.closed
            if stop:
                assert rc == 1 and cursor < total
            else:
                assert rc == 0 and positions[-1] == total
                assert raw.tell() == total
    print('Verified cancellation, boundaries and writer offset', source.name, len(positions))


if __name__ == '__main__':
    library, source, output = (Path(s).resolve() for s in sys.argv[1:])
    if output.exists():
        raise SystemExit('The test output must be a new file')
    test_stream(library, source, output)
