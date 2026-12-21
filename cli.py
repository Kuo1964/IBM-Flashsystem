"""
IBM FlashSystem 專家系統 - CLI 本地測試與管理工具
"""

import argparse
import json
import sys

import community_crawler
import community_store
import config
import fix_central_crawler
import ingest
import rag_core
import support_store
import support_sync
import vector_store


def main() -> None:
    parser = argparse.ArgumentParser(description="IBM FlashSystem 專家系統 CLI 工具")
    subparsers = parser.add_subparsers(dest="command", help="可執行的子命令")

    # 1. 檢索測試
    query_parser = subparsers.add_parser("query", help="測試查詢專家知識庫")
    query_parser.add_argument("text", type=str, help="查詢問題或關鍵字")
    query_parser.add_argument("--top_k", type=int, default=5, help="返回最相關筆數")

    # 2. 增量更新
    ingest_parser = subparsers.add_parser("ingest", help="執行增量更新掃描")
    ingest_parser.add_argument("--force-url", action="store_true", help="強制重新抓取與解析所有技術網頁 (不跳過)")
    ingest_parser.add_argument("--depth", type=int, default=3, help="網頁子連結遞迴抓取最大深度 (預設 3 層)")
    ingest_parser.add_argument("--max-pages", type=int, default=100, help="每個入口網頁最多抓取子頁面數 (預設 100 頁)")

    # 3. 狀態檢視
    subparsers.add_parser("stats", help="顯示當前知識庫與 IBM Support 庫統計資訊")

    # 4. IBM Support 增量與斷點續傳同步
    sync_parser = subparsers.add_parser("sync-support", help="背景增量同步 IBM Support Flashes/Alerts/Release Notes/相容性矩陣")
    sync_parser.add_argument("--force", action="store_true", help="重設斷點並強制重新檢查所有來源")
    sync_parser.add_argument("--tc", action="append", default=None, help="指定僅同步特定產品代碼（可重複指定，例如 --tc STPVGU）")
    sync_parser.add_argument("--no-matrix", action="store_true", help="略過 1 跳白名單 Release Notes 與相容性矩陣")
    sync_parser.add_argument("--only-two-hop", action="store_true", help="僅執行第 2 跳白名單種子（如 node/690527）增量補抓")
    sync_parser.add_argument("--only-technotes", action="store_true", help="僅補抓 4 大主力家族全類別 TechNotes / Troubleshooting / FAQ（跳過 Fix Central 下載頁）")
    sync_parser.add_argument("--max-pages", type=int, default=None, help="每個產品代碼最多抓取搜尋頁數")

    # 5. Fix Central / Release Notes 三軌結構化同步（每版已修正與未修正問題）
    rn_parser = subparsers.add_parser("sync-release-notes", help="三軌同步 Release Notes 與 APAR（解析每版已修正與尚未修正問題）")
    rn_parser.add_argument("--force", action="store_true", help="重設 Release Notes 斷點並強制重跑")
    rn_parser.add_argument("--local-dir", type=str, default=None, help="指定本機下載之 Release Notes HTML 目錄（預設 raw_data/release_notes）")
    rn_parser.add_argument("--no-track1", action="store_true", help="略過軌道一（公開 APAR 與既有庫回填）")
    rn_parser.add_argument("--no-track2", action="store_true", help="略過軌道二（DHE 自動探測補抓）")
    rn_parser.add_argument("--no-track3", action="store_true", help="略過軌道三（本機目錄匯入）")

    # 6. IBM Community 獨立第三層社群 Q&A 參考庫同步
    comm_parser = subparsers.add_parser("sync-community", help="同步 IBM FlashSystem Community Q&A（含跨群組擴展）至獨立第三層參考資料庫")
    comm_parser.add_argument("--force", action="store_true", help="重設斷點並強制全量重新掃描")
    comm_parser.add_argument("--max-pages", type=int, default=None, help="限制最大抓取頁數（預設自動掃完主群組 71 頁與相關群組）")
    comm_parser.add_argument("--no-cross-group", action="store_true", help="僅掃描 IBM FlashSystem 主群組，跳過跨群組擴展")

    args = parser.parse_args()

    if args.command == "query":
        print(f"\n🔍 正在使用中央零差別 RAG 核心檢索: '{args.text}' (Top {args.top_k}) ...\n")
        res = rag_core.process_query(query_text=args.text, top_k=args.top_k)

        sources = res.get("sources", [])
        answer = res.get("answer", "")

        if not sources:
            print("❌ 未找到匹配的技術資料。")
            return

        for idx, src in enumerate(sources, 1):
            print(f"[{idx}] 分數: {src['score']:.2f} | 來源: {src['source']} (頁碼 {src['page']})")

        print("\n=================== 資深專家解答 ===================")
        print(answer)
        print("===================================================\n")

    elif args.command == "ingest":
        ingest.run_ingestion(force_url=args.force_url, max_depth=args.depth, max_pages=args.max_pages)

    elif args.command == "sync-support":
        print("🔄 啟動 IBM Support 獨立知識庫增量同步（支援斷點續傳與跨產品代碼去重）...")
        try:
            summary = support_sync.run_support_sync(
                trigger_source="cli",
                force_full=args.force,
                target_tcs=args.tc,
                include_one_hop_matrix=not args.no_matrix,
                only_two_hop=args.only_two_hop,
                only_technotes=args.only_technotes,
                max_search_pages=args.max_pages,
            )
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        except support_sync.SyncAlreadyRunningError as err:
            print(f"⚠️ {err}")
            sys.exit(1)

    elif args.command == "sync-release-notes":
        print("🔄 啟動 Release Notes / APAR 三軌結構化同步（區分已修正與尚未修正問題）...")
        try:
            summary = fix_central_crawler.run_release_notes_sync(
                trigger_source="cli",
                force_full=args.force,
                local_dir=args.local_dir,
                enable_track1_apar=not args.no_track1,
                enable_track2_dhe=not args.no_track2,
                enable_track3_local=not args.no_track3,
            )
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        except support_sync.SyncAlreadyRunningError as err:
            print(f"⚠️ {err}")
            sys.exit(1)

    elif args.command == "sync-community":
        print("💬 啟動 IBM FlashSystem Community 獨立第三層社群參考庫同步（支援斷點續傳、跨群組擴展與去重）...")
        try:
            summary = community_crawler.run_community_sync(
                trigger_source="cli",
                force_full=args.force,
                max_pages=args.max_pages,
                include_cross_group=not args.no_cross_group,
            )
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        except support_sync.SyncAlreadyRunningError as err:
            print(f"⚠️ {err}")
            sys.exit(1)

    elif args.command == "stats":
        manifest = {}
        if config.MANIFEST_FILE.exists():
            try:
                manifest = json.loads(config.MANIFEST_FILE.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}
        pdf_count = sum(1 for v in manifest.values() if isinstance(v, dict) and v.get("type") == "pdf")
        url_count = sum(1 for v in manifest.values() if isinstance(v, dict) and v.get("type") == "url")
        sup_stats = support_store.get_support_store().get_sync_status()
        print("\n📊 IBM FlashSystem 專家知識庫統計:")
        print(f"  - 已載入紅皮書 (PDF): {pdf_count} 本")
        print(f"  - 已載入網頁連結 (URL): {url_count} 個")
        print(f"  - Manifest 總記錄數: {len(manifest)} 項")
        print("\n📰 IBM Support 獨立知識庫統計:")
        print(f"  - 總收錄通告/文件數: {sup_stats['total_documents']} 篇")
        print(f"  - 獨立向量切片數: {sup_stats['vector_chunks']} 筆")
        print(f"  - 分類分布: {sup_stats['by_doc_type']}")
        print(f"  - Release Note / APAR 結構化問題數: {sup_stats.get('release_note_issues_count', 0)} 條 ({sup_stats.get('by_issue_status', {})})")
        print(f"  - 斷點狀態: {sup_stats['checkpoints']}")
        last_sync = sup_stats.get("last_sync")
        if last_sync:
            print(f"  - 最近同步: {last_sync.get('started_at')} ({last_sync.get('status')})")
        else:
            print("  - 最近同步: 尚未執行")

        comm_stats = community_store.get_community_store().get_sync_status()
        print("\n💬 IBM FlashSystem Community 獨立參考庫統計（非官方參考）:")
        print(f"  - 總收錄討論串數: {comm_stats['total_threads']} 篇（具回覆: {comm_stats['threads_with_replies']} / 最佳解答: {comm_stats['threads_with_best_answer']}）")
        print(f"  - 獨立向量切片數: {comm_stats['vector_chunks']} 筆")
        print(f"  - 斷點狀態: {comm_stats['checkpoints']}")
        c_last = comm_stats.get("last_sync")
        if c_last:
            print(f"  - 最近同步: {c_last.get('started_at')} ({c_last.get('status')})\n")
        else:
            print("  - 最近同步: 尚未執行\n")
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
