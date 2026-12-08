# 在桌面创建「Pulse 直播控制台」快捷方式
#
# 用途：仓库里的 Pulse 直播控制台启动器（启动Pulse控制台.bat），
#       把它做成桌面快捷方式，双击就启动服务并打开 http://localhost:8765。
#
# 用法（右键 → 使用 PowerShell 运行，或在终端里执行）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\创建桌面快捷方式.ps1
#
# 说明：快捷方式指向本仓库里的 bat（绝对路径），所以换机器/换目录后
#       重新跑一次这个脚本即可；tools\Pulse 直播控制台.lnk 是当前这台机器
#       已经生成好的副本，仓库里留着是为了对照。

$ErrorActionPreference = 'Stop'

$repo   = Split-Path -Parent $PSScriptRoot
$target = Join-Path $repo '启动Pulse控制台.bat'
$icon   = Join-Path $repo 'pulse\static\pulse.ico'
$desktop = [Environment]::GetFolderPath('Desktop')
$linkPath = Join-Path $desktop 'Pulse 直播控制台.lnk'

if (-not (Test-Path $target)) {
    throw "找不到启动器：$target"
}

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($linkPath)
$lnk.TargetPath = $target
$lnk.WorkingDirectory = $repo
$lnk.Description = 'Pulse 直播数据监听与 AI 陪伴中台'
if (Test-Path $icon) { $lnk.IconLocation = "$icon,0" }
$lnk.WindowStyle = 7          # 最小化运行
$lnk.Save()

Write-Host "已创建：$linkPath"
Write-Host "指向   ：$target"
