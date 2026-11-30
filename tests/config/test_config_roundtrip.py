from __future__ import annotations

from pathlib import Path

import pytest
from unreal_rag.config.model import DEFAULT_CONFIG, ProjectConfig, parse_candidate_yaml
from unreal_rag.config.service import ConfigService


def test_default_config_yaml_roundtrip_is_canonical() -> None:
    rendered = DEFAULT_CONFIG.to_yaml()
    reparsed = parse_candidate_yaml(rendered)
    assert reparsed == DEFAULT_CONFIG
    assert reparsed.to_yaml() == rendered


def test_unknown_fields_are_rejected() -> None:
    candidate = DEFAULT_CONFIG.to_yaml() + "unknown: true\\n"
    with pytest.raises(ValueError, match="unknown config field: unknown"):
        parse_candidate_yaml(candidate)


def test_partial_candidate_is_rejected() -> None:
    with pytest.raises(ValueError, match="complete candidate"):
        parse_candidate_yaml("schema_version: 1\\n")


def test_duplicate_yaml_keys_are_rejected_at_every_level() -> None:
    duplicate_root = DEFAULT_CONFIG.to_yaml() + "schema_version: 1\n"
    with pytest.raises(ValueError, match="candidate YAML is invalid"):
        parse_candidate_yaml(duplicate_root)

    duplicate_nested = DEFAULT_CONFIG.to_yaml().replace(
        "  max_file_bytes: 4194304\n",
        "  max_file_bytes: 4194304\n  max_file_bytes: 8\n",
    )
    with pytest.raises(ValueError, match="candidate YAML is invalid"):
        parse_candidate_yaml(duplicate_nested)


def test_unsupported_glob_is_rejected_while_parsing_candidate() -> None:
    for pattern in (
        "Source/{Public,Private}/**",
        "../outside/**",
        "C:/outside/**",
        r"Source\\Private\\**",
        "Source/[Pp]rivate/**",
        "Source/***.cpp",
    ):
        candidate = DEFAULT_CONFIG.to_mapping()
        candidate["include"] = [pattern]
        with pytest.raises(ValueError, match="unsupported glob pattern"):
            ProjectConfig.from_mapping(candidate)


def test_forbidden_machine_specific_fields_are_rejected() -> None:
    candidate = DEFAULT_CONFIG.to_mapping()
    candidate["center_url"] = "http://127.0.0.1:8010"
    with pytest.raises(ValueError, match="unknown config field: center_url"):
        ProjectConfig.from_mapping(candidate)


def test_missing_config_only_returns_template(tmp_path: Path) -> None:
    service = ConfigService(tmp_path)
    read = service.read()
    assert read.state == "missing"
    assert read.config is None
    assert read.diagnostics == ("PROJECT_CONFIG_MISSING",)
    assert read.template_yaml == DEFAULT_CONFIG.to_yaml()
    assert not (tmp_path / ".rag" / ".unreal-rag.yaml").exists()
