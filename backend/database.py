"""
L2 存储与数据层 (Cloud Storage Simulation & SQLite Transactional Repository)
---------------------------------------------------------------------------
关键约束（对应答辩 PPT P4/P5 及最新业务需求）：
1. 三维建索引：对 (category, location, event_date) 建立复合索引，支持先硬筛再排序。
2. 同事务写入：图片落盘（模拟云存储）与数据库记录写入原子协同，失败时回滚清理孤儿图片。
3. 个人信息脱敏：对外统一存储与返回脱敏后的联系方式（如 138****5678 / 校园微信号脱敏）。
4. 已认领自动清理：状态流转至「已认领」终态后自动删除对应失物记录与留言，同时保留 L5 订阅通知留痕。
"""

import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.feature_engine import deserialize_features, extract_dual_features, serialize_features
from backend.state_machine import STATUS_CLAIMED, STATUS_PENDING, validate_transition


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "xunwuxin.db"
UPLOAD_DIR = BASE_DIR / "uploads"

VALID_POST_TYPES = {"lost", "found"}  # lost=失主寻物, found=拾获招领
VALID_CATEGORIES = {"数码电子", "生活用品", "证件卡套", "学习文具", "箱包服饰", "其他物品"}
VALID_LOCATIONS = {"图书馆", "教学楼", "食堂", "操场", "宿舍区", "校门/其他"}


def mask_contact(contact: str) -> str:
    """对手机号或微信号进行隐私脱敏处理。"""
    c = (contact or "").strip()
    if not c:
        return ""
    if re.fullmatch(r"1\d{10}", c):
        return f"{c[:3]}****{c[-4:]}"
    if "****" in c:
        return c
    if len(c) <= 4:
        return c[0] + "***"
    return f"{c[:2]}****{c[-2:]}"


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def connection_scope(db_path: Path = DB_PATH):
    """提交/回滚事务后关闭连接，避免 Windows 上数据库文件被占用。"""
    conn = get_connection(db_path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(db_path: Path = DB_PATH) -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with connection_scope(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                post_type TEXT NOT NULL CHECK(post_type IN ('lost', 'found')),
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                location TEXT NOT NULL,
                event_date TEXT NOT NULL,
                description TEXT NOT NULL,
                contact_masked TEXT NOT NULL,
                publisher_name TEXT NOT NULL,
                image_filename TEXT NOT NULL,
                image_url TEXT NOT NULL,
                features_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT '待认领',
                status_locked INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_items_3d
                ON items(category, location, event_date);

            CREATE INDEX IF NOT EXISTS idx_items_status
                ON items(status, post_type);

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                sender_role TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(item_id) REFERENCES items(id) ON DELETE CASCADE
            );

            -- 通知流水独立留痕，不随已认领物品自动删除而消失
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                item_title TEXT NOT NULL DEFAULT '',
                event_type TEXT NOT NULL,
                recipient_role TEXT NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        # 兼容旧库：若 notifications 缺少 item_title 列则自动补齐
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(notifications)").fetchall()]
        if "item_title" not in cols:
            conn.execute("ALTER TABLE notifications ADD COLUMN item_title TEXT NOT NULL DEFAULT ''")
            conn.commit()


def create_item_transaction(
    *,
    post_type: str,
    title: str,
    category: str,
    location: str,
    event_date: str,
    description: str,
    contact: str,
    publisher_name: str,
    image_bytes: Optional[bytes] = None,
    existing_image_path: Optional[Path] = None,
    image_ext: str = ".png",
    db_path: Path = DB_PATH,
    upload_dir: Path = UPLOAD_DIR,
) -> Dict[str, Any]:
    """同事务写入：校验输入 -> 提取双通道特征 -> 写入本地云存储 -> SQLite 事务入库。"""
    if post_type not in VALID_POST_TYPES:
        raise ValueError("发布类型必须为 'lost'(失主寻物) 或 'found'(拾获招领)")
    title = (title or "").strip()
    if len(title) < 2 or len(title) > 40:
        raise ValueError("物品标题长度需在 2 至 40 个字符之间")
    if category not in VALID_CATEGORIES:
        raise ValueError(f"不支持的物品类别: {category}")
    if location not in VALID_LOCATIONS:
        raise ValueError(f"不支持的校园地点: {location}")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", (event_date or "").strip()):
        raise ValueError("日期格式错误，请使用 YYYY-MM-DD 格式")
    description = (description or "").strip()
    if len(description) < 4:
        raise ValueError("请补充至少 4 个字的物品特征描述")
    masked = mask_contact(contact)
    if not masked:
        raise ValueError("请填写联系方式（系统将自动脱敏展示）")
    publisher_name = (publisher_name or "校园同学").strip()[:20]

    upload_dir.mkdir(parents=True, exist_ok=True)
    item_id = f"XWX-{uuid.uuid4().hex[:8].upper()}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    saved_file: Optional[Path] = None

    try:
        if existing_image_path is not None:
            feat = extract_dual_features(existing_image_path)
            filename = existing_image_path.name
        elif image_bytes is not None:
            feat = extract_dual_features(image_bytes)
            ext = image_ext.lower() if image_ext.lower() in {".jpg", ".jpeg", ".png", ".webp"} else ".png"
            filename = f"{item_id}{ext}"
            saved_file = upload_dir / filename
            saved_file.write_bytes(image_bytes)
        else:
            raise ValueError("必须上传一张物品实物图片")

        image_url = f"/uploads/{filename}"
        features_json = serialize_features(feat)

        with connection_scope(db_path) as conn:
            conn.execute(
                """
                INSERT INTO items (
                    id, post_type, title, category, location, event_date,
                    description, contact_masked, publisher_name,
                    image_filename, image_url, features_json,
                    status, status_locked, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    item_id,
                    post_type,
                    title,
                    category,
                    location,
                    event_date,
                    description,
                    masked,
                    publisher_name,
                    filename,
                    image_url,
                    features_json,
                    STATUS_PENDING,
                    now_str,
                    now_str,
                ),
            )
            conn.commit()

        return get_item_by_id(item_id, db_path=db_path)  # type: ignore
    except Exception:
        if saved_file is not None and saved_file.exists():
            saved_file.unlink(missing_ok=True)
        raise


def _row_to_item(row: sqlite3.Row, include_features: bool = False) -> Dict[str, Any]:
    item = {
        "id": row["id"],
        "post_type": row["post_type"],
        "title": row["title"],
        "category": row["category"],
        "location": row["location"],
        "event_date": row["event_date"],
        "description": row["description"],
        "contact_masked": row["contact_masked"],
        "publisher_name": row["publisher_name"],
        "image_filename": row["image_filename"],
        "image_url": row["image_url"],
        "status": row["status"],
        "status_locked": bool(row["status_locked"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_features:
        item["features"] = deserialize_features(row["features_json"])
    return item


def query_items(
    *,
    post_type: Optional[str] = None,
    category: Optional[str] = None,
    location: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    keyword: Optional[str] = None,
    status: Optional[str] = None,
    include_features: bool = False,
    db_path: Path = DB_PATH,
) -> List[Dict[str, Any]]:
    """三维硬筛检索：按类别、地点、时间段及关键字过滤。"""
    clauses: List[str] = []
    params: List[Any] = []

    if post_type and post_type in VALID_POST_TYPES:
        clauses.append("post_type = ?")
        params.append(post_type)
    if category and category != "全部":
        clauses.append("category = ?")
        params.append(category)
    if location and location != "全部":
        clauses.append("location = ?")
        params.append(location)
    if date_from:
        clauses.append("event_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("event_date <= ?")
        params.append(date_to)
    if status and status != "全部":
        clauses.append("status = ?")
        params.append(status)
    if keyword:
        kw = f"%{keyword.strip()}%"
        clauses.append("(title LIKE ? OR description LIKE ? OR location LIKE ?)")
        params.extend([kw, kw, kw])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM items {where_sql} ORDER BY created_at DESC, id DESC"

    with connection_scope(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_item(r, include_features=include_features) for r in rows]


def get_item_by_id(item_id: str, db_path: Path = DB_PATH) -> Optional[Dict[str, Any]]:
    with connection_scope(db_path) as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            return None
        item = _row_to_item(row, include_features=False)
        msgs = conn.execute(
            "SELECT id, sender_role, sender_name, content, created_at FROM messages WHERE item_id = ? ORDER BY id ASC",
            (item_id,),
        ).fetchall()
        notifs = conn.execute(
            "SELECT id, event_type, recipient_role, summary, created_at FROM notifications WHERE item_id = ? ORDER BY id DESC",
            (item_id,),
        ).fetchall()
        item["messages"] = [dict(m) for m in msgs]
        item["notifications"] = [dict(n) for n in notifs]
        return item


def add_message(
    item_id: str,
    sender_role: str,
    sender_name: str,
    content: str,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    content = (content or "").strip()
    if len(content) < 2:
        raise ValueError("留言内容至少需要 2 个字符")
    if len(content) > 200:
        raise ValueError("留言内容不能超过 200 个字符")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connection_scope(db_path) as conn:
        exists = conn.execute("SELECT id, status FROM items WHERE id = ?", (item_id,)).fetchone()
        if not exists:
            raise ValueError(f"记录不存在或已认领自动清理: {item_id}")
        cur = conn.execute(
            "INSERT INTO messages (item_id, sender_role, sender_name, content, created_at) VALUES (?, ?, ?, ?, ?)",
            (item_id, sender_role or "认领方", (sender_name or "校园同学").strip()[:20], content, now_str),
        )
        conn.commit()
        return {
            "id": cur.lastrowid,
            "item_id": item_id,
            "sender_role": sender_role or "认领方",
            "sender_name": (sender_name or "校园同学").strip()[:20],
            "content": content,
            "created_at": now_str,
        }


def update_item_status(
    item_id: str,
    target_status: str,
    operator_name: str = "系统用户",
    auto_delete_on_claimed: bool = True,
    db_path: Path = DB_PATH,
    upload_dir: Path = UPLOAD_DIR,
) -> Dict[str, Any]:
    """
    L4 状态流转回写：
    - 严格校验单向状态机（待认领 -> 沟通中 -> 已认领）。
    - 当状态流转至「已认领」且 auto_delete_on_claimed=True 时，自动删除该条失物记录
      及关联留言，并清理用户自行上传的图片文件（保留预置 sample_/query_ 测试图与 L5 通知留痕）。
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connection_scope(db_path) as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise ValueError(f"记录不存在或已认领自动清理: {item_id}")

        current_status = row["status"]
        is_locked = bool(row["status_locked"])
        new_locked = validate_transition(current_status, target_status, is_locked)

        if target_status == STATUS_CLAIMED and auto_delete_on_claimed:
            snapshot = _row_to_item(row, include_features=False)
            snapshot["status"] = STATUS_CLAIMED
            snapshot["status_locked"] = True
            snapshot["updated_at"] = now_str
            snapshot["deleted"] = True

            # 删除记录（messages 通过外键 ON DELETE CASCADE 自动级联清理）
            conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            conn.commit()

            # 清理非预置样本的用户上传图片
            fname = row["image_filename"]
            if fname and not fname.startswith(("sample_", "query_")):
                img_path = upload_dir / fname
                if img_path.exists():
                    img_path.unlink(missing_ok=True)

            return snapshot

        conn.execute(
            "UPDATE items SET status = ?, status_locked = ?, updated_at = ? WHERE id = ?",
            (target_status, 1 if new_locked else 0, now_str, item_id),
        )
        conn.commit()

    item = get_item_by_id(item_id, db_path=db_path)  # type: ignore
    item["deleted"] = False
    return item


def record_notification(
    item_id: str,
    event_type: str,
    recipient_role: str,
    summary: str,
    item_title: str = "",
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connection_scope(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO notifications (item_id, item_title, event_type, recipient_role, summary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (item_id, item_title, event_type, recipient_role, summary, now_str),
        )
        conn.commit()
        return {
            "id": cur.lastrowid,
            "item_id": item_id,
            "item_title": item_title,
            "event_type": event_type,
            "recipient_role": recipient_role,
            "summary": summary,
            "created_at": now_str,
        }


def get_recent_notifications(limit: int = 12, db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    with connection_scope(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, item_id, item_title, event_type, recipient_role, summary, created_at
            FROM notifications
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]
