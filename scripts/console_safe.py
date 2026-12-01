"""
console_safe.py — imported first by every script so output never crashes on Windows.

On Windows, when output is redirected or captured and Python is not in UTF-8 mode, stdout
uses the ANSI code page (e.g. cp1252), and printing a character such as an arrow or an emoji
raises UnicodeEncodeError. The workspace terminals set PYTHONUTF8=1 (.vscode/settings.json),
which avoids this; this module is the safety net when they don't: characters the console
can't show are replaced instead of crashing the script.
"""

import sys


def _make_safe() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            enc = (stream.encoding or "").lower().replace("-", "").replace("_", "")
            if enc not in ("utf8", "utf8sig"):
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):   # replaced or closed streams
            pass


_make_safe()
