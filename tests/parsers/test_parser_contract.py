from __future__ import annotations

from unreal_rag.contracts.baseline import ParserContract, ensure_generation_publishable
from unreal_rag.parsers.base import ParseRequest
from unreal_rag.parsers.registry import EXTENSION_LANGUAGE, ParserRegistry


def test_task10_parser_contract_is_frozen_and_publishable() -> None:
    contract = ParserContract.v1()
    raw = contract.to_mapping()

    assert contract.status == "frozen"
    assert contract.publishable is True
    assert contract.contract_id == contract.compute_id()
    assert raw["implementation_version"] == "parser-runtime-v1"
    assert raw["options"]["grammars"]["cpp"] == {
        "library": "tree-sitter-cpp",
        "version": "0.23.4",
        "runtime": "tree-sitter==0.27.0",
    }
    assert raw["options"]["fallback_policy"]["relationships"] == "forbidden"
    assert raw["options"]["extension_mapping"][".as"]["parser"] == "bounded-text-fallback"
    ensure_generation_publishable([contract])


def test_parser_contract_option_change_produces_new_id() -> None:
    contract = ParserContract.v1()
    raw = contract.to_mapping()
    raw["options"]["fallback_policy"]["max_lines_per_node"] += 1
    changed_id = ParserContract.compute_id_for(raw)

    assert changed_id != contract.contract_id




def test_parser_contract_has_stable_formal_id() -> None:
    assert ParserContract.v1().contract_id == "3bc8699b0bc9ad46a2ff1ed09d961fad7c15d70019d5359babc66fb7d5681470"


def test_frozen_extension_mapping_matches_registry_and_runtime() -> None:
    mapping = ParserContract.v1().to_mapping()["options"]["extension_mapping"]
    assert set(mapping) == set(EXTENSION_LANGUAGE)
    samples = {
        "cpp": "int value;\n",
        "c": "int value;\n",
        "angelscript": "class Value {}\n",
        "csharp": "class Value {}\n",
        "typescript": "export const value = 1;\n",
        "tsx": "export const Value = () => <div />;\n",
        "javascript": "export const value = 1;\n",
        "vue": "<template><div></div></template>\n",
        "html": "<div></div>\n",
        "css": ".x { color: red; }\n",
        "scss": "$x: red;\n",
        "ini": "[Core]\nValue=1\n",
        "json": '{"value": 1}\n',
        "yaml": "value: 1\n",
        "toml": "value = 1\n",
        "xml": "<root></root>\n",
        "markdown": "# Value\n",
        "text": "value\n",
        "rst": "Value\n=====\n",
        "powershell": "Write-Output value\n",
        "batch": "echo value\n",
    }
    for extension, language in EXTENSION_LANGUAGE.items():
        result = ParserRegistry.v1().parse(ParseRequest(f"sample{extension}", samples[language]))
        assert mapping[extension]["language"] == language
        assert result.language == language
        assert result.parser == mapping[extension]["parser"]
        assert result.fallback is (mapping[extension]["failure"] == "always")
