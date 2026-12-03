"""KH2 co-op relay server.
Two players connect here by a 4-letter code — no port forwarding needed.

Deploy anywhere Python runs (Railway, Render, a VPS …).
  railway up  /  python relay_server.py [port]

Both players' launchers need RELAY_URL = "yourhost:7420" set in launcher.pyw.
"""
import os, secrets, socket, string, sys, threading

PORT      = int(os.environ.get("PORT", sys.argv[1] if len(sys.argv) > 1 else 7420))
ALPHABET  = "ABCDEFGHJKLMNPQRSTUVWXYZ"   # no I/O confusion
CODE_LEN  = 4
ROOM_TTL  = 600   # seconds a room waits for a joiner before timing out

rooms: dict = {}   # code -> {"host": conn, "joiner": None, "event": Event}
lock  = threading.Lock()


def gen_code() -> str:
    for _ in range(200):
        c = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
        if c not in rooms:
            return c
    raise RuntimeError("room space full")


def pipe(src: socket.socket, dst: socket.socket):
    """Forward bytes from src to dst until either closes."""
    try:
        while True:
            data = src.recv(8192)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.close()
            except OSError:
                pass


def readline(conn: socket.socket) -> str:
    buf = b""
    conn.settimeout(15)
    while b"\n" not in buf:
        c = conn.recv(1)
        if not c:
            return ""
        buf += c
    conn.settimeout(None)
    return buf.decode("utf-8", errors="replace").strip()


def handle(conn: socket.socket, addr):
    try:
        line = readline(conn)
        if not line:
            conn.close()
            return

        if line == "HOST":
            with lock:
                code = gen_code()
                ev = threading.Event()
                rooms[code] = {"host": conn, "joiner": None, "event": ev}
            conn.sendall(f"CODE:{code}\n".encode())
            print(f"[+] {addr} opened room {code}")

            paired = ev.wait(timeout=ROOM_TTL)
            with lock:
                room = rooms.pop(code, None)

            if not paired or not room or room["joiner"] is None:
                try:
                    conn.sendall(b"TIMEOUT\n")
                    conn.close()
                except OSError:
                    pass
                print(f"[-] Room {code} timed out")
                return

            joiner = room["joiner"]
            conn.sendall(b"GO\n")
            print(f"[=] Room {code} relaying")
            t = threading.Thread(target=pipe, args=(joiner, conn), daemon=True)
            t.start()
            pipe(conn, joiner)

        elif line.startswith("JOIN:"):
            code = line[5:].strip().upper()
            with lock:
                room = rooms.get(code)
                if not room or room["joiner"] is not None:
                    conn.sendall(b"ERR\n")
                    conn.close()
                    return
                room["joiner"] = conn
                room["event"].set()
            conn.sendall(b"GO\n")
            print(f"[+] {addr} joined room {code}")
            # relay is owned by the host thread; keep this thread alive until conn closes
            try:
                while conn.recv(1):
                    pass
            except OSError:
                pass

        else:
            conn.sendall(b"ERR\n")
            conn.close()

    except Exception as exc:
        print(f"[!] {addr}: {exc}")
        try:
            conn.close()
        except OSError:
            pass


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", PORT))
    srv.listen(100)
    print(f"KH2 relay server on port {PORT}")
    while True:
        conn, addr = srv.accept()
        threading.Thread(target=handle, args=(conn, addr), daemon=True).start()


if __name__ == "__main__":
    main()
