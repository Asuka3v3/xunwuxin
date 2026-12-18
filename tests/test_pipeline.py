"""
寻物芯 · 端到端全链路自动化测试
覆盖：
1. L2/L3 样本初始化与双通道特征提取
2. L3 双通道图像相似度排序准确性（同款异光微斜图必须命中 Top1）
3. L2 三维硬筛（类别/地点/日期）与空数据边界
4. L2 异常输入拦截（缺图、标题过短、非法日期、联系方式自动脱敏）
5. L4 单向状态机闭环（待认领 -> 沟通中 -> 已认领）与终态锁定（禁止二次变更）
6. L5 订阅消息通知记录
"""

import tempfile
import unittest
from pathlib import Path

from backend.database import (
    add_message,
    create_item_transaction,
    get_item_by_id,
    get_recent_notifications,
    mask_contact,
    query_items,
    update_item_status,
)
from backend.feature_engine import compute_dual_similarity, extract_dual_features
from backend.notifier import dispatch_subscription_message
from backend.seed_data import ensure_sample_images, seed_database


class TestXunWuXinPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.upload_dir = Path(self.tmp.name) / "uploads"
        self.imgs = ensure_sample_images(self.upload_dir)
        seed_database(db_path=self.db_path, upload_dir=self.upload_dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_01_contact_masking(self):
        self.assertEqual(mask_contact("138" + "12345678"), "138****5678")
        self.assertEqual(mask_contact("wx_campus_01"), "wx****01")

    def test_02_dual_channel_similarity_ranks_target_top1(self):
        # 偏暗倾斜拍摄的棕色笔记本，应在全库 10 件物品中将“棕色皮质笔记本”排在 Top1
        q_feat = extract_dual_features(self.imgs["query_notebook"])
        items = query_items(include_features=True, db_path=self.db_path)
        scored = []
        for it in items:
            total, c_sim, v_sim = compute_dual_similarity(q_feat, it["features"])
            scored.append((total, c_sim, v_sim, it["title"]))
        scored.sort(key=lambda x: x[0], reverse=True)
        top_total, _, _, top_title = scored[0]
        self.assertIn("棕色皮质笔记本", top_title)
        self.assertGreater(top_total, 0.78)

        # 偏亮侧拍的深海蓝保温杯，也应在全库中命中“深海蓝不锈钢保温杯” Top1
        q_th = extract_dual_features(self.imgs["query_thermos"])
        scored_th = [
            (compute_dual_similarity(q_th, it["features"])[0], it["title"])
            for it in items
        ]
        scored_th.sort(key=lambda x: x[0], reverse=True)
        self.assertIn("深海蓝不锈钢保温杯", scored_th[0][1])

    def test_03_three_dimensional_hard_filter_and_empty_state(self):
        lib_items = query_items(location="图书馆", db_path=self.db_path)
        self.assertGreaterEqual(len(lib_items), 3)
        empty = query_items(category="数码电子", location="操场", date_from="2026-12-30", db_path=self.db_path)
        self.assertEqual(empty, [])

    def test_04_invalid_input_rejection(self):
        with self.assertRaises(ValueError):
            create_item_transaction(
                post_type="found",
                title="短",
                category="数码电子",
                location="图书馆",
                event_date="2026-12-01",
                description="足够长的有效描述文字",
                contact="138" + "00001111",
                publisher_name="测试",
                existing_image_path=self.imgs["earbuds"],
                db_path=self.db_path,
                upload_dir=self.upload_dir,
            )
        with self.assertRaises(ValueError):
            create_item_transaction(
                post_type="found",
                title="正常标题",
                category="数码电子",
                location="图书馆",
                event_date="2026/12/01",  # 非法日期格式
                description="足够长的有效描述文字",
                contact="138" + "00001111",
                publisher_name="测试",
                existing_image_path=self.imgs["earbuds"],
                db_path=self.db_path,
                upload_dir=self.upload_dir,
            )

    def test_05_state_machine_closed_loop_and_lock(self):
        items = query_items(db_path=self.db_path)
        target_id = items[0]["id"]

        add_message(target_id, "失主", "张同学", "封面里夹着一枚复古铜钥匙，方便下午去图书馆领取。", db_path=self.db_path)
        talking = update_item_status(target_id, "沟通中", db_path=self.db_path)
        self.assertEqual(talking["status"], "沟通中")
        self.assertFalse(talking["status_locked"])

        claimed = update_item_status(
            target_id, "已认领", auto_delete_on_claimed=True, db_path=self.db_path, upload_dir=self.upload_dir
        )
        self.assertEqual(claimed["status"], "已认领")
        self.assertTrue(claimed["deleted"])

        dispatch_subscription_message(
            item_id=target_id,
            item_title=claimed["title"],
            event_type="CLAIMED_AUTO_DELETED",
            recipient_role="双方当事人",
            detail="已确认认领，系统已自动删除该条失物记录。",
            db_path=self.db_path,
        )
        notifs = get_recent_notifications(5, db_path=self.db_path)
        self.assertTrue(any(n["event_type"] == "CLAIMED_AUTO_DELETED" for n in notifs))

        # 已认领自动删除后，记录不再存在于库中，且再次修改状态会抛出异常
        self.assertIsNone(get_item_by_id(target_id, db_path=self.db_path))
        with self.assertRaises(ValueError):
            update_item_status(target_id, "沟通中", db_path=self.db_path)

    def test_06_local_image_bytes_similarity_match(self):
        # 模拟前端从本地选取图片读取的原始字节流
        raw_bytes = self.imgs["query_notebook"].read_bytes()
        q_feat = extract_dual_features(raw_bytes)
        items = query_items(include_features=True, db_path=self.db_path)
        scored = sorted(
            [(compute_dual_similarity(q_feat, it["features"])[0], it["title"]) for it in items],
            key=lambda x: x[0],
            reverse=True,
        )
        self.assertIn("棕色皮质笔记本", scored[0][1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
