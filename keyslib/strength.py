"""Is a new password hard enough to guess?

The file it protects can be copied and guessed at in private, so nothing but
the password slows that down. NIST and ANSSI ask for 15 characters when a
password stands alone, and that known ones be refused. This knows the most obvious
kinds, not every password that ever leaked. No rule about
capitals or symbols, which only make people type Password1!.

Model.js has the same rules, to show them while one is typed in the window:
tests/passwords.json holds both to the same answers.
"""

import unicodedata

from .model import KeysError

LENGTH = 15
PIECES = 10
# Each counts as one character, however long. So does a stretch of a row
# (either way), or of what was typed before.
WORDS = ("password", "passphrase", "motdepasse", "passwort", "contraseña", "iloveyou", "letmein", "welcome",
         "bienvenue", "sunshine", "princess", "football", "baseball", "superman", "batman", "dragon", "monkey",
         "master", "shadow", "michael", "trustno1", "secret", "changeme", "administrator", "admin", "login",
         "user", "test", "omarchy", "linux", "apikeys", "keys", "p@ssw0rd", "passw0rd", "thisis", "christopher",
         "alexander", "jennifer", "jessica")
ROWS = ("abcdefghijklmnopqrstuvwxyz", "01234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm", "azertyuiop",
        "qsdfghjklm", "wxcvbn", "qwertzuiop", "yxcvbnm", "1qaz2wsx3edc4rfv5tgb6yhn7ujm", "!@#$%^&*()",
        "1q2w3e4r5t6y7u8i9o0p", "q1w2e3r4t5y6u7i8o9p0", "1a2b3c4d5e6f7g8h9i0j", "a1b2c3d4e5f6g7h8i9j0", "147258369",
        "789456123")
# Long, and in every list of guesses.
FAMOUS = ("correcthorsebatterystaple", "tobeornottobethatisthequestion", "thequickbrownfoxjumpsoverthelazydog",
          "thequickbrownfox", "loremipsumdolorsitamet", "maytheforcebewithyou")
ALL_ROWS = ROWS + tuple(row[::-1] for row in ROWS)


def _stretch(text, i):
    """How many characters from `i` on are as good as one."""
    longest = max([len(w) for w in WORDS if text.startswith(w, i)] or [1])
    n = 1
    while i + n < len(text) and text[i + n] == text[i]:
        n += 1
    longest = max(longest, n)
    n = 3
    while i + n <= len(text) and (text.index(text[i:i + n]) < i or any(text[i:i + n] in row for row in ALL_ROWS)):
        longest = max(longest, n)
        n += 1
    return longest


def pieces(password):
    text = password.lower()
    once = "".join(c for i, c in enumerate(text) if text[i - 1:i] != c)  # 112233 is 123
    return min(_count(text), _count(once))


def _count(text):
    i, count = 0, 0
    while i < len(text):
        i += _stretch(text, i)
        count += 1
    return count


def weakness(password):
    """"short", "easy", or "" when it will do."""
    password = unicodedata.normalize("NFC", password)
    if len(password) < LENGTH:
        return "short"
    bare = "".join(c for c in password.lower() if "a" <= c <= "z")
    return "easy" if bare in FAMOUS or pieces(password[:256]) < PIECES else ""


class Weak(KeysError):
    pass


def refuse_weak(password):
    why = weakness(password)
    if password and why:
        raise Weak({
            "short": "too short: use %d characters or more. Four or five words that have nothing to do with "
                     "each other are easy to remember, and hard to guess" % LENGTH,
            "easy": "too easy to guess: it's mostly common words, repeats, or keys in a row"}[why])
