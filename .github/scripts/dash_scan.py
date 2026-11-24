#!/usr/bin/env python3
"""Byte scan every tracked file for the forbidden dash characters U+2014 and
U+2013. Exits 0 when the tree is clean; otherwise exits 1 with one line per
hit (path:line: character label). Uses git ls-files -z so exactly the tracked
surface is scanned (untracked scratch files cannot fail the scan), reads
bytes without decoding, and counts lines by byte offsets so binary blobs
report the exact offending line.
"""
from __future__ import annotations

import subprocess
import sys

FORBIDDEN = {
    b"\xe2\x80\x94": "U+2014 EM DASH",
    b"\xe2\x80\x93": "U+2013 EN DASH",
}


def tracked_files(git: str = "git") -> list:
    """Every path tracked by git in the current working directory."""
    out = subprocess.run([git, "ls-files", "-z"], check=True,
                         stdout=subprocess.PIPE).stdout
    return [entry.decode("utf-8", "surrogateescape")
            for entry in out.split(b"\x00") if entry]


def main(argv: list) -> int:
    hits: list = []
    try:
        names = tracked_files()
    except (OSError, subprocess.SubprocessError) as exc:
        print("dash scan: git ls-files failed: %s" % type(exc).__name__)
        return 2
    for name in names:
        try:
            with open(name, "rb") as handle:
                payload = handle.read()
        except OSError as exc:
            hits.append((name, 0, "unreadable: " + type(exc).__name__))
            continue
        for index, line in enumerate(payload.split(b"\n"), start=1):
            for needle, label in FORBIDDEN.items():
                if needle in line:
                    hits.append((name, index, label))
    for name, line, label in hits:
        print("%s:%d: %s" % (name, line, label))
    if hits:
        print("dash scan: %d forbidden dash hits" % len(hits))
        return 1
    print("dash scan: clean (no U+2014 or U+2013 bytes in tracked files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
