"""
IBM Support 背景增量同步管線
設計原則：
1. 零影響既有 16 GB 主向量庫，所有狀態與向量獨立寫入 SupportStore。
2. 檔案鎖（fcntl.flock）防併發重入，支援背景慢慢執行。
3. 斷點續傳（sync_checkpoints）：每完成一個主頁、一條延伸連結或一個搜尋分頁立即落盤，中斷後可無縫續跑。
4. 跨 9 個產品代碼全域去重：先合併 product_codes，已存在且未更新的 doc_id 直接跳過抓取。
"""

from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

import config
from support_crawler import (
    IBMSupportCrawler,
    _VERSION_PATTERN,
    derive_doc_id,
    extract_whitelisted_links,
    is_within_scope,
    parse_support_html_to_document,
)
from support_store import SupportStore, get_support_store


class SyncAlreadyRunningError(RuntimeError):
    """已有另一個 Support 同步作業正在執行中。"""


@contextmanager
def _acquire_sync_lock(lock_path: Path) -> Iterator[None]:
    """透過非阻塞檔案鎖防止多進程同時執行同步。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SyncAlreadyRunningError("IBM Support 同步作業已在背景執行中，請稍候再試。") from exc
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode("utf-8"))
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def is_sync_running(lock_path: Optional[Path] = None) -> bool:
    """非阻塞檢測目前是否有同步作業持有鎖。"""
    path = Path(lock_path or config.SUPPORT_SYNC_LOCK_FILE)
    if not path.exists():
        return False
    fd = os.open(str(path), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def load_support_sources(sources_file: Optional[Path] = None) -> Dict[str, Any]:
    """讀取宣告式 IBM Support 產品清單與白名單設定。"""
    path = Path(sources_file or config.SUPPORT_SOURCES_FILE)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def run_support_sync(
    trigger_source: str = "cli",
    force_full: bool = False,
    target_tcs: Optional[Sequence[str]] = None,
    include_one_hop_matrix: bool = True,
    only_two_hop: bool = False,
    include_technotes: bool = True,
    only_technotes: bool = False,
    max_search_pages: Optional[int] = None,
    commit_batch_size: int = 100,
    store: Optional[SupportStore] = None,
    crawler: Optional[IBMSupportCrawler] = None,
    sources_file: Optional[Path] = None,
    lock_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    執行 IBM Support 增量與斷點續傳同步管線。
    - force_full=True 會重設斷點檢查點並重新驗證所有來源。
    - target_tcs 可指定僅同步特定產品代碼（例如 ["STPVGU"]）。
    """
    active_store = store or get_support_store()
    sources_cfg = load_support_sources(sources_file)
    delay_cfg = sources_cfg.get("request_delay_seconds", [1.2, 2.0])
    active_crawler = crawler or IBMSupportCrawler(delay_range=(float(delay_cfg[0]), float(delay_cfg[1])))

    lookback_years = int(sources_cfg.get("lookback_years", config.SUPPORT_LOOKBACK_YEARS))
    min_version = str(sources_cfg.get("min_code_version", config.SUPPORT_MIN_VERSION))
    max_pages = int(max_search_pages or sources_cfg.get("max_search_pages_per_tc", 10))
    max_matrix_links = int(sources_cfg.get("max_matrix_links_per_home", 25))
    allowed_domains = sources_cfg.get("allowed_one_hop_domains", ["www.ibm.com"])
    allowed_prefixes = sources_cfg.get("allowed_one_hop_path_prefixes", ["/support/pages/", "/docs/en/"])
    keyword_rules = sources_cfg.get("one_hop_keyword_rules", {})

    products: List[Dict[str, Any]] = sources_cfg.get("products", [])
    if target_tcs:
        wanted = {c.strip().upper() for c in target_tcs if c and c.strip()}
        products = [p for p in products if str(p.get("tc", "")).upper() in wanted]

    active_lock = Path(lock_file or config.SUPPORT_SYNC_LOCK_FILE)

    with _acquire_sync_lock(active_lock):
        if force_full:
            active_store.reset_checkpoints(prefix="technote_tc:" if only_technotes else None)
        elif not only_two_hop and not only_technotes:
            # 若上一輪同步所有檢查點皆已完成（無 in_progress / failed），則開啟新一輪週期性增量掃描，
            # 避免每週排程因舊 checkpoint 全數為 done 而永久跳過新通告（既有文件仍靠 doc_id/modified_date 去重跳過）。
            cp_summary = active_store.get_sync_status().get("checkpoints") or {}
            has_unfinished = (cp_summary.get("in_progress", 0) + cp_summary.get("failed", 0)) > 0
            if cp_summary and not has_unfinished:
                active_store.reset_checkpoints()

        run_id = active_store.start_sync_run(trigger_source=trigger_source)
        counts = {"added": 0, "updated": 0, "skipped": 0, "errors": 0}
        error_notes: List[str] = []
        written_since_flush = 0

        def _record_write_and_maybe_flush(write_status: str, checkpoint_key: str, cursor_page: int, last_id: str) -> None:
            nonlocal written_since_flush
            counts[write_status] += 1
            if write_status in ("added", "updated"):
                written_since_flush += 1
                if commit_batch_size > 0 and written_since_flush >= commit_batch_size:
                    active_store.flush_wal()
                    active_store.upsert_checkpoint(
                        checkpoint_key,
                        status="in_progress",
                        cursor_page=cursor_page,
                        last_doc_id=last_id,
                        run_id=run_id,
                    )
                    written_since_flush = 0
                    print(
                        f"[SupportSync 批次落盤] 累計新增={counts['added']} 更新={counts['updated']} "
                        f"跳過={counts['skipped']} 錯誤={counts['errors']} (checkpoint={checkpoint_key}, page={cursor_page})",
                        flush=True,
                    )

        try:
            # 1. 依 Support Information 主頁去重分組（多個 tc 共用同一個家族主頁）
            home_groups: Dict[str, List[str]] = {}
            if not only_two_hop and not only_technotes:
                for prod in products:
                    home_url = str(prod.get("support_home_url", "")).strip()
                    tc = str(prod.get("tc", "")).strip().upper()
                    if home_url and tc:
                        home_groups.setdefault(home_url, []).append(tc)

            for home_url, tcs in home_groups.items():
                home_key = f"home:{derive_doc_id(home_url)}"
                cp = active_store.get_checkpoint(home_key)
                if not force_full and cp and cp.get("status") == "done":
                    continue

                active_store.upsert_checkpoint(home_key, status="in_progress", run_id=run_id)
                try:
                    html = active_crawler.fetch_html(home_url)
                    home_doc = parse_support_html_to_document(
                        url=home_url,
                        html=html,
                        product_codes=tcs,
                        default_type="support_home",
                    )
                    res = active_store.upsert_document(home_doc)
                    counts[res] += 1

                    # 1 跳白名單：Release Notes 與相容性矩陣
                    if include_one_hop_matrix:
                        one_hop_links = extract_whitelisted_links(
                            html=html,
                            base_url=home_url,
                            allowed_domains=allowed_domains,
                            allowed_prefixes=allowed_prefixes,
                            keyword_rules=keyword_rules,
                            max_links=max_matrix_links,
                        )
                        for link_url, link_type in one_hop_links:
                            link_doc_id = derive_doc_id(link_url)
                            link_key = f"onehop:{link_doc_id}"
                            link_cp = active_store.get_checkpoint(link_key)
                            if not force_full and link_cp and link_cp.get("status") == "done":
                                active_store.merge_product_codes(link_doc_id, tcs)
                                counts["skipped"] += 1
                                continue
                            try:
                                sub_doc = active_crawler.fetch_document(
                                    url=link_url,
                                    product_codes=tcs,
                                    default_type=link_type,
                                )
                                sub_res = active_store.upsert_document(sub_doc)
                                counts[sub_res] += 1
                                active_store.upsert_checkpoint(
                                    link_key, status="done", last_doc_id=link_doc_id, run_id=run_id
                                )
                            except Exception as sub_err:
                                counts["errors"] += 1
                                error_notes.append(f"onehop {link_url}: {sub_err}")
                                active_store.upsert_checkpoint(
                                    link_key,
                                    status="failed",
                                    last_doc_id=link_doc_id,
                                    run_id=run_id,
                                    error_message=str(sub_err)[:300],
                                )

                    active_store.upsert_checkpoint(
                        home_key, status="done", last_doc_id=home_doc.doc_id, run_id=run_id
                    )
                except Exception as home_err:
                    counts["errors"] += 1
                    error_notes.append(f"home {home_url}: {home_err}")
                    active_store.upsert_checkpoint(
                        home_key,
                        status="failed",
                        run_id=run_id,
                        error_message=str(home_err)[:300],
                    )

            # 1.5 第 2 跳精準白名單種子頁（例如 node/690527 Upgrade Planning 延伸之版本政策與相容性矩陣）
            second_hop_seeds: List[Dict[str, Any]] = sources_cfg.get("second_hop_seeds", [])
            if (include_one_hop_matrix or only_two_hop) and not only_technotes:
                for seed in second_hop_seeds:
                    seed_url = str(seed.get("seed_url", "")).strip()
                    if not seed_url:
                        continue
                    seed_id = derive_doc_id(seed_url)
                    seed_cp_key = f"twohop_seed:{seed_id}"
                    seed_cp = active_store.get_checkpoint(seed_cp_key)
                    if not force_full and not only_two_hop and seed_cp and seed_cp.get("status") == "done":
                        continue

                    seed_tcs = [str(c).strip().upper() for c in (seed.get("product_codes") or []) if str(c).strip()]
                    seed_prefixes = seed.get("allowed_path_prefixes") or allowed_prefixes
                    seed_excludes = seed.get("exclude_substrings") or ["ibmsearch"]
                    seed_max = int(seed.get("max_links", 30))

                    active_store.upsert_checkpoint(seed_cp_key, status="in_progress", run_id=run_id)
                    try:
                        seed_html = active_crawler.fetch_html(seed_url)
                        two_hop_links = extract_whitelisted_links(
                            html=seed_html,
                            base_url=seed_url,
                            allowed_domains=allowed_domains,
                            allowed_prefixes=seed_prefixes,
                            keyword_rules=keyword_rules,
                            max_links=seed_max,
                            exclude_substrings=seed_excludes,
                            require_keyword_match=False,
                        )
                        for link_url, link_type in two_hop_links:
                            link_doc_id = derive_doc_id(link_url)
                            link_key = f"twohop:{link_doc_id}"
                            existing_meta = active_store.get_document_meta(link_doc_id)
                            if not force_full and existing_meta is not None:
                                active_store.merge_product_codes(link_doc_id, seed_tcs)
                                counts["skipped"] += 1
                                active_store.upsert_checkpoint(
                                    link_key, status="done", last_doc_id=link_doc_id, run_id=run_id
                                )
                                continue
                            try:
                                sub_doc = active_crawler.fetch_document(
                                    url=link_url,
                                    product_codes=seed_tcs,
                                    default_type=link_type,
                                )
                                sub_res = active_store.upsert_document(sub_doc)
                                _record_write_and_maybe_flush(sub_res, link_key, 1, link_doc_id)
                                active_store.upsert_checkpoint(
                                    link_key, status="done", last_doc_id=link_doc_id, run_id=run_id
                                )
                            except Exception as sub_err:
                                counts["errors"] += 1
                                error_notes.append(f"twohop {link_url}: {sub_err}")
                                active_store.upsert_checkpoint(
                                    link_key,
                                    status="failed",
                                    last_doc_id=link_doc_id,
                                    run_id=run_id,
                                    error_message=str(sub_err)[:300],
                                )
                        active_store.flush_wal()
                        active_store.upsert_checkpoint(
                            seed_cp_key, status="done", last_doc_id=seed_id, run_id=run_id
                        )
                    except Exception as seed_err:
                        counts["errors"] += 1
                        error_notes.append(f"twohop_seed {seed_url}: {seed_err}")
                        active_store.upsert_checkpoint(
                            seed_cp_key,
                            status="failed",
                            run_id=run_id,
                            error_message=str(seed_err)[:300],
                        )

            # 2. 逐產品代碼同步 Flashes / Alerts / Security Bulletins（支援分頁斷點續傳與跨 tc 去重）
            for prod in ([] if (only_two_hop or only_technotes) else products):
                tc = str(prod.get("tc", "")).strip().upper()
                search_url = str(prod.get("search_url", "")).strip()
                if not tc or not search_url:
                    continue

                tc_key = f"tc:{tc}"
                cp = active_store.get_checkpoint(tc_key)
                start_page = 1
                if not force_full and cp:
                    if cp.get("status") == "done":
                        continue
                    if cp.get("status") in ("in_progress", "failed") and int(cp.get("cursor_page") or 0) >= 1:
                        start_page = int(cp["cursor_page"])

                active_store.upsert_checkpoint(
                    tc_key, status="in_progress", cursor_page=start_page, run_id=run_id
                )
                current_page = start_page
                try:
                    last_doc_id = ""
                    for page_num in range(start_page, max_pages + 1):
                        current_page = page_num
                        entries = active_crawler.fetch_ibmsearch_page_entries(search_url, page_num=page_num)
                        if not entries:
                            break

                        in_scope_count = 0
                        for entry in entries:
                            did = entry["doc_id"]
                            mod_date = entry.get("modified_date", "")
                            title_versions = _VERSION_PATTERN.findall(entry.get("title", ""))
                            if not is_within_scope(
                                mod_date, title_versions, lookback_years=lookback_years, min_version=min_version
                            ):
                                continue
                            in_scope_count += 1
                            last_doc_id = did

                            existing_meta = active_store.get_document_meta(did)
                            if (
                                not force_full
                                and existing_meta is not None
                                and (not mod_date or existing_meta.get("modified_date", "") >= mod_date)
                            ):
                                active_store.merge_product_codes(did, [tc])
                                counts["skipped"] += 1
                                continue

                            try:
                                doc = active_crawler.fetch_document(
                                    url=entry["url"],
                                    product_codes=[tc],
                                    default_type="flash",
                                    published_date=mod_date,
                                )
                                if not is_within_scope(
                                    doc.modified_date or doc.published_date,
                                    doc.affected_versions + doc.fixed_versions,
                                    lookback_years=lookback_years,
                                    min_version=min_version,
                                ):
                                    counts["skipped"] += 1
                                    continue
                                res = active_store.upsert_document(doc)
                                _record_write_and_maybe_flush(res, tc_key, page_num, did)
                            except Exception as doc_err:
                                counts["errors"] += 1
                                error_notes.append(f"doc {entry.get('url')}: {doc_err}")

                        # 每完成一頁立即寫入斷點，確保中斷重跑可從下一頁續傳
                        current_page = page_num + 1
                        active_store.upsert_checkpoint(
                            tc_key,
                            status="in_progress",
                            cursor_page=current_page,
                            last_doc_id=last_doc_id,
                            run_id=run_id,
                        )
                        if in_scope_count == 0:
                            # 本頁全數超出 3 年範圍，因清單為日期降冪排序，提前結束該產品線
                            break

                    active_store.upsert_checkpoint(
                        tc_key,
                        status="done",
                        cursor_page=max_pages + 1,
                        last_doc_id=last_doc_id,
                        run_id=run_id,
                    )
                except Exception as tc_err:
                    counts["errors"] += 1
                    error_notes.append(f"tc {tc}: {tc_err}")
                    active_store.upsert_checkpoint(
                        tc_key,
                        status="failed",
                        cursor_page=current_page,
                        run_id=run_id,
                        error_message=str(tc_err)[:300],
                    )

            # 3. 全類別 TechNotes / Troubleshooting / How-to / FAQ 增量補齊（不限 dc，僅收錄 /support/pages/node/）
            if (include_technotes or only_technotes) and not only_two_hop:
                tn_cfg = sources_cfg.get("technote_expansion") or {}
                tn_tcs = [str(c).strip().upper() for c in (tn_cfg.get("target_tcs") or []) if str(c).strip()]
                if target_tcs:
                    wanted_tn = {c.strip().upper() for c in target_tcs if c and c.strip()}
                    tn_tcs = [c for c in tn_tcs if c in wanted_tn]
                tn_max_pages = int(max_search_pages or tn_cfg.get("max_pages_per_tc", 25))
                only_node_pages = bool(tn_cfg.get("only_node_pages", True))

                for tc in tn_tcs:
                    tn_key = f"technote_tc:{tc}"
                    cp = active_store.get_checkpoint(tn_key)
                    start_page = 1
                    if not force_full and cp:
                        if cp.get("status") == "done":
                            continue
                        if cp.get("status") in ("in_progress", "failed") and int(cp.get("cursor_page") or 0) >= 1:
                            start_page = int(cp["cursor_page"])

                    search_url = f"https://www.ibm.com/support/pages/ibmsearch?tc={tc}&sortby=desc"
                    active_store.upsert_checkpoint(tn_key, status="in_progress", cursor_page=start_page, run_id=run_id)
                    current_page = start_page
                    try:
                        last_doc_id = ""
                        for page_num in range(start_page, tn_max_pages + 1):
                            current_page = page_num
                            entries = active_crawler.fetch_ibmsearch_page_entries(search_url, page_num=page_num)
                            if not entries:
                                break

                            in_scope_count = 0
                            for entry in entries:
                                entry_url = str(entry.get("url", "")).strip()
                                # 過濾掉 Fix Central 軟體下載卡片頁，僅收錄技術文章 /support/pages/node/
                                if only_node_pages and "/support/pages/node/" not in entry_url:
                                    continue

                                did = entry["doc_id"]
                                mod_date = entry.get("modified_date", "")
                                title_versions = _VERSION_PATTERN.findall(entry.get("title", ""))
                                if not is_within_scope(
                                    mod_date, title_versions, lookback_years=lookback_years, min_version=min_version
                                ):
                                    continue
                                in_scope_count += 1
                                last_doc_id = did

                                existing_meta = active_store.get_document_meta(did)
                                if (
                                    not force_full
                                    and existing_meta is not None
                                    and (not mod_date or existing_meta.get("modified_date", "") >= mod_date)
                                ):
                                    active_store.merge_product_codes(did, [tc])
                                    counts["skipped"] += 1
                                    continue

                                try:
                                    doc = active_crawler.fetch_document(
                                        url=entry_url,
                                        product_codes=[tc],
                                        default_type="technote",
                                        published_date=mod_date,
                                    )
                                    if not is_within_scope(
                                        doc.modified_date or doc.published_date,
                                        doc.affected_versions + doc.fixed_versions,
                                        lookback_years=lookback_years,
                                        min_version=min_version,
                                    ):
                                        counts["skipped"] += 1
                                        continue
                                    res = active_store.upsert_document(doc)
                                    _record_write_and_maybe_flush(res, tn_key, page_num, did)
                                except Exception as doc_err:
                                    counts["errors"] += 1
                                    error_notes.append(f"technote {entry_url}: {doc_err}")

                            current_page = page_num + 1
                            active_store.upsert_checkpoint(
                                tn_key,
                                status="in_progress",
                                cursor_page=current_page,
                                last_doc_id=last_doc_id,
                                run_id=run_id,
                            )
                            if in_scope_count == 0:
                                break

                        active_store.flush_wal()
                        active_store.upsert_checkpoint(
                            tn_key,
                            status="done",
                            cursor_page=tn_max_pages + 1,
                            last_doc_id=last_doc_id,
                            run_id=run_id,
                        )
                    except Exception as tn_err:
                        counts["errors"] += 1
                        error_notes.append(f"technote_tc {tc}: {tn_err}")
                        active_store.upsert_checkpoint(
                            tn_key,
                            status="failed",
                            cursor_page=current_page,
                            run_id=run_id,
                            error_message=str(tn_err)[:300],
                        )

            final_status = "success" if counts["errors"] == 0 else "partial"
            active_store.finish_sync_run(
                run_id=run_id,
                status=final_status,
                added_count=counts["added"],
                updated_count=counts["updated"],
                skipped_count=counts["skipped"],
                error_message=" | ".join(error_notes[:10]),
            )
            return {
                "run_id": run_id,
                "status": final_status,
                "counts": counts,
                "errors": error_notes[:10],
            }
        except Exception as fatal_err:
            active_store.finish_sync_run(
                run_id=run_id,
                status="failed",
                added_count=counts["added"],
                updated_count=counts["updated"],
                skipped_count=counts["skipped"],
                error_message=str(fatal_err)[:500],
            )
            raise
