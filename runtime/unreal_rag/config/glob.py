from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MANDATORY_EXCLUDED_DIRS = frozenset(
    {".git", ".rag/unreal-rag", "binaries", "intermediate", "saved", "deriveddatacache", "node_modules"}
)


def _normalise_relative(path: str) -> str:
    value = path.replace("\\", "/").strip("/")
    pure = PurePosixPath(value)
    if not value or pure.is_absolute() or ".." in pure.parts or ":" in value:
        raise ValueError("path must be project-relative")
    return pure.as_posix()


def _segment_regex(segment: str) -> str:
    result = ""
    for char in segment:
        if char == "*":
            result += "[^/]*"
        elif char == "?":
            result += "[^/]"
        else:
            result += re.escape(char)
    return result


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    if not isinstance(pattern, str) or not pattern:
        raise ValueError("unsupported glob pattern")
    anchored = pattern.startswith("/")
    raw = pattern[1:] if anchored else pattern
    if (
        not raw
        or "\\" in raw
        or ":" in raw
        or any(char in raw for char in "!{}[]")
        or ".." in PurePosixPath(raw).parts
    ):
        raise ValueError("unsupported glob pattern")
    parts = raw.strip("/").split("/")
    if any("**" in part and part != "**" for part in parts):
        raise ValueError("unsupported glob pattern")
    body = ""
    for index, part in enumerate(parts):
        if part == "**":
            body += "(?:[^/]+/)*" if index < len(parts) - 1 else ".*"
        else:
            body += _segment_regex(part)
            if index < len(parts) - 1:
                body += "/"
    if anchored or "/" in raw:
        expression = f"^{body}$"
    else:
        expression = f"(?:^|.*/){body}$"
    return re.compile(expression, re.IGNORECASE)


def validate_glob_pattern(pattern: str) -> None:
    _pattern_regex(pattern)


def gitignore_match(pattern: str, path: str) -> bool:
    relative = _normalise_relative(path)
    return _pattern_regex(pattern).fullmatch(relative) is not None or _pattern_regex(pattern).match(relative) is not None


def _mandatory_excluded(path: str) -> bool:
    lowered = path.casefold()
    parts = lowered.split("/")
    if any(part in {".git", "binaries", "intermediate", "saved", "deriveddatacache", "node_modules"} for part in parts):
        return True
    return len(parts) >= 2 and parts[0] == ".rag" and parts[1] == "unreal-rag"


@dataclass(frozen=True, slots=True)
class PathPolicy:
    include: tuple[str, ...]
    exclude: tuple[str, ...]

    def accepts(self, relative_path: str) -> bool:
        relative = _normalise_relative(relative_path)
        if _mandatory_excluded(relative):
            return False
        included = any(gitignore_match(pattern, relative) for pattern in self.include)
        excluded = any(gitignore_match(pattern, relative) for pattern in self.exclude)
        return included and not excluded

    def accepts_path(self, root: Path, candidate: Path, *, is_reparse: bool = False) -> bool:
        if root.is_symlink() or root.is_junction():
            return False
        if is_reparse or candidate.is_symlink() or candidate.is_junction():
            return False
        resolved_root = root.resolve(strict=False)
        try:
            relative_input = candidate.relative_to(root)
        except ValueError:
            return False
        cursor = root
        for part in relative_input.parts:
            cursor = cursor / part
            if cursor.is_symlink() or cursor.is_junction():
                return False
        resolved_candidate = candidate.resolve(strict=False)
        try:
            relative = resolved_candidate.relative_to(resolved_root)
        except ValueError:
            return False
        return self.accepts(relative.as_posix())
