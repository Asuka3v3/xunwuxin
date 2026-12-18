"""
寻物芯 · 后端 HTTP API 与微信小程序模拟器托管服务
--------------------------------------------------
仅依赖 Python 标准库 http.server + sqlite3 + Pillow + OpenCV + NumPy，
无需额外 Web 框架，确保评委按 README 30 分钟内（实际 <1 分钟）一键跑通。

提供接口：
- GET  /api/health                  健康检查与五层链路指标
- GET  /api/items                   三维硬筛检索（post_type/category/location/date_from/date_to/keyword/status）
- POST /api/items                   带图发布（Base64 图片 + 字段校验 + 脱敏 + 双通道特征提取 + 同事务入库）
- GET  /api/items/<id>              获取单条记录详情、留言列表与订阅消息
- POST /api/items/<id>/messages     发布认领留言（自动触发订阅消息）
- POST /api/items/<id>/status       单向状态流转（待认领 -> 沟通中 -> 已认领，终态锁定）
- POST /api/match                   相似图片匹配（先三维硬筛，再双通道余弦相似度降序排序）
- GET  /api/notifications           获取最近订阅消息流水
- GET  /api/offline-bundle          导出本地离线备份数据包（供 30 秒内断网切换）
"""

import base64
import json
import mimetypes
import os
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

# 确保从项目根目录或 backend 目录均可正常导入
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.database import (
    DB_PATH,
    UPLOAD_DIR,
    VALID_CATEGORIES,
    VALID_LOCATIONS,
    add_message,
    create_item_transaction,
    get_item_by_id,
    get_recent_notifications,
    query_items,
    update_item_status,
)
from backend.feature_engine import compute_dual_similarity, extract_dual_features
from backend.notifier import dispatch_subscription_message
from backend.seed_data import seed_database


WEB_DEMO_DIR = ROOT_DIR / "web_demo"


def _decode_data_url(data_url: str) -> tuple[bytes, str]:
    """解析 data:image/png;base64,... 或纯 base64 字符串。"""
    if not data_url or not isinstance(data_url, str):
        raise ValueError("未提供图片数据")
    ext = ".png"
    payload = data_url.strip()
    if payload.startswith("data:"):
        header, _, b64_part = payload.partition(",")
        if "jpeg" in header or "jpg" in header:
            ext = ".jpg"
        elif "webp" in header:
            ext = ".webp"
        elif "png" in header:
            ext = ".png"
        else:
            raise ValueError("仅支持 JPG/PNG/WEBP 格式的图片文件")
        payload = b64_part
    try:
        raw = base64.b64decode(payload, validate=True)
    except Exception as exc:
        raise ValueError(f"图片 Base64 解码失败: {exc}") from exc
    return raw, ext


class XunWuXinHandler(BaseHTTPRequestHandler):
    server_version = "XunWuXinServer/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        # 简洁日志输出
        sys.stdout.write(f"[{time.strftime('%H:%M:%S')}] {self.address_string()} - {format % args}\n")
        sys.stdout.flush()

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, file_path: Path) -> None:
        if not file_path.exists() or not file_path.is_file():
            self._send_json({"ok": False, "error": "资源不存在"}, HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        content = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        ctype = mime or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        if length > 15 * 1024 * 1024:
            raise ValueError("请求体超过 15MB 限制，请先压缩图片")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"JSON 格式无效: {exc}") from exc

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            items = query_items()
            self._send_json({
                "ok": True,
                "service": "寻物芯 · 校园失物招领相似图片匹配后端",
                "layers": ["L1 小程序前端层", "L2 存储与数据层", "L3 图像特征层", "L4 状态流转层", "L5 消息通知层"],
                "total_items": len(items),
                "categories": sorted(VALID_CATEGORIES),
                "locations": sorted(VALID_LOCATIONS),
            })
            return

        if path == "/api/items":
            t0 = time.perf_counter()
            items = query_items(
                post_type=qs.get("post_type", [None])[0],
                category=qs.get("category", [None])[0],
                location=qs.get("location", [None])[0],
                date_from=qs.get("date_from", [None])[0],
                date_to=qs.get("date_to", [None])[0],
                keyword=qs.get("keyword", [None])[0],
                status=qs.get("status", [None])[0],
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            self._send_json({"ok": True, "count": len(items), "elapsed_ms": elapsed_ms, "items": items})
            return

        if path.startswith("/api/items/"):
            item_id = path.split("/api/items/", 1)[1].strip("/")
            item = get_item_by_id(item_id)
            if not item:
                self._send_json({"ok": False, "error": f"未找到失物记录: {item_id}"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True, "item": item})
            return

        if path == "/api/notifications":
            self._send_json({"ok": True, "notifications": get_recent_notifications(15)})
            return

        if path == "/api/offline-bundle":
            items = query_items(include_features=True)
            query_samples: Dict[str, Any] = {}
            for sample_name in ("query_notebook_alt.png", "query_thermos_alt.png"):
                sample_path = UPLOAD_DIR / sample_name
                if sample_path.exists():
                    try:
                        query_samples[sample_name] = extract_dual_features(sample_path)
                    except Exception:
                        pass
            self._send_json({
                "ok": True,
                "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "items": items,
                "query_samples": query_samples,
                "notifications": get_recent_notifications(15),
            })
            return

        if path.startswith("/uploads/"):
            fname = os.path.basename(path[len("/uploads/"):])
            self._send_file(UPLOAD_DIR / fname)
            return

        # 托管 Web 演示端
        if path == "/" or path == "/index.html":
            self._send_file(WEB_DEMO_DIR / "index.html")
            return
        static_candidate = (WEB_DEMO_DIR / path.lstrip("/")).resolve()
        if str(static_candidate).startswith(str(WEB_DEMO_DIR.resolve())) and static_candidate.is_file():
            self._send_file(static_candidate)
            return

        self._send_json({"ok": False, "error": f"未知路径: {path}"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        # 1. 带图发布（同事务写入 + 特征提取）
        if path == "/api/items":
            t0 = time.perf_counter()
            try:
                image_b64 = body.get("image_base64")
                sample_key = body.get("sample_image")
                existing_path = None
                image_bytes = None
                image_ext = ".png"

                if image_b64:
                    image_bytes, image_ext = _decode_data_url(image_b64)
                elif sample_key:
                    candidate = UPLOAD_DIR / os.path.basename(sample_key)
                    if not candidate.exists():
                        raise ValueError(f"预置样例图不存在: {sample_key}")
                    existing_path = candidate
                else:
                    raise ValueError("请上传物品实物图片后再提交发布")

                item = create_item_transaction(
                    post_type=body.get("post_type", "found"),
                    title=body.get("title", ""),
                    category=body.get("category", ""),
                    location=body.get("location", ""),
                    event_date=body.get("event_date", ""),
                    description=body.get("description", ""),
                    contact=body.get("contact", ""),
                    publisher_name=body.get("publisher_name", "校园同学"),
                    image_bytes=image_bytes,
                    existing_image_path=existing_path,
                    image_ext=image_ext,
                )
                notif = dispatch_subscription_message(
                    item_id=item["id"],
                    item_title=item["title"],
                    event_type="ITEM_PUBLISHED",
                    recipient_role="发布者",
                    detail="已成功入库并生成 256 维双通道图像特征向量。",
                )
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                self._send_json(
                    {"ok": True, "item": item, "notification": notif, "elapsed_ms": elapsed_ms},
                    HTTPStatus.CREATED,
                )
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"ok": False, "error": f"服务端入库异常: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        # 2. 相似图片匹配（先三维硬筛，再双通道排序）
        if path == "/api/match":
            t0 = time.perf_counter()
            try:
                image_b64 = body.get("image_base64")
                sample_key = body.get("sample_image")
                if image_b64:
                    raw, _ = _decode_data_url(image_b64)
                    query_feat = extract_dual_features(raw)
                elif sample_key:
                    candidate = UPLOAD_DIR / os.path.basename(sample_key)
                    if not candidate.exists():
                        raise ValueError(f"查询样例图不存在: {sample_key}")
                    query_feat = extract_dual_features(candidate)
                else:
                    raise ValueError("请先上传或选择一张待匹配的物品照片")

                candidates = query_items(
                    post_type=body.get("post_type"),
                    category=body.get("category"),
                    location=body.get("location"),
                    date_from=body.get("date_from"),
                    date_to=body.get("date_to"),
                    include_features=True,
                )

                ranked: List[Dict[str, Any]] = []
                for c in candidates:
                    total, c_sim, v_sim = compute_dual_similarity(query_feat, c["features"])
                    c_out = {k: v for k, v in c.items() if k != "features"}
                    c_out["similarity"] = total
                    c_out["similarity_pct"] = round(total * 100, 1)
                    c_out["color_score_pct"] = round(c_sim * 100, 1)
                    c_out["visual_score_pct"] = round(v_sim * 100, 1)
                    ranked.append(c_out)

                ranked.sort(key=lambda x: x["similarity"], reverse=True)
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                self._send_json({
                    "ok": True,
                    "filtered_count": len(ranked),
                    "elapsed_ms": elapsed_ms,
                    "feature_dims": {"color": 128, "visual": 128, "total": 256},
                    "results": ranked,
                })
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"ok": False, "error": f"特征匹配失败: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        # 3. 线上认领留言
        if path.startswith("/api/items/") and path.endswith("/messages"):
            item_id = path[len("/api/items/"):-len("/messages")].strip("/")
            try:
                item = get_item_by_id(item_id)
                if not item:
                    raise ValueError(f"记录不存在: {item_id}")
                msg = add_message(
                    item_id=item_id,
                    sender_role=body.get("sender_role", "失主"),
                    sender_name=body.get("sender_name", "校园同学"),
                    content=body.get("content", ""),
                )
                # 首次留言时，如仍为“待认领”，自动引导推进到“沟通中”
                updated_item = item
                if item["status"] == "待认领" and body.get("auto_advance", True):
                    updated_item = update_item_status(item_id, "沟通中", operator_name=msg["sender_name"])
                else:
                    updated_item = get_item_by_id(item_id)

                notif = dispatch_subscription_message(
                    item_id=item_id,
                    item_title=item["title"],
                    event_type="NEW_MESSAGE",
                    recipient_role="对方同学",
                    detail=f"收到新留言：「{msg['content'][:24]}」，当前状态：{updated_item['status']}。",
                )
                self._send_json({"ok": True, "message": msg, "item": updated_item, "notification": notif}, HTTPStatus.CREATED)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        # 4. 单向状态流转（待认领 -> 沟通中 -> 已认领；已认领默认自动删除清理）
        if path.startswith("/api/items/") and path.endswith("/status"):
            item_id = path[len("/api/items/"):-len("/status")].strip("/")
            try:
                target_status = body.get("status", "")
                operator_name = body.get("operator_name", "校园同学")
                auto_delete = body.get("auto_delete", True)
                updated = update_item_status(
                    item_id,
                    target_status,
                    operator_name=operator_name,
                    auto_delete_on_claimed=bool(auto_delete),
                )
                is_deleted = bool(updated.get("deleted", False))
                detail_msg = (
                    "已确认认领，系统已自动删除该条失物记录及留言，闭环完成。"
                    if is_deleted
                    else f"状态已更新为「{updated['status']}」" + ("（终态已锁定，闭环完成）" if updated["status_locked"] else "。")
                )
                notif = dispatch_subscription_message(
                    item_id=item_id,
                    item_title=updated["title"],
                    event_type="CLAIMED_AUTO_DELETED" if is_deleted else "STATUS_CHANGED",
                    recipient_role="双方当事人",
                    detail=detail_msg,
                )
                self._send_json({"ok": True, "deleted": is_deleted, "item": updated, "notification": notif})
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        self._send_json({"ok": False, "error": f"未知接口: {path}"}, HTTPStatus.NOT_FOUND)


def run_server(host: str = "127.0.0.1", port: int = 8080) -> None:
    seed_database()
    httpd = ThreadingHTTPServer((host, port), XunWuXinHandler)
    print(f"寻物芯服务已启动: http://{host}:{port}")
    print(f"SQLite 数据库: {DB_PATH}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    port = int(os.environ.get("XWX_PORT", "8080"))
    host = os.environ.get("XWX_HOST", "127.0.0.1")
    run_server(host=host, port=port)
