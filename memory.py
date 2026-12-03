"""Read/write KH2's memory from outside the game (Windows only, no extra installs)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct

PROCESS_ALL_ACCESS = 0x1F0FFF
TH32CS_SNAPPROCESS = 0x2
TH32CS_SNAPMODULE = 0x8
TH32CS_SNAPMODULE32 = 0x10

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD), ("th32ModuleID", wt.DWORD), ("th32ProcessID", wt.DWORD),
        ("GlblcntUsage", wt.DWORD), ("ProccntUsage", wt.DWORD),
        ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", wt.DWORD),
        ("hModule", wt.HMODULE), ("szModule", ctypes.c_wchar * 256),
        ("szExePath", ctypes.c_wchar * 260),
    ]


k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.OpenProcess.restype = wt.HANDLE
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]


def _find_pid(name: str):
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == name.lower():
                return entry.th32ProcessID
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return None


def _module_base(pid: int, name: str):
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    entry = MODULEENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        ok = k32.Module32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szModule.lower() == name.lower():
                return entry.modBaseAddr
            ok = k32.Module32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return None


class GameMemory:
    def __init__(self, process_name: str, pid: int = None):
        if pid is None:
            pid = _find_pid(process_name)
        if pid is None:
            raise RuntimeError(f"{process_name} is not running. Start KH2 first.")
        self.pid = pid   # (same-PC co-op: two games of the same name; anything per-process must use this)
        self.handle = k32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
        if not self.handle:
            raise RuntimeError("Couldn't open the game process. Try running as administrator.")
        self.base = _module_base(pid, process_name)

    def read(self, addr: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        n = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.handle, addr, buf, size, ctypes.byref(n)):
            raise OSError(f"read failed at {addr:#x}")
        return buf.raw

    def write(self, addr: int, data: bytes) -> None:
        n = ctypes.c_size_t()
        if not k32.WriteProcessMemory(self.handle, addr, data, len(data), ctypes.byref(n)):
            raise OSError(f"write failed at {addr:#x}")

    def resolve(self, entry: dict) -> int:
        """Follow a pointer chain from config.json to a final address."""
        addr = self.base + int(entry["base"], 16)
        for off in entry["offsets"]:
            addr = struct.unpack("<Q", self.read(addr, 8))[0] + int(off, 16)
        return addr

    def read_floats(self, entry: dict, count: int):
        return struct.unpack(f"<{count}f", self.read(self.resolve(entry), 4 * count))

    def write_floats(self, entry: dict, values) -> None:
        self.write(self.resolve(entry), struct.pack(f"<{len(values)}f", *values))

    def read_u32(self, entry: dict) -> int:
        return struct.unpack("<I", self.read(self.resolve(entry), 4))[0]

    def read_u16(self, entry: dict) -> int:
        return struct.unpack("<H", self.read(self.resolve(entry), 2))[0]
