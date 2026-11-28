from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).parents[2]


def module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_types_complete", ROOT / "tools/contracts/generate_types.py")
    assert spec is not None and spec.loader is not None
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def test_generator_supports_defs_refs_unions_literals_null_objects_and_arrays(tmp_path: Path) -> None:
    schema_dir = tmp_path / "schemas"
    python_dir = tmp_path / "python"
    ts_dir = tmp_path / "typescript"
    schema_dir.mkdir()
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://example.invalid/complete.schema.json",
        "title": "Complete",
        "type": "object",
        "additionalProperties": False,
        "required": ["kind", "nested", "maybe", "items", "choice"],
        "properties": {
            "kind": {"const": "complete"},
            "nested": {"$ref": "#/$defs/Nested"},
            "maybe": {"type": ["string", "null"]},
            "items": {"type": "array", "items": {"$ref": "#/$defs/Nested"}},
            "choice": {"oneOf": [{"const": "a"}, {"type": "integer"}]},
            "mode": {"enum": ["x", "y"]},
        },
        "$defs": {
            "Nested": {
                "type": "object", "additionalProperties": False, "required": ["flag"],
                "properties": {"flag": {"type": "boolean"}, "labels": {"type": "array", "items": {"type": "string"}}},
            }
        },
    }
    (schema_dir / "complete.schema.json").write_text(json.dumps(schema), encoding="utf-8")
    generator = module()
    generator.generate(schema_dir, python_dir)
    generator.generate_typescript(schema_dir, ts_dir)
    py = (python_dir / "complete.py").read_text(encoding="utf-8")
    ts = (ts_dir / "complete.ts").read_text(encoding="utf-8")
    assert "class Nested(TypedDict):" in py
    assert "nested: Nested" in py
    assert "maybe: str | None" in py
    assert "items: list[Nested]" in py
    assert "choice: Literal['a'] | int" in py
    assert "mode: NotRequired[Literal['x', 'y']]" in py
    assert "export interface Nested" in ts
    assert 'nested: Nested;' in ts
    assert 'maybe: string | null;' in ts
    assert 'items: Nested[];' in ts
    assert 'choice: "a" | number;' in ts
    assert 'mode?: "x" | "y";' in ts


def test_cli_generates_python_and_typescript_and_is_stable(tmp_path: Path) -> None:
    python_dir = tmp_path / "python"
    ts_dir = tmp_path / "typescript"
    command = [
        sys.executable, "tools/contracts/generate_types.py", "--schema-dir", "contracts",
        "--python-output-dir", str(python_dir), "--typescript-output-dir", str(ts_dir),
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    first = {path.relative_to(tmp_path): path.read_bytes() for path in sorted(tmp_path.rglob("*")) if path.is_file()}
    subprocess.run(command, cwd=ROOT, check=True)
    second = {path.relative_to(tmp_path): path.read_bytes() for path in sorted(tmp_path.rglob("*")) if path.is_file()}
    assert first == second
    assert len(list(python_dir.glob("*.py"))) == 12
    assert len(list(ts_dir.glob("*.ts"))) == 12
