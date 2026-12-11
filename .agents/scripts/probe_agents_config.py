#!/usr/bin/env python3
"""IBM FlashSystem Knowledge_DB 專案之 Harness² (.agents) 探針檢測與組合評估腳本。

本模組實作 Propose-Probe-Compose 工作流中的決定論探針（Deterministic Probe），
自動檢驗專案內 8 大外圍元件（System Prompt、Guardrails、Memory、Skills、
Tool Guidance、Scripts、Subagents、Plugins）的結構完整性與領域規則覆蓋率。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# 動態推導專案根目錄（無本機硬編碼路徑，支援獨立 Worktree 與跨機部署）
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]

# 定義必須攔截的 IBM Storage 禁用 CLI 指令清單
REQUIRED_BLOCKED_CLIS: tuple[str, ...] = (
    "chnodeip",
    "lserrorlog",
    "lserrorevent",
    "lsdate",
    "getdate",
    "lshyperswap",
)

# 定義必須隔離的高消耗日誌檔案清單
REQUIRED_EXCLUDED_LOGS: tuple[str, ...] = (
    "db_trace.log",
    "cloudflared.log",
    "vector_db/",
)


def probe_component_files(project_root: Path = PROJECT_ROOT) -> dict[str, bool]:
    """探針 1：檢查 .agents 目錄下對應 8 大元件的核心檔案是否齊備。"""
    agents_dir: Path = project_root / ".agents"
    expected_paths: dict[str, Path] = {
        "system_prompt_and_tool_guidance": agents_dir / "rules" / "workspace-navigation.md",
        "guardrails": agents_dir / "rules" / "ibm-storage-guardrails.md",
        "skills": agents_dir / "skills" / "rag-grounding-verification" / "SKILL.md",
        "subagents": agents_dir / "agents" / "storage-grounding-reviewer.md",
        "memory": agents_dir / "memory" / "improvement_harness.md",
        "scripts": agents_dir / "scripts" / "probe_agents_config.py",
        "core_prompts_module": project_root / "prompts.py",
        "middleware_ambiguity_detector": project_root / "universal_ambiguity_detector.py",
    }
    return {name: path.is_file() for name, path in expected_paths.items()}


def probe_invariant_edits(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """探針 2：驗證候選配置 A（通用不變性修改 Invariant Edits）的覆蓋率。"""
    nav_rule_path: Path = project_root / ".agents" / "rules" / "workspace-navigation.md"
    if not nav_rule_path.is_file():
        return {"passed": False, "coverage": 0.0, "missing_exclusions": list(REQUIRED_EXCLUDED_LOGS)}

    content: str = nav_rule_path.read_text(encoding="utf-8")
    missing: list[str] = [item for item in REQUIRED_EXCLUDED_LOGS if item not in content]
    coverage: float = (len(REQUIRED_EXCLUDED_LOGS) - len(missing)) / len(REQUIRED_EXCLUDED_LOGS)
    return {
        "passed": len(missing) == 0,
        "coverage": round(coverage, 4),
        "missing_exclusions": missing,
    }


def probe_domain_specific_edits(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """探針 3：驗證候選配置 B（領域特定修改 Domain-Specific Edits）的 CLI 與硬體防護覆蓋率。"""
    guardrail_path: Path = project_root / ".agents" / "rules" / "ibm-storage-guardrails.md"
    if not guardrail_path.is_file():
        return {
            "passed": False,
            "cli_blocklist_coverage": 0.0,
            "missing_clis": list(REQUIRED_BLOCKED_CLIS),
            "has_nvme_sas_rule": False,
            "has_citation_rule": False,
        }

    content: str = guardrail_path.read_text(encoding="utf-8")
    missing_clis: list[str] = [cli for cli in REQUIRED_BLOCKED_CLIS if cli not in content]
    cli_coverage: float = (len(REQUIRED_BLOCKED_CLIS) - len(missing_clis)) / len(REQUIRED_BLOCKED_CLIS)
    has_nvme_sas_rule: bool = "未內建任何原生 SAS 連接埠" in content
    has_citation_rule: bool = "[來源:" in content

    passed: bool = (len(missing_clis) == 0) and has_nvme_sas_rule and has_citation_rule
    return {
        "passed": passed,
        "cli_blocklist_coverage": round(cli_coverage, 4),
        "missing_clis": missing_clis,
        "has_nvme_sas_rule": has_nvme_sas_rule,
        "has_citation_rule": has_citation_rule,
    }


def compose_and_evaluate(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """對比並組合候選配置 A 與候選配置 B 的探針證據，輸出最終 Adopted Harness 評估報告。"""
    files_status: dict[str, bool] = probe_component_files(project_root)
    invariant_probe: dict[str, Any] = probe_invariant_edits(project_root)
    domain_probe: dict[str, Any] = probe_domain_specific_edits(project_root)

    all_files_ready: bool = all(files_status.values())
    overall_passed: bool = (
        all_files_ready
        and bool(invariant_probe["passed"])
        and bool(domain_probe["passed"])
    )

    return {
        "overall_passed": overall_passed,
        "component_files_status": files_status,
        "candidate_a_invariant_probe": invariant_probe,
        "candidate_b_domain_probe": domain_probe,
        "adopted_harness_decision": (
            "COMPOSED_CANDIDATE_A_AND_B" if overall_passed else "REQUIRES_REMEDIATION"
        ),
    }


def main() -> None:
    """執行探針檢測並以 JSON 格式輸出評估結果。"""
    report: dict[str, Any] = compose_and_evaluate(PROJECT_ROOT)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["overall_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
