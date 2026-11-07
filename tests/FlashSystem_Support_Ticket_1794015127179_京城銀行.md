# IBM FlashSystem 技術支援單 (Support Ticket)

**諮詢時間**: 2026/11/7 上午9:32:07
**會話 ID**: sess_1793842237291

---

### 👤 工程師/客戶提問

我的環境是SVC加FS5030,現在我在 5030上面加了硬碟把他的容量擴充從15 TB到18 TB這個動作已經完成，但是從SVC來看這座5030上面的mdisk還是15TB可能的原因是什麼？我要怎麼重新讓S V C執行掃描mdisk

---

### 🤖 AI 技術客服解答

🚨 故障根本原因分析

在 IBM SAN Volume Controller (SVC) 外接後端儲存陣列（如 FlashSystem 5030 / V5030）的架構中，當後端 FS5030 擴充容量後，SVC 端識別的 MDisk 容量未同步更新為 18 TB，根本原因通常為以下三種情況之一：

1. **SVC 尚未觸發後端光纖架構與 SCSI LUN 重新掃描**：
   後端儲存系統若對既有 Volume 進行擴展或劃分新 LUN，SVC 預設不會主動即時探測後端 Logical Block Address (LBA) 空間或新映射 LUN 的變更，必須由管理者手動在 SVC 觸發儲存光纖結構（Fabric）重掃描與裝置探索。
2. **後端 FS5030 僅完成 Pool 擴充，未實際擴展 Mapping 給 SVC 的 Volume**：
   在 FS5030 上加入硬碟通常僅是擴充了 FS5030 內部的 Storage Pool（MDiskGrp）。若原本映射（Host Mapping）給 SVC 作為 MDisk 的 Volume（VDisk）本身尚未執行擴充（`expandvdisksize`），或未劃分新 Volume 映射給 SVC，後端呈現給 SVC 的 SCSI LUN 空間依然維持 15 TB。
3. **MDisk 模式限制（Managed 模式不支援原地擴大單一 MDisk 容量）**：
   - 若該 MDisk 已加入 SVC 的 Storage Pool 作為 **Managed MDisk**，IBM Storage Virtualize 架構限制：**不支援對已劃入 Pool 的 Managed MDisk 執行原地（In-place）動態容量擴充**。因為 Storage Virtualize 在將 MDisk 劃入 Pool 時已依固定 Extent Size 劃分完成，無法動態追加該 MDisk 後續的 Extent。
   - 原廠標準做法是將 FS5030 新增的 3 TB 空間在 FS5030 上建立為一個**獨立的新 Volume**，映射給 SVC 後作為第二顆 MDisk，再透過 `addmdisk` 加入 SVC 的 Storage Pool。

---

📋 Step-by-Step 樹狀診斷步驟與排查指令

### 步驟 1：確認後端 FS5030 映射之 Volume 實際配置狀態
登入 FS5030 CLI，確認映射給 SVC 的 Volume 容量與 Storage Pool 可用空間：
```bash
# 1. 檢視 FS5030 儲存池剩餘可用空間
lsmdiskgrp

# 2. 檢視映射給 SVC 的 Volume 容量 (確認 capacity 欄位是否為 15 TB 或 18 TB)
lsvdisk <fs5030_vdisk_name_or_id>
```

### 步驟 2：從 SVC 執行後端光纖架構與磁碟重新掃描 (Rescan)
登入 SVC CLI，執行光纖網路與後端 MDisk 探索：
```bash
# 觸發 SVC 對所有光纖通道控制器與 LUN 進行線上動態重掃描
detectmdisk
```

### 步驟 3：在 SVC 上查詢目標 MDisk 屬性與模式
執行完 `detectmdisk` 後，檢查該 MDisk 在 SVC 上的模式（Managed, Image, 或 Unmanaged）：
```bash
# 查詢來自 FS5030 控制器的 MDisk 清單與目前配置模式
lsmdisk -filtervalue controller_name=<FS5030_Controller_Name>

# 檢視特定 MDisk 詳細資訊 (確認 mode, capacity, mdisk_grp_name)
lsmdisk <mdisk_id_or_name>
```

### 步驟 4：檢查 SVC 事件日誌確認後端狀態
```bash
# 檢視 SVC 最新事件紀錄，確認是否有感知到外部儲存裝置路徑或容量變化
lseventlog -order date -filtervalue fixed=no
```

---

🛠️ 處置與修復指引

### 方案 A：該 MDisk 為 Managed 模式（已加入 SVC 儲存池，原廠標準實施作法）
若原先 15 TB MDisk 已屬於 SVC 某個 Pool（`mode` 為 `managed`），請勿直接在後端擴展原 Volume，應採取「**擴充後端 Pool ➔ 建立新 Volume ➔ 映射至 SVC ➔ 加入 SVC Pool**」標準流程：

1. **在 FS5030 上建立新 Volume 並映射**：
   在 FS5030 上將擴充硬碟所釋放的 3 TB 空間建立為一個獨立的 Volume，並映射給 SVC 叢集：
   ```bash
   # (在 FS5030 執行) 建立 3 TB Volume
   mkvdisk -mdiskgrp <fs5030_pool> -size 3 -unit tb -name vol_fs5030_add3tb

   # (在 FS5030 執行) 映射給 SVC Host 叢集 (主機物件)
   mkvdiskhostmap -host <SVC_Host_Object> vol_fs5030_add3tb
   ```

2. **在 SVC 上掃描並納管新 MDisk**：
   ```bash
   # 1. 執行掃描以發現新 LUN
   detectmdisk

   # 2. 檢視新識別為 unmanaged 的 MDisk
   lsmdisk -filtervalue mode=unmanaged

   # 3. 將新增的 3 TB MDisk 加入現有的 SVC Storage Pool
   addmdisk -mdiskgrp <svc_pool_name> -mdisk <new_mdisk_id>
   ```

3. **效能評估與資料平衡 (Volume Rebalancing)**：
   新 MDisk 加入 Pool 後，SVC 會自動開始在新舊 MDisk 間進行平衡配置，可檢視 Pool 空間即時增長：
   ```bash
   lsmdiskgrp <svc_pool_name>
   ```

---

### 方案 B：該 MDisk 為 Image 模式（一對一透通映射給 SVC VDisk）
若該 15 TB MDisk 在 SVC 上是作為 `image` 模式映射給特定 SVC Volume，且後端 FS5030 已將該 Volume 擴展至 18 TB：

1. **在 SVC 執行動態探測**：
   ```bash
   detectmdisk
   ```

2. **擴充 SVC 端對應的 Volume 容量**：
   在 SVC 上擴展該 Image 模式 Volume，使其與後端 LUN 容量對齊：
   ```bash
   # 將 SVC Volume 擴充 3 TB (擴展後容量為 18 TB)
   expandvdisksize -size 3 -unit tb <svc_vdisk_name>
   ```


---

### 👤 工程師/客戶提問

MDisk 模式限制（Managed 模式不支援原地擴大單一 MDisk 容量）：
若該 MDisk 已加入 SVC 的 Storage Pool 作為 Managed MDisk，IBM Storage Virtualize 架構限制：不支援對已劃入 Pool 的 Managed MDisk 執行原地（In-place）動態容量擴充。因為 Storage Virtualize 在將 MDisk 劃入 Pool 時已依固定 Extent Size 劃分完成，無法動態追加該 MDisk 後續的 Extent。知道文字是出自哪個文件請給我PDF或者網站連結

---

### 🤖 AI 技術客服解答



---

