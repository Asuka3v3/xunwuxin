"""
L5 消息通知层 (WeChat Subscription Message Dispatch Simulator)
--------------------------------------------------------------
在关键节点（发布入库、新留言、进入沟通中、确认已认领并自动清理）触发微信订阅消息模板，
在本地/演示环境中记录完整通知流水并返回前端实时展示。
"""

from pathlib import Path
from typing import Any, Dict

from backend.database import DB_PATH, record_notification


def dispatch_subscription_message(
    *,
    item_id: str,
    item_title: str,
    event_type: str,
    recipient_role: str,
    detail: str,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    summary = f"【寻物芯订阅通知】《{item_title}》{detail}"
    return record_notification(
        item_id=item_id,
        item_title=item_title,
        event_type=event_type,
        recipient_role=recipient_role,
        summary=summary,
        db_path=db_path,
    )
