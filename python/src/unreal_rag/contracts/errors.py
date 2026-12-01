"""闭合错误码与错误体（05 §7）。

- `ErrorCode`：闭合枚举，分类与码名逐项来自 05 §7 码表；值携带 `(category, 默认中文描述)`。
- `retryable_for(code)` / `details_keys_for(code)`：逐项来自 05 §7 的 `retryable` / `details` 键表；
  可重试 = 05 §7 表中显式标 `retryable=true` 的码（`EDITOR_DIRTY`、`EDITOR_CLOSED`、
  `CENTER_BUSY`、`CENTER_UNAVAILABLE`）；表中未列出的码 `retryable=false`、`details` 无允许键。
- `RagError(code, message=None, details=None)`：
  - `code` 为 `ErrorCode` 成员或其名称（精确匹配）；未知码 → `ValueError`。
  - `message` 省略时取该码的默认中文描述。
  - `details` 的键必须 ⊆ 该码允许的键集合；多出的键属实现缺陷 → `ValueError`。
  - `to_body()` 返回 `{"code","message","retryable","details"}`，`code` 为大写枚举名；
    API 只透传调用方给出的 `message`/`details`，**不会**自动加入路径、查询文本或其它内容。
"""

from __future__ import annotations

from enum import Enum
from typing import Any

__all__ = ["ErrorCode", "RagError", "retryable_for", "details_keys_for"]

# fmt: off
class ErrorCode(Enum):
    """工具错误码（闭合）。05 §7 两张表之外的码不得加入。"""

    # 请求
    INVALID_REQUEST             = ("request",  "请求参数无效")
    UNKNOWN_FIELD               = ("request",  "含未知字段")
    EVIDENCE_REQUIREMENTS_INVALID = ("request", "证据要求无效")
    # 配置/身份
    INVALID_CONFIG              = ("config",   "配置无效")
    PROJECT_NOT_FOUND           = ("config",   "未找到项目")
    PROJECT_AMBIGUOUS           = ("config",   "项目不唯一")
    # 构建
    BUILD_IN_PROGRESS           = ("build",    "构建进行中")
    BUILD_FAILED                = ("build",    "构建失败")
    INDEX_NOT_READY             = ("build",    "索引未就绪")
    STORAGE_CORRUPT             = ("build",    "存储损坏")
    TASK_NOT_FOUND              = ("build",    "任务不存在")
    CANCEL_TOO_LATE             = ("build",    "取消过晚")
    # 运行时
    RUNTIME_NOT_READY           = ("runtime",  "运行时未就绪")
    # 资产
    UE_MCP_UNAVAILABLE          = ("asset",    "UE-MCP 不可用")
    UE_MCP_INCOMPATIBLE         = ("asset",    "UE-MCP 版本或能力不兼容")
    EDITOR_CLOSED               = ("asset",    "编辑器未打开")
    EDITOR_PROJECT_MISMATCH     = ("asset",    "编辑器打开的项目不匹配")
    EDITOR_DIRTY                = ("asset",    "编辑器存在未保存更改")
    SNAPSHOT_PARTIAL            = ("asset",    "资产快照不完整")
    ACTION_NOT_ALLOWED          = ("asset",    "动作不允许")
    ASSET_SCOPE_DISABLED        = ("asset",    "资产范围已禁用")
    ASSET_SCOPE_UNSUPPORTED     = ("asset",    "资产范围不受支持")
    ASSET_NOT_BUILT             = ("asset",    "资产索引未构建")
    # 中心
    ENGINE_LIBRARY_NOT_FOUND    = ("center",   "引擎库不存在")
    ENGINE_CONTRACT_MISMATCH    = ("center",   "引擎契约不匹配")
    ENGINE_LIBRARY_NOT_READY    = ("center",   "引擎库未就绪")
    CENTER_UNAVAILABLE          = ("center",   "中心不可用")
    CENTER_TEXT_NOT_CONSENTED   = ("center",   "未同意中心文本检索")
    CENTER_REQUEST_TOO_LARGE    = ("center",   "中心请求过大")
    CENTER_BUSY                 = ("center",   "中心繁忙")
    # 检索
    RELATIONSHIP_BUDGET_EXCEEDED = ("retrieval", "关系遍历预算超限")
    PATH_MISSING                = ("retrieval", "路径缺失")

    @property
    def category(self) -> str:
        """05 §7 的分类：request/config/build/runtime/asset/center/retrieval。"""
        return self.value[0]

    @property
    def default_message(self) -> str:
        """该码的简短中文描述；不含路径或查询文本。"""
        return self.value[1]
# fmt: on


# 05 §7 的 details 键表（闭合）；未列出的码无允许键。
_DETAILS_KEYS: dict[ErrorCode, frozenset[str]] = {
    ErrorCode.BUILD_IN_PROGRESS: frozenset({"holder_pid", "holder_started_at"}),
    ErrorCode.CANCEL_TOO_LATE: frozenset({"task_id"}),
    ErrorCode.TASK_NOT_FOUND: frozenset({"task_id"}),
    ErrorCode.INVALID_CONFIG: frozenset({"field", "reason"}),
    ErrorCode.INVALID_REQUEST: frozenset({"field"}),
    ErrorCode.UNKNOWN_FIELD: frozenset({"field"}),
    ErrorCode.EVIDENCE_REQUIREMENTS_INVALID: frozenset({"claim_index", "reason"}),
    ErrorCode.PROJECT_AMBIGUOUS: frozenset({"candidates"}),
    ErrorCode.UE_MCP_INCOMPATIBLE: frozenset(
        {"missing_actions", "missing_tools", "plugin_version"}
    ),
    ErrorCode.EDITOR_PROJECT_MISMATCH: frozenset({"reason", "answering_count"}),
    ErrorCode.EDITOR_DIRTY: frozenset({"dirty_count"}),
    ErrorCode.SNAPSHOT_PARTIAL: frozenset({"assets", "page"}),
    ErrorCode.ACTION_NOT_ALLOWED: frozenset({"action"}),
    ErrorCode.ENGINE_CONTRACT_MISMATCH: frozenset({"expected", "got"}),
    ErrorCode.CENTER_REQUEST_TOO_LARGE: frozenset({"limit", "bytes"}),
    ErrorCode.ASSET_SCOPE_UNSUPPORTED: frozenset({"mount"}),
}

# 05 §7 表中显式标 `retryable=true` 的码（其余落「其余 → false」行）：
# EDITOR_DIRTY = 脏集非空，等待编辑器稳定后可重试构建；EDITOR_CLOSED = 条件重试（04 §2.8、08 §4）；
# CENTER_BUSY / CENTER_UNAVAILABLE = 瞬态（05 §8.3 映射 429 与连接失败/超时）。
_RETRYABLE: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.EDITOR_DIRTY,
        ErrorCode.EDITOR_CLOSED,
        ErrorCode.CENTER_BUSY,
        ErrorCode.CENTER_UNAVAILABLE,
    }
)


def _coerce(code: ErrorCode | str) -> ErrorCode:
    if isinstance(code, ErrorCode):
        return code
    if isinstance(code, str):
        try:
            return ErrorCode[code]
        except KeyError:
            raise ValueError(f"未知错误码：{code!r}") from None
    raise TypeError(f"错误码必须是 ErrorCode 或其名称，得到 {type(code).__name__}")


def retryable_for(code: ErrorCode | str) -> bool:
    """该码是否可重试（05 §7；不可重试错误不提供自动重试建议）。"""
    return _coerce(code) in _RETRYABLE


def details_keys_for(code: ErrorCode | str) -> frozenset[str]:
    """该码 `details` 允许的键集合（闭合）。"""
    return _DETAILS_KEYS.get(_coerce(code), frozenset())


class RagError(Exception):
    """携带闭合错误码的异常；`to_body()` 给出 05 §7 的错误体。"""

    def __init__(
        self,
        code: ErrorCode | str,
        message: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = _coerce(code)
        self.message = message if message is not None else self.code.default_message
        self.retryable = retryable_for(self.code)
        self.details: dict[str, Any] = {}
        if details is not None:
            if not isinstance(details, dict):
                raise TypeError(f"details 必须是对象，得到 {type(details).__name__}")
            allowed = details_keys_for(self.code)
            for key, value in details.items():
                if not isinstance(key, str):
                    raise TypeError(f"details 的键必须是 str，得到 {key!r}")
                if key not in allowed:
                    raise ValueError(
                        f"错误码 {self.code.name} 的 details 不允许键 {key!r}"
                        f"（允许：{sorted(allowed)}）；属实现缺陷"
                    )
                self.details[key] = value
        # args 不持有 details 的同一对象，避免经 args 绕过键校验改写
        super().__init__(self.code.name, self.message)

    def to_body(self) -> dict[str, Any]:
        """05 §7 错误体 `{"code","message","retryable","details"}`（`details` 为副本）。"""
        return {
            "code": self.code.name,
            "message": self.message,
            "retryable": self.retryable,
            "details": dict(self.details),
        }

    def __str__(self) -> str:
        return f"[{self.code.name}] {self.message}"
