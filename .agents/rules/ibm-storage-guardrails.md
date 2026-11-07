---
description: IBM FlashSystem 與 Storage Virtualize 原廠硬體架構、CLI 語法與引述防護欄（Harness² Domain-Specific Edits）
globs: "**/*.py,**/*.md"
alwaysApply: true
---

# IBM FlashSystem 領域知識與防幻覺防護欄 (Domain Guardrails)

本規則由 **Harness² 任務層級遞迴（領域特定修改 Domain-Specific Edits）** 提煉自 `prompts.py`、`CONTEXT.md` 與 `grounding_auditor.py`，作為 Agent 生成程式碼、調整 Prompt 或回答儲存技術問題時的強制約束。

## 1. 硬體架構物理邊界 (Hardware Architecture Truths)
* **NVMe 控制機箱無原生 SAS 埠**：
  * 針對 FlashSystem 5200 / 5300 / 5600 / 7200 / 7300 / 7600 / 9200 / 9500 / 9600，節點機匣（Node Canister）僅內建乙太網路管理埠、Technician Port 與 USB，**未內建任何原生 SAS 連接埠**。
  * 若需連接 SAS 擴充機箱或 SAS 主機，必須於 PCIe 插槽額外選配安裝 PCIe SAS 介面卡，且雙機匣（Canister 1 & Canister 2）之 PCIe 介面卡配置必須對稱。
* **傳統 SAS 控制機箱**：
  * FlashSystem 5000（5015 / 5035 / 5045）控制機箱背板為原生 SAS 架構，節點機匣內建 SAS 擴充埠。
* **機箱機構形態區分**：
  * **1U 機箱（FS5200 / FS5300）**：雙 Canister 水平左右並排。
  * **2U 機箱（FS7200 / FS7300 / FS9200）**：雙 Canister 上下垂直堆疊，兩側為獨立電源供應器。
  * **4U 機箱（FS9500 / FS9600）**：支援最多 4 組 PCIe 插槽與 4 組冗餘電源。
* **Volume Mirroring 副本上限**：單一 VDisk 最多僅支援 **2 個 Copies**，嚴禁建議建立第 3 個 Volume Mirror 副本。

## 2. 官方 CLI 標準指令與禁用清單 (CLI Allowlist & Blocklist)
* **強制禁用之廢棄或虛構指令（Zero-Tolerance Blocklist）**：
  * 嚴禁輸出 `chnodeip`（已廢棄 Deprecated，修改乙太網路埠與 MTU 唯一官方指令為 `chportethernet`，IP 配置為 `cfgportip`）。
  * 嚴禁輸出 `lserrorlog`、`lserrorevent`（事件與錯誤日誌唯一官方指令為 `lseventlog`）。
  * 嚴禁輸出 `lsdate`、`getdate`（系統時間與時區查詢唯一官方指令為 `showtimezone` 或 `lstimezones`）。
  * 嚴禁自行拼湊未記載指令（如 `lsreplicationvolumegroup`、`lshyperswap`、`lsrcremotesystem`、`lsquorumserver`、`lsfru`、`lscanister`）。
* **關鍵遷移指令規範**：
  * 跨 Storage Pool 線上遷移：`migratevdisk -mdiskgrp <pool> -copy <copy_id> -vdisk <vdisk> -rate <migration_rate>`，動態調速使用 `chmigratestatus -rate <new_rate> <vdisk>`。
  * 跨系統無中斷遷移（Volume Mobility）：基於 8.4.2+ SCSI ALUA 與 Metro Mirror 鏈路，**無需 Remote Mirroring 授權（No License Required）**。

## 3. 原廠文檔權威引述與術語規範 (Grounding & Terminology)
* **強制標註頁碼出處**：每一條核心架構論點、標準作業步驟與 CLI 指令段落，必須在文末標註官方來源標籤，格式為 `[來源: <檔名.pdf>, 第 <頁碼> 頁]`。
* **正統命名規範**：一律使用 `FlashSystem`、`SAN Volume Controller (SVC)`、`Node Canister`、`FlashCore Module (FCM)`、`Active Quorum Disk`，避免使用 `Storwize`、`V7000`（除非特指舊機型遷移）、`Controller box` 或 `Heartbeat disk`。
