"""Minimal STUN client (RFC 5389) — discovers your public IP and UDP port."""
import secrets
import socket
import struct

SERVERS = [
    ("stun.l.google.com",    19302),
    ("stun1.l.google.com",   19302),
    ("stun.cloudflare.com",  3478),
]


def get_public_endpoint(sock: socket.socket, timeout: float = 3.0) -> tuple:
    """Return (public_ip, public_port) for the given bound UDP socket."""
    tx  = secrets.token_bytes(12)
    req = struct.pack(">HHI12s", 0x0001, 0, 0x2112A442, tx)
    sock.settimeout(timeout)
    for host, port in SERVERS:
        try:
            sock.sendto(req, (socket.gethostbyname(host), port))
            data, _ = sock.recvfrom(512)
        except OSError:
            continue
        if len(data) < 20:
            continue
        typ, length, _, rx = struct.unpack(">HHI12s", data[:20])
        if typ != 0x0101 or rx != tx:
            continue
        pos = 20
        while pos + 4 <= 20 + length:
            atyp, alen = struct.unpack(">HH", data[pos:pos + 4])
            v   = data[pos + 4: pos + 4 + alen]
            pos += 4 + ((alen + 3) & ~3)
            if atyp == 0x0020 and len(v) >= 8:   # XOR-MAPPED-ADDRESS
                p  = struct.unpack(">H", v[2:4])[0] ^ 0x2112
                ip = bytes(a ^ b for a, b in zip(v[4:8], struct.pack(">I", 0x2112A442)))
                return socket.inet_ntoa(ip), p
            if atyp == 0x0001 and len(v) >= 8:   # MAPPED-ADDRESS (fallback)
                p  = struct.unpack(">H", v[2:4])[0]
                return socket.inet_ntoa(v[4:8]), p
    raise OSError("STUN failed — all servers unreachable")
