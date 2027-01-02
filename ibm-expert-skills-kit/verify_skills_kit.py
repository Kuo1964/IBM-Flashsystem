#!/usr/bin/env python3
"""
IBM 產品專家系統製造工廠 (ibm-expert-skills-kit) 自動化品質與合規檢核工具
驗證：
1. 6 個 Skill 目錄皆存在且具備合法 YAML Frontmatter (name, description)。
2. SKILL.md 內所有相對檔案連結皆真實存在（無斷鏈）。
3. 所有 .py.tmpl 範本皆通過 Python 語法編譯 (py_compile)。
4. 所有 .yaml / .template.yaml 範本皆可正常解析。
5. 零硬編碼殘留檢查（無特定產品名、無特定產品錯誤碼/文件鍵、無私人本機帳號路徑、無真實 API Key）。
"""

from __future__ import annotations

import py_compile
import re
import sys
import tempfile
from pathlib import Path
from typing import List, Tuple

import yaml

KIT_ROOT: Path = Path(__file__).resolve().parent
SKILLS_DIR: Path = KIT_ROOT / "skills"

EXPECTED_SKILLS: List[str] = [
    "ibm-expert-factory",
    "ibm-kb-builder",
    "ibm-ssot-rag-engine",
    "ibm-portal-auth-admin",
    "ibm-kb-auto-sync",
    "ibm-expert-verify-deploy",
]

FORBIDDEN_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("特定產品名稱硬編碼 (FlashSystem)", re.compile(r"flashsystem", re.IGNORECASE)),
    ("特定產品名稱硬編碼 (Storage Scale)", re.compile(r"storage[\s_-]?scale", re.IGNORECASE)),
    ("特定產品錯誤碼前綴硬編碼", re.compile(r"\b(?:CMMVC|6027-)\b")),
    ("特定產品文件鍵硬編碼", re.compile(r"\b(?:STXKQY|SSZL24|SSYSP8)\b")),
    ("私人本機帳號路徑硬編碼", re.compile(r"/Users/johnkuo", re.IGNORECASE)),
    ("疑似外洩 API Key", re.compile(r"(AIzaSy[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{20,})")),
]


def check_frontmatter(skill_md: Path, expected_name: str) -> List[str]:
    """檢查 SKILL.md 的 YAML Frontmatter 是否合法。"""
    errors: List[str] = []
    text = skill_md.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        return [f"{skill_md}: 缺少 YAML Frontmatter 標頭"]
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except Exception as exc:
        return [f"{skill_md}: YAML 解析失敗 ({exc})"]

    if meta.get("name") != expected_name:
        errors.append(f"{skill_md}: frontmatter name={meta.get('name')!r} 與預期 {expected_name!r} 不符")
    if not str(meta.get("description", "")).strip():
        errors.append(f"{skill_md}: frontmatter 缺少 description")
    return errors


def check_markdown_links(skill_md: Path) -> List[str]:
    """檢查 SKILL.md 中引用的相對檔案連結是否存在。"""
    errors: List[str] = []
    text = skill_md.read_text(encoding="utf-8")
    for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
        if link.startswith(("http://", "https://", "#", "mailto:")):
            continue
        target = (skill_md.parent / link).resolve()
        if not target.exists():
            errors.append(f"{skill_md}: 斷鏈 -> {link}")
    return errors


def check_python_templates(skill_dir: Path) -> List[str]:
    """以 py_compile 驗證所有 .py.tmpl 範本的 Python 語法。"""
    errors: List[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for tmpl in sorted(skill_dir.rglob("*.py.tmpl")):
            tmp_py = Path(tmp) / tmpl.name.replace(".tmpl", "")
            tmp_py.write_text(tmpl.read_text(encoding="utf-8"), encoding="utf-8")
            try:
                py_compile.compile(str(tmp_py), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"{tmpl}: Python 語法錯誤 ({exc})")
    return errors


def check_yaml_templates(skill_dir: Path) -> List[str]:
    """驗證所有 .yaml 範本皆可正常解析。"""
    errors: List[str] = []
    for yml in sorted(skill_dir.rglob("*.yaml")):
        try:
            parsed = yaml.safe_load(yml.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                errors.append(f"{yml}: YAML 根節點須為字典")
        except Exception as exc:
            errors.append(f"{yml}: YAML 解析失敗 ({exc})")
    return errors


def check_forbidden_hardcoding(root: Path) -> List[str]:
    """掃描 skills/ 目錄所有檔案，確保零產品硬編碼與私密資訊殘留。"""
    errors: List[str] = []
    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file():
            continue
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        for label, pattern in FORBIDDEN_PATTERNS:
            if pattern.search(content):
                errors.append(f"{file_path}: 命中禁止規則 [{label}]")
    return errors


def main() -> int:
    """執行完整套件驗證並回傳退出碼。"""
    all_errors: List[str] = []

    for skill_name in EXPECTED_SKILLS:
        skill_dir = SKILLS_DIR / skill_name
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            all_errors.append(f"缺少技能主檔：{skill_md}")
            continue
        all_errors.extend(check_frontmatter(skill_md, skill_name))
        all_errors.extend(check_markdown_links(skill_md))
        all_errors.extend(check_python_templates(skill_dir))
        all_errors.extend(check_yaml_templates(skill_dir))

    all_errors.extend(check_forbidden_hardcoding(SKILLS_DIR))

    profile_tmpl = SKILLS_DIR / "ibm-expert-factory" / "templates" / "product_profile.template.yaml"
    try:
        parsed = yaml.safe_load(profile_tmpl.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict) and "product" in parsed and "sources" in parsed and "portal" in parsed
    except Exception as exc:
        all_errors.append(f"{profile_tmpl}: YAML 結構驗證失敗 ({exc})")

    if all_errors:
        print("❌ 驗證失敗，發現以下問題：")
        for err in all_errors:
            print(f"  - {err}")
        return 1

    print("✅ 全部 6 個 Skills 結構、連結、Python/YAML 範本語法與去硬編碼檢查皆 100% 通過！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
