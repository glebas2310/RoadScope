from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def protect_bytes(data: bytes, decrypt=False) -> bytes:
    if os.name != "nt":
        raise RuntimeError("Для сохранения токена требуется Windows DPAPI.")
    source_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), source_buffer)
    output = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise RuntimeError("Не удалось открыть защищённое хранилище Windows.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(output.data)


class TokenStore:
    def __init__(self, directory: Path):
        self.file = directory / "mapillary.secret"

    def read(self):
        return protect_bytes(self.file.read_bytes(), decrypt=True).decode() if self.file.exists() else ""

    def save(self, token):
        temporary = self.file.with_suffix(".secret.tmp")
        temporary.write_bytes(protect_bytes(token.encode()))
        temporary.replace(self.file)

    def delete(self):
        self.file.unlink(missing_ok=True)
