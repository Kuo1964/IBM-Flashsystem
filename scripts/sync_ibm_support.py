#!/usr/bin/env python3
"""
IBM Support 獨立知識庫背景增量同步入口腳本
設計供 macOS launchd 每週排程或手動背景執行，搭配輪替日誌與斷點續傳，
全程零影響既有 16 GB 主向量庫運作。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import community_crawler
import fix_central_crawler
import support_sync


def _setup_logger() -> logging.Logger:
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "support_sync.log"

    logger = logging.getLogger("ibm_support_sync")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(
            str(log_file), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)
    return logger


def main() -> int:
    parser = argparse.ArgumentParser(description="IBM Support 背景增量同步腳本")
    parser.add_argument("--trigger", default="launchd", help="觸發來源標記（launchd / cli / manual）")
    parser.add_argument("--force", action="store_true", help="重設斷點並強制重新驗證所有來源")
    parser.add_argument("--tc", action="append", default=None, help="僅同步指定產品代碼")
    parser.add_argument("--no-matrix", action="store_true", help="略過 1 跳白名單 Release Notes 與相容性矩陣")
    parser.add_argument("--no-release-notes", action="store_true", help="略過三軌 Release Notes / APAR 結構化同步")
    parser.add_argument("--no-community", action="store_true", help="略過獨立第三層 IBM Community 社群參考庫增量同步")
    parser.add_argument("--max-pages", type=int, default=None, help="每產品代碼最大搜尋頁數")
    args = parser.parse_args()

    # 調降背景處理程序優先權，避免影響日常作業與 Web Portal 回應
    try:
        os.nice(15)
    except OSError:
        pass

    logger = _setup_logger()
    logger.info("開始執行 IBM Support 背景增量同步 (trigger=%s, force=%s, tc=%s)", args.trigger, args.force, args.tc)
    try:
        result = support_sync.run_support_sync(
            trigger_source=args.trigger,
            force_full=args.force,
            target_tcs=args.tc,
            include_one_hop_matrix=not args.no_matrix,
            max_search_pages=args.max_pages,
        )
        logger.info("Support 通告同步完成: %s", json.dumps(result, ensure_ascii=False))

        if not args.no_release_notes:
            rn_result = fix_central_crawler.run_release_notes_sync(
                trigger_source=args.trigger,
                force_full=args.force,
            )
            logger.info("Release Notes / APAR 三軌同步完成: %s", json.dumps(rn_result, ensure_ascii=False))

        if not args.no_community:
            comm_result = community_crawler.run_community_sync(
                trigger_source=args.trigger,
                force_full=args.force,
            )
            logger.info("IBM Community 社群參考庫增量同步完成: %s", json.dumps(comm_result, ensure_ascii=False))
        return 0
    except support_sync.SyncAlreadyRunningError as err:
        logger.warning("略過本次排程：%s", err)
        return 0
    except Exception as exc:
        logger.exception("IBM Support 同步失敗：%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
