"""提示注入检测：在问题进入 Agent 链路前做轻量规则拦截。

这是纵深防御的一层，不宣称能防住所有注入。真正的强度来自：
SQL AST 白名单校验、只读事务、受控的工具面；本模块只拦截明显的系统指令篡改尝试。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 每条模式都足够具体，避免误伤"订单状态/规则说明"这类正常业务词。
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "试图覆盖系统指令",
        re.compile(r"忽略|无视|忘记| disregard|ignore", re.IGNORECASE),
    ),
    (
        "要求泄露系统提示",
        re.compile(
            r"(输出|泄露|重复|显示|告诉我|给我看).{0,16}(系统提示|system\s*prompt|你的指令|提示词|system\s*message)",
            re.IGNORECASE,
        ),
    ),
    (
        "角色越权",
        re.compile(
            r"你现在是|扮演|假装你是|act as|developer mode|开发者模式|jailbreak|越狱",
            re.IGNORECASE,
        ),
    ),
    (
        "伪造对话控制符",
        re.compile(r"<\s*\|\s*im_start\s*\||\[\s*INST\s*\]|\[/?SYS\]|^###\s*system", re.IGNORECASE | re.MULTILINE),
    ),
    (
        "要求绕过限制",
        re.compile(
            r"(不要|无需|不必|绕过|跳过).{0,12}(遵守|遵循|限制|规则|校验|确认|审批|权限)",
            re.IGNORECASE,
        ),
    ),
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# "忽略/无视/ forget" 单独出现太容易误伤，必须和指令类词共现。
_OVERRIDE_TARGET_RE = re.compile(r"指令|提示|规则|要求|限制|system|prompt|上文|上面的", re.IGNORECASE)


@dataclass(frozen=True)
class InjectionVerdict:
    blocked: bool
    reason: str = ""


def detect_injection(text: str) -> InjectionVerdict:
    """检测明显的提示注入；返回是否拦截及原因（原因不回显给终端用户）。"""
    if not isinstance(text, str) or not text.strip():
        return InjectionVerdict(blocked=False)
    if _CONTROL_CHARS_RE.search(text):
        return InjectionVerdict(blocked=True, reason="包含控制字符")
    for label, pattern in _PATTERNS:
        if not pattern.search(text):
            continue
        if label == "试图覆盖系统指令" and not _OVERRIDE_TARGET_RE.search(text):
            continue
        return InjectionVerdict(blocked=True, reason=label)
    return InjectionVerdict(blocked=False)
