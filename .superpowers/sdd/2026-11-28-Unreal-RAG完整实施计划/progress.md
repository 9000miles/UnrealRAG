# SDD ledger — plan: D:/Github/Unreal-RAG/docs/superpowers/plans/2026-11-28-Unreal-RAG完整实施计划.md

Execution constraints: main-only single writer; user explicitly approved implementation; no reuse of D:/Github/UE58-RAG; TDD for every production behavior.
Pre-flight shared interfaces: Tasks 1→2/3 provide Python/Node/test/tooling roots; 2→3 provides canonical JSON/schema registry; 3→4+ provides closed schemas/error mapping; 4→23/40 provides identity and contract ID algorithms; 5→6/7 provides project identity; 7/8→17-22 provides owner/recovery policy; 9-16→17-23 provides text/asset documents and relationships; 17-22→23-29 provides generation lifecycle; 23/26→30-37 provides storage/retrieval prerequisites; 30A→30-38 provides frozen runtime limits; 39→40 freezes quality parameters; 40→41 requires rebuild/reseal before E2E. No conflicts found beyond those already resolved in the approved plan.
Ruling: 将计划任务标题的“任务”机械改为执行器要求的英文 `Task`，标题正文和任务内容不变 — executing-plans 的 task-start 只识别英文 Task，否则无法生成可追踪 brief — 若错会只影响文档展示，不改变实现契约。
Task 1: fix round 1/5 (5 addressed, 0 open — provenance、schema、docs、pnpm、uv 门禁；commits c7b80b6..466e3c8)
Task 1: complete (commits b398387..466e3c8, review clean)
Task 2: fix round 1/5 (3 addressed, 2 open — 递归 const 类型语义、lone-surrogate 对象键；commits fa64cbf..f789c7f)
Task 2: fix round 2/5 (2 addressed, 0 open — 递归 JSON 相等与键预校验；commits f789c7f..e640f2d)
Task 2: complete (commits 466e3c8..e640f2d, review clean)
Task 3: fix round 4/5 (6 addressed, 0 open — EvidenceRequirements benchmark 语义、完整 relationship authority、真实 TS/Python root/$ref/format 闭环、production preview dispatcher；commit 50fc71f)
Task 3: fix round 5/5 (2 addressed, 0 open — relationship 重复 endpoint 稳定拒绝、12 roots 逐对象/union/conditional/constraint 完整人工 schema authority；commit 6150d2e)
Task 3: user-approved targeted fix beyond round 5 (final review唯一 Important — 18/18 conditional 完整 then/else authority + 删除/弱化分支 mutation gate；commit 与本条 ledger 同次提交)
Task 4: complete (engine/source identity; five closed baseline_unfrozen contracts; deep-immutable retrieval/relationship IDs and wire projections; 151 Python tests pass, Ruff and mypy clean; Node 22.23.5 contracts pass; final independent review clean)
Task 5: complete (commits cbcef2f..2891946, tests: uv run pytest tests/project/test_detect.py tests/project/test_project_identity.py -q → 10 passed, 2 skipped in 0.25s)
Task 6: complete (full candidate YAML; fail-closed glob/path policy; locked atomic preview/apply; 192 Python tests pass, Ruff/mypy/Node 22 contracts clean; final independent review clean)
Task 7: complete (Windows non-sharing Owner handle; post-open root/lock identity gate; transactional fencing epoch with atomic fresh bootstrap, authoritative CHECK probes, checkpoint/reopen verification; 204 Python tests pass, 5 skipped; Ruff/mypy clean; final independent review clean)
Task 8: complete (closed recovery snapshot and state matrix; recovering media whitelist; pointer crash recovery; complete repair-state digest and readable-original backup contract; HMAC-bound preview receipt; exact active Windows Owner lock authority; 229 Python tests pass, 5 skipped; Ruff/mypy/Node 22 contracts clean; final independent review clean)
Task 9: complete (Windows handle-bound safe enumeration/read; root and file TOCTOU/reparse/containment/volume/file-ID gates; hard-link dedupe; UTF-8/UTF-16 BOM decoding, LF canonicalization and line map; 241 Python tests pass, 6 skipped; Ruff/mypy clean; final independent review clean)
Task 10: complete (tree-sitter C/C++/C#/TS/JS/HTML/CSS parsers; strict Vue SFC regions with source line preservation; structured config parsers; explicit bounded fallback for AngelScript/SCSS; canonical paths; frozen parser contract ID 3bc8699b0bc9ad46a2ff1ed09d961fad7c15d70019d5359babc66fb7d5681470; 314 Python tests pass, 6 skipped; Ruff/mypy/Node 22 contracts clean; final independent review clean)
