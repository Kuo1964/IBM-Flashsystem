# -*- coding: utf-8 -*-
"""
Grounding Auditor - 官方手冊真理審計與反向向量檢索校驗引擎
負責：
1. 提取回答中的所有 CLI 指令，比對 497 筆官方白名單庫
2. 自動捕捉並糾正大模型的幻想指令 (如 importvdisk -> mkvdisk -image, mkstoragepartition -> managegrid 等)
3. 提取回答中的所有 CMMVC / 事件代碼，比對官方錯誤碼字典庫
4. 對大模型的回答執行反向向量比對 (Reverse Semantic Grounding)
"""

import re
import json
import sqlite3
from pathlib import Path
from typing import Dict, List, Tuple, Any

import config

class GroundingAuditor:
    # 類別級別官方 CLI 手冊指令規格與旗標快取 (避免每次實例化重複開啟 1,216 頁 PDF)
    _MANUAL_COMMAND_INDEX: Dict[str, Dict[str, Any]] = {}
    _CMD_SPEC_CACHE: Dict[str, Dict[str, Any]] = {}

    def __init__(self):
        # 1. 載入官方 497 筆 CLI 指令白名單
        self.whitelist_file = config.RAW_DATA_DIR / "manual_docs" / "official_cli_commands_whitelist.json"
        self.cli_whitelist = {}
        if self.whitelist_file.exists():
            with open(self.whitelist_file, "r", encoding="utf-8") as f:
                self.cli_whitelist = json.load(f)
                
        # 官方特許常用標準工具與複製/遷移/3-Site/分區指令白名單 (涵蓋 8.5~9.1.x)
        self.builtin_utils = {
            "ping", "showtimezone", "lstimezones", "applysoftware", "svcupgradepack",
            "satask", "sainfo", "svctask", "svcinfo", "svc_check", "systemctl",
            "mkpartnership", "chpartnership", "rmpartnership", "lspartnership",
            "mkrcrelationship", "chrcrelationship", "rmrcrelationship", "lsrcrelationship",
            "startrcrelationship", "stoprcrelationship",
            "lsrcconsistgrp", "startrcconsistgrp", "stoprcconsistgrp", "rmrcconsistgrp", "chrcconsistgrp",
            "mkvdisk", "chvdisk", "rmvdisk", "lsvdisk",
            "addvolumecopy", "rmvolumecopy", "rmvdiskcopy", "migratevdisk", "lsvdiskmigrate", "lsvdiskcopy",
            "movevolume", "cfgportip", "mkportset", "chportset", "rmportset", "lsportset",
            "addfcportsetmember", "mkreplicationpolicy", "lsreplicationpolicy", "rmreplicationpolicy",
            "mkvolumegroup", "chvolumegroup", "lsvolumegroup", "rmvolumegroup",
            "chvolumegroupreplication", "lsvolumegroupreplication",
            "mkpartition", "chpartition", "lspartition", "rmpartition", "mergepartition",
            "lsgrid", "lsgridmembers", "lsgridpartition", "lsgridsystem", "managegrid",
            "lsiogrp", "chiogrp", "lsquorum", "chquorum", "mkipquorum", "mksite", "lsmdiskgrp", "chmdiskgrp",
            "lsmdisk", "lsarray", "lsdrive", "lsnode", "rmnode", "rmnodecanister",
            "chhost", "lshost", "chsystem", "lssystem", "lsenclosurecanister",
            "lsportip", "lsportethernet", "chportethernet", "chmigratestatus", "lsmigrate", "migrateexts",
            "ls3siteconfig", "ch3siteconfig", "mk3siteconfig", "rm3siteconfig",
            "ls3sitercconsistgrp", "ch3sitercconsistgrp", "stop3sitercconsistgrp", "rm3sitercconsistgrp", "start3sitercconsistgrp",
            "ls3sitercrelationship", "mk3sitercrelationship", "rm3sitercrelationship",
            "convertrcrelationship", "stop3sitecg", "rm3sitecg"
        }

        # 2. 核心已知非官方幻想指令 ➔ 官方真理指令精確對照映射表
        self.known_hallucination_map = {
            "importvdisk": {
                "real_command": "mkvdisk -image -mdisk <mdisk_name> -mdiskgrp <pool_name> -iogrp <iogrp_name>",
                "reason": "IBM Storage Virtualize 9.1.0 手冊中無 importvdisk 指令，將外部陣列 Image Mode LUN 接入虛擬化的官方指令為 mkvdisk -image",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 791 頁"
            },
            "mkstoragepartition": {
                "real_command": "mkpartition -name <partition_name> [-replicationpolicy <policy_name>]",
                "reason": "IBM Storage Virtualize 9.1.0 官方 CLI 手冊無 mkstoragepartition 指令，建立儲存分區之唯一合法標準指令為 mkpartition",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 527 頁"
            },
            "lsstoragepartition": {
                "real_command": "lspartition / lsgridpartition",
                "reason": "IBM Storage Virtualize 9.1.0 官方查詢儲存分區之標準指令為 lspartition 或 lsgridpartition，無 lsstoragepartition 指令",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 434, 495 頁"
            },
            "chstoragepartition": {
                "real_command": "chpartition -location <remote_system> <partition_name>",
                "reason": "IBM Storage Virtualize 9.1.0 官方修改或遷移儲存分區之標準指令為 chpartition",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 517 頁"
            },
            "restorevolumegroup": {
                "real_command": "chvolumegroup",
                "reason": "Safeguarded 快照恢復與狀態管理官方指令為 chvolumegroup 或建立 Thin-clone 磁區",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 748 頁"
            },
            "manageflashgrid": {
                "real_command": "managegrid",
                "reason": "manageflashgrid 為 8.7.3 早期前綴，9.1.0 已全面標準化為 managegrid",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 431 頁"
            },
            "mkquorumapp": {
                "real_command": "下載並部署 IP Quorum Java 應用程式套件 (Management GUI / REST API)",
                "reason": "IBM Storage Virtualize 仲裁應用無 mkquorumapp CLI 指令，應由 GUI 下載 IP Quorum Java 應用程式部署包或透過 mkipquorum / lsquorum 配置仲裁",
                "pdf_ref": "SG24-8569 第 113 頁"
            },
            "lserrorlog": {
                "real_command": "lseventlog",
                "reason": "IBM Storage Virtualize 官方唯一錯誤與事件查詢指令為 lseventlog",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 270 頁"
            },
            "lserrorevent": {
                "real_command": "lseventlog",
                "reason": "IBM Storage Virtualize 官方唯一錯誤與事件查詢指令為 lseventlog",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 270 頁"
            },
            "lsdate": {
                "real_command": "showtimezone",
                "reason": "系統時間查詢官方指令為 showtimezone 或 lstimezones",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 246 頁"
            },
            "lshyperswap": {
                "real_command": "lsvdisk / lsquorum",
                "reason": "HyperSwap 狀態查詢官方指令為 lsvdisk 與 lsquorum",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 208, 762 頁"
            },
            "lsreplicationvolumegroup": {
                "real_command": "lsreplicationpolicy / lsvolumegroup",
                "reason": "複製原則與磁區群組查詢指令為 lsreplicationpolicy 與 lsvolumegroup",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 386, 786 頁"
            },
            "chnodeip": {
                "real_command": "chportethernet -mtu <1500|9000> <port_id>",
                "reason": "chnodeip 為早期版本已廢棄 (Deprecated) 指令，IBM Storage Virtualize 9.1.0 官方修改乙太網路埠 MTU 與屬性之唯一標準指令為 chportethernet，IP 配置為 cfgportip",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 543 頁"
            },
            "lsrcremotesystem": {
                "real_command": "lspartnership",
                "reason": "遠端夥伴系統查詢唯一官方指令為 lspartnership",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 344 頁"
            },
            "lsquorumserver": {
                "real_command": "lsquorum",
                "reason": "Quorum 與仲裁狀態查詢唯一官方指令為 lsquorum",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 208 頁"
            },
            "lsfru": {
                "real_command": "lsenclosurecanister / lsdrive / lsnode",
                "reason": "機箱、機匣與硬碟零件狀態查詢官方標準指令為 lsenclosurecanister, lsdrive, lsnode",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 221 頁"
            },
            "lscanister": {
                "real_command": "lsenclosurecanister",
                "reason": "機匣狀態查詢標準指令為 lsenclosurecanister",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 221 頁"
            },
            "chnodesshkey": {
                "real_command": "chauthservice / chsystemcertstore",
                "reason": "SSH 金鑰與互信機制統一納入系統認證服務與 Truststore 管理",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 523 頁"
            },
            "svcupgradepack": {
                "real_command": "applysoftware",
                "reason": "系統韌體與軟體升級統一由 applysoftware 執行",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 189 頁"
            },
            "lscluster": {
                "real_command": "lssystem",
                "reason": "叢集總體屬性與名稱查詢唯一標準指令為 lssystem",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 398 頁"
            },
            "chsystemip": {
                "real_command": "cfgportip / satask chserviceip",
                "reason": "系統管理 IP 與服務 IP 分別由 cfgportip 與 satask chserviceip 管理",
                "pdf_ref": "9.1.0_svc_bkmap_cliguidebk.pdf 第 512 頁"
            },
            "chvolumegroup -suspend": {
                "real_command": "chvolumegroupreplication -mode independent <volume_group_name> (或 chvolumegroup -noreplicationpolicy)",
                "reason": "IBM Storage Virtualize 官方手冊明確指出 chvolumegroup 無 -suspend 參數。切換獨立存取暫停同調官方標準指令為 chvolumegroupreplication -mode independent，或解除複製原則 chvolumegroup -noreplicationpolicy",
                "pdf_ref": "REDP-5704 第 69 頁 Figure 4-43 與 第 71-72 頁 Section 4.2.13"
            },
            "chvolumegroup -resume": {
                "real_command": "chvolumegroupreplication -mode production <volume_group_name> (或 chvolumegroup -replicationpolicy)",
                "reason": "IBM Storage Virtualize 官方手冊明確指出 chvolumegroup 無 -resume 參數。重啟全量同調官方標準指令為 chvolumegroupreplication -mode production，或重新指派複製原則 chvolumegroup -replicationpolicy",
                "pdf_ref": "REDP-5704 第 69 頁 Figure 4-43 與 第 72 頁 Figure 4-44"
            }
        }

    @classmethod
    def _ensure_manual_index(cls) -> None:
        """懶載入並快取 9.1.0 / 8.5.x / 9.2.0 官方 CLI 手冊之精確指令頁碼與段落邊界"""
        if cls._MANUAL_COMMAND_INDEX:
            return
        try:
            import pymupdf
        except ImportError:
            return

        manual_specs = [
            ("9.1.0_svc_bkmap_cliguidebk.pdf", config.RAW_PDF_DIR / "9.1.0_svc_bkmap_cliguidebk.pdf"),
            ("STPVGU_8.5.x_svc_bkmap_cliguidebk.pdf", config.RAW_PDF_DIR / "STPVGU_8.5.x_svc_bkmap_cliguidebk.pdf"),
            ("SSGDKBF_9.2.0_svc_bkmap_cliguidebk.pdf", config.RAW_PDF_DIR / "SSGDKBF_9.2.0_svc_bkmap_cliguidebk.pdf"),
        ]
        for pdf_name, pdf_path in manual_specs:
            if not pdf_path.exists():
                continue
            try:
                with pymupdf.open(pdf_path) as doc:
                    pages_text = [doc[i].get_text("text") for i in range(len(doc))]
                for idx, txt in enumerate(pages_text):
                    for m in re.finditer(r'(?:^|\n)([a-z][a-z0-9_]+)\s*\n+Use the \1 command', txt):
                        cmd = m.group(1).lower()
                        # 擷取最多往後 8 頁的完整指令章節，避免多頁長指令（如 chrcrelationship）漏掉後段參數
                        joined = txt[m.start():] + "\n" + "\n".join(pages_text[idx + 1:min(len(pages_text), idx + 8)])
                        m_next = re.search(rf'\n([a-z][a-z0-9_]+)\s*\n+Use the (?!{re.escape(cmd)}\b)\1 command', joined[20:])
                        seg = joined[:20 + m_next.start()] if m_next else joined
                        # 關鍵防護：跳過僅有一兩句話的章節 Summary / 命令總表項目，只收錄真正包含 Syntax 的詳細定義頁
                        if not re.search(r'(?:^|\n)\s*Syntax\b', seg):
                            continue

                        m_syn = re.search(r'Syntax\n(.*?)\nParameters', seg, re.DOTALL)
                        syntax_text = m_syn.group(1).strip() if m_syn else seg[:450]
                        flags = {f.lower() for f in re.findall(r'(?:^|\s)(-[a-zA-Z][a-zA-Z0-9_]*)\b', seg)}
                        if cmd.startswith("ls"):
                            flags.update({"-delim", "-nohdr", "-filtervalue", "-bytes"})

                        existing = cls._MANUAL_COMMAND_INDEX.get(cmd)
                        if existing and existing.get("source") != pdf_name:
                            # 若為 9.2.0 新版手冊，保留 9.1.0 原有來源頁碼並將新版新增之合法 -flag 併入聯集
                            if "9.2.0" in pdf_name:
                                existing["flags"] = sorted(set(existing.get("flags", [])) | flags)
                                continue
                            if len(existing.get("flags", [])) > 0:
                                continue

                        if existing and existing.get("source") == pdf_name and len(existing.get("flags", [])) >= len(flags):
                            continue

                        cls._MANUAL_COMMAND_INDEX[cmd] = {
                            "command": cmd,
                            "source": pdf_name,
                            "page": idx + 1,
                            "flags": sorted(flags),
                            "syntax": syntax_text,
                            "raw_segment": seg[:2400],
                        }
            except Exception as e:
                print(f"[警告] 解析官方 CLI 手冊 {pdf_name} 失敗: {e}")

    def get_command_spec(self, cmd_name: str) -> Dict[str, Any]:
        """取得指定官方指令之手冊頁碼、Syntax 原文與合法 -flag 參數集合（含快取）"""
        cmd = cmd_name.strip().lower()
        if not cmd:
            return {}
        if cmd in GroundingAuditor._CMD_SPEC_CACHE:
            return GroundingAuditor._CMD_SPEC_CACHE[cmd]

        self._ensure_manual_index()
        if cmd in GroundingAuditor._MANUAL_COMMAND_INDEX:
            spec = GroundingAuditor._MANUAL_COMMAND_INDEX[cmd]
            GroundingAuditor._CMD_SPEC_CACHE[cmd] = spec
            return spec

        info = self.cli_whitelist.get(cmd)
        if info:
            pdf_path = config.RAW_PDF_DIR / info.get("source", "9.1.0_svc_bkmap_cliguidebk.pdf")
            page_num = int(info.get("page", 1))
            if pdf_path.exists():
                try:
                    import pymupdf
                    with pymupdf.open(pdf_path) as doc:
                        p0 = max(0, page_num - 1)
                        joined = "\n".join(doc[i].get_text("text") for i in range(p0, min(len(doc), p0 + 4)))
                    flags = set(re.findall(r'(?:^|\s)(-[a-zA-Z][a-zA-Z0-9_]*)\b', joined))
                    if cmd.startswith("ls"):
                        flags.update({"-delim", "-nohdr", "-filtervalue", "-bytes"})
                    spec = {
                        "command": cmd,
                        "source": pdf_path.name,
                        "page": page_num,
                        "flags": sorted(flags),
                        "syntax": info.get("syntax", joined[:300]),
                        "raw_segment": joined[:2000],
                    }
                    GroundingAuditor._CMD_SPEC_CACHE[cmd] = spec
                    return spec
                except Exception:
                    pass
        return {}

    def _iter_command_invocations(self, text: str) -> List[Tuple[str, List[str], str]]:
        """解析文本中所有 CLI 命令呼叫，回傳 (cmd_name, tokens_args, original_line)"""
        invocations: List[Tuple[str, List[str], str]] = []
        valid_cmd_prefixes = (
            "ls", "mk", "ch", "rm", "start", "stop", "manage", "apply", "import",
            "migrate", "restore", "ping", "show", "expand", "split", "recover",
            "trigger", "validate", "add", "set"
        )
        shell_skip = {
            "echo", "sleep", "while", "for", "if", "then", "else", "elif", "fi",
            "done", "do", "export", "read", "cat", "grep", "awk", "sed", "curl",
            "systemctl", "sudo", "ssh", "scp", "python", "python3"
        }
        non_cmd_words = {
            "status", "name", "type", "mode", "state", "size", "start", "stop",
            "set", "add", "show", "storage", "standard", "snapshot", "snapshots"
        }

        def _parse_single_line(raw_line: str):
            line = re.sub(r'\s+#.*$', '', raw_line.strip())
            if not line or line.startswith(('#', '*', '//', '$')):
                return
            if '|' in line:
                line = line.split('|', 1)[0].strip()
            tokens = line.split()
            if not tokens:
                return
            first = tokens[0].strip("`'\"()[],:;").lower()
            if '=' in first or first in shell_skip or not re.match(r'^[a-z][a-z0-9]*$', first):
                return

            if first in {"svctask", "svcinfo"} and len(tokens) > 1:
                sub_cmd = tokens[1].strip("`'\"()[],:;").lower()
                if re.match(r'^[a-z][a-z0-9]*$', sub_cmd):
                    invocations.append((sub_cmd, tokens[2:], raw_line.strip()))
            elif first in {"satask", "sainfo"} and len(tokens) > 1:
                second = tokens[1].strip("`'\"()[],:;").lower()
                sub_cmd = f"{first} {second}"
                invocations.append((sub_cmd, tokens[2:], raw_line.strip()))
            elif first.startswith(valid_cmd_prefixes) or first in self.known_hallucination_map or first in self.cli_whitelist:
                if first not in non_cmd_words:
                    invocations.append((first, tokens[1:], raw_line.strip()))

        # 1. 解析程式碼區塊 (支援反斜線續行合併)
        code_blocks = re.findall(r'```(?:bash|sh|cli)?\n(.*?)```', text, re.DOTALL)
        for block in code_blocks:
            joined_block = re.sub(r'\\\s*\n\s*', ' ', block)
            for line in joined_block.split('\n'):
                _parse_single_line(line)

        # 2. 解析行內反引號指令片段
        for code in re.findall(r'`([^`\n]{2,300})`', text):
            _parse_single_line(code)

        return invocations

    def verify_cli_flags_in_text(self, text: str) -> List[Dict[str, Any]]:
        """檢查回答中所有 CLI 命令的 -flag 參數與關鍵枚舉值是否符合官方手冊"""
        violations: List[Dict[str, Any]] = []
        seen_keys: set = set()
        self._ensure_manual_index()
        valid_topology_values = {"2-site-async-dr", "2-site-ha", "async-dr"}

        for cmd, args, _raw_line in self._iter_command_invocations(text):
            if cmd in self.known_hallucination_map:
                continue

            spec = self.get_command_spec(cmd)
            if not spec:
                continue

            allowed_flags = {f.lower() for f in spec.get("flags", [])}
            # 若該分段未解析出參數表且無任何已知旗標，避免以空集合誤殺合法旗標
            if not allowed_flags and "parameters" not in (spec.get("raw_segment") or "").lower():
                continue
            for tok in args:
                clean_tok = tok.strip("`'\"(),;")
                if re.match(r'^-[a-zA-Z][a-zA-Z0-9_]*$', clean_tok):
                    if clean_tok.lower() not in allowed_flags:
                        vkey = (cmd, "flag", clean_tok.lower())
                        if vkey not in seen_keys:
                            seen_keys.add(vkey)
                            violations.append({
                                "type": "INVALID_CLI_FLAG",
                                "invalid_command": f"{cmd} {clean_tok}",
                                "command": cmd,
                                "invalid_flag": clean_tok,
                                "allowed_flags": sorted(allowed_flags),
                                "real_command": spec.get("syntax", ""),
                                "pdf_ref": f"{spec.get('source', '9.1.0_svc_bkmap_cliguidebk.pdf')} 第 {spec.get('page')} 頁",
                                "reason": f"官方手冊記載 `{cmd}` 不支援 `{clean_tok}` 參數。合法參數僅限: {', '.join(sorted(allowed_flags))}"
                            })

            if cmd == "mkreplicationpolicy":
                for idx, tok in enumerate(args[:-1]):
                    if tok.strip("`'\"").lower() == "-topology":
                        topo_val = args[idx + 1].strip("`'\",;")
                        if not topo_val.startswith(("<", "[", "$", "{")) and topo_val.lower() not in valid_topology_values:
                            vkey = (cmd, "topology_val", topo_val.lower())
                            if vkey not in seen_keys:
                                seen_keys.add(vkey)
                                violations.append({
                                    "type": "INVALID_CLI_PARAM_VALUE",
                                    "invalid_command": f"mkreplicationpolicy -topology {topo_val}",
                                    "command": cmd,
                                    "invalid_flag": f"-topology {topo_val}",
                                    "allowed_flags": sorted(allowed_flags),
                                    "real_command": spec.get("syntax", ""),
                                    "pdf_ref": f"{spec.get('source', '9.1.0_svc_bkmap_cliguidebk.pdf')} 第 {spec.get('page')} 頁",
                                    "reason": f"`mkreplicationpolicy -topology` 不可使用 `{topo_val}`，合法值僅限 2-site-async-dr、2-site-ha 或 async-dr"
                                })

        return violations

    def extract_commands(self, text: str) -> List[str]:
        """從 Markdown 文本中提取所有被當作指令調用的單詞 (精準排除輸出屬性欄位與續行前綴)"""
        commands = set()
        for cmd, _args, _line in self._iter_command_invocations(text):
            commands.add(cmd)

        # 全文關鍵字掃描：精確捕捉已知幻想/廢棄指令 (無論是否有代碼塊或反引號)
        for bad_cmd in self.known_hallucination_map.keys():
            if re.search(rf'\b{re.escape(bad_cmd)}\b', text, re.IGNORECASE):
                commands.add(bad_cmd.lower())

        return sorted(list(commands))

    def extract_error_codes(self, text: str) -> List[str]:
        """從文本中提取所有 CMMVC 或 4 位數錯誤代碼"""
        cmmvc_codes = re.findall(r'(CMMVC\d{4,5}[E|W|I])', text, re.IGNORECASE)
        num_codes = re.findall(r'(?:錯誤碼|error code|event code)\s*[:：]?\s*(\d{4})', text, re.IGNORECASE)
        return list(set([c.upper() for c in cmmvc_codes] + num_codes))

    def sanitize_and_correct_commands(self, text: str) -> str:
        """
        全自動語法清洗與偽指令矯正閘門：
        依據已知幻想指令字典，將輸出文本中的偽指令安全替換為官方標準合法指令。
        """
        if not text:
            return ""
        
        corrected = text
        direct_replacements = {
            r"\bmkstoragepartition\b": "mkpartition",
            r"\blsstoragepartition\b": "lspartition",
            r"\bchstoragepartition\b": "chpartition",
            r"\blserrorlog\b": "lseventlog",
            r"\blserrorevent\b": "lseventlog",
            r"\blsdate\b": "showtimezone",
            r"\bgetdate\b": "showtimezone",
            r"\bchnodeip\b": "chportethernet"
        }
        for pattern, replacement in direct_replacements.items():
            corrected = re.sub(pattern, replacement, corrected)
            
        return corrected

    def audit_response(self, query: str, draft_answer: str) -> Dict[str, Any]:
        """
        執行全方位真理審計：
        1. 比對 497 筆官方 CLI 白名單
        2. 檢查已知幻想指令映射
        3. 輸出結構化糾錯指導
        """
        hallucinations = []
        corrections = []
        self._ensure_manual_index()
        extracted_cmds = self.extract_commands(draft_answer)

        for cmd in extracted_cmds:
            base_cmd = cmd.split()[0]
            
            # 檢查是否為已知幻想指令
            if cmd in self.known_hallucination_map:
                info = self.known_hallucination_map[cmd]
                hallucinations.append({
                    "type": "KNOWN_HALLUCINATED_COMMAND",
                    "invalid_command": cmd,
                    "real_command": info["real_command"],
                    "reason": info["reason"],
                    "pdf_ref": info["pdf_ref"]
                })
                corrections.append(
                    f"• 🚨 嚴禁使用幻想指令 `{cmd}`！{info['reason']}。官方唯一正確指令為 `{info['real_command']}` [出處: {info['pdf_ref']}]。"
                )
            elif base_cmd in self.known_hallucination_map:
                info = self.known_hallucination_map[base_cmd]
                hallucinations.append({
                    "type": "KNOWN_HALLUCINATED_COMMAND",
                    "invalid_command": base_cmd,
                    "real_command": info["real_command"],
                    "reason": info["reason"],
                    "pdf_ref": info["pdf_ref"]
                })
                corrections.append(
                    f"• 🚨 嚴禁使用幻想指令 `{base_cmd}`！{info['reason']}。官方唯一正確指令為 `{info['real_command']}` [出處: {info['pdf_ref']}]。"
                )
            # 檢查是否在官方 9.1.0 CLI 白名單、特許指令庫或已索引官方手冊條目中
            elif (
                cmd not in self.cli_whitelist
                and base_cmd not in self.cli_whitelist
                and cmd not in self.builtin_utils
                and base_cmd not in self.builtin_utils
                and cmd not in self._MANUAL_COMMAND_INDEX
                and base_cmd not in self._MANUAL_COMMAND_INDEX
            ):
                hallucinations.append({
                    "type": "UNVERIFIED_COMMAND",
                    "invalid_command": cmd,
                    "reason": f"指令 `{cmd}` 未記載於 IBM 官方 CLI Guide 白名單中",
                    "pdf_ref": "官方手冊白名單查無此命令"
                })
                corrections.append(
                    f"• 🚨 指令 `{cmd}` 非官方手冊認可之標準命令，請查證並僅能引用官方手冊明確記載的合法指令！"
                )

        # 4. 逐條驗證回答中所有命令的 -flag 參數旗標與關鍵拓撲枚舉值是否符合 9.1.0 手冊原文
        flag_violations = self.verify_cli_flags_in_text(draft_answer)
        for fv in flag_violations:
            hallucinations.append(fv)
            corrections.append(
                f"• 🚨 {fv['reason']} [出處: {fv['pdf_ref']}]。\n"
                f"  官方 Syntax 原文：\n  {fv.get('real_command', '')}"
            )

        passed = len(hallucinations) == 0
        return {
            "passed": passed,
            "extracted_commands": extracted_cmds,
            "hallucinations": hallucinations,
            "corrections": corrections
        }
