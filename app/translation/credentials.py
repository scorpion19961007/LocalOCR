"""API credentials stay in Windows Credential Manager, scoped to the exact endpoint."""
import ctypes as C
from ctypes import wintypes as W
import hashlib

AD = C.WinDLL("advapi32", use_last_error=True)


class Entry(C.Structure):
    _fields_ = [("Flags", W.DWORD), ("Type", W.DWORD), ("TargetName", W.LPWSTR),
                ("Comment", W.LPWSTR), ("LastWritten", W.FILETIME), ("CredentialBlobSize", W.DWORD),
                ("CredentialBlob", C.POINTER(C.c_ubyte)), ("Persist", W.DWORD),
                ("AttributeCount", W.DWORD), ("Attributes", C.c_void_p),
                ("TargetAlias", W.LPWSTR), ("UserName", W.LPWSTR)]


READ = AD.CredReadW
READ.argtypes = (W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(C.POINTER(Entry)))
WRITE = AD.CredWriteW
WRITE.argtypes = (C.POINTER(Entry), W.DWORD)
DELETE = AD.CredDeleteW
DELETE.argtypes = (W.LPCWSTR, W.DWORD, W.DWORD)
FREE = AD.CredFree
FREE.argtypes = (C.c_void_p,)
FREE.restype = None


def slot(url):
    return "LocalOCR/translate/" + hashlib.sha256(url.encode("utf-8")).hexdigest()


def get(url):
    handle = C.POINTER(Entry)()
    if not READ(slot(url), 1, 0, C.byref(handle)):
        if C.get_last_error() == 1168:
            return ""
        raise C.WinError(C.get_last_error())
    try:
        item = handle.contents
        return C.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("ascii")
    finally:
        FREE(handle)


def set_key(url, value):
    if not value or len(value) > 1024 or any(not (33 <= ord(ch) < 127) for ch in value):
        raise ValueError("密钥应为可见 ASCII 字符，最长 1024 字符。")
    raw = value.encode("ascii")
    data = (C.c_ubyte * len(raw)).from_buffer_copy(raw)
    item = Entry(Type=1, TargetName=slot(url), CredentialBlobSize=len(raw),
                 CredentialBlob=data, Persist=2, UserName="Local OCR")
    try:
        if not WRITE(C.byref(item), 0):
            raise C.WinError(C.get_last_error())
    finally:
        C.memset(data, 0, len(data))


def remove(url):
    if not DELETE(slot(url), 1, 0) and C.get_last_error() != 1168:
        raise C.WinError(C.get_last_error())
