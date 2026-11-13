# IBM FlashSystem 技術支援單 (Support Ticket)

**諮詢時間**: 2026/11/13 下午4:37:35
**會話 ID**: sess_1794556545351

---

### 👤 工程師/客戶提問

客户在问有新的solution 取代3-site replication嗎? 他們最近又因為copy線路塞爆問題影響production IO

---

### 🤖 AI 技術客服解答

### 🔍 一、 關鍵架構條件釐清與情境確認 (Clarification & Key Assumptions)

傳統 3-Site Replication（以 3-Site Orchestrator 協同 Metro Mirror/HyperSwap + Global Mirror）在跨站鏈路頻寬飽和時，容易因為排隊反壓（Queue Full）、Bitmap 追蹤開銷與循環週期拉長，進而影響 Production I/O 造成延遲飆高。

要評估取代方案，需先釐清以下 3 個核心邊界維度：

1. **儲存韌體版本（Firmware Version）**：
   - 是否已升級至 **Storage Virtualize 8.6.0+ / 8.7.x 或 9.1.x+**？新世代的架構方案（例如 Policy-Based Replication 及 Policy-Based HA）有最低版本要求。
2. **三站點拓撲與業務容錯目標（Topology & RTO/RPO）**：
   - **情境 A（近端高可用 + 遠端災難復原）**：Site 1 與 Site 2 處於都會區（同城雙活/熱備，RPO=0），Site 3 位於異地非同步備份（RPO 分鐘級）。
   - **情境 B（純非同步長距離災備 + 邏輯防毒隔離）**：客戶是否真正需要實體三站點？還是因為過去防勒索/誤刪除需求而建置第 3 站，若改用原地不可變快照（Safeguarded Copy/Snapshot Policy）即可化簡站點架構。
3. **複製傳輸通道架構**：
   - 複製鏈路是走 FC 專線還是 IP 網路？是否規劃專屬 Replication Portset 進行實體流量分流。

---

### 🏛️ 二、 原廠新一代替代架構方案剖析

IBM 在 Storage Virtualize 最新世代中，針對複製架構推出了重大革新，能有效緩解傳統 3-Site 的塞車與管理負擔：

#### 方案 1：新世代 Policy-Based HA (PB-HA) + Policy-Based Replication (PBR)
- **架構特點**：在 Storage Virtualize 8.6+ / 9.1+ 中，全面採用**基於策略（Policy-Based）的儲存分區（Storage Partition）與 Volume Group 管理機制** [來源: web_e27640b110, 第 1 頁]。
- **擺脫外部 Orchestrator**：徹底移除獨立 Linux 主機上的 3-Site Orchestrator，仲裁改由原生輕量化 **Partnership IP Quorum** 負責 [來源: web_cf240f0a15, 第 1 頁]。
- **徹底保護 Production I/O（防反壓機制）**：
  - 傳統 Global Mirror Change Volumes (GMCV) 在頻寬飽和時，快照循環（Cycle Period）拉長會導致大量 Bitmap 追蹤開銷與寫入延遲。
  - PBR 採用微快照日誌串流（Micro-snapshot / Log-based），內建動態頻寬平滑與優先級降速保護。即便遠端鏈路飽和，亦不會掛起或拖垮來源端的生產寫入快取。

#### 方案 2：雙站點 Policy-Based HA 搭配不可變快照架構（PB-HA + Safeguarded Snapshot）
- 若客戶 Site 3 僅是用於「資料防竄改」或「防勒索安全防線」，強烈建議將 Site 3 實體機房退役，改以 **Site 1/Site 2 PB-HA + 原廠 Safeguarded Snapshot 策略**。
- 不可變快照直接儲存於本地 Flash 陣列的內部隔離空間，完全無需跨廣域網路複製，**對 WAN 頻寬消耗為 0**，徹底消除複製塞車的物理根源。

---

### 💡 三、 基準情境處置指引與標準 CLI (Baseline Technical SOP)

以下以原廠最新標準架構：**雙系統 Policy-Based HA 拓撲（取代傳統繁瑣的 HyperSwap/3-Site）**為例，提供標準設定流程：

#### 步驟 1：建立專用 IP 複製連接埠與 Portset（實體頻寬隔離）
避免複製流量與主機 Host I/O 爭搶實體網卡，修改 MTU 9000 並配置 IP。
```bash
# 1. 調整實體乙太網路埠 MTU 為 9000
chportethernet -mtu 9000 1

# 2. 建立專屬 IP Partnership Portset
mkportset -name ReplicationPortset -type ipaddress

# 3. 配置節點複製 IP 並綁定至 Portset
cfgportip -node node1 -port 1 -portset ReplicationPortset -ip 192.168.10.11 -mask 255.255.255.0
cfgportip -node node2 -port 1 -portset ReplicationPortset -ip 192.168.10.12 -mask 255.255.255.0
```

#### 步驟 2：建立系統間夥伴關係（Partnership）與 IP 仲裁
```bash
# 建立雙向安全 IP Partnership (需確保 443/6443/7443 埠互通)
mkpartnership -type ip -clusterip 192.168.20.10 -portset ReplicationPortset

# 產生第三方仲裁應用部署包 (取代傳統外部 Orchestrator 依賴)
mkquorumapp -partnersystem FS9500_Remote
```
[來源: web_cf240f0a15, 第 1 頁; web_6616e7c684, 第 1 頁]

#### 步驟 3：建立 2-site-ha 複製策略 (Replication Policy)
```bash
# 定義高可用雙活複製原則
mkreplicationpolicy -topology 2-site-ha \
  -location1system FS9500_Site1 -location1iogrp 0 \
  -location2system FS9500_Site2 -location2iogrp 0
```
[來源: web_ad04613a8f, 第 1 頁; web_e01ab9c0da, 第 1 頁]

#### 步驟 4：建立 HA 儲存分區 (Storage Partition)
```bash
# 建立分區並直接關聯 HA 策略，其下 Volume Group 自動繼承雙站點 active-active 保護
mkpartition -name Production_HA_Partition -replicationpolicy 2-site-ha
```
[來源: web_e01ab9c0da, 第 1 頁]

---

### 🛠️ 四、 現有 3-Site 線上緊急止血與降級排查

若目前客戶環境仍處於舊架構且正在發生 Production I/O 衝擊，應立即執行以下處置：

1. **線上停用遠端非同步複製，確保近端 Production 存活**：
   ```bash
   # 查詢目前 3-Site 一致性群組狀態
   ls3sitercconsistgrp

   # 若狀態異常且影響生產，暫停 3-site 複製群組以切斷 Site 3 鏈路反壓
   stop3sitercconsistgrp <3site_consistgrp_name>
   ```
   [來源: web_eccb098b2e, 第 1 頁; web_8170059164, 第 1 頁]

2. **驗證系統錯誤事件日誌**：
   使用官方標準指令排查是否有鏈路中斷或反壓報警：
   ```bash
   lseventlog -message yes -order date
   ```

3. **頻寬與 QoS 限制**：
   檢查現有 `chpartnership` 設定，確認是否有設置背景頻寬上限 `-linkbandwidthmbits`，避免同步流量突發打滿鏈路。

---

### ⚠️ 五、 架構邊界與安全規範提醒

1. **TLS 安全性協定規範**：
   - 跨系統 PBR 與 IP Partnership 採用相互 TLS 驗證。若系統層級調至 SSL Level 6 或 7（僅支援 TLS 1.3），需確保部署的 IP Quorum Java 運行環境亦支援 TLS 1.3，且兩端儲存系統之 TLS 等級不可產生 TLS 1.2 與 TLS 1.3 衝突 [來源: web_cf240f0a15, 第 1 頁; web_e3bc9e62bd, 第 1 頁]。
2. **I/O Group 記憶體與 Bitmap 限制**：
   - 由舊版 Remote Mirroring / 3-Site 轉向 Policy-Based 架構前，必須預先檢查 I/O Group Bitmap 記憶體配置，確認有足夠的記憶體供 Policy-Based Replication 重新配置 [來源: web_21039123b5, 第 1 頁]。


---

### 👤 工程師/客戶提問

那你可以提供我轉換的步驟嗎？它會對現有的架構有什麼衝擊影響需要注意？

---

### 🤖 AI 技術客服解答

### 🔍 一、 關鍵架構條件釐清與情境確認 (Clarification & Key Assumptions)

將現有「傳統 3-Site Replication（3-Site Orchestrator + Metro Mirror/HyperSwap + Global Mirror Change Volumes）」轉換為原廠新一代架構時，轉換程序與架構衝擊高度取決於以下 3 個核心維度：

1. **儲存微碼版本（Code Level）**：
   - 官方全新架構 **Policy-Based High Availability (PB-HA)** 與 **Policy-Based Replication (PBR)** 要求雙端/多端系統版本至少為 **Storage Virtualize 8.6.0+（完整分區支援推薦 8.7.x 或 9.1.x+）**。
2. **目標架構情境選擇**：
   - **情境 A（雙站點 Policy-Based HA + 本地不可變安全防禦，強烈推薦）**：
     若客戶 Site 3 原本僅是為了邏輯防毒或勒索軟體隔離，新架構建議直接精簡為 **Site 1 與 Site 2 的 PB-HA 主動雙活**，並於本地儲存池直接啟用 **Safeguarded Snapshot Policy**。完全免除實體第 3 站點與長途複製線路，徹底消除 WAN 線路塞車對生產 I/O 的任何反壓。
   - **情境 B（站點 1/2 PB-HA 同步雙活 + 站點 3 PBR 異地非同步複製）**：
     若客戶業務合規強制要求具備實體第三機房異地容災，則需將 Orchestrator 架構切換至 **2-site-ha 策略 + Volume Group 非同步複製策略 (PBR)**。
3. **現有 Production I/O 停機容許度（Downtime Tolerance）**：
   - 主機資料存取可保持在線，但從舊版 Remote Copy 關係（RC Relationship）解綁並切換到 Policy-Based 的瞬間，**複製保護鏈路會有短暫的保護窗口中斷**。

以下以業界與原廠最推薦的**基準情境（情境 A：升級轉換為 Policy-Based HA + Safeguarded 策略保護架構）**提供標準轉換 SOP 與衝擊剖析。

---

### 💻 二、 基準情境轉換步驟與標準 CLI (Baseline Technical Migration SOP)

#### 階段 0：架構前置檢查與準備（完全在線，無衝擊）
1. **檢查 I/O Group Bitmap 記憶體配置**：
   Policy-Based Replication 與傳統 Relationship 共用 I/O Group 記憶體，需確認具備足夠 Bitmap 空間以供切換。
   ```bash
   lsiogrp 0
   ```
2. **網路連通與防火牆驗證**：
   Policy-Based 架構要求節點管理 IP 間開放 REST API 通訊，必須確保雙方節點叢集 IP 互通 **TCP Port 443、6443、7443**。
   ```bash
   ping -srcip 192.168.1.10 192.168.2.10
   ```
3. **部署輕量化 IP Quorum Application（取代 3-Site Orchestrator）**：
   在第三方獨立伺服器上部署 Java IP Quorum 應用（需支援 TLS 1.3）。
   ```bash
   # 產生夥伴仲裁應用程式封裝包
   mkquorumapp -partnersystem FS9500_Remote
   ```

---

#### 階段 1：安全停用現有 3-Site 複製與外部 Orchestrator（關鍵變更窗口）
1. **停止 3-Site 一致性群組（切斷遠端 Site 3 塞車鏈路）**：
   在 Orchestrator 伺服器或儲存 CLI 執行停止複製指令，中斷背景寫入佇列：
   ```bash
   ls3sitercconsistgrp
   stop3sitercconsistgrp <3site_consistgrp_name>
   ```
2. **解除 3-Site Orchestrator 納管**：
   從 3-Site Orchestrator 主機停止服務：
   ```bash
   systemctl stop ibmrconsrv
   ```
3. **拆除舊版 Remote Copy 關係（此動作僅刪除鏡像關係，保留兩端 Volume 原始資料）**：
   ```bash
   # 檢查現有 RC 關聯並刪除
   lsrcrelationship
   rmrcrelationship -force <rc_rel_name_or_id>
   ```

---

#### 階段 2：建立 Policy-Based HA 架構（無中斷主機 I/O）
1. **建立系統間專屬 IP Partnership 與 Replication Portset**：
   使用官方標準指令配置 MTU 9000 與 IP 夥伴關係：
   ```bash
   # 修改實體乙太網路埠 MTU
   chportethernet -mtu 9000 1

   # 建立專用 IP 複製 Portset 並配置節點 IP
   mkportset -name ReplicationPortset -porttype ipaddress
   cfgportip -node node1 -port 1 -portset ReplicationPortset -ip 192.168.10.11 -mask 255.255.255.0
   cfgportip -node node2 -port 1 -portset ReplicationPortset -ip 192.168.10.12 -mask 255.255.255.0

   # 建立安全雙向 IP Partnership
   mkpartnership -type ip -clusterip 192.168.20.10 -linkbandwidthmbits 10000
   ```

2. **建立 2-Site-HA 複製原則 (Replication Policy)**：
   ```bash
   mkreplicationpolicy -topology 2-site-ha \
     -location1system FS9500_Site1 -location1iogrp 0 \
     -location2system FS9500_Site2 -location2iogrp 0
   ```

3. **建立 Storage Partition 並綁定 Replication Policy**：
   ```bash
   # 建立高可用分區
   mkpartition -name Prod_HA_Partition -replicationpolicy 2-site-ha
   ```

4. **將現有 Production Volume 納入 Volume Group 並加入 Partition**：
   ```bash
   # 建立生產 Volume Group
   mkvolumegroup -name Prod_VG

   # 將現有 Volume 加入 Volume Group
   chvdisk -volumegroup Prod_VG <vdisk_name>

   # 將 Volume Group 移入高可用分區（觸發 PB-HA 背景同調機制）
   chvolumegroup -storagepartition Prod_HA_Partition Prod_VG
   ```

---

#### 階段 3：啟用 Safeguarded Snapshot 本地防護（取代 Site 3 實體備份機房）
1. **建立 Snapshot Policy**：
   ```bash
   mksnapshotpolicy -name Hourly_Safeguarded -retentionhours 72 -schedule "every 1 hours"
   ```
2. **套用至 Production Volume Group 實施不可變防護**：
   ```bash
   chvolumegroup -snapshotpolicy Hourly_Safeguarded -safeguarded yes Prod_VG
   ```

---

### ⚠️ 三、 對現有架構的衝擊影響與注意事項 (Architecture Impacts & Risks)

| 影響層面 | 具體衝擊分析 | 風險緩解處置規範 |
| :--- | :--- | :--- |
| **主機 Production I/O 延遲** | **【根本性改善】** 徹底解決傳統 Global Mirror Change Volumes 的反壓問題。舊架構線路塞車會拉長快照循環（Cycle Period），導致生產快取髒資料無法下刷；新一代 PBR/PB-HA 具備日誌緩衝與隔離，WAN 飽和時自動降速保護來源端寫入延遲。 | 在轉換階段（`rmrcrelationship`）前後，安排於離峰窗口作業，避免初期背景全量校驗佔用陣列頻寬。 |
| **容災保護窗口中斷 (RPO 暫時失效)** | 在執行 `rmrcrelationship` 解除傳統 3-Site 到完成 `mkreplicationpolicy` 並加入 Partition 期間，**該 Volume Group 暫時失去站點間保護**。 | 必須提前預做本地快照（FlashCopy），確保轉換期間若遇突發事故具備原地還原能力。 |
| **I/O Group 記憶體開銷 (Bitmap Memory)** | Policy-Based Replication 需要獨立的 Bitmap 空間。若系統原有舊的 FlashCopy / Remote Copy 佔滿記憶體，建立策略可能遭遇記憶體不足報錯。 | 執行前使用 `lsiogrp` 檢查，先刪除已退役的廢棄 Mapping 與舊關係，釋放記憶體池。 |
| **網路通訊與 TLS 協議衝突** | 新架構 Partnership 要求嚴格的雙向 REST API 互通（TCP 443/6443/7443）。若單端儲存升級後 SSL Level 設為 6 或 7（強制作業 TLS 1.3），而對端維持 TLS 1.2（SSL Level 2-4），IP Partnership 將直接中斷無法連線。 | 轉換前雙方系統必須對齊 SSL 安全等級，並確保 IP Quorum Server Java 執行環境完整支援 TLS 1.3。 |
| **運維維護架構精簡** | **【極大正面影響】** 徹底退役運算資源沉重的獨立 Linux 3-Site Orchestrator 虛擬機，免除 Orchestrator 與儲存微碼升級不一致造成的失聯風險，回歸標準原廠原生仲裁（IP Quorum Application）。 | 廢棄 Orchestrator 伺服器前，確保其與儲存系統間的 SSH 金鑰與特定背景監控排程已完全關閉。 |

---

### 🔍 四、 狀態驗證指令 (Verification)

完成轉換後，使用以下官方標準指令驗證新架構健康度：
```bash
# 1. 檢查系統夥伴關係與連線狀態
lspartnership

# 2. 檢查 Storage Partition 與複製策略健康狀態
lspartition
lsreplicationpolicy

# 3. 驗證 Volume Group 與不可變快照運行狀況
lsvolumegroup
lssnapshotpolicy
```


---

