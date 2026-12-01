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
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx import lock
from unreal_rag.store import layout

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


# --------------------------------------------------------------------------
# T2-04：第二进程取锁 → BUILD_IN_PROGRESS 且 details.holder_pid 为持有进程
# --------------------------------------------------------------------------

#: 子脚本：尝试取锁并经 RESULT 行回传结果（只回传 JSON，不打印路径）
_CHILD_TRY_ACQUIRE = '''\
import json
import os
import sys

from unreal_rag.contracts.errors import RagError
from unreal_rag.fsx.lock import acquire

project_root = sys.argv[1]
try:
    held = acquire(project_root)
except RagError as exc:
    body = exc.to_body()
    out = {"acquired": False, "code": body["code"], "retryable": body["retryable"], "details": body["details"]}
else:
    info = held.holder_info()
    out = {"acquired": True, "pid": os.getpid(), "started_at": info["started_at"]}
    held.release()
print("RESULT " + json.dumps(out, ensure_ascii=False))
'''


def test_lock_second_acquire_reports_pid(tmp_path: Path) -> None:
    """T2-04：父持锁 → 子进程取锁得 BUILD_IN_PROGRESS（holder_pid=父 pid、retryable=false）；
    同进程第二句柄同样失败（Ruling-2）；父释放后子进程取锁成功。"""
    root = str(tmp_path)
    script = tmp_path / "child_try_acquire.py"
    script.write_text(_CHILD_TRY_ACQUIRE, encoding="utf-8")

    held = lock.acquire(root)
    try:
        result = crash_runner.run_child(script, None, [root])
        assert result.returncode == 0, f"子进程异常退出：{result.stderr[:200]}"
        payload = result.json_payload()
        assert payload["acquired"] is False
        assert payload["code"] == "BUILD_IN_PROGRESS"
        assert payload["retryable"] is False
        assert payload["details"] == {
            "holder_pid": os.getpid(),
            "holder_started_at": held.holder_info()["started_at"],
        }

        # Ruling-2：锁按句柄而非进程——同进程第二个文件句柄取锁必须失败
        with pytest.raises(RagError) as excinfo:
            lock.acquire(root)
        err = excinfo.value
        assert err.code is ErrorCode.BUILD_IN_PROGRESS
        assert err.retryable is False
        assert err.details == {
            "holder_pid": os.getpid(),
            "holder_started_at": held.holder_info()["started_at"],
        }
        body = err.to_body()
        assert set(body) == {"code", "message", "retryable", "details"}
        assert "/" not in body["message"] and "\\" not in body["message"]
    finally:
        held.release()

    # 父进程 release() 后，同一子进程再取 → 成功
    result = crash_runner.run_child(script, None, [root])
    assert result.returncode == 0, f"子进程异常退出：{result.stderr[:200]}"
    payload = result.json_payload()
    assert payload["acquired"] is True
    assert payload["started_at"]


# --------------------------------------------------------------------------
# T2-37：持锁子进程硬退出（绕过 atexit/finally）→ OS 自动释放锁
# --------------------------------------------------------------------------

#: 子脚本：取锁成功后在检查点 os._exit；atexit/finally 只打印标记，绝不 release()
_CHILD_ACQUIRE_THEN_CRASH = '''\
import atexit
import json
import os
import sys

from crash_runner import checkpoint
from unreal_rag.fsx.lock import acquire


def _atexit_ran() -> None:
    print("ATEXIT-RAN")


atexit.register(_atexit_ran)

project_root = sys.argv[1]
try:
    held = acquire(project_root)
    info = held.holder_info()
    print("RESULT " + json.dumps({"acquired": True, "pid": os.getpid(), "started_at": info["started_at"]}))
    checkpoint("after_acquire")
    print("DONE")
finally:
    print("FINALLY-RAN")
'''


def test_lock_is_os_released_on_process_death(tmp_path: Path) -> None:
    """T2-37：子进程持锁后 os._exit 自杀（无任何清理路径执行）；
    父进程等到退出后**立即**取锁成功（无 sleep 重试）；死进程留下的锁文件
    内容仍是其 pid——证明内容只是诊断、不参与正确性（Ruling-3 正面证明）。"""
    root = str(tmp_path)
    script = tmp_path / "child_acquire_then_crash.py"
    script.write_text(_CHILD_ACQUIRE_THEN_CRASH, encoding="utf-8")

    result = crash_runner.run_child(script, "after_acquire", [root])

    # 硬退出证据：退出码 9；正常结束与任何清理标记都不许出现
    assert result.returncode == crash_runner.CRASH_EXIT_CODE == 9
    payload = result.json_payload()
    assert payload["acquired"] is True
    child_pid = payload["pid"]
    assert child_pid != os.getpid()
    assert "DONE" not in result.stdout
    assert "ATEXIT-RAN" not in result.stdout
    assert "FINALLY-RAN" not in result.stdout

    # 死进程的锁文件内容原样留着（无人清理；内容不参与锁语义）
    diag = lock._read_diagnostic(layout.lock_path(root))
    assert diag == {"holder_pid": child_pid, "holder_started_at": payload["started_at"]}

    # 子进程已退出（run_child 内 wait 完成）→ 立即取锁成功，无任何 sleep/重试；
    # 此刻文件内容仍是死进程 pid，取锁不受其影响（不猜测、不接管）
    held = lock.acquire(root)
    held.release()


# --------------------------------------------------------------------------
# 边界用例（不单列 ID）：幂等释放、上下文管理、诊断退化、路径来源、目录纪律
# --------------------------------------------------------------------------

_UTC_FIELD_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")


def test_acquire_release_reacquire_and_holder_info(tmp_path: Path) -> None:
    """基本生命周期：holder_info 形状与 UTC 格式；释放后为 None；可再取。"""
    root = str(tmp_path)
    a = lock.acquire(root)
    info = a.holder_info()
    assert set(info) == {"pid", "started_at"}
    assert info["pid"] == os.getpid()
    assert _UTC_FIELD_RE.match(info["started_at"]), "started_at 必须是 %Y-%m-%dT%H:%M:%SZ 形"
    stamp = datetime.strptime(info["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc
    )
    assert abs(datetime.now(timezone.utc) - stamp).total_seconds() < 300
    a.release()
    assert a.holder_info() is None
    b = lock.acquire(root)
    b.release()


def test_release_is_idempotent_and_does_not_unlock_others(tmp_path: Path) -> None:
    """Ruling-4：release 幂等、未取锁直接 release 不炸；旧对象的重复 release
    不得替别人释放锁（b 持锁期间第二句柄取锁仍须失败）。"""
    root = str(tmp_path)
    a = lock.acquire(root)
    a.release()
    a.release()  # 两次不抛

    b = lock.acquire(root)
    idle = lock.BuildLock(root)
    idle.release()  # 未 acquire 直接 release：不抛
    a.release()  # 已释放对象的再次 release：不得动到 b 的锁
    with pytest.raises(RagError) as excinfo:
        lock.acquire(root)
    assert excinfo.value.code is ErrorCode.BUILD_IN_PROGRESS
    b.release()


def test_context_manager_releases_on_exception(tmp_path: Path) -> None:
    """`with acquire(...)` 异常路径也释放。"""
    root = str(tmp_path)
    with pytest.raises(RuntimeError, match="boom"):
        with lock.acquire(root):
            raise RuntimeError("boom")
    again = lock.acquire(root)
    again.release()


def test_corrupt_diagnostic_degrades_details_but_code_unchanged(tmp_path: Path) -> None:
    """锁被持有时用第二句柄把 byte 1 起覆写为垃圾（byte 0 在锁区间内不可写）：
    取锁失败仍是 BUILD_IN_PROGRESS，但 details 退化为 None/None。"""
    root = str(tmp_path)
    held = lock.acquire(root)
    try:
        path = layout.lock_path(root)
        size = os.path.getsize(path)
        with open(path, "rb+", buffering=0) as fh:
            fh.seek(1)
            fh.write(b"!" * (size - 1))
        with pytest.raises(RagError) as excinfo:
            lock.acquire(root)
        err = excinfo.value
        assert err.code is ErrorCode.BUILD_IN_PROGRESS
        assert err.retryable is False
        assert err.details == {"holder_pid": None, "holder_started_at": None}

        # 类型非法的合法 JSON 同样整体退化（不做部分采信）
        body = b'{"pid": "not-an-int"}'
        pad = size - 1 - len(body)
        assert pad >= 0
        with open(path, "rb+", buffering=0) as fh:
            fh.seek(1)
            fh.write(body + b" " * pad)
        with pytest.raises(RagError) as excinfo:
            lock.acquire(root)
        assert excinfo.value.details == {"holder_pid": None, "holder_started_at": None}

        # 内容可解析时照实呈现——即便它与真实持有者无关（内容不参与正确性）
        body = b'{"pid": 4242, "started_at": "2026-11-30T10:15:00Z"}'
        pad = size - 1 - len(body)
        assert pad >= 0
        with open(path, "rb+", buffering=0) as fh:
            fh.seek(1)
            fh.write(body + b" " * pad)
        with pytest.raises(RagError) as excinfo:
            lock.acquire(root)
        assert excinfo.value.details == {
            "holder_pid": 4242,
            "holder_started_at": "2026-11-30T10:15:00Z",
        }
    finally:
        held.release()


def test_lock_path_comes_from_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """锁文件路径必须经 store.layout.lock_path，不得自行拼接。"""
    root = str(tmp_path)
    calls: list[str] = []
    real = layout.lock_path

    def spy(pr: str) -> str:
        calls.append(pr)
        return real(pr)

    monkeypatch.setattr(layout, "lock_path", spy)
    held = lock.acquire(root)
    held.release()
    assert calls == [root]


def test_acquire_creates_only_design_dirs(tmp_path: Path) -> None:
    """取锁前经 ensure_store_dirs 建目录：store 内只出现 02 §3.1 设计内条目。"""
    root = str(tmp_path)
    assert not os.path.exists(layout.store_dir(root))
    held = lock.acquire(root)
    entries = sorted(os.listdir(layout.store_dir(root)))
    assert entries == ["assets", "cache", "lock", "staging", "text", "tmp"]
    assert os.path.isfile(layout.lock_path(root))
    held.release()
