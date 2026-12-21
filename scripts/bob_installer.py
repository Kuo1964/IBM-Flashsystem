#!/usr/bin/env python3
"""
IBM FlashSystem 專家系統 - 另一台 Mac 之 IBM Bob 一鍵安裝與資料庫搬運引擎
特色：
1. 100% 採用 Python 標準庫撰寫，全新 Mac 無須預裝任何第三方套件即可執行。
2. 自動完成 .venv 建立、套件安裝（含 fastembed 離線 768 維向量）、.env 配置、
   跨平台 MCP 啟動器與 IBM Bob (.bob/mcp.json, .bob/rules/, .bob/skills/) 配置。
3. 提供 export-db（來源機一鍵匯出資料庫包）、install（目標機一鍵安裝與可選自動匯入）
   及 verify（環境與資料庫完整性健檢）三大指令。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_REPO_URL: str = "https://github.com/Kuo1964/IBM-Flashsystem.git"
DEFAULT_BRANCH: str = "main"

# 預設安裝於 .bob/mcp.json 的自動放行唯讀工具清單
DEFAULT_ALWAYS_ALLOW_TOOLS: List[str] = [
    "search_flashsystem_kb",
    "inspect_redbook_toc",
    "read_pdf_pages",
    "verify_cli_commands",
    "audit_flashsystem_response",
    "check_query_ambiguity",
    "get_kb_stats",
    "ask_flashsystem_expert",
]


def _sanitize_hardcoded_paths(text: str) -> str:
    """移除文字中任何寫死的本機 macOS 使用者絕對路徑，替換為跨機器相對路徑"""
    # 將 /Users/<any_user>/.../.venv/bin/python 替換為 .venv/bin/python
    cleaned = re.sub(
        r"/Users/[^/\s]+/[^\s\"']*?\.venv/bin/python",
        ".venv/bin/python",
        text,
    )
    # 將 /Users/<any_user>/.../Knowledge_DB/ 替換為 ./
    cleaned = re.sub(
        r"/Users/[^/\s]+/[^\s\"']*?Knowledge_DB/",
        "./",
        cleaned,
    )
    return cleaned


def _copy_path_smart(src: Path, dst: Path) -> None:
    """智慧複製檔案或資料夾（macOS 同磁碟優先使用 APFS Copy-on-Write，失敗則自動回退標準複製）"""
    if src.is_dir():
        dst.parent.mkdir(parents=True, exist_ok=True)
        if platform.system() == "Darwin" and not dst.exists():
            # 嘗試 APFS 瞬時複製（同磁碟極速且不重複佔用區塊）
            proc = subprocess.run(
                ["cp", "-cR", str(src), str(dst)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if proc.returncode == 0:
                return
        shutil.copytree(src, dst, dirs_exist_ok=True)
    elif src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        if platform.system() == "Darwin":
            proc = subprocess.run(
                ["cp", "-c", str(src), str(dst)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if proc.returncode == 0:
                return
        shutil.copy2(src, dst)


def _ensure_executable(file_path: Path) -> None:
    """賦予腳本檔案可執行權限 (chmod +x)"""
    current_mode = file_path.stat().st_mode
    file_path.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def ensure_project_checkout(
    target_dir: Path,
    repo_url: str = DEFAULT_REPO_URL,
    branch: str = DEFAULT_BRANCH,
) -> Path:
    """確保目標目錄包含專案原始碼；若目錄不存在或為空則自動從 GitHub clone"""
    target_dir = target_dir.expanduser().resolve()
    if (target_dir / "mcp_server.py").is_file():
        return target_dir

    if target_dir.exists() and any(target_dir.iterdir()):
        # 若目標目錄已有檔案但非完整專案，直接返回由呼叫端決定
        return target_dir

    target_dir.parent.mkdir(parents=True, exist_ok=True)
    print(f"📥 正在從 GitHub 下載專案 ({repo_url}, 分支: {branch}) 至 {target_dir} ...")
    subprocess.run(
        ["git", "clone", "-b", branch, repo_url, str(target_dir)],
        check=True,
    )
    return target_dir


def setup_virtualenv(project_dir: Path, skip_pip: bool = False) -> Path:
    """建立獨立的 .venv 虛擬環境並安裝必要相依套件（含 fastembed 離線向量引擎）"""
    venv_dir = project_dir / ".venv"
    venv_python = venv_dir / "bin" / "python"

    if not venv_python.is_file():
        print(f"🐍 正在建立獨立 Python 虛擬環境：{venv_dir}")
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
    else:
        print(f"✅ 偵測到既有虛擬環境：{venv_dir}")

    if skip_pip:
        print("⏭️  已啟用 --skip-pip，略過套件下載與安裝步驟。")
        return venv_python

    print("📦 正在升級 pip 並安裝專案依賴套件...")
    subprocess.run([str(venv_python), "-m", "pip", "install", "--upgrade", "pip"], check=True)

    req_file = project_dir / "requirements.txt"
    if req_file.is_file():
        subprocess.run([str(venv_python), "-m", "pip", "install", "-r", str(req_file)], check=True)

    # 確保安裝離線 768 維向量模型 (fastembed) 與 YAML 解析支援，讓目標 Mac 免裝 Ollama 即可檢索
    print("🧠 正在安裝離線向量支援套件 (fastembed, PyYAML)...")
    subprocess.run(
        [str(venv_python), "-m", "pip", "install", "fastembed>=0.2.0", "PyYAML>=6.0.0"],
        check=True,
    )
    return venv_python


def ensure_env_file(project_dir: Path) -> Path:
    """安全建立或補齊 .env，預設指向本專案獨立的 ./vector_db，絕不覆蓋使用者既有金鑰"""
    env_file = project_dir / ".env"
    default_env_content = (
        "# IBM FlashSystem 專家系統 - 本機環境設定\n"
        "# 指向本專案目錄下獨立的向量資料庫（只需將 vector_db 拷貝至此處即可）\n"
        "VECTOR_DB_PATH=./vector_db\n"
        "\n"
        "# 本地 Ollama 位址（選配；若未安裝 Ollama，系統會自動透過 fastembed 離線計算 768 維向量）\n"
        "OLLAMA_HOST=http://localhost:11434\n"
        "\n"
        "# 選配外部 LLM 金鑰（若僅透過 IBM Bob 自身模型呼叫檢索/查證 MCP 工具，以下可完全留空）\n"
        "LLM_PROVIDER=gemini\n"
        "GEMINI_API_KEY=\n"
        "OPENAI_API_KEY=\n"
    )

    if not env_file.is_file():
        env_file.write_text(default_env_content, encoding="utf-8")
        print(f"📝 已建立預設環境檔：{env_file}")
        return env_file

    existing_text = env_file.read_text(encoding="utf-8")
    if not re.search(r"^\s*VECTOR_DB_PATH\s*=", existing_text, flags=re.MULTILINE):
        sep = "\n" if existing_text.endswith("\n") or not existing_text else "\n\n"
        env_file.write_text(existing_text + f"{sep}VECTOR_DB_PATH=./vector_db\n", encoding="utf-8")
        print(f"📝 已於既有 .env 補入 VECTOR_DB_PATH=./vector_db（保留原有金鑰）")
    else:
        print(f"✅ 保留既有環境檔：{env_file}")
    return env_file


def generate_bob_mcp_runner(project_dir: Path) -> Path:
    """建立跨機器、零硬編碼路徑的 scripts/run_bob_mcp.sh 啟動腳本"""
    scripts_dir = project_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    runner_path = scripts_dir / "run_bob_mcp.sh"

    script_content = """#!/usr/bin/env bash
# IBM FlashSystem 專家系統 - 跨 Mac 零硬編碼路徑 MCP 啟動器（供 IBM Bob 自動調用）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

# 自動載入專案根目錄下的 .env（確保 VECTOR_DB_PATH 等路徑變數優先於 config.py 生效）
if [ -f "${PROJECT_ROOT}/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "${PROJECT_ROOT}/.env"
  set +a
fi

# 若設定為相對路徑，轉為基於 PROJECT_ROOT 的絕對路徑確保子程序一致
if [ -n "${VECTOR_DB_PATH:-}" ] && [[ "${VECTOR_DB_PATH}" != /* ]]; then
  export VECTOR_DB_PATH="${PROJECT_ROOT}/${VECTOR_DB_PATH#./}"
fi

if [ -x "${PROJECT_ROOT}/.venv/bin/python" ]; then
  PYTHON_BIN="${PROJECT_ROOT}/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  PYTHON_BIN="$(command -v python)"
fi

export PYTHONPATH="${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
exec "${PYTHON_BIN}" "${PROJECT_ROOT}/mcp_server.py"
"""
    runner_path.write_text(script_content, encoding="utf-8")
    _ensure_executable(runner_path)
    return runner_path


def configure_ibm_bob(project_dir: Path) -> Dict[str, Any]:
    """建置 IBM Bob 原生專案配置（.bob/mcp.json、.bob/rules/、.bob/skills/）"""
    bob_dir = project_dir / ".bob"
    rules_dir = bob_dir / "rules"
    skills_dir = bob_dir / "skills"
    for d in (bob_dir, rules_dir, skills_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 1. 建立或安全合併 .bob/mcp.json
    mcp_json_path = bob_dir / "mcp.json"
    server_entry: Dict[str, Any] = {
        "command": "./scripts/run_bob_mcp.sh",
        "args": [],
        "disabled": False,
        "alwaysAllow": list(DEFAULT_ALWAYS_ALLOW_TOOLS),
    }

    if mcp_json_path.is_file():
        try:
            payload = json.loads(mcp_json_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                payload = {}
        except Exception:
            payload = {}
    else:
        payload = {}

    if not isinstance(payload.get("mcpServers"), dict):
        payload["mcpServers"] = {}
    payload["mcpServers"]["ibm-flashsystem-kb"] = server_entry
    mcp_json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 2. 同步或建立 .bob/rules/（自動清理所有本機絕對路徑）
    synced_rules: List[str] = []
    agents_rules_dir = project_dir / ".agents" / "rules"
    if agents_rules_dir.is_dir():
        for rule_file in sorted(agents_rules_dir.glob("*.md")):
            cleaned = _sanitize_hardcoded_paths(rule_file.read_text(encoding="utf-8"))
            dest_rule = rules_dir / rule_file.name
            dest_rule.write_text(cleaned, encoding="utf-8")
            synced_rules.append(rule_file.name)

    if not (rules_dir / "ibm-storage-guardrails.md").is_file():
        default_rule = (
            "---\n"
            "description: IBM FlashSystem 與 Storage Virtualize 原廠硬體架構、CLI 語法與引述防護欄\n"
            "globs: '**/*'\n"
            "alwaysApply: true\n"
            "---\n\n"
            "# IBM FlashSystem 領域防護欄\n\n"
            "1. 回答技術問題前，必須先呼叫 `search_flashsystem_kb` 等 MCP 工具查證官方手冊。\n"
            "2. 嚴禁輸出廢棄或虛構指令（如 `chnodeip`、`lserrorlog`、`lsdate`、`importvdisk`）。\n"
            "3. NVMe 控制機箱（FS5200~9600）未內建原生 SAS 連接埠；Volume Mirroring 最多 2 個 Copies。\n"
            "4. 每一條核心技術論點與步驟文末必須標註 `[來源: <檔名.pdf>, 第 <頁碼> 頁]`。\n"
        )
        (rules_dir / "ibm-storage-guardrails.md").write_text(default_rule, encoding="utf-8")
        synced_rules.append("ibm-storage-guardrails.md")

    # 3. 同步 .agents/skills/ 至 .bob/skills/（自動清理絕對路徑）
    synced_skills: List[str] = []
    agents_skills_dir = project_dir / ".agents" / "skills"
    if agents_skills_dir.is_dir():
        for skill_md in sorted(agents_skills_dir.rglob("SKILL.md")):
            rel_path = skill_md.relative_to(agents_skills_dir)
            dest_skill = skills_dir / rel_path
            dest_skill.parent.mkdir(parents=True, exist_ok=True)
            cleaned = _sanitize_hardcoded_paths(skill_md.read_text(encoding="utf-8"))
            dest_skill.write_text(cleaned, encoding="utf-8")
            synced_skills.append(str(rel_path))

    return {
        "mcp_json": str(mcp_json_path),
        "rules": synced_rules,
        "skills": synced_skills,
    }


def prepare_data_directories(project_dir: Path) -> Dict[str, Path]:
    """預先建立標準資料庫接收目錄，並清理斷裂符號連結"""
    vector_db_dir = project_dir / "vector_db"
    if vector_db_dir.is_symlink() and not vector_db_dir.exists():
        vector_db_dir.unlink()

    raw_data_dir = project_dir / "raw_data"
    pdfs_dir = raw_data_dir / "pdfs"
    manual_docs_dir = raw_data_dir / "manual_docs"

    for d in (vector_db_dir, raw_data_dir, pdfs_dir, manual_docs_dir):
        d.mkdir(parents=True, exist_ok=True)

    return {
        "vector_db": vector_db_dir,
        "raw_data": raw_data_dir,
        "pdfs": pdfs_dir,
        "manual_docs": manual_docs_dir,
        "fts5": raw_data_dir / "authoritative_pdfs_fts.sqlite3",
    }


def import_database_from_source(project_dir: Path, db_source: Path) -> Dict[str, bool]:
    """從使用者指定的外接硬碟或資料庫包自動偵測並拷貝 4 大核心資料庫資產"""
    db_source = db_source.expanduser().resolve()
    if not db_source.is_dir():
        raise FileNotFoundError(f"找不到資料庫來源目錄：{db_source}")

    targets = prepare_data_directories(project_dir)
    imported: Dict[str, bool] = {
        "vector_db": False,
        "pdfs": False,
        "manual_docs": False,
        "fts5": False,
    }

    # 1. 偵測並複製 vector_db（支援直接指向含 chroma.sqlite3 的資料夾或其上層目錄）
    vector_candidates = [db_source / "vector_db", db_source]
    for cand in vector_candidates:
        if (cand / "chroma.sqlite3").is_file():
            print(f"📂 正在匯入向量資料庫 (vector_db)：{cand} -> {targets['vector_db']}")
            # 若目標為空目錄，移除空殼以便 APFS cp -cR 直接生效
            if targets["vector_db"].is_dir() and not any(targets["vector_db"].iterdir()):
                targets["vector_db"].rmdir()
            _copy_path_smart(cand, targets["vector_db"])
            imported["vector_db"] = True
            break

    # 2. 偵測並複製官方 PDF 目錄
    pdf_candidates = [db_source / "raw_data" / "pdfs", db_source / "pdfs"]
    for cand in pdf_candidates:
        if cand.is_dir() and any(cand.glob("*.pdf")):
            print(f"📚 正在匯入官方 PDF 手冊：{cand} -> {targets['pdfs']}")
            if targets["pdfs"].is_dir() and not any(targets["pdfs"].iterdir()):
                targets["pdfs"].rmdir()
            _copy_path_smart(cand, targets["pdfs"])
            imported["pdfs"] = True
            break

    # 3. 偵測並複製 CLI 白名單 (manual_docs)
    manual_candidates = [db_source / "raw_data" / "manual_docs", db_source / "manual_docs"]
    for cand in manual_candidates:
        if cand.is_dir() and any(cand.iterdir()):
            print(f"📋 正在匯入官方 CLI 白名單：{cand} -> {targets['manual_docs']}")
            if targets["manual_docs"].is_dir() and not any(targets["manual_docs"].iterdir()):
                targets["manual_docs"].rmdir()
            _copy_path_smart(cand, targets["manual_docs"])
            imported["manual_docs"] = True
            break

    # 4. 偵測並複製 FTS5 全文索引
    fts_candidates = [
        db_source / "raw_data" / "authoritative_pdfs_fts.sqlite3",
        db_source / "authoritative_pdfs_fts.sqlite3",
    ]
    for cand in fts_candidates:
        if cand.is_file():
            print(f"🔎 正在匯入 FTS5 全文索引：{cand} -> {targets['fts5']}")
            _copy_path_smart(cand, targets["fts5"])
            imported["fts5"] = True
            break

    # 5. 選配：偵測並還原獨立 IBM Support 知識庫 (support_kb.sqlite3 與 support_vector_db)
    local_kb_dir = Path.home() / ".ibm_flashsystem_kb"
    local_kb_dir.mkdir(parents=True, exist_ok=True)
    sup_sqlite_candidates = [
        db_source / "support_kb" / "support_kb.sqlite3",
        db_source / "support_kb.sqlite3",
    ]
    for cand in sup_sqlite_candidates:
        if cand.is_file():
            dst_sqlite = local_kb_dir / "support_kb.sqlite3"
            print(f"📰 正在匯入 IBM Support 中繼資料與 FTS5：{cand} -> {dst_sqlite}")
            _copy_path_smart(cand, dst_sqlite)
            imported["support_sqlite"] = True
            break

    sup_vec_candidates = [
        db_source / "support_kb" / "support_vector_db",
        db_source / "support_vector_db",
    ]
    for cand in sup_vec_candidates:
        if cand.is_dir() and any(cand.iterdir()):
            dst_vec = local_kb_dir / "support_vector_db"
            print(f"🧠 正在匯入 IBM Support 獨立向量庫：{cand} -> {dst_vec}")
            if dst_vec.is_dir() and not any(dst_vec.iterdir()):
                dst_vec.rmdir()
            _copy_path_smart(cand, dst_vec)
            imported["support_vector_db"] = True
            break

    # 6. 選配：偵測並還原獨立第三層 IBM Community 社群參考庫
    comm_sqlite_candidates = [
        db_source / "community_qa" / "community_qa.sqlite3",
        db_source / "community_qa.sqlite3",
    ]
    for cand in comm_sqlite_candidates:
        if cand.is_file():
            dst_comm_sqlite = local_kb_dir / "community_qa.sqlite3"
            print(f"💬 正在匯入 IBM Community 社群參考庫 SQLite：{cand} -> {dst_comm_sqlite}")
            _copy_path_smart(cand, dst_comm_sqlite)
            imported["community_sqlite"] = True
            break

    comm_vec_candidates = [
        db_source / "community_qa" / "community_vector_db",
        db_source / "community_vector_db",
    ]
    for cand in comm_vec_candidates:
        if cand.is_dir() and any(cand.iterdir()):
            dst_comm_vec = local_kb_dir / "community_vector_db"
            print(f"💬 正在匯入 IBM Community 社群參考向量庫：{cand} -> {dst_comm_vec}")
            if dst_comm_vec.is_dir() and not any(dst_comm_vec.iterdir()):
                dst_comm_vec.rmdir()
            _copy_path_smart(cand, dst_comm_vec)
            imported["community_vector_db"] = True
            break

    return imported


def export_database_bundle(source_project_dir: Path, dest_dir: Path) -> Dict[str, Any]:
    """在來源 Mac 上將 4 大資料庫資產與雙擊安裝程式一鍵匯出至外接硬碟資料夾"""
    source_project_dir = source_project_dir.expanduser().resolve()
    dest_dir = dest_dir.expanduser().resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    exported: Dict[str, str] = {}
    missing: List[str] = []

    # 1. 尋找來源 vector_db（優先專案內，其次 ~/.ibm_flashsystem_kb/vector_db）
    home_vdb = Path.home() / ".ibm_flashsystem_kb" / "vector_db"
    proj_vdb = source_project_dir / "vector_db"
    vdb_src: Optional[Path] = None
    for cand in (proj_vdb, home_vdb):
        if (cand / "chroma.sqlite3").is_file():
            vdb_src = cand.resolve()
            break

    if vdb_src is not None:
        vdb_dst = dest_dir / "vector_db"
        print(f"📦 [1/4] 正在匯出向量資料庫 ({vdb_src}) -> {vdb_dst} ...")
        _copy_path_smart(vdb_src, vdb_dst)
        exported["vector_db"] = str(vdb_dst)
    else:
        missing.append("vector_db (chroma.sqlite3)")

    # 2. 匯出 raw_data/pdfs
    pdfs_src = source_project_dir / "raw_data" / "pdfs"
    if pdfs_src.is_dir() and any(pdfs_src.glob("*.pdf")):
        pdfs_dst = dest_dir / "raw_data" / "pdfs"
        print(f"📦 [2/4] 正在匯出官方 PDF 手冊 ({pdfs_src}) -> {pdfs_dst} ...")
        _copy_path_smart(pdfs_src, pdfs_dst)
        exported["pdfs"] = str(pdfs_dst)
    else:
        missing.append("raw_data/pdfs")

    # 3. 匯出 raw_data/manual_docs
    manual_src = source_project_dir / "raw_data" / "manual_docs"
    if manual_src.is_dir() and any(manual_src.iterdir()):
        manual_dst = dest_dir / "raw_data" / "manual_docs"
        print(f"📦 [3/4] 正在匯出官方 CLI 白名單 ({manual_src}) -> {manual_dst} ...")
        _copy_path_smart(manual_src, manual_dst)
        exported["manual_docs"] = str(manual_dst)
    else:
        missing.append("raw_data/manual_docs")

    # 4. 匯出 FTS5 索引
    fts_src = source_project_dir / "raw_data" / "authoritative_pdfs_fts.sqlite3"
    if fts_src.is_file():
        fts_dst = dest_dir / "raw_data" / "authoritative_pdfs_fts.sqlite3"
        print(f"📦 [4/4] 正在匯出 FTS5 全文索引 ({fts_src}) -> {fts_dst} ...")
        _copy_path_smart(fts_src, fts_dst)
        exported["fts5"] = str(fts_dst)
    else:
        missing.append("raw_data/authoritative_pdfs_fts.sqlite3")

    # 5. 匯出獨立 IBM Support 知識庫 (support_kb.sqlite3 與 support_vector_db，存在即一併打包)
    local_kb_dir = Path.home() / ".ibm_flashsystem_kb"
    sup_sqlite_src = local_kb_dir / "support_kb.sqlite3"
    if sup_sqlite_src.is_file():
        sup_sqlite_dst = dest_dir / "support_kb" / "support_kb.sqlite3"
        print(f"📦 [選配] 正在匯出 IBM Support 中繼資料庫 ({sup_sqlite_src}) -> {sup_sqlite_dst} ...")
        _copy_path_smart(sup_sqlite_src, sup_sqlite_dst)
        exported["support_sqlite"] = str(sup_sqlite_dst)

    sup_vec_src = local_kb_dir / "support_vector_db"
    if sup_vec_src.is_dir() and any(sup_vec_src.iterdir()):
        sup_vec_dst = dest_dir / "support_kb" / "support_vector_db"
        print(f"📦 [選配] 正在匯出 IBM Support 獨立向量庫 ({sup_vec_src}) -> {sup_vec_dst} ...")
        _copy_path_smart(sup_vec_src, sup_vec_dst)
        exported["support_vector_db"] = str(sup_vec_dst)

    # 6. 匯出獨立第三層 IBM Community 社群參考庫（存在即一併打包）
    comm_sqlite_src = local_kb_dir / "community_qa.sqlite3"
    if comm_sqlite_src.is_file():
        comm_sqlite_dst = dest_dir / "community_qa" / "community_qa.sqlite3"
        print(f"📦 [選配] 正在匯出 IBM Community 社群參考庫 ({comm_sqlite_src}) -> {comm_sqlite_dst} ...")
        _copy_path_smart(comm_sqlite_src, comm_sqlite_dst)
        exported["community_sqlite"] = str(comm_sqlite_dst)

    comm_vec_src = local_kb_dir / "community_vector_db"
    if comm_vec_src.is_dir() and any(comm_vec_src.iterdir()):
        comm_vec_dst = dest_dir / "community_qa" / "community_vector_db"
        print(f"📦 [選配] 正在匯出 IBM Community 社群參考向量庫 ({comm_vec_src}) -> {comm_vec_dst} ...")
        _copy_path_smart(comm_vec_src, comm_vec_dst)
        exported["community_vector_db"] = str(comm_vec_dst)

    # 順便附上一鍵雙擊安裝檔，帶到另一台 Mac 直接雙擊即可安裝
    installer_cmd = source_project_dir / "Install_FlashSystem_Bob.command"
    if installer_cmd.is_file():
        dst_cmd = dest_dir / "Install_FlashSystem_Bob.command"
        _copy_path_smart(installer_cmd, dst_cmd)
        _ensure_executable(dst_cmd)
        exported["installer_command"] = str(dst_cmd)

    return {
        "dest_dir": str(dest_dir),
        "exported": exported,
        "missing": missing,
        "ok": len(missing) == 0,
    }


def verify_installation(project_dir: Path) -> Dict[str, Any]:
    """檢查系統環境與 4 項資料庫資產是否皆已就緒"""
    project_dir = project_dir.expanduser().resolve()
    venv_python = project_dir / ".venv" / "bin" / "python"
    bob_mcp = project_dir / ".bob" / "mcp.json"
    runner = project_dir / "scripts" / "run_bob_mcp.sh"
    env_file = project_dir / ".env"
    vdb_sqlite = project_dir / "vector_db" / "chroma.sqlite3"
    pdfs_dir = project_dir / "raw_data" / "pdfs"
    pdf_count = len(list(pdfs_dir.glob("*.pdf"))) if pdfs_dir.is_dir() else 0
    fts5_file = project_dir / "raw_data" / "authoritative_pdfs_fts.sqlite3"
    manual_docs_dir = project_dir / "raw_data" / "manual_docs"
    manual_docs_ready = manual_docs_dir.is_dir() and any(manual_docs_dir.iterdir())

    env_checks = {
        "venv_python": venv_python.is_file(),
        "bob_mcp_json": bob_mcp.is_file(),
        "run_bob_mcp_executable": runner.is_file() and os.access(runner, os.X_OK),
        "env_file": env_file.is_file(),
    }
    db_checks = {
        "vector_db_sqlite": vdb_sqlite.is_file(),
        "pdfs_present": pdf_count > 0,
        "pdfs_count": pdf_count,
        "fts5_sqlite": fts5_file.is_file(),
        "manual_docs_present": manual_docs_ready,
    }

    env_ok = all(env_checks.values())
    db_ok = bool(
        db_checks["vector_db_sqlite"]
        and db_checks["pdfs_present"]
        and db_checks["fts5_sqlite"]
        and db_checks["manual_docs_present"]
    )

    return {
        "project_dir": str(project_dir),
        "env_ok": env_ok,
        "db_ok": db_ok,
        "ready_for_bob": env_ok and db_ok,
        "env_checks": env_checks,
        "db_checks": db_checks,
    }


def print_verification_report(report: Dict[str, Any]) -> None:
    """以清晰繁體中文印出安裝與資料庫健檢報告"""
    env_c = report["env_checks"]
    db_c = report["db_checks"]
    project_dir = report["project_dir"]

    print("\n" + "=" * 66)
    print("📋 IBM FlashSystem 專家系統 (IBM Bob 版) 安裝健檢報告")
    print("=" * 66)
    print(f"專案位置：{project_dir}\n")

    print("【一、系統與 IBM Bob 環境】")
    print(f"  {'✅' if env_c['venv_python'] else '❌'} Python 獨立虛擬環境 (.venv)")
    print(f"  {'✅' if env_c['bob_mcp_json'] else '❌'} IBM Bob MCP 配置 (.bob/mcp.json)")
    print(f"  {'✅' if env_c['run_bob_mcp_executable'] else '❌'} 跨機啟動腳本 (scripts/run_bob_mcp.sh)")
    print(f"  {'✅' if env_c['env_file'] else '❌'} 本機環境設定 (.env)")

    print("\n【二、本機知識庫資產（只需拷貝此 4 項）】")
    print(f"  {'✅' if db_c['vector_db_sqlite'] else '⚠️ '} 向量資料庫 (vector_db/chroma.sqlite3)")
    print(f"  {'✅' if db_c['pdfs_present'] else '⚠️ '} 官方 PDF 手冊 (raw_data/pdfs/，目前 {db_c['pdfs_count']} 本)")
    print(f"  {'✅' if db_c['fts5_sqlite'] else '⚠️ '} FTS5 全文索引 (raw_data/authoritative_pdfs_fts.sqlite3)")
    print(f"  {'✅' if db_c['manual_docs_present'] else '⚠️ '} 官方 CLI 白名單 (raw_data/manual_docs/)")

    print("\n" + "-" * 66)
    if report["ready_for_bob"]:
        print("🎉 系統環境與資料庫已 100% 就緒！請直接用 IBM Bob 開啟此資料夾即可開始使用。")
    elif report["env_ok"]:
        print("✅ 系統與 IBM Bob 環境已安裝完成！現在只需拷貝資料庫至以下對應路徑：")
        print(f"   1. vector_db/                       -> {project_dir}/vector_db/")
        print(f"   2. raw_data/pdfs/                   -> {project_dir}/raw_data/pdfs/")
        print(f"   3. raw_data/manual_docs/            -> {project_dir}/raw_data/manual_docs/")
        print(f"   4. authoritative_pdfs_fts.sqlite3   -> {project_dir}/raw_data/authoritative_pdfs_fts.sqlite3")
        print("   拷貝完成後，直接用 IBM Bob 開啟上述專案資料夾即可！")
    else:
        print("❌ 部分系統環境項目尚未就緒，請檢視上方 ❌ 標記後重新執行安裝。")
    print("=" * 66 + "\n")


def run_install(
    target_dir: Path,
    repo_url: str = DEFAULT_REPO_URL,
    branch: str = DEFAULT_BRANCH,
    db_source: Optional[Path] = None,
    skip_pip: bool = False,
) -> Dict[str, Any]:
    """執行完整一鍵安裝流程"""
    project_dir = ensure_project_checkout(target_dir=target_dir, repo_url=repo_url, branch=branch)
    prepare_data_directories(project_dir)
    setup_virtualenv(project_dir, skip_pip=skip_pip)
    ensure_env_file(project_dir)
    generate_bob_mcp_runner(project_dir)
    bob_summary = configure_ibm_bob(project_dir)

    imported: Dict[str, bool] = {}
    if db_source is not None:
        imported = import_database_from_source(project_dir, db_source)

    report = verify_installation(project_dir)
    report["bob_config"] = bob_summary
    report["imported"] = imported
    return report


def build_arg_parser() -> argparse.ArgumentParser:
    """建立命令列參數解析器"""
    parser = argparse.ArgumentParser(
        prog="bob_installer.py",
        description="IBM FlashSystem 專家系統 - 另一台 Mac 之 IBM Bob 一鍵安裝與資料庫搬運工具",
    )
    subparsers = parser.add_subparsers(dest="command", help="可用子指令")

    # install
    p_install = subparsers.add_parser("install", help="在目標 Mac 上執行一鍵安裝（可選配自動匯入外接硬碟資料庫）")
    p_install.add_argument(
        "--target-dir",
        type=str,
        default=str(Path(__file__).resolve().parents[1]),
        help="目標安裝資料夾路徑（預設為目前專案根目錄）",
    )
    p_install.add_argument("--repo-url", type=str, default=DEFAULT_REPO_URL, help="GitHub 儲存庫網址")
    p_install.add_argument("--branch", type=str, default=DEFAULT_BRANCH, help="欲安裝的 Git 分支名稱")
    p_install.add_argument("--db-source", type=str, default="", help="選填：外接硬碟資料庫包路徑，提供時會自動匯入")
    p_install.add_argument("--skip-pip", action="store_true", help="略過 pip 套件安裝（供離線或測試使用）")
    p_install.add_argument("--json", action="store_true", help="以純 JSON 格式輸出安裝結果")

    # export-db
    p_export = subparsers.add_parser("export-db", help="在來源 Mac 上一鍵匯出 4 大資料庫資產與安裝程式至外接硬碟")
    p_export.add_argument(
        "--source-dir",
        type=str,
        default=str(Path(__file__).resolve().parents[1]),
        help="來源專案根目錄",
    )
    p_export.add_argument("--dest", type=str, required=True, help="匯出目的地資料夾（例如外接 SSD 路徑）")
    p_export.add_argument("--json", action="store_true", help="以純 JSON 格式輸出匯出結果")

    # verify
    p_verify = subparsers.add_parser("verify", help="檢查指定目錄的 IBM Bob 環境與資料庫就緒狀態")
    p_verify.add_argument(
        "--target-dir",
        type=str,
        default=str(Path(__file__).resolve().parents[1]),
        help="要健檢的專案目錄",
    )
    p_verify.add_argument("--json", action="store_true", help="以純 JSON 格式輸出健檢結果")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """主程式入口"""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 0

    if args.command == "install":
        db_src = Path(args.db_source) if args.db_source.strip() else None
        report = run_install(
            target_dir=Path(args.target_dir),
            repo_url=args.repo_url,
            branch=args.branch,
            db_source=db_src,
            skip_pip=args.skip_pip,
        )
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print_verification_report(report)
        return 0 if report["env_ok"] else 1

    if args.command == "export-db":
        res = export_database_bundle(
            source_project_dir=Path(args.source_dir),
            dest_dir=Path(args.dest),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print("\n✅ 資料庫包匯出完成！目的地：", res["dest_dir"])
            if res["missing"]:
                print("⚠️  以下來源項目未找到（略過）：", ", ".join(res["missing"]))
            print("👉 請將此外接硬碟插上另一台 Mac，直接雙擊裡面的 Install_FlashSystem_Bob.command 即可一鍵安裝！")
        return 0 if res["ok"] else 1

    if args.command == "verify":
        report = verify_installation(Path(args.target_dir))
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print_verification_report(report)
        return 0 if report["ready_for_bob"] else 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
