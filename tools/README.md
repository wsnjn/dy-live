# tools · 本地辅助

| 文件 | 用途 |
| --- | --- |
| `创建桌面快捷方式.ps1` | 在桌面生成「Pulse 直播控制台」快捷方式，指向仓库里的 `启动Pulse控制台.bat`（自动用 `pulse/static/pulse.ico` 当图标） |
| `Pulse 直播控制台.lnk` | 当前这台机器已经生成好的快捷方式副本（Windows 快捷方式里存的是绝对路径，换机器请重新跑上面的脚本） |

```powershell
# 生成/修复桌面快捷方式
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\创建桌面快捷方式.ps1
```

快捷方式的行为：双击 → 检查 8765 端口 → 没起服务就最小化启动 `python -m pulse.server` →
等就绪后打开 `http://localhost:8765`。只想起服务不开浏览器时，先设 `PULSE_NO_BROWSER=1`。
