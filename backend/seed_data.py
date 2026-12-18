"""
校园失物样本图片生成器与数据库初始化脚本
----------------------------------------
生成 10 张高辨识度校园失物实物风格照片（模拟校园桌面/木桌/地砖实拍光照与阴影），
外加 2 张用于相似图片匹配演示的“同款不同光线角度”查询照片，确保双通道特征算法在冷启动下
能够真实计算出高区分度的相似度排序结果。
"""

from pathlib import Path
from typing import List, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from backend.database import DB_PATH, UPLOAD_DIR, add_message, create_item_transaction, init_db, query_items
from backend.notifier import dispatch_subscription_message


def _make_background(w: int, h: int, style: str, seed: int = 42) -> Image.Image:
    rng = np.random.default_rng(seed)
    arr = np.zeros((h, w, 3), dtype=np.float32)

    if style == "wood":
        base = np.array([196, 166, 134], dtype=np.float32)
        for y in range(h):
            grain = 10.0 * np.sin(y * 0.12 + seed) + 4.0 * np.sin(y * 0.45)
            arr[y, :, :] = base + grain
    elif style == "desk_light":
        base = np.array([228, 232, 236], dtype=np.float32)
        for y in range(h):
            arr[y, :, :] = base - (y / h) * 18.0
    elif style == "slate":
        base = np.array([180, 186, 194], dtype=np.float32)
        for x in range(w):
            arr[:, x, :] = base - (x / w) * 20.0
    else:  # warm_wood
        base = np.array([175, 140, 108], dtype=np.float32)
        for y in range(h):
            grain = 12.0 * np.sin(y * 0.09 + seed * 2)
            arr[y, :, :] = base + grain

    noise = rng.normal(0, 3.2, (h, w, 3)).astype(np.float32)
    arr = np.clip(arr + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _add_soft_shadow(img: Image.Image, bbox: Tuple[int, int, int, int], radius: int = 24, offset: Tuple[int, int] = (10, 14)) -> Image.Image:
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(shadow)
    x0, y0, x1, y1 = bbox
    ox, oy = offset
    d.rounded_rectangle([x0 + ox, y0 + oy, x1 + ox, y1 + oy], radius=radius, fill=(20, 24, 30, 88))
    shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    out = img.convert("RGBA")
    out.alpha_composite(shadow)
    return out.convert("RGB")


def _draw_notebook_and_key(path: Path, tilt: float = 0.0, brightness: float = 1.0) -> None:
    """棕色皮质笔记本 + 金属书签/钥匙（对应 PPT P4 场景图风格）"""
    img = _make_background(480, 360, "wood" if tilt == 0 else "warm_wood", seed=11 if tilt == 0 else 19)
    img = _add_soft_shadow(img, (120, 68, 360, 298), radius=18)
    d = ImageDraw.Draw(img)
    # 棕色封面
    d.rounded_rectangle([120, 68, 360, 298], radius=16, fill=(122, 68, 42), outline=(84, 44, 24), width=4)
    # 书脊压痕与缝线
    d.rectangle([136, 72, 152, 294], fill=(96, 52, 30))
    for y in range(84, 286, 14):
        d.line([(160, y), (160, y + 6)], fill=(198, 154, 108), width=2)
    # 浅金弹性绑带
    d.rectangle([318, 68, 336, 298], fill=(48, 34, 28))
    # 封面烫金矩形标签
    d.rounded_rectangle([188, 118, 296, 174], radius=6, fill=(142, 82, 52), outline=(214, 176, 118), width=2)
    d.line([(206, 138), (278, 138)], fill=(224, 192, 138), width=3)
    d.line([(218, 154), (266, 154)], fill=(210, 178, 126), width=2)
    # 铜色钥匙挂饰
    d.ellipse([212, 206, 246, 240], outline=(212, 170, 96), width=5)
    d.line([(244, 223), (298, 223)], fill=(212, 170, 96), width=5)
    d.line([(280, 223), (280, 236)], fill=(212, 170, 96), width=4)
    d.line([(292, 223), (292, 239)], fill=(212, 170, 96), width=4)

    if tilt != 0.0:
        img = img.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=(172, 138, 106))
    if brightness != 1.0:
        arr = np.clip(np.array(img, dtype=np.float32) * brightness, 0, 255).astype(np.uint8)
        img = Image.fromarray(arr)
    img.save(path, quality=92)


def _draw_thermos(path: Path, tilt: float = 0.0, brightness: float = 1.0) -> None:
    """深海蓝不锈钢保温杯"""
    img = _make_background(480, 360, "desk_light", seed=22 if tilt == 0 else 28)
    img = _add_soft_shadow(img, (186, 52, 294, 314), radius=26)
    d = ImageDraw.Draw(img)
    # 杯身
    d.rounded_rectangle([186, 98, 294, 314], radius=24, fill=(22, 78, 124), outline=(14, 52, 86), width=3)
    # 高光条
    d.rounded_rectangle([202, 114, 218, 296], radius=8, fill=(58, 124, 176))
    # 不锈钢杯盖
    d.rounded_rectangle([190, 52, 290, 104], radius=16, fill=(208, 216, 224), outline=(148, 158, 168), width=3)
    d.rectangle([190, 92, 290, 104], fill=(42, 52, 62))
    # 白色环带装饰
    d.rectangle([188, 236, 292, 254], fill=(235, 244, 250))

    if tilt != 0.0:
        img = img.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=(220, 225, 230))
    if brightness != 1.0:
        arr = np.clip(np.array(img, dtype=np.float32) * brightness, 0, 255).astype(np.uint8)
        img = Image.fromarray(arr)
    img.save(path, quality=92)


def _draw_earbuds(path: Path) -> None:
    """哑光黑蓝牙耳机充电盒"""
    img = _make_background(480, 360, "desk_light", seed=33)
    img = _add_soft_shadow(img, (150, 96, 330, 266), radius=42)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([150, 96, 330, 266], radius=44, fill=(32, 36, 44), outline=(16, 18, 24), width=4)
    d.line([(152, 156), (328, 156)], fill=(68, 76, 88), width=3)
    # 绿色电量指示灯
    d.ellipse([235, 174, 245, 184], fill=(46, 204, 113))
    # 顶部高光
    d.rounded_rectangle([176, 110, 304, 124], radius=6, fill=(56, 62, 74))
    img.save(path, quality=92)


def _draw_campus_card(path: Path) -> None:
    """天蓝色校园一卡通与卡套挂绳"""
    img = _make_background(480, 360, "wood", seed=44)
    img = _add_soft_shadow(img, (118, 92, 362, 268), radius=18)
    d = ImageDraw.Draw(img)
    # 挂绳
    d.line([(240, 20), (240, 94)], fill=(38, 128, 198), width=10)
    # 卡套
    d.rounded_rectangle([118, 92, 362, 268], radius=18, fill=(38, 146, 206), outline=(22, 102, 156), width=4)
    # 内卡
    d.rounded_rectangle([134, 108, 346, 252], radius=10, fill=(242, 248, 252))
    d.rectangle([134, 108, 346, 142], fill=(15, 118, 138))
    # 芯片
    d.rounded_rectangle([156, 166, 194, 196], radius=5, fill=(222, 186, 98), outline=(172, 136, 58), width=2)
    # 脱敏信息线条
    d.rectangle([212, 166, 322, 180], fill=(160, 174, 188))
    d.rectangle([212, 192, 294, 204], fill=(192, 204, 214))
    d.rectangle([212, 216, 272, 228], fill=(192, 204, 214))
    img.save(path, quality=92)


def _draw_umbrella(path: Path, color: Tuple[int, int, int], seed: int) -> None:
    """折叠晴雨伞"""
    img = _make_background(480, 360, "slate", seed=seed)
    img = _add_soft_shadow(img, (86, 132, 394, 224), radius=28)
    d = ImageDraw.Draw(img)
    # 伞套主体
    d.rounded_rectangle([112, 136, 376, 218], radius=34, fill=color, outline=(40, 44, 52), width=3)
    # 束带
    d.rectangle([218, 136, 244, 218], fill=(240, 242, 245))
    # 手柄
    d.rounded_rectangle([72, 152, 120, 202], radius=14, fill=(44, 48, 56))
    # 挂绳环
    d.arc([48, 158, 86, 196], start=90, end=270, fill=(44, 48, 56), width=4)
    img.save(path, quality=92)


def _draw_mouse(path: Path) -> None:
    """银灰色无线鼠标"""
    img = _make_background(480, 360, "desk_light", seed=66)
    img = _add_soft_shadow(img, (176, 72, 304, 288), radius=60)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([176, 72, 304, 288], radius=62, fill=(192, 198, 206), outline=(128, 136, 148), width=3)
    d.line([(240, 74), (240, 158)], fill=(120, 128, 138), width=3)
    d.line([(178, 158), (302, 158)], fill=(138, 146, 156), width=2)
    d.rounded_rectangle([232, 102, 248, 140], radius=6, fill=(46, 52, 60))
    img.save(path, quality=92)


def _draw_backpack(path: Path) -> None:
    """深灰黑色双肩包"""
    img = _make_background(480, 360, "slate", seed=77)
    img = _add_soft_shadow(img, (132, 54, 348, 314), radius=34)
    d = ImageDraw.Draw(img)
    # 提手
    d.arc([204, 30, 276, 86], start=180, end=360, fill=(36, 40, 48), width=10)
    # 包身
    d.rounded_rectangle([132, 62, 348, 312], radius=36, fill=(44, 50, 60), outline=(24, 28, 34), width=4)
    # 前袋
    d.rounded_rectangle([156, 178, 324, 294], radius=22, fill=(58, 66, 78), outline=(30, 34, 42), width=3)
    # 拉链线
    d.line([(168, 196), (312, 196)], fill=(180, 190, 202), width=3)
    d.rectangle([286, 192, 302, 202], fill=(16, 154, 168))
    img.save(path, quality=92)


def _draw_glasses_case(path: Path) -> None:
    """墨绿色硬壳眼镜盒"""
    img = _make_background(480, 360, "wood", seed=88)
    img = _add_soft_shadow(img, (104, 118, 376, 246), radius=46)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([104, 118, 376, 246], radius=48, fill=(34, 102, 86), outline=(20, 68, 56), width=4)
    d.line([(114, 182), (366, 182)], fill=(20, 68, 56), width=3)
    d.rounded_rectangle([208, 140, 272, 162], radius=6, fill=(214, 196, 156))
    img.save(path, quality=92)


def _draw_powerbank(path: Path) -> None:
    """白色数显充电宝"""
    img = _make_background(480, 360, "desk_light", seed=99)
    img = _add_soft_shadow(img, (162, 74, 318, 288), radius=22)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([162, 74, 318, 288], radius=22, fill=(246, 248, 250), outline=(196, 204, 214), width=3)
    # 数显黑窗
    d.rounded_rectangle([196, 108, 284, 156], radius=10, fill=(24, 30, 38))
    d.rectangle([216, 124, 232, 140], fill=(46, 213, 196))
    d.rectangle([240, 124, 256, 140], fill=(46, 213, 196))
    # 底部接口示意
    d.rounded_rectangle([214, 266, 266, 278], radius=4, fill=(176, 184, 196))
    img.save(path, quality=92)


def ensure_sample_images(upload_dir: Path = UPLOAD_DIR) -> dict:
    upload_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "notebook": upload_dir / "sample_notebook.png",
        "thermos": upload_dir / "sample_thermos.png",
        "earbuds": upload_dir / "sample_earbuds.png",
        "card": upload_dir / "sample_card.png",
        "red_umbrella": upload_dir / "sample_red_umbrella.png",
        "white_umbrella": upload_dir / "sample_white_umbrella.png",
        "mouse": upload_dir / "sample_mouse.png",
        "backpack": upload_dir / "sample_backpack.png",
        "glasses": upload_dir / "sample_glasses.png",
        "powerbank": upload_dir / "sample_powerbank.png",
        # 两张用于相似图检索演示的“不同角度/光线”查询图
        "query_notebook": upload_dir / "query_notebook_alt.png",
        "query_thermos": upload_dir / "query_thermos_alt.png",
    }

    _draw_notebook_and_key(files["notebook"], tilt=0.0, brightness=1.0)
    _draw_thermos(files["thermos"], tilt=0.0, brightness=1.0)
    _draw_earbuds(files["earbuds"])
    _draw_campus_card(files["card"])
    _draw_umbrella(files["red_umbrella"], (192, 52, 58), seed=55)
    _draw_umbrella(files["white_umbrella"], (236, 240, 244), seed=56)
    _draw_mouse(files["mouse"])
    _draw_backpack(files["backpack"])
    _draw_glasses_case(files["glasses"])
    _draw_powerbank(files["powerbank"])

    # 模拟真实失主拍摄：轻微旋转 + 暖光/暗光差异
    _draw_notebook_and_key(files["query_notebook"], tilt=5.5, brightness=0.92)
    _draw_thermos(files["query_thermos"], tilt=-4.0, brightness=1.06)
    return files


def seed_database(db_path: Path = DB_PATH, upload_dir: Path = UPLOAD_DIR) -> List[dict]:
    init_db(db_path)
    imgs = ensure_sample_images(upload_dir)

    existing = query_items(db_path=db_path)
    if existing:
        return existing

    records = [
        ("found", "棕色皮质笔记本（附铜色钥匙）", "学习文具", "图书馆", "2026-11-28",
         "在图书馆三楼东区自习桌拾获，棕色硬皮封皮带黑色绑带，夹有一枚铜色钥匙。", "138****5678", "林同学", imgs["notebook"]),
        ("found", "深海蓝不锈钢保温杯", "生活用品", "教学楼", "2026-11-29",
         "二教 305 教室课后遗留，深蓝色磨砂杯身带白色环带，银色杯盖。", "139****4321", "陈同学", imgs["thermos"]),
        ("found", "哑光黑无线蓝牙耳机盒", "数码电子", "食堂", "2026-11-29",
         "一食堂二楼靠窗餐桌拾获，黑色圆角充电盒，电量指示灯亮绿灯。", "150****8899", "周同学", imgs["earbuds"]),
        ("found", "天蓝色校园一卡通（带挂绳）", "证件卡套", "图书馆", "2026-11-30",
         "图书馆一楼闸机旁拾获，天蓝色卡套配蓝色挂绳，已做信息脱敏保管。", "137****4455", "赵同学", imgs["card"]),
        ("lost", "红色折叠晴雨伞", "生活用品", "操场", "2026-11-27",
         "晚间在南操场看台遗失，酒红色伞套带白色束带与黑色直柄。", "186****3322", "吴同学", imgs["red_umbrella"]),
        ("found", "白色极简折叠伞", "生活用品", "教学楼", "2026-11-30",
         "三教一楼大厅伞架旁拾获，纯白色伞套配深灰手柄。", "158****1122", "郑同学", imgs["white_umbrella"]),
        ("found", "银灰色静音无线鼠标", "数码电子", "图书馆", "2026-11-28",
         "图书馆四楼电子阅览室拾获，银灰色机身配黑色滚轮。", "136****3344", "孙同学", imgs["mouse"]),
        ("lost", "深灰黑色双肩电脑包", "箱包服饰", "操场", "2026-11-29",
         "操场东侧储物凳附近遗失，深灰黑色面料，前袋带青色拉链头。", "135****0011", "钱同学", imgs["backpack"]),
        ("found", "墨绿色硬壳眼镜盒", "生活用品", "食堂", "2026-11-30",
         "二食堂一楼窗口附近拾获，墨绿色硬壳材质，盒盖有米色铭牌。", "152****5566", "许同学", imgs["glasses"]),
        ("found", "白色数显便携充电宝", "数码电子", "教学楼", "2026-11-30",
         "一教 204 阶梯教室拾获，白色磨砂外壳，顶部黑色数显窗。", "131****6677", "何同学", imgs["powerbank"]),
    ]

    created = []
    for post_type, title, category, loc, dt, desc, contact, pub, img_path in records:
        item = create_item_transaction(
            post_type=post_type,
            title=title,
            category=category,
            location=loc,
            event_date=dt,
            description=desc,
            contact=contact,
            publisher_name=pub,
            existing_image_path=img_path,
            db_path=db_path,
            upload_dir=upload_dir,
        )
        created.append(item)

    # 为第一条记录预置一条真实留言与通知示范
    first_id = created[0]["id"]
    add_message(first_id, "拾获者", "林同学", "物品目前暂存在图书馆一楼服务台，失主核对封面特征后可线上确认认领。", db_path=db_path)
    dispatch_subscription_message(
        item_id=first_id,
        item_title=created[0]["title"],
        event_type="ITEM_PUBLISHED",
        recipient_role="拾获者",
        detail="已入库并完成双通道特征提取，进入「待认领」状态。",
        db_path=db_path,
    )
    return created


if __name__ == "__main__":
    items = seed_database()
    print(f"Seeded {len(items)} campus lost-and-found records into {DB_PATH}")
