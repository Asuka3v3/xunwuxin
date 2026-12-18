"""
L4 状态流转层 (Single-Transition Claim State Machine)
-----------------------------------------------------
严格遵循答辩 PPT P4/P5 约束：
- 状态路径：待认领 -> 沟通中 -> 已认领
- 关键约束：状态变更不可逆；一旦进入“已认领”终态即锁定，防止重复认领或恶意回滚。
"""

STATUS_PENDING = "待认领"
STATUS_TALKING = "沟通中"
STATUS_CLAIMED = "已认领"

ALLOWED_TRANSITIONS = {
    STATUS_PENDING: {STATUS_TALKING, STATUS_CLAIMED},
    STATUS_TALKING: {STATUS_CLAIMED},
    STATUS_CLAIMED: set(),
}


def validate_transition(current_status: str, target_status: str, is_locked: bool) -> bool:
    """
    校验状态流转是否合法。
    返回布尔值：流转后是否进入终态锁定 (status_locked)。
    """
    if is_locked or current_status == STATUS_CLAIMED:
        raise ValueError("该失物已完成认领并锁定，状态变更只允许一次，无法再次修改")

    if target_status == current_status:
        raise ValueError(f"当前已处于「{current_status}」状态，无需重复提交")

    allowed = ALLOWED_TRANSITIONS.get(current_status, set())
    if target_status not in allowed:
        raise ValueError(
            f"非法状态流转：{current_status} -> {target_status}（仅允许按 待认领 → 沟通中 → 已认领 顺序推进）"
        )

    return target_status == STATUS_CLAIMED
