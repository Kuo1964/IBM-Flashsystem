# Linux 環境排程對照指引（Cron 與 Systemd Timer）

當 `product_profile.yaml` 中的 `sync_and_deploy.os_target` 為 `linux` 時，使用以下任一方式替代 macOS `launchd`：

## 方式一：Crontab（最簡單）

執行 `crontab -e` 加入以下設定（每週一凌晨 03:00 以低優先權執行增量同步）：

```cron
0 3 * * 1 cd /path/to/project && /usr/bin/nice -n 15 /path/to/project/.venv/bin/python scripts/sync_ibm_support.py --trigger cron >> /path/to/project/logs/support_sync.log 2>&1
```

## 方式二：Systemd User Timer（建議用於伺服器）

1. 建立 `~/.config/systemd/user/ibm-expert-sync.service`：
```ini
[Unit]
Description=IBM Product Expert KB Weekly Support Sync

[Service]
Type=oneshot
Nice=15
WorkingDirectory=/path/to/project
ExecStart=/path/to/project/.venv/bin/python scripts/sync_ibm_support.py --trigger systemd
```

2. 建立 `~/.config/systemd/user/ibm-expert-sync.timer`：
```ini
[Unit]
Description=Run IBM Expert KB Weekly Sync Every Monday 03:00

[Timer]
OnCalendar=Mon *-*-* 03:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

3. 啟用計時器：
```bash
systemctl --user daemon-reload
systemctl --user enable --now ibm-expert-sync.timer
```
