"""The little of libsodium the vault needs, through ctypes.

No cryptography is written here: Argon2id turns a password into a key, and
XChaCha20-Poly1305 seals bytes so they can't be read or changed without it.
"""

import ctypes
import os

from .model import KeysError

KEY = 32
SALT = 16
NONCE = 24  # long enough to pick at random, every time
TAG = 16
ARGON2ID13 = 2

_lib = None


def lib():
    global _lib
    if _lib is None:
        # By name first: find_library starts ldconfig, and maybe a compiler.
        for name in ("libsodium.so.26", "libsodium.so.23", None):
            if name is None:
                from ctypes.util import find_library
                name = find_library("sodium")
            try:
                found = ctypes.CDLL(name) if name else None
            except OSError:
                continue
            if found is not None:
                break
        else:
            found = None
        if found is None or found.sodium_init() < 0:
            raise KeysError("libsodium is missing (install libsodium)")
        size, big = ctypes.c_size_t, ctypes.c_ulonglong
        data, length = ctypes.c_char_p, ctypes.POINTER(ctypes.c_ulonglong)
        found.crypto_pwhash.argtypes = [data, big, data, big, data, big, size, ctypes.c_int]
        for f in (found.crypto_aead_xchacha20poly1305_ietf_encrypt, found.crypto_aead_xchacha20poly1305_ietf_decrypt):
            f.restype = ctypes.c_int
        found.crypto_aead_xchacha20poly1305_ietf_encrypt.argtypes = \
            [data, length, data, big, data, big, data, data, data]
        found.crypto_aead_xchacha20poly1305_ietf_decrypt.argtypes = \
            [data, length, data, data, big, data, big, data, data]
        _lib = found
    return _lib


def stretch(password, salt, ops, mem):
    """A key from a password: Argon2id, `ops` passes over `mem` bytes."""
    if len(salt) != SALT:
        raise ValueError("salt")
    out = ctypes.create_string_buffer(KEY)
    if lib().crypto_pwhash(out, KEY, password, len(password), salt, ops, mem, ARGON2ID13) != 0:
        raise KeysError("not enough memory to check the password (it takes %d MB)" % (mem >> 20))
    return out.raw


def seal(key, plain, about, nonce=None):
    """(nonce, sealed). `about` isn't in it, but opening needs the same."""
    nonce = nonce or os.urandom(NONCE)
    if len(key) != KEY or len(nonce) != NONCE:
        raise ValueError("key or nonce")
    out = ctypes.create_string_buffer(len(plain) + TAG)
    if lib().crypto_aead_xchacha20poly1305_ietf_encrypt(
            out, None, plain, len(plain), about, len(about), None, nonce, key) != 0:
        raise KeysError("libsodium couldn't encrypt")
    return nonce, out.raw


def unseal(key, nonce, sealed, about):
    """What was sealed, or None: another key, or something was changed."""
    if len(key) != KEY or len(nonce) != NONCE or len(sealed) < TAG:
        return None
    out = ctypes.create_string_buffer(max(1, len(sealed) - TAG))
    if lib().crypto_aead_xchacha20poly1305_ietf_decrypt(
            out, None, None, sealed, len(sealed), about, len(about), nonce, key) != 0:
        return None
    return out.raw[:len(sealed) - TAG]
