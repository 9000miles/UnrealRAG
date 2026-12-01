"""P2 破坏性测试共享夹具：子进程内在指定检查点硬退出。

服务测试：P2-T2（T2-37 进程死亡 OS 释放锁）、P2-T3（构建协议崩溃注入
T2-07/T2-08）、P2-T5（清理/恢复注入 T2-11/T2-25）——接口保持通用。

父侧（测试进程内）::

    result = crash_runner.run_child(script_path, "after_write", args=[root])
    assert result.returncode == crash_runner.CRASH_EXIT_CODE
    payload = result.json_payload()          # stdout 上最后一行 "RESULT <JSON>"

子侧脚本（必须经本文件的 CLI 启动器运行，`run_child` 已自动处理）::

    from crash_runner import checkpoint      # 启动器保证 fixtures 目录在 sys.path[0]
    ...做一段真实工作...
    checkpoint("after_write")                # 若注入点==该名字 → os._exit(9)，
                                             # atexit/finally 一律不执行
    print("RESULT {\\"ok\\": true}")

契约与纪律：

- 子进程解释器固定为仓库 `python/.venv/Scripts/python.exe`（editable install 生效，
  子脚本不需要任何 sys.path 技巧即可 `import unreal_rag`）。
- 崩溃 = `os._exit(CRASH_EXIT_CODE)`：不走 atexit、不走 finally、不走解释器清理，
  这是「证明 OS 释放而非代码清理」的关键手段。
- 子 → 父通信用 stdout 上的 `RESULT <一行 JSON>`；子脚本不得把绝对路径、查询原文、
  向量数值写进输出（01「不出本机」）。`ChildResult` 的 stdout/stderr 只保留有界摘要。
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Sequence

__all__ = [
    "CRASH_EXIT_CODE",
    "RESULT_PREFIX",
    "ChildResult",
    "checkpoint",
    "run_child",
    "venv_python",
]

#: 硬退出码：区别于 0（正常）与 1（异常栈），测试直接断言该值
CRASH_EXIT_CODE = 9

#: 子 → 父结构化回传行的前缀（约定：每行一条 JSON）
RESULT_PREFIX = "RESULT "

#: 注入点经环境变量传给子脚本内的 checkpoint()（模块双实例也无歧义）
_CRASH_AT_ENV = "UNREAL_RAG_CRASH_AT"

#: stdout/stderr 摘要上限（字符）；断言消息只引用摘要，不放大输出
MAX_SUMMARY_CHARS = 4000

_REPO_ROOT = Path(__file__).resolve().parents[2]


def venv_python() -> str:
    """仓库虚拟环境解释器路径；缺失即失败（绝不静默降级到系统 Python）。"""
    exe = _REPO_ROOT / "python" / ".venv" / "Scripts" / "python.exe"
    if not exe.is_file():
        raise RuntimeError("未找到仓库 .venv 的 python.exe：测试必须经该解释器运行")
    return str(exe)


def checkpoint(name: str | None) -> None:
    """子脚本内调用：当前进程被注入到该检查点时 os._exit 硬退出，否则无操作。"""
    if name is not None and os.environ.get(_CRASH_AT_ENV) == name:
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (OSError, ValueError):
                pass
        os._exit(CRASH_EXIT_CODE)  # noqa: RUF100 —— 故意绕过一切清理


@dataclasses.dataclass(frozen=True)
class ChildResult:
    """子进程一次运行的有界结果。"""

    returncode: int
    stdout: str
    stderr: str

    def json_payload(self, *, last: bool = True) -> dict:
        """解析 stdout 中最后（或唯一）一条 `RESULT <JSON>` 行。

        缺失或多义时抛 AssertionError，消息只含前缀名，不含路径。
        """
        lines = [
            line[len(RESULT_PREFIX) :]
            for line in self.stdout.splitlines()
            if line.startswith(RESULT_PREFIX)
        ]
        assert lines, f"子进程 stdout 没有 {RESULT_PREFIX.strip()!r} 行"
        if last:
            lines = lines[-1:]
        assert len(lines) == 1, "子进程 RESULT 行多于一条，回传协议被破坏"
        payload = json.loads(lines[0])
        assert isinstance(payload, dict), "RESULT 载荷必须是 JSON 对象"
        return payload


def _truncate(text: str) -> str:
    if len(text) <= MAX_SUMMARY_CHARS:
        return text
    head = text[: MAX_SUMMARY_CHARS // 2]
    tail = text[-MAX_SUMMARY_CHARS // 2 :]
    return f"{head}\n…[truncated]…\n{tail}"


def run_child(
    script: str | Path,
    checkpoint: str | None = None,
    args: Sequence[str] = (),
    *,
    timeout: float = 120.0,
) -> ChildResult:
    """经启动器用仓库 .venv 解释器运行 `script`，等待退出并返回有界结果。

    - `checkpoint`：崩溃注入点名字（子脚本内 `crash_runner.checkpoint(同名)`
      处 `os._exit(9)`）；None 表示不注入，正常跑完。
    - `args`：追加给子脚本的命令行参数（如项目根路径——只进 argv，不进输出）。
    - 超时 `subprocess.TimeoutExpired` 直接上抛：挂死属测试缺陷，不粉饰为跳过。
    """
    cmd = [
        venv_python(),
        str(Path(__file__).resolve()),
        "--checkpoint",
        checkpoint if checkpoint is not None else "",
        str(Path(script).resolve()),
        *(str(a) for a in args),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    assert proc is not None
    return ChildResult(
        returncode=proc.returncode,
        stdout=_truncate(proc.stdout or ""),
        stderr=_truncate(proc.stderr or ""),
    )


def _main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="crash_runner", description=__doc__ or "")
    parser.add_argument("--checkpoint", default="", help="崩溃注入点名字；空串=不注入")
    parser.add_argument("script", help="要运行的子脚本路径")
    parser.add_argument("script_args", nargs="*", help="透传给子脚本")
    ns = parser.parse_args(list(argv))

    if ns.checkpoint:
        os.environ[_CRASH_AT_ENV] = ns.checkpoint
    else:
        os.environ.pop(_CRASH_AT_ENV, None)

    script = str(Path(ns.script).resolve())
    sys.argv = [script, *ns.script_args]
    # run_path 会把脚本目录临时放到 sys.path 首位；本启动器所在 fixtures 目录
    # （sys.path[0] 的初始值）仍在，子脚本 `import crash_runner` 可直接命中。
    runpy.run_path(script, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
