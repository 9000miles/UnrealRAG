"""P2-T2：OS 级构建独占锁（T2-04 / T2-37）+ 崩溃注入夹具。

依据：02 §3（`lock` 条目，文件内容仅诊断、锁正确性完全由 OS 提供）；
03 §3 步骤 1 与其「锁」要点（`LockFileEx` 独占字节范围锁、持有到步骤 7、
进程死亡 OS 自动释放、不存在校验 PID 后接管的代码路径）；05 §7
（`BUILD_IN_PROGRESS` → `retryable=false`，`details` 键只有
`holder_pid`/`holder_started_at`）；计划全局约束（破坏性测试只在测试专用目录）。

纪律：
- 子进程真实用 `python/.venv/Scripts/python.exe` 启动，绝不用 `pytest.skip` 抹红。
- 子进程 → 父进程通信用 stdout 上的 `RESULT <一行 JSON>`，不回显绝对路径；
  断言消息同样不出现绝对路径（01「不出本机」）。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# crash_runner 夹具装载（按文件路径加载，避免依赖 sys.path 技巧）
# --------------------------------------------------------------------------

_FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def _load_crash_runner():
    path = _FIXTURES_DIR / "crash_runner.py"
    spec = importlib.util.spec_from_file_location("crash_runner", path)
    assert spec is not None and spec.loader is not None, "crash_runner 夹具文件缺失"
    module = importlib.util.module_from_spec(spec)
    # dataclasses 解析字符串注解需要模块在 sys.modules 中（标准加载模式）
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


crash_runner = _load_crash_runner()


# --------------------------------------------------------------------------
# crash_runner 夹具自身的最小用例：检查点必须硬退出（不跑 atexit/finally）
# --------------------------------------------------------------------------

_CHILD_HARD_EXIT = '''\
import atexit
import json
import os

from crash_runner import checkpoint


def _atexit_ran() -> None:
    print("ATEXIT-RAN")


atexit.register(_atexit_ran)

print("RESULT " + json.dumps({"pid": os.getpid()}))
try:
    checkpoint("boom")
finally:
    print("FINALLY-RAN")
print("DONE")
'''


def test_crash_runner_checkpoint_hard_exits(tmp_path: Path) -> None:
    """T2 前置：夹具在指定检查点 os._exit(9)，atexit/finally 均不执行。"""
    script = tmp_path / "child_hard_exit.py"
    script.write_text(_CHILD_HARD_EXIT, encoding="utf-8")

    result = crash_runner.run_child(script, checkpoint="boom")

    assert result.returncode == crash_runner.CRASH_EXIT_CODE == 9
    payload = result.json_payload()
    assert payload["pid"] > 0
    # 硬退出证据：清理钩子与正常结束标记都不得出现
    assert "ATEXIT-RAN" not in result.stdout
    assert "FINALLY-RAN" not in result.stdout
    assert "DONE" not in result.stdout


def test_crash_runner_without_checkpoint_runs_to_completion(tmp_path: Path) -> None:
    """未注入崩溃时子进程正常走完：退出码 0、DONE 出现、atexit 执行。"""
    script = tmp_path / "child_clean.py"
    script.write_text(_CHILD_HARD_EXIT, encoding="utf-8")

    result = crash_runner.run_child(script, checkpoint=None)

    assert result.returncode == 0
    assert "DONE" in result.stdout
    assert "ATEXIT-RAN" in result.stdout
