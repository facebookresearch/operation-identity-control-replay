# Copyright (c) Meta Platforms, Inc. and affiliates.
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""Replay the recorded operation identity guard controls counts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from collections.abc import Collection, Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, NoReturn

MANIFEST: str = "TREE.json"
INPUT: str = "checks.json"
REFERENCE: str = "reference.json"
FILES: tuple[str, ...] = (
    ".github/workflows/reader.yml",
    ".gitignore",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "DATA.md",
    "LICENSE",
    "NOTICE.md",
    "README.md",
    INPUT,
    REFERENCE,
    "replay.py",
    "tests/test_replay.py",
)
MAX_BYTES: int = 64 * 1024


def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def bad_constant(text: str) -> NoReturn:
    raise ValueError(f"invalid JSON constant: {text}")


def decode(blob: bytes) -> Any:
    return json.loads(blob, object_pairs_hook=unique, parse_constant=bad_constant)


def digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


@contextmanager
def directory(name: str, parent: int | None = None) -> Generator[int, None, None]:
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def read_file(parent: int, name: str) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or stat.S_IMODE(before.st_mode) != 0o644
            or before.st_nlink != 1
            or not 0 < before.st_size <= MAX_BYTES
        ):
            raise ValueError(f"invalid type, mode, link count, or size: {name}")
        data = stream.read(MAX_BYTES + 1)
        after = os.fstat(fd)
        if len(data) != before.st_size or after.st_ctime_ns != before.st_ctime_ns:
            raise ValueError(f"file changed during read: {name}")
        return data


def manifest_rows(blob: bytes) -> dict[str, tuple[int, str]]:
    obj = decode(blob)
    if (
        not isinstance(obj, dict)
        or set(obj) != {"schema", "files"}
        or type(obj["schema"]) is not int
        or obj["schema"] != 1
        or not isinstance(obj["files"], list)
    ):
        raise ValueError("invalid manifest schema")
    result = {}
    for row in obj["files"]:
        if not isinstance(row, dict) or set(row) != {"path", "bytes", "sha256"}:
            raise ValueError("invalid manifest row")
        name, length, sha = row["path"], row["bytes"], row["sha256"]
        if (
            not isinstance(name, str)
            or name not in FILES
            or name in result
            or type(length) is not int
            or not 0 < length <= MAX_BYTES
            or not isinstance(sha, str)
            or re.fullmatch(r"[a-f0-9]{64}", sha) is None
        ):
            raise ValueError("invalid or duplicate manifest member")
        result[name] = length, sha
    if list(result) != sorted(FILES):
        raise ValueError("manifest membership or order differs")
    return result


def checked(parent: int, name: str, expected: tuple[int, str]) -> bytes:
    blob = read_file(parent, name)
    if (len(blob), digest(blob)) != expected:
        raise ValueError(f"manifest mismatch: {name}")
    return blob


def scan(fd: int, inventory: dict[str, tuple[int, str]]) -> dict[str, bytes]:
    flat = {name for name in inventory if "/" not in name}
    directories = {".github", "tests"}
    if set(os.listdir(fd)) != flat | {MANIFEST} | directories:
        raise ValueError("missing or undeclared reader member")
    found = {name: checked(fd, name, inventory[name]) for name in sorted(flat)}
    with directory(".github", fd) as gh:
        if set(os.listdir(gh)) != {"workflows"}:
            raise ValueError("unexpected workflow directory")
        with directory("workflows", gh) as workflow:
            if set(os.listdir(workflow)) != {"reader.yml"}:
                raise ValueError("unexpected workflow member")
            member = ".github/workflows/reader.yml"
            found[member] = checked(workflow, "reader.yml", inventory[member])
    with directory("tests", fd) as tests:
        if set(os.listdir(tests)) != {"test_replay.py"}:
            raise ValueError("unexpected test member")
        member = "tests/test_replay.py"
        found[member] = checked(tests, "test_replay.py", inventory[member])
    return found


def snapshot(root: Path, pin: str) -> tuple[bytes, dict[str, bytes]]:
    if ".." in root.parts:
        raise ValueError("parent traversal in reader path")
    absolute = root.absolute()
    with ExitStack() as stack:
        fd = stack.enter_context(directory(absolute.anchor))
        for part in absolute.parts[1:]:
            fd = stack.enter_context(directory(part, fd))
        blob = read_file(fd, MANIFEST)
        if digest(blob) != pin:
            raise ValueError("reader differs from trusted manifest pin")
        return blob, scan(fd, manifest_rows(blob))


def nonnegative(value: object) -> int:
    if type(value) is not int or not 0 <= value <= 100_000:
        raise ValueError("invalid recorded count")
    return value


def checked_counts(obj: object, categories: set[str]) -> dict[str, int]:
    if not isinstance(obj, dict) or set(obj) != categories:
        raise ValueError("unexpected or missing outcome category")
    return {category: nonnegative(obj[category]) for category in categories}


def checked_groups(
    obj: object,
    key: str,
    expected: tuple[str, ...],
    row_fields: set[str],
    extra_keys: Collection[str] = (),
) -> dict[str, dict[str, object]]:
    if (
        not isinstance(obj, dict)
        or set(obj) != {"schema", key, *extra_keys}
        or type(obj["schema"]) is not int
        or obj["schema"] != 1
        or not isinstance(obj[key], list)
    ):
        raise ValueError("invalid observation schema")
    groups = {}
    for row in obj[key]:
        if not isinstance(row, dict) or set(row) != {"id", *row_fields}:
            raise ValueError("invalid observation group")
        group_id = row["id"]
        if (
            not isinstance(group_id, str)
            or group_id not in expected
            or group_id in groups
        ):
            raise ValueError("unexpected or duplicate group ID")
        groups[group_id] = row
    if tuple(groups) != expected:
        raise ValueError("missing or out-of-order group ID")
    return groups


def recount(blob: bytes) -> dict[str, dict[str, int]]:
    obj = decode(blob)
    axes = {
        "neutral": {"exact", "omitted"},
        "repeat": {"duplicate", "exact", "suppressed"},
        "retry": {"exact", "unresolved"},
        "revise": {"exact", "exact_comp", "stale"},
    }
    groups = checked_groups(
        obj, "groups", tuple(axes), {"episodes", "count_by_outcome"}
    )
    result = {}
    for group, row in groups.items():
        counts = checked_counts(row["count_by_outcome"], axes[group])
        total = nonnegative(row["episodes"])
        if total == 0 or sum(counts.values()) != total:
            raise ValueError("outcome counts do not partition the episode denominator")
        correct = counts["exact"] + counts.get("exact_comp", 0)
        result[f"{group}_correct"] = {"count": correct, "denominator": total}
        if group == "repeat":
            result["repeat_suppressed"] = {
                "count": counts["suppressed"],
                "denominator": total,
            }
    return result


def run(root: Path, pin: str, action: str) -> dict[str, object]:
    _, files = snapshot(root, pin)
    report: dict[str, object] = {"files": len(files) + 1, "manifest_sha256": pin}
    if action == "replay":
        observed = recount(files[INPUT])
        if json.dumps(observed, sort_keys=True) != json.dumps(
            decode(files[REFERENCE]), sort_keys=True
        ):
            raise ValueError("recounted outcomes differ from frozen reference")
        report["outcomes"] = observed
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "replay"))
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    try:
        result = run(
            Path(__file__).absolute().parent, args.manifest_sha256, args.action
        )
    except (OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
