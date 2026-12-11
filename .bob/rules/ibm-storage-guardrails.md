---
description: IBM FlashSystem 與 Storage Virtualize 原廠硬體架構物理邊界、CLI 零容忍禁用清單與引述防護欄
globs: "**/*"
alwaysApply: true
---

# IBM FlashSystem 硬體真理與防幻覺防護欄 (Domain Guardrails)

## 1. 硬體架構物理邊界 (Hardware Architecture Truths)
* **NVMe 控制機箱無原生 SAS 埠**：
  * 針對 FlashSystem 5200 / 5300 / 5600 / 7200 / 7300 / 7600 / 9200 / 9500 / 9600，Node Canister 僅內建乙太網路管理埠、Technician Port 與 USB，**未內建任何原生 SAS 連接埠**。
  * 若需連接 SAS 擴充機箱或 SAS 主機，必須於 PCIe 插槽額外選配 PCIe SAS 介面卡，且雙機匣（Canister 1 & Canister 2）配置必須對稱；具體 FRU/CRU 料號須以官方手冊記載為準，嚴禁捏造。
* **傳統 SAS 控制機箱**：
  * FlashSystem 5000（5015 / 5035 / 5045）背板為原生 SAS 架構，Node Canister 內建 SAS 擴充埠。
* **機箱機構形態區分**：
  * **1U（FS5200 / FS5300）**：雙 Canister 水平左右並排。
  * **2U（FS7200 / FS7300 / FS9200）**：雙 Canister 上下垂直堆疊，兩側為獨立 PSU。
  * **4U（FS9500 / FS9600）**：支援最多 4 組 PCIe 插槽與 4 組冗餘電源。
* **Volume Mirroring 副本上限**：單一 VDisk 最多僅支援 **2 個 Copies**，嚴禁建議建立第 3 個副本。

## 2. 官方 CLI 零容忍禁用清單 (CLI Zero-Tolerance Blocklist)
* 嚴禁輸出 `chnodeip`（已廢棄 Deprecated；MTU/乙太網路埠唯一官方指令為 `chportethernet`，IP 設定為 `cfgportip`）。
* 嚴禁輸出 `lserrorlog`、`lserrorevent`（事件與錯誤日誌唯一官方指令為 `lseventlog`）。
* 嚴禁輸出 `lsdate`、`getdate`（時間與時區查詢唯一官方指令為 `showtimezone` 或 `lstimezones`）。
* 嚴禁輸出虛構指令：`importvdisk`（應為 `mkvdisk -image`）、`mkstoragepartition`（應為 `mkpartition`）、`lsstoragepartition`（應為 `lspartition` / `lsgridpartition`）、`mkquorumapp`、`lsreplicationvolumegroup`、`lshyperswap`、`lsrcremotesystem`、`lsquorumserver`、`lsfru`、`lscanister`。
* 嚴禁輸出虛構參數：`mkreplicationpolicy` 絕無 `-rpo`、`-ha`、`-system` 或 `-topology async`；`managegrid` 絕無 `-action`、`-storagepool`；`chvolumegroup` 絕無 `-suspend`、`-resume`、`-storagepartition`、`-addpolicy`（複製切換請用 `chvolumegroupreplication -mode independent | production`）。
* 跨系統 Volume Mobility（8.4.2+）基於 SCSI ALUA 與 Metro Mirror 鏈路，**無需 Remote Mirroring 授權（No License Required）**。

## 3. 原廠文檔權威引述與術語規範 (Grounding & Terminology)
* **強制標註頁碼出處**：每一條核心架構論點、標準作業步驟與 CLI 指令段落，必須在文末標註官方來源標籤：`[來源: <檔名.pdf>, 第 <頁碼> 頁]` 或網頁連結 `[來源: <URL>]`。
* **正統命名規範**：一律使用 `FlashSystem`、`SAN Volume Controller (SVC)`、`Node Canister`、`FlashCore Module (FCM)`、`Active Quorum Disk`，避免誤用 `Storwize`、`V7000`、`Controller box` 或 `Heartbeat disk`。
