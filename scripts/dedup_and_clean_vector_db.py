"""
IBM FlashSystem RAG 向量庫清洗與無損去重重建工具

職責：
1. 以唯讀模式掃描原庫（預設 ~/.ibm_flashsystem_kb/vector_db）全部切片。
2. 剔除空/極短切片、IBM Docs 左側 TOC 導覽連結清單垃圾。
3. 剝除 IBM Docs 固定頁首/頁尾樣板（Focus sentinel、意見回饋提示等）。
4. 跨版本正規化內容雜湊去重（對齊 Storage Scale）：保留優先權為 pdf > text > 最新版本 web。
5. 直接從原庫 HNSW 索引無損讀取 768 維向量（零重算 Embedding 成本），寫入新目錄 vector_db_clean。
6. 僅建立主集合 ibm_flashsystem_kb（移除廢棄的 flashsystem_docs 與孤立目錄），並產出 JSON 統計報告。
"""

from __future__ import annotations

import argparse
import json
import pickle
import re
import shutil
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from parser import (
    compute_chunk_dedup_hash,
    is_toc_nav_chunk,
    strip_ibm_boilerplate,
)

DEFAULT_SRC_DB_DIR = Path.home() / ".ibm_flashsystem_kb" / "vector_db"
DEFAULT_DST_DB_DIR = Path.home() / ".ibm_flashsystem_kb" / "vector_db_clean"
DEFAULT_COLLECTION_NAME = "ibm_flashsystem_kb"
_URL_VERSION_RE = re.compile(r"/([0-9]+(?:\.[0-9]+){1,3})(?:/|\?|$)")


def parse_version_tuple(url: str) -> Tuple[int, ...]:
    """從 IBM Docs URL 擷取版本號元組（例如 9.2.0 -> (9, 2, 0)），供降冪比較。"""
    if not url:
        return (0,)
    match = _URL_VERSION_RE.search(url)
    if not match:
        return (0,)
    parts = []
    for token in match.group(1).split("."):
        try:
            parts.append(int(token))
        except ValueError:
            parts.append(0)
    return tuple(parts) if parts else (0,)


def extract_version_rank(url: str, doc_type: str) -> Tuple[int, Tuple[int, ...]]:
    """計算去重保留優先權：pdf (3) > text (2) > web (1)，同類型依版本號降冪保留最新。"""
    dtype = (doc_type or "").strip().lower()
    if dtype == "pdf":
        priority = 3
    elif dtype == "text":
        priority = 2
    else:
        priority = 1
    return (priority, parse_version_tuple(url))


def _find_collection_segments(conn: sqlite3.Connection, collection_name: str) -> Tuple[str, str, str, int]:
    """查詢目標集合的 collection_id、metadata_segment_id、vector_segment_id 與向量維度。"""
    cur = conn.cursor()
    row = cur.execute(
        "SELECT id, dimension FROM collections WHERE name = ? LIMIT 1",
        (collection_name,),
    ).fetchone()
    if not row:
        raise ValueError(f"找不到集合: {collection_name}")
    col_id, dim = row[0], int(row[1] or 768)
    segs = cur.execute(
        "SELECT id, scope FROM segments WHERE collection = ?",
        (col_id,),
    ).fetchall()
    meta_seg = next((s[0] for s in segs if s[1] == "METADATA"), "")
    vec_seg = next((s[0] for s in segs if s[1] == "VECTOR"), "")
    if not meta_seg or not vec_seg:
        raise ValueError(f"集合 {collection_name} 缺少 METADATA 或 VECTOR segment")
    return col_id, meta_seg, vec_seg, dim


def _load_metadata_for_ids(conn: sqlite3.Connection, row_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """批次讀取指定 row_id 清單的 metadata（不含 chroma:document）。"""
    result: Dict[int, Dict[str, Any]] = {}
    if not row_ids:
        return result
    cur = conn.cursor()
    chunk_size = 900
    for i in range(0, len(row_ids), chunk_size):
        batch = row_ids[i : i + chunk_size]
        placeholders = ",".join("?" for _ in batch)
        rows = cur.execute(
            f"""
            SELECT id, key, string_value, int_value, float_value, bool_value
            FROM embedding_metadata
            WHERE id IN ({placeholders}) AND key != 'chroma:document'
            """,
            batch,
        ).fetchall()
        for rid, key, sval, ival, fval, bval in rows:
            meta = result.setdefault(rid, {})
            if sval is not None:
                meta[key] = sval
            elif ival is not None:
                meta[key] = int(ival)
            elif fval is not None:
                meta[key] = float(fval)
            elif bval is not None:
                meta[key] = bool(bval)
    return result


def _load_meta_key_map(conn: sqlite3.Connection, meta_key: str) -> Dict[int, str]:
    """一次掃描讀取單一 metadata 欄位映射，供大規模排序去重使用（極省記憶體）。"""
    cur = conn.cursor()
    mapping: Dict[int, str] = {}
    cur.execute(
        "SELECT id, string_value FROM embedding_metadata WHERE key = ? AND string_value IS NOT NULL",
        (meta_key,),
    )
    while True:
        rows = cur.fetchmany(50000)
        if not rows:
            break
        for rid, val in rows:
            mapping[rid] = val
    return mapping


def _load_hnsw_id_to_label(hnsw_dir: Path) -> Dict[str, int]:
    """讀取 ChromaDB HNSW index_metadata.pickle 的 id_to_label 映射。"""
    meta_path = hnsw_dir / "index_metadata.pickle"
    if not meta_path.exists():
        raise FileNotFoundError(f"找不到 HNSW 索引 metadata: {meta_path}")
    with open(meta_path, "rb") as fp:
        data = pickle.load(fp)
    return dict(data.id_to_label)


def scan_and_plan_cleanup(
    src_db_dir: Path,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    batch_size: int = 20000,
) -> Tuple[Dict[int, Tuple[str, str]], Dict[str, Any]]:
    """
    唯讀掃描原庫，計算要保留的 (row_id -> (embedding_id, dedup_hash)) 與完整統計報告。
    """
    t0 = time.time()
    sqlite_path = src_db_dir / "chroma.sqlite3"
    if not sqlite_path.exists():
        raise FileNotFoundError(f"找不到 SQLite 資料庫: {sqlite_path}")

    conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    _, meta_seg, vec_seg, dim = _find_collection_segments(conn, collection_name)
    hnsw_dir = src_db_dir / vec_seg
    id_to_label = _load_hnsw_id_to_label(hnsw_dir)
    print(f"• 已載入 HNSW 映射：{len(id_to_label):,} 筆向量（維度 {dim}）", flush=True)

    print("• 預先載入 type 與 url 映射（用於 pdf > text > 最新版本 web 優先保留）...", flush=True)
    type_map = _load_meta_key_map(conn, "type")
    url_map = _load_meta_key_map(conn, "url")
    print(f"  - type_map: {len(type_map):,} 筆 | url_map: {len(url_map):,} 筆", flush=True)

    stats: Counter[str] = Counter()
    kept_types: Counter[str] = Counter()
    dropped_types: Counter[str] = Counter()

    # hash -> (rank, has_vec, row_id, embedding_id)
    best_by_hash: Dict[str, Tuple[Tuple[int, Tuple[int, ...]], int, int, str]] = {}

    cur = conn.cursor()
    cur.execute(
        """
        SELECT e.id, e.embedding_id, f.c0
        FROM embeddings e
        JOIN embedding_fulltext_search_content f ON f.id = e.id
        WHERE e.segment_id = ?
        """,
        (meta_seg,),
    )

    sample_dropped_toc: List[str] = []
    sample_kept: List[Dict[str, Any]] = []

    while True:
        rows = cur.fetchmany(batch_size)
        if not rows:
            break
        for rid, emb_id, raw_doc in rows:
            stats["total_scanned"] += 1
            doc = raw_doc or ""
            dtype = type_map.get(rid, "unknown")
            url = url_map.get(rid, "")

            if len(doc.strip()) < 30:
                stats["dropped_short_or_empty"] += 1
                dropped_types[dtype] += 1
                continue

            if is_toc_nav_chunk(doc):
                stats["dropped_toc_nav"] += 1
                dropped_types[dtype] += 1
                if len(sample_dropped_toc) < 3:
                    sample_dropped_toc.append(doc[:200].replace("\n", " "))
                continue

            cleaned = strip_ibm_boilerplate(doc)
            if len(cleaned) < 30:
                stats["dropped_boilerplate_only"] += 1
                dropped_types[dtype] += 1
                continue

            h = compute_chunk_dedup_hash(cleaned)
            rank = extract_version_rank(url, dtype)
            has_vec = 1 if emb_id in id_to_label else 0
            # 同雜湊優先保留：較高優先權 (pdf > text > 最新版 web)，若同權重則優先保留有 HNSW 向量者
            candidate_key = (rank, has_vec)

            prev = best_by_hash.get(h)
            if prev is None:
                best_by_hash[h] = (rank, has_vec, rid, emb_id)
                if len(sample_kept) < 5:
                    sample_kept.append({"id": rid, "type": dtype, "url": url, "preview": cleaned[:180]})
            else:
                stats["dropped_normalized_dup"] += 1
                prev_rank, prev_has_vec, prev_rid, _ = prev
                if candidate_key > (prev_rank, prev_has_vec):
                    dropped_types[type_map.get(prev_rid, "unknown")] += 1
                    best_by_hash[h] = (rank, has_vec, rid, emb_id)
                else:
                    dropped_types[dtype] += 1

        if stats["total_scanned"] % 400000 == 0:
            print(
                f"  ⏳ 已掃描 {stats['total_scanned']:,} 筆 | 目前保留候選 {len(best_by_hash):,} 筆 | "
                f"TOC 丟棄 {stats['dropped_toc_nav']:,} | 跨版重複丟棄 {stats['dropped_normalized_dup']:,}",
                flush=True,
            )

    conn.close()

    kept_map: Dict[int, Tuple[str, str]] = {}
    kept_with_vec = 0
    kept_without_vec = 0
    for h, (_, has_vec, rid, emb_id) in best_by_hash.items():
        kept_map[rid] = (emb_id, h)
        kept_types[type_map.get(rid, "unknown")] += 1
        if has_vec:
            kept_with_vec += 1
        else:
            kept_without_vec += 1

    report: Dict[str, Any] = {
        "src_db_dir": str(src_db_dir),
        "collection_name": collection_name,
        "vec_segment_id": vec_seg,
        "dimension": dim,
        "elapsed_seconds": round(time.time() - t0, 2),
        "total_scanned": stats["total_scanned"],
        "kept_total": len(kept_map),
        "kept_with_hnsw_vector": kept_with_vec,
        "kept_without_hnsw_vector": kept_without_vec,
        "dropped_total": stats["total_scanned"] - len(kept_map),
        "dropped_breakdown": {
            "short_or_empty": stats["dropped_short_or_empty"],
            "toc_nav_list": stats["dropped_toc_nav"],
            "boilerplate_only": stats["dropped_boilerplate_only"],
            "normalized_cross_version_dup": stats["dropped_normalized_dup"],
        },
        "kept_by_type": dict(kept_types.most_common()),
        "dropped_by_type": dict(dropped_types.most_common()),
        "sample_dropped_toc": sample_dropped_toc,
        "sample_kept": sample_kept,
    }
    return kept_map, report


def execute_rebuild_clean_db(
    src_db_dir: Path,
    dst_db_dir: Path,
    kept_map: Dict[int, Tuple[str, str]],
    report: Dict[str, Any],
    write_batch_size: int = 2000,
) -> None:
    """從原庫 HNSW 索引無損讀取保留切片的 768 維向量，重建乾淨的 ChromaDB 資料庫。"""
    import chromadb
    import hnswlib
    from chromadb.config import Settings

    t0 = time.time()
    if dst_db_dir.exists():
        print(f"• 移除舊的輸出目錄以確保乾淨重建：{dst_db_dir}", flush=True)
        shutil.rmtree(dst_db_dir)
    dst_db_dir.mkdir(parents=True, exist_ok=True)

    sqlite_path = src_db_dir / "chroma.sqlite3"
    vec_seg = report["vec_segment_id"]
    dim = int(report["dimension"])
    hnsw_dir = src_db_dir / vec_seg

    print("• 載入原庫 HNSW 向量索引（唯讀讀取向量，不重算 Embedding）...", flush=True)
    id_to_label = _load_hnsw_id_to_label(hnsw_dir)
    hnsw_index = hnswlib.Index(space="cosine", dim=dim)
    hnsw_index.load_index(
        str(hnsw_dir),
        is_persistent_index=True,
        max_elements=max(len(id_to_label), 1) + 1024,
    )

    print(f"• 初始化新庫：{dst_db_dir}", flush=True)
    dst_client = chromadb.PersistentClient(
        path=str(dst_db_dir),
        settings=Settings(anonymized_telemetry=False, allow_reset=False),
    )
    dst_collection = dst_client.get_or_create_collection(
        name=report["collection_name"],
        metadata={"hnsw:space": "cosine"},
    )

    conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    cur = conn.cursor()

    kept_ids_sorted = sorted(kept_map.keys())
    written_vec_count = 0
    skipped_no_vec_count = 0
    global_hashes: List[str] = []

    for i in range(0, len(kept_ids_sorted), write_batch_size):
        batch_rids = kept_ids_sorted[i : i + write_batch_size]
        placeholders = ",".join("?" for _ in batch_rids)
        doc_rows = cur.execute(
            f"SELECT id, c0 FROM embedding_fulltext_search_content WHERE id IN ({placeholders})",
            batch_rids,
        ).fetchall()
        doc_by_rid = {rid: (doc or "") for rid, doc in doc_rows}
        meta_by_rid = _load_metadata_for_ids(conn, batch_rids)

        ids_to_add: List[str] = []
        docs_to_add: List[str] = []
        metas_to_add: List[Dict[str, Any]] = []
        labels_to_fetch: List[int] = []

        for rid in batch_rids:
            emb_id, dedup_hash = kept_map[rid]
            global_hashes.append(dedup_hash)
            label = id_to_label.get(emb_id)
            if label is None:
                skipped_no_vec_count += 1
                continue
            cleaned_doc = strip_ibm_boilerplate(doc_by_rid.get(rid, ""))
            if not cleaned_doc:
                continue
            meta = meta_by_rid.get(rid, {})
            if not meta:
                meta = {"type": "unknown"}
            ids_to_add.append(emb_id)
            docs_to_add.append(cleaned_doc)
            metas_to_add.append(meta)
            labels_to_fetch.append(int(label))

        if ids_to_add:
            vectors = hnsw_index.get_items(labels_to_fetch)
            embeddings_list = [v.tolist() if hasattr(v, "tolist") else list(v) for v in vectors]
            dst_collection.add(
                ids=ids_to_add,
                embeddings=embeddings_list,
                documents=docs_to_add,
                metadatas=metas_to_add,
            )
            written_vec_count += len(ids_to_add)

        if (i + write_batch_size) % 20000 < write_batch_size:
            print(
                f"  💾 進度：{min(i + write_batch_size, len(kept_ids_sorted)):,}/{len(kept_ids_sorted):,} "
                f"| 已寫入向量 {written_vec_count:,} 筆 | 無原向量略過 {skipped_no_vec_count:,} 筆",
                flush=True,
            )

    conn.close()

    # 同步寫入無原 HNSW 向量但具檢索價值的保留切片（僅進 SQLite + FTS5，不塞假向量，對齊原庫混合檢索行為）
    fts_only_records: List[Tuple[str, str, Dict[str, Any]]] = []
    # 重新掃描一次補寫清單（僅針對 skipped_no_vec_count > 0）
    written_fts_only_count = 0
    if skipped_no_vec_count > 0:
        print(f"• 正在補寫 {skipped_no_vec_count:,} 筆無原向量保留切片至新庫 SQLite + FTS5（確保 CLI 手冊與紅皮書不遺失）...", flush=True)
        src_conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(str(dst_db_dir / "chroma.sqlite3"), timeout=60.0)
        src_cur = src_conn.cursor()
        dst_cur = dst_conn.cursor()

        _, dst_meta_seg, _, _ = _find_collection_segments(dst_conn, report["collection_name"])
        max_id_row = dst_cur.execute("SELECT COALESCE(MAX(id), 0) FROM embeddings").fetchone()
        next_id = int(max_id_row[0]) + 1

        no_vec_rids = [rid for rid in kept_ids_sorted if kept_map[rid][0] not in id_to_label]
        dst_cur.execute("BEGIN TRANSACTION")
        try:
            for i in range(0, len(no_vec_rids), write_batch_size):
                batch_rids = no_vec_rids[i : i + write_batch_size]
                placeholders = ",".join("?" for _ in batch_rids)
                doc_rows = src_cur.execute(
                    f"SELECT id, c0 FROM embedding_fulltext_search_content WHERE id IN ({placeholders})",
                    batch_rids,
                ).fetchall()
                doc_by_rid = {rid: (doc or "") for rid, doc in doc_rows}
                meta_by_rid = _load_metadata_for_ids(src_conn, batch_rids)

                emb_rows = []
                meta_rows = []
                fts_rows = []
                for rid in batch_rids:
                    emb_id, _ = kept_map[rid]
                    cleaned_doc = strip_ibm_boilerplate(doc_by_rid.get(rid, ""))
                    if len(cleaned_doc) < 30:
                        continue
                    cur_id = next_id
                    next_id += 1
                    seq_blob = int(cur_id).to_bytes(8, "big")
                    emb_rows.append((cur_id, dst_meta_seg, emb_id, seq_blob))
                    meta = meta_by_rid.get(rid, {}) or {"type": "unknown"}
                    meta_rows.append((cur_id, "chroma:document", cleaned_doc, None, None, None))
                    for k, v in meta.items():
                        if k == "chroma:document":
                            continue
                        if isinstance(v, bool):
                            meta_rows.append((cur_id, k, None, None, None, 1 if v else 0))
                        elif isinstance(v, int):
                            meta_rows.append((cur_id, k, None, v, None, None))
                        elif isinstance(v, float):
                            meta_rows.append((cur_id, k, None, None, v, None))
                        else:
                            meta_rows.append((cur_id, k, str(v), None, None, None))
                    fts_rows.append((cur_id, cleaned_doc))

                if emb_rows:
                    dst_cur.executemany(
                        "INSERT OR IGNORE INTO embeddings (id, segment_id, embedding_id, seq_id) VALUES (?, ?, ?, ?)",
                        emb_rows,
                    )
                    dst_cur.executemany(
                        "INSERT OR REPLACE INTO embedding_metadata (id, key, string_value, int_value, float_value, bool_value) VALUES (?, ?, ?, ?, ?, ?)",
                        meta_rows,
                    )
                    dst_cur.executemany(
                        "INSERT OR REPLACE INTO embedding_fulltext_search_content (id, c0) VALUES (?, ?)",
                        fts_rows,
                    )
                    written_fts_only_count += len(emb_rows)

                if (i + write_batch_size) % 80000 < write_batch_size:
                    print(
                        f"  📝 FTS5 補寫進度：{min(i + write_batch_size, len(no_vec_rids)):,}/{len(no_vec_rids):,} "
                        f"| 已補寫 {written_fts_only_count:,} 筆",
                        flush=True,
                    )

            # 同步更新 METADATA segment 的 max_seq_id (8-byte big-endian BLOB) 與重建 FTS5 倒排索引
            dst_cur.execute(
                "UPDATE max_seq_id SET seq_id = ? WHERE segment_id = ?",
                (int(next_id - 1).to_bytes(8, "big"), dst_meta_seg),
            )
            dst_cur.execute("INSERT INTO embedding_fulltext_search(embedding_fulltext_search) VALUES('rebuild')")
            dst_conn.commit()
        except Exception:
            dst_conn.rollback()
            raise
        finally:
            src_conn.close()
            dst_conn.close()

    # 同步落盤新庫對應的去重雜湊集合
    hashes_out = dst_db_dir / "global_content_hashes.json"
    hashes_out.write_text(json.dumps(sorted(set(global_hashes)), ensure_ascii=False), encoding="utf-8")

    # 對新庫 SQLite 執行 VACUUM 釋放空間
    dst_sqlite = dst_db_dir / "chroma.sqlite3"
    if dst_sqlite.exists():
        print("• 對新庫 chroma.sqlite3 執行 VACUUM 壓實...", flush=True)
        vconn = sqlite3.connect(str(dst_sqlite))
        vconn.execute("VACUUM")
        vconn.close()

    report["rebuild_elapsed_seconds"] = round(time.time() - t0, 2)
    report["written_with_vectors"] = written_vec_count
    report["written_fts_only"] = written_fts_only_count
    report["skipped_without_vectors_in_dst"] = 0
    report["dst_db_dir"] = str(dst_db_dir)

    report_out = dst_db_dir / "cleanup_report.json"
    report_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"✅ 乾淨向量庫建置完成！向量切片 {written_vec_count:,} 筆 + FTS5 補寫 {written_fts_only_count:,} 筆"
        f"（總計 {written_vec_count + written_fts_only_count:,} 筆，耗時 {report['rebuild_elapsed_seconds']}s）",
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="IBM FlashSystem RAG 向量庫清洗與無損去重重建工具")
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC_DB_DIR, help="原始 ChromaDB 目錄（唯讀）")
    parser.add_argument("--dst", type=Path, default=DEFAULT_DST_DB_DIR, help="輸出乾淨 ChromaDB 目錄")
    parser.add_argument("--collection", type=str, default=DEFAULT_COLLECTION_NAME, help="集合名稱")
    parser.add_argument("--dry-run", action="store_true", help="僅掃描統計不建立新庫")
    parser.add_argument("--execute", action="store_true", help="實際執行清洗並輸出至 --dst")
    parser.add_argument("--report", type=Path, default=None, help="統計報告 JSON 輸出路徑")
    args = parser.parse_args()

    do_execute = bool(args.execute) and not bool(args.dry_run)
    print("=" * 65)
    print(f"🧹 IBM FlashSystem RAG 向量庫去重清洗工具（模式：{'EXECUTE 重建' if do_execute else 'DRY-RUN 預覽'}）")
    print(f"   來源（唯讀）：{args.src}")
    print(f"   目標輸出目錄：{args.dst}")
    print("=" * 65, flush=True)

    kept_map, report = scan_and_plan_cleanup(args.src, collection_name=args.collection)

    print("\n--- 清洗掃描統計摘要 ---")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if do_execute:
        execute_rebuild_clean_db(args.src, args.dst, kept_map, report)
        print(json.dumps({
            "written_with_vectors": report["written_with_vectors"],
            "skipped_without_vectors_in_dst": report["skipped_without_vectors_in_dst"],
            "rebuild_elapsed_seconds": report["rebuild_elapsed_seconds"],
        }, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
