"""Per-agent secret storage (Phase 1.3).

The agent secret (and the derived agent_id) are stored under
``C:\\ProgramData\\CyberMonitor``. On Windows the value is encrypted with
DPAPI at **machine scope** (``CryptProtectData`` with CRYPTPROTECT_LOCAL_MACHINE),
so only code running on that machine can read it and it is not portable to
another PC. Off Windows (dev/tests) there is a clearly-marked plaintext
fallback so the flow can be developed and tested anywhere.

Nothing here depends on pywin32: DPAPI is called via ctypes.
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"


def data_dir() -> Path:
    """Where agent state lives. ProgramData on Windows; a local dev dir else."""
    if IS_WINDOWS:
        base = Path(os.getenv("PROGRAMDATA", r"C:\ProgramData")) / "CyberMonitor"
    else:
        base = Path(os.getenv("CM_STATE_DIR", "./.cm_dev_state"))
    base.mkdir(parents=True, exist_ok=True)
    return base


# --------------------------- DPAPI (Windows) ---------------------------------
if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _CRYPTPROTECT_LOCAL_MACHINE = 0x4

    def _blob(data: bytes) -> _DATA_BLOB:
        buf = ctypes.create_string_buffer(data, len(data))
        return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    def _blob_bytes(blob: _DATA_BLOB) -> bytes:
        return ctypes.string_at(blob.pbData, blob.cbData)

    def _dpapi_protect(plaintext: bytes) -> bytes:
        out = _DATA_BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(_blob(plaintext)), None, None, None, None,
            _CRYPTPROTECT_LOCAL_MACHINE, ctypes.byref(out),
        ):
            raise OSError("CryptProtectData failed")
        try:
            return _blob_bytes(out)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)

    def _dpapi_unprotect(ciphertext: bytes) -> bytes:
        out = _DATA_BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(_blob(ciphertext)), None, None, None, None,
            _CRYPTPROTECT_LOCAL_MACHINE, ctypes.byref(out),
        ):
            raise OSError("CryptUnprotectData failed")
        try:
            return _blob_bytes(out)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)


# ------------------------------- API -----------------------------------------
def store_secret(name: str, value: str) -> None:
    path = data_dir() / f"{name}.bin"
    raw = value.encode("utf-8")
    if IS_WINDOWS:
        path.write_bytes(_dpapi_protect(raw))
    else:
        # Dev fallback: base64 (NOT encryption). Marked so it's never mistaken
        # for the protected form. Never ship this path to production.
        path.write_bytes(b"DEVPLAIN:" + base64.b64encode(raw))


def load_secret(name: str) -> str | None:
    path = data_dir() / f"{name}.bin"
    if not path.exists():
        return None
    blob = path.read_bytes()
    if blob.startswith(b"DEVPLAIN:"):
        return base64.b64decode(blob[len(b"DEVPLAIN:"):]).decode("utf-8")
    if IS_WINDOWS:
        return _dpapi_unprotect(blob).decode("utf-8")
    # A protected blob on a non-Windows host can't be read.
    return None


def delete_secret(name: str) -> None:
    path = data_dir() / f"{name}.bin"
    path.unlink(missing_ok=True)
