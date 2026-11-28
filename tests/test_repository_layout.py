from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_required_monorepo_layout_exists() -> None:
    required = [
        "package.json",
        "pnpm-workspace.yaml",
        "pyproject.toml",
        "uv.lock",
        "packages/unreal-rag-mcp/package.json",
        "packages/unreal-rag-mcp/tsconfig.json",
        "runtime/unreal_rag/__init__.py",
        ".github/workflows/ci.yml",
        ".editorconfig",
    ]
    missing = [item for item in required if not (ROOT / item).is_file()]
    assert missing == []


def test_runtime_versions_and_test_entrypoints_are_frozen() -> None:
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert package["packageManager"].startswith("pnpm@")
    assert package["engines"]["node"] == ">=22 <23"
    assert set(package["scripts"]) >= {"test", "lint", "typecheck", "check:schemas", "check:docs"}
    assert 'requires-python = ">=3.12,<3.13"' in pyproject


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


def test_provenance_scan_targets_implementation_not_policy_docs() -> None:
    forbidden = ("D:/Github/UE58-RAG", "UE58-RAG")
    implementation_roots = ["runtime", "packages", "tools", "contracts", "benchmarks"]
    violations: list[str] = []
    for name in implementation_roots:
        root = ROOT / name
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or any(
                part in {"node_modules", "dist", "build"} for part in path.parts
            ):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if any(marker in text for marker in forbidden):
                violations.append(path.relative_to(ROOT).as_posix())
    assert violations == []
    assert "UE58-RAG" in (ROOT / "docs/design/产品目标与系统边界.md").read_text(encoding="utf-8")
