from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_PROVENANCE = ("D:/Github/UE58-RAG", "UE58-RAG")
PROVENANCE_ROOTS = ("runtime", "packages", "tools", "contracts", "benchmarks", ".github")
PROVENANCE_ROOT_FILES = {
    ".gitmodules",
    "CMakeLists.txt",
    "Dockerfile",
    "Makefile",
    "package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "pyproject.toml",
    "uv.lock",
}
PROVENANCE_MANIFEST_PATTERNS = ("*manifest*.json", "*manifest*.toml", "*manifest*.yaml", "*manifest*.yml")
PROVENANCE_ALLOWLIST_PREFIXES = ("docs/design/",)
PROVENANCE_ALLOWLIST_FILES = {
    "docs/superpowers/plans/2026-11-28-Unreal-RAG完整实施计划.md",
}
MARKDOWN_LINK = re.compile(r"(?<!!)\[[^]]+\]\(([^)]+)\)")


def _git_tracked_files(root: Path) -> list[str]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return [item.decode("utf-8") for item in completed.stdout.split(b"\0") if item]


def _is_provenance_input(relative_path: str) -> bool:
    path = PurePosixPath(relative_path)
    if relative_path in PROVENANCE_ALLOWLIST_FILES or relative_path.startswith(
        PROVENANCE_ALLOWLIST_PREFIXES
    ):
        return False
    if path.name in PROVENANCE_ROOT_FILES:
        return True
    if path.parts and path.parts[0] in PROVENANCE_ROOTS:
        return True
    return any(path.match(pattern) for pattern in PROVENANCE_MANIFEST_PATTERNS)


def _provenance_violations(root: Path, tracked_files: list[str]) -> list[str]:
    violations: list[str] = []
    for relative_path in tracked_files:
        if not _is_provenance_input(relative_path):
            continue
        path = root / relative_path
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if any(marker in text for marker in FORBIDDEN_PROVENANCE):
            violations.append(relative_path)
    return violations


def _missing_markdown_links(root: Path, markdown_files: list[str]) -> list[str]:
    missing: list[str] = []
    for relative_path in markdown_files:
        source = root / relative_path
        text = source.read_text(encoding="utf-8")
        for raw_target in MARKDOWN_LINK.findall(text):
            target = raw_target.split("#", 1)[0]
            if not target or "://" in target or target.startswith(("mailto:", "#")):
                continue
            resolved = source.parent / target
            if not resolved.exists():
                missing.append(f"{relative_path} -> {raw_target}")
    return missing


def test_required_monorepo_layout_exists() -> None:
    required = [
        "package.json",
        "pnpm-workspace.yaml",
        "pyproject.toml",
        "uv.lock",
        "packages/unreal-rag-mcp/package.json",
        "packages/unreal-rag-mcp/tsconfig.json",
        "runtime/unreal_rag/__init__.py",
        "tests/schemas/test_schema_entrypoint.py",
        ".github/workflows/ci.yml",
        ".editorconfig",
    ]
    missing = [item for item in required if not (ROOT / item).is_file()]
    assert missing == []


def test_runtime_versions_and_test_entrypoints_are_frozen() -> None:
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert package["packageManager"] == "pnpm@10.23.0"
    assert package["engines"]["node"] == ">=22 <23"
    assert package["scripts"]["check:schemas"] == "uv run pytest tests/schemas -q"
    assert package["scripts"]["check:docs"] == (
        "uv run pytest tests/test_repository_layout.py -q -k markdown"
    )
    assert 'requires-python = ">=3.12,<3.13"' in pyproject
    assert "version: 10.23.0" in ci
    assert "run: pnpm check:schemas" in ci
    assert "run: pnpm check:docs" in ci


def test_text_sources_are_utf8_lf() -> None:
    checked_suffixes = {".py", ".ts", ".json", ".yaml", ".yml", ".toml", ".md"}
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in checked_suffixes:
            continue
        if any(
            part in {".git", ".superpowers", ".venv", "node_modules"}
            for part in path.parts
        ):
            continue
        raw = path.read_bytes()
        assert b"\r\n" not in raw, path
        raw.decode("utf-8")


def test_provenance_scan_rejects_forbidden_reference_in_each_input_class(tmp_path: Path) -> None:
    tracked = [
        "runtime/module.py",
        "package.json",
        ".github/workflows/ci.yml",
        "release/artifact-manifest.json",
        ".gitmodules",
    ]
    for relative_path in tracked:
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("source = D:/Github/UE58-RAG", encoding="utf-8")
    assert _provenance_violations(tmp_path, tracked) == tracked


def test_provenance_scan_explicitly_allows_policy_documents(tmp_path: Path) -> None:
    tracked = [
        "docs/design/产品目标与系统边界.md",
        "docs/superpowers/plans/2026-11-28-Unreal-RAG完整实施计划.md",
    ]
    for relative_path in tracked:
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("禁止复用 UE58-RAG", encoding="utf-8")
    assert _provenance_violations(tmp_path, tracked) == []


def test_versioned_provenance_inputs_do_not_reference_old_repository() -> None:
    assert _provenance_violations(ROOT, _git_tracked_files(ROOT)) == []


def test_markdown_relative_links_resolve() -> None:
    markdown_files = [path for path in _git_tracked_files(ROOT) if path.endswith(".md")]
    assert _missing_markdown_links(ROOT, markdown_files) == []


def test_markdown_link_checker_rejects_missing_target(tmp_path: Path) -> None:
    source = tmp_path / "docs" / "index.md"
    source.parent.mkdir(parents=True)
    source.write_text("[missing](missing.md)", encoding="utf-8")
    assert _missing_markdown_links(tmp_path, ["docs/index.md"]) == [
        "docs/index.md -> missing.md"
    ]
