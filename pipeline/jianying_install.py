#!/usr/bin/env python3
# ============================================================
# 把生成的剪映草稿「装」进剪映 Mac 的草稿列表
#
# 为什么要这一步：
#   剪映 Mac 版没有「导入 JSON」入口。草稿必须是留在剪映自己的草稿目录里、
#   并且登记在 root_meta_info.json 里，剪映启动时才会把它列出来。
#
# 用法：
#   # 1. 先退出剪映（Cmd+Q）——否则剪映退出时会把 root_meta_info 写回旧内容
#   # 2. 运行：
#   python3 pipeline/jianying_install.py --episode episodes_output/红楼梦
#
# 可选参数：
#   --name 草稿名      默认「打标室的日常·{题目}」
#   --root 草稿目录     默认 ~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft
#   --force            剪映在运行也强行装（不推荐）
# ============================================================

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).parent.parent
DEFAULT_ROOT = (Path.home() / "Movies" / "JianyingPro" / "User Data"
                / "Projects" / "com.lveditor.draft")
# 剪映主进程（不含常驻托盘 TrayHelper 和 GPU/渲染 helper）
APP_MAIN_RE = re.compile(r"/Contents/MacOS/VideoFusion-macOS(\s|$)")


def app_running() -> bool:
    try:
        out = subprocess.check_output(["ps", "-axo", "args"], text=True)
    except FileNotFoundError:
        return False
    return any(APP_MAIN_RE.search(line) for line in out.splitlines())


def _uid() -> str:
    return str(uuid.uuid4()).upper()


def install(episode_dir: str, name: str = "", root: str = "",
            force: bool = False, dry_run: bool = False) -> int:
    ep = Path(episode_dir)
    src = ep / "剪映草稿"
    info_path = src / "draft_info.json"
    meta_path = src / "draft_meta_info.json"

    if not info_path.exists() or not meta_path.exists():
        print(f"❌ 找不到 {info_path} / {meta_path}")
        print(f"   先跑：python3 pipeline/jianying_generator.py --episode {episode_dir}")
        return 1

    draft_root = Path(root).expanduser() if root else DEFAULT_ROOT
    if not draft_root.exists():
        print(f"❌ 剪映草稿目录不存在：{draft_root}")
        print("   打开一次剪映专业版，它会自己创建这个目录。")
        return 1

    if not root and app_running() and not force:
        print("⚠️ 剪映正在运行。请先 Cmd+Q 退出剪映再装——")
        print("   否则剪映退出时会把内存里的草稿列表写回 root_meta_info.json，")
        print("   把刚登记的草稿覆盖掉。")
        print("   （确实要现在装：加 --force，装完记得手动检查列表）")
        return 2

    draft_name = name or f"打标室的日常·{ep.name}"
    dest = draft_root / draft_name

    draft = json.loads(info_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    new_id = _uid()
    now_us = int(time.time() * 1e6)

    # ---- 1. 写目标文件夹 ----
    if not dry_run:
        if dest.exists():
            # 只替换我们自己的三个文件，不碰剪映可能生成的缓存目录
            for fn in ("draft_info.json", "draft_meta_info.json", "draft_cover.jpg"):
                p = dest / fn
                if p.exists():
                    p.unlink()
        else:
            dest.mkdir(parents=True)

        draft["id"] = new_id
        (dest / "draft_info.json").write_text(
            json.dumps(draft, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8")

        meta.update({
            "draft_id": new_id,
            "draft_name": draft_name,
            "draft_fold_path": str(dest),
            "draft_root_path": str(draft_root),
            "draft_cover": "draft_cover.jpg",
            "draft_timeline_materials_size_": (dest / "draft_info.json").stat().st_size,
            "tm_draft_create": now_us,
            "tm_draft_modified": now_us,
            "tm_duration": int(draft.get("duration") or 0),
        })
        (dest / "draft_meta_info.json").write_text(
            json.dumps(meta, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8")

        cover_src = src / "draft_cover.jpg"
        if cover_src.exists():
            shutil.copyfile(cover_src, dest / "draft_cover.jpg")

    # ---- 2. 登记到 root_meta_info.json ----
    root_meta_path = draft_root / "root_meta_info.json"
    if root_meta_path.exists():
        raw = root_meta_path.read_text(encoding="utf-8")
        root_meta = json.loads(raw)
    else:
        root_meta = {"all_draft_store": [], "draft_ids": 0, "root_path": str(draft_root)}

    store = root_meta.get("all_draft_store") or []
    # 同路径 / 同名 / 同 id 的旧登记先删掉（重复安装 == 更新）
    store = [
        e for e in store
        if e.get("draft_fold_path") != str(dest)
        and e.get("draft_id") != new_id
        and e.get("draft_name") != draft_name
    ]

    entry = {
        "cloud_draft_cover": False,
        "cloud_draft_sync": False,
        "draft_cloud_last_action_download": False,
        "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "",
        "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "",
        "draft_cover": str(dest / "draft_cover.jpg"),
        "draft_fold_path": str(dest),
        "draft_id": new_id,
        "draft_is_ai_shorts": False,
        "draft_is_cloud_temp_draft": False,
        "draft_is_infinite_canvas_draft": False,
        "draft_is_invisible": False,
        "draft_is_pippit_draft": False,
        "draft_is_web_article_video": False,
        "draft_json_file": str(dest / "draft_info.json"),
        "draft_name": draft_name,
        "draft_new_version": "",
        "draft_root_path": str(draft_root),
        "draft_timeline_materials_size": 0,
        "draft_type": "",
        "draft_web_article_video_enter_from": "",
        "pippit_avatar_url": "",
        "pippit_extra_info": "",
        "pippit_id": "",
        "pippit_user_name": "",
        "streaming_edit_draft_ready": True,
        "tm_draft_cloud_completed": "",
        "tm_draft_cloud_entry_id": -1,
        "tm_draft_cloud_modified": 0,
        "tm_draft_cloud_parent_entry_id": -1,
        "tm_draft_cloud_space_id": -1,
        "tm_draft_cloud_user_id": -1,
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_draft_removed": 0,
        "tm_duration": int(draft.get("duration") or 0),
    }
    store.append(entry)
    root_meta["all_draft_store"] = store
    root_meta["draft_ids"] = len(store)
    root_meta["root_path"] = str(draft_root)

    if not dry_run:
        if root_meta_path.exists():
            shutil.copyfile(root_meta_path, draft_root / "root_meta_info.json.bak")
        root_meta_path.write_text(
            json.dumps(root_meta, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8")

    # ---- 3. 汇报 ----
    dur_s = (draft.get("duration") or 0) / 1e6
    print(("🧪 [dry-run] " if dry_run else "✓ ") + f"已装进剪映草稿列表：{draft_name}")
    print(f"   草稿目录：{dest}")
    print(f"   时间线时长：{dur_s:.2f} 秒　|　draft_id：{new_id}")
    print(f"   已登记到：{root_meta_path}（旧文件备份为 root_meta_info.json.bak）")

    # 缺失素材提醒
    missing = []
    for v in (draft.get("materials") or {}).get("videos") or []:
        p = v.get("path") or ""
        if p and not Path(p).exists():
            missing.append(v.get("material_name") or p)
    if missing:
        print(f"   ⚠️ 有 {len(missing)} 个镜头视频文件还不存在，剪映里这些片段会显示缺失；")
        print("      视频生成后重跑 jianying_generator.py + 本脚本即可更新。")
    return 0


def main():
    parser = argparse.ArgumentParser(description="把剪映草稿装进剪映 Mac 的草稿列表")
    parser.add_argument("--episode", required=True, help="产物目录，比如 episodes_output/红楼梦")
    parser.add_argument("--name", default="", help="剪映里显示的草稿名（默认 打标室的日常·{题目}）")
    parser.add_argument("--root", default="", help="剪映草稿目录（默认 ~/Movies/JianyingPro/.../com.lveditor.draft）")
    parser.add_argument("--force", action="store_true", help="剪映正在运行也强行装")
    parser.add_argument("--dry-run", action="store_true", help="只检查不写文件")
    args = parser.parse_args()
    sys.exit(install(args.episode, args.name, args.root, args.force, args.dry_run))


if __name__ == "__main__":
    main()
