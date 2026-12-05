"""Tiny BAR archive helper.  python bar.py list <file.bar|.2ld>   |   python bar.py extract <file> <outdir>"""
import os, struct, sys


def entries(data):
    assert data[:4] == b"BAR\x01", data[:4]
    n, = struct.unpack_from("<i", data, 4)
    for i in range(n):
        typ, dup, name, off, size = struct.unpack_from("<HH4sII", data, 0x10 + i * 0x10)
        yield i, typ, name.rstrip(b"\0").decode(errors="replace"), off, size


if __name__ == "__main__":
    data = open(sys.argv[2], "rb").read()
    for i, typ, name, off, size in entries(data):
        print(f"{i:3} type {typ:#06x} {name:6} off {off:#x} size {size:#x}")
        if sys.argv[1] == "extract":
            os.makedirs(sys.argv[3], exist_ok=True)
            open(os.path.join(sys.argv[3], f"{i:02}_{name}.t{typ:x}"), "wb").write(data[off:off + size])
