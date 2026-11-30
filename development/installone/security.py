"""Local operator credentials and exact filesystem permissions; no default password."""
import base64
from contextlib import contextmanager
import ctypes
from functools import lru_cache
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
from time import monotonic


@lru_cache(maxsize=1)
def windows_identity():
    from ctypes import wintypes as w
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    adv.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
    token, size, sid = w.HANDLE(), w.DWORD(), w.LPWSTR()
    if not adv.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        data = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, 1, data, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not adv.ConvertSidToStringSidW(ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.byref(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return sid.value
        finally:
            kernel.LocalFree(sid)
    finally:
        kernel.CloseHandle(token)


@contextmanager
def windows_descriptor(directory):
    from ctypes import wintypes as w
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    inherit = 'OICI' if directory else ''
    sddl = 'D:P' + ''.join(f'(A;{inherit};FA;;;{sid})' for sid in (windows_identity(), 'SY', 'BA'))
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield descriptor
    finally:
        kernel.LocalFree(descriptor)


def windows_owner(path):
    from ctypes import wintypes as w
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    pointer = ctypes.POINTER(ctypes.c_void_p)
    adv.GetNamedSecurityInfoW.argtypes = [w.LPCWSTR, ctypes.c_int, w.DWORD, pointer, pointer, pointer, pointer, pointer]
    adv.GetNamedSecurityInfoW.restype = w.DWORD
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    owner, descriptor, sid = ctypes.c_void_p(), ctypes.c_void_p(), w.LPWSTR()
    error = adv.GetNamedSecurityInfoW(str(Path(path).absolute()), 1, 1, ctypes.byref(owner), None, None, None, ctypes.byref(descriptor))
    if error:
        raise ctypes.WinError(error)
    try:
        if not owner or not adv.ConvertSidToStringSidW(owner, ctypes.byref(sid)):
            raise ValueError('파일 소유자를 확인할 수 없습니다.')
        return sid.value
    finally:
        kernel.LocalFree(sid)
        kernel.LocalFree(descriptor)


def protect(path):
    """Replace, rather than extend, the DACL. Refuse all Windows reparse points."""
    path = Path(path)
    if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
        raise ValueError('보호할 경로에 링크를 사용할 수 없습니다.')
    if os.name != 'nt':
        path.chmod(0o700 if path.is_dir() else 0o600)
        return
    # An untrusted owner can undo a restrictive DACL; do not adopt their files.
    if windows_owner(path) not in {windows_identity(), 'S-1-5-18', 'S-1-5-32-544'}:
        raise ValueError(f'신뢰할 수 없는 파일 소유자입니다. 관리자 확인이 필요합니다: {path}')
    from ctypes import wintypes as w
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    adv.SetFileSecurityW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.c_void_p]
    with windows_descriptor(path.is_dir()) as descriptor:
        if not adv.SetFileSecurityW(str(path.absolute()), 0x80000004, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())


def private_directory(path):
    path = Path(path)
    if not path.exists():
        if not path.parent.exists():
            private_directory(path.parent)
        if os.name == 'nt':
            from ctypes import wintypes as w
            class SecurityAttributes(ctypes.Structure):
                _fields_ = [('length', w.DWORD), ('descriptor', ctypes.c_void_p), ('inherit', w.BOOL)]
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.CreateDirectoryW.argtypes = [w.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
            with windows_descriptor(True) as descriptor:
                attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
                if not kernel.CreateDirectoryW(str(path.absolute()), ctypes.byref(attributes)) and ctypes.get_last_error() != 183:
                    raise ctypes.WinError(ctypes.get_last_error())
        else:
            path.mkdir(mode=0o700, exist_ok=True)
    protect(path)
    return path


def protect_tree(path):
    path = Path(path)
    protect(path)
    if path.is_dir():
        for child in path.iterdir():
            protect_tree(child)


class OperatorAuth:
    COOKIE = 'installone_session'
    LIFETIME = 8 * 60 * 60

    def __init__(self, path):
        self.path = Path(path)
        self.sessions = {}
        self.lock = threading.Lock()

    def configure(self, password):
        if not isinstance(password, str) or not 12 <= len(password) <= 128:
            raise ValueError('비밀번호는 12~128자로 입력하세요.')
        private_directory(self.path.parent)
        salt = secrets.token_bytes(32)
        record = dict(salt=base64.b64encode(salt).decode(),
                      digest=hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600_000).hex())
        temporary = self.path.with_name('operator-' + secrets.token_hex(16) + '.tmp')
        with temporary.open('x', encoding='utf-8') as stream:
            protect(temporary)
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.path)
        with self.lock:
            self.sessions.clear()

    def login(self, password):
        if not self.path.is_file():
            return None
        revision = self.path.read_bytes()
        record = json.loads(revision)
        value = hashlib.pbkdf2_hmac('sha256', password.encode(), base64.b64decode(record['salt'], validate=True), 600_000).hex()
        if not hmac.compare_digest(value, record['digest']):
            return None
        session = secrets.token_urlsafe(32)
        with self.lock:
            if revision != self.path.read_bytes():
                return None
            self.sessions = {key: expiry for key, expiry in self.sessions.items() if expiry[0] > monotonic()}
            if len(self.sessions) >= 8:
                del self.sessions[next(iter(self.sessions))]
            self.sessions[session] = (monotonic() + self.LIFETIME, revision)
        return session

    def authenticated(self, session):
        with self.lock:
            expiry, revision = self.sessions.get(session, (0, None))
            if expiry <= monotonic() or not self.path.is_file() or revision != self.path.read_bytes():
                self.sessions.pop(session, None)
                return False
            return True

    def logout(self, session):
        with self.lock:
            self.sessions.pop(session, None)
