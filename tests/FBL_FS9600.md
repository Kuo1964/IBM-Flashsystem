如何利用 migratevdisk 的命令来搬迁有 volume mirror 的 Vdisk 的 second copy,同时对客户的系统效能影响最小。我的环境里面是 SVC + FS9100(Secondary) +FS9200(Primary) 互相做 Metro Mirror。我现在要加入一台 FS9600 取代 FS9100，把在 FS9100 上面的 second copy 全部搬到 FS9600 上面。 

在 IBM SVC / FlashSystem 環境中，若要將具有 **Volume Mirroring（雙副本）** 的特定 Copy（例如位在 FS9100 上的 Secondary Copy / Copy 1）搬遷到新的 FS9600 Storage Pool，並將對主機業務效能的衝擊降到最低，請參考以下標準架構流程與最佳實踐：

---

### 一、核心指令與參數說明

SVC 的 `migratevdisk` 支援針對 Mirrored Volume 指定特定副本（Copy ID）進行遷移：

```bash
migratevdisk -mdiskgrp <FS9600_Pool_Name/ID> -copy <copy_id> -vdisk <vdisk_name/id> -rate <migration_rate>
```

- **`-mdiskgrp`**：指定 FS9600 所建立的新儲存池（Storage Pool / MDisk Group）。
- **`-copy`**：指定要搬遷的副本編號（通常 `0` 代表第一副本/FS9200，`1` 代表第二副本/FS9100）。**務必指定 `-copy 1`**，避免動到 FS9200 上的 Primary Copy。
- **`-vdisk`**：欲遷移的 Volume 名稱或 ID。
- **`-rate`**：遷移速率（範圍 `1` ~ `100`，預設通常為 `50`）。**此參數是控制效能衝擊的核心關鍵**。

---

### 二、最小化效能衝擊的最佳實踐策略

1. **精準控制遷移速率 (`-rate`)**：
   - **日間/尖峰時段**：建議將 `-rate` 設在 **`10 ~ 20`**（甚至 `5 ~ 10`），讓 SVC 背景遷移 I/O 優先級降到極低，確保主機前端 I/O 不受延遲抖動影響。
   - **夜間/離峰時段**：可調高至 **`50 ~ 70`** 加速搬遷。
   - **動態調速**：遷移進行中無需中斷，可隨時透過 `chmigratestatus` 指令即時調整速度：
     ```bash
     chmigratestatus -rate <new_rate> <vdisk_name/id>
     ```

2. **限制同時遷移的 Volume 數量（並行數控制）**：
   - **嚴禁一次性對所有 Vdisk 發起遷移**。
   - 建議維持 **2 ~ 4 個 Vdisk** 同步遷移，避免打滿 FS9100 後端讀取頻寬、FS9600 寫入頻寬或 SVC 後端 SAN Switch ISL 鏈路。

3. **遷移前確認狀態同步 (`synchronized=yes`)**：
   - 搬遷前確認 Volume 狀態正常且兩端 Copy 皆已同步。
   - 當搬遷第二副本（`-copy 1`）時，主機讀取仍會主要由 Primary Copy（FS9200）提供服務，主機寫入則會正常同步寫入至搬遷中的區塊，大幅降低讀取端的衝擊。

---

### 三、完整實施步驟範例

#### 步驟 1：確認目前 Volume 的 Copy 配置與狀態
先檢視要遷移的 Volume 副本狀態，確認 FS9100 所在的 `copy_id`（通常為 `1`）：
```bash
lsvdiskcopy -vdisk <vdisk_name>
```
> 確認輸出中 `copy_id` 為 `1` 的 `mdisk_group_name` 為 FS9100 的 Pool，且 `synchronized` 為 `yes`。

#### 步驟 2：下達低衝擊遷移指令
將該 Volume 的 Copy 1 搬移到 FS9600 的 Storage Pool，並設定保守速率（如 `15`）：
```bash
migratevdisk -mdiskgrp Pool_FS9600 -copy 1 -vdisk <vdisk_name> -rate 15
```

#### 步驟 3：監控搬遷進度與後端效能
查看當前正在遷移的任務進度：
```bash
lsmigrate
```
若主機業務進入離峰時段欲加快進度，可調整速率：
```bash
chmigratestatus -rate 60 <vdisk_name>
```

#### 步驟 4：驗證遷移完成
當 `lsmigrate` 不再顯示該 Volume 時，再次檢查副本配置：
```bash
lsvdiskcopy -vdisk <vdisk_name>
```
> 確認 `copy_id 1` 已經位於 `Pool_FS9600`，且 `status` 為 `online`、`synchronized` 為 `yes`。

---

### 四、批次執行腳本建議

若有多個 Volume 需要循序遷移，建議撰寫簡單的控制腳本（或每次發起 2~3 個），等前一組完成後再觸發下一組，例如：

```bash
#!/bin/bash
TARGET_POOL="Pool_FS9600"
RATE=15

for VDISK in $(cat vdisk_list.txt); do
    echo "開始遷移 ${VDISK} 的 Copy 1 到 ${TARGET_POOL}..."
    migratevdisk -mdiskgrp ${TARGET_POOL} -copy 1 -vdisk ${VDISK} -rate ${RATE}
    
    # 等待當前 Volume 遷移完成後再進行下一個
    while lsmigrate | grep -q "${VDISK}"; do
        sleep 30
    done
    echo "${VDISK} 遷移完成。"
done
```