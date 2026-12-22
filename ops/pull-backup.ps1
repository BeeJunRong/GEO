<#
.SYNOPSIS
  在负责人电脑上运行：把服务器上加密的备份取回来，另存一份。
.DESCRIPTION
  取回的文件仍是加密的，打开要用服务器上的 backup.pass，两样东西请分开保存。
  服务器上删掉的旧备份，这里不会跟着删，本地每类留最近 Keep 份。
  没有新备份或传输出错时，退出码是 1，并弹窗提醒。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File ops\pull-backup.ps1 -Server geo-server -RemoteDir geo/backups -LocalDir D:\geo-backup
#>
param(
  [Parameter(Mandatory)][string]$Server,     # ssh 能直接登录的名字
  [Parameter(Mandatory)][string]$RemoteDir,  # 服务器上的备份目录
  [Parameter(Mandatory)][string]$LocalDir,
  [int]$Keep = 14,
  [switch]$NoPopup
)
$ErrorActionPreference = 'Stop'

function Stop-WithNotice([string]$Text) {
  Write-Host "失败：$Text"
  if (-not $NoPopup) {
    (New-Object -ComObject WScript.Shell).Popup($Text, 0, 'GEO 备份没有取回来', 48) | Out-Null
  }
  exit 1
}

if ($RemoteDir -notmatch '^[A-Za-z0-9_./-]+$') { Stop-WithNotice "目录名只能用字母、数字和 . _ - /" }

# 一次取回所有文件的校验值，再和本地比，只下载缺的和变了的
$list = & ssh -o BatchMode=yes $Server "cd '$RemoteDir' && sha256sum daily/geo-*.tar weekly/geo-*.tar"
if ($LASTEXITCODE -ne 0 -or -not $list) { Stop-WithNotice "连不上服务器，或者服务器上没有备份" }

foreach ($line in $list) {
  $hash, $name = $line -split '\s+', 2
  $local = Join-Path $LocalDir $name
  if ((Test-Path $local) -and (Get-FileHash $local -Algorithm SHA256).Hash -eq $hash) { continue }
  New-Item -ItemType Directory -Force (Split-Path $local) | Out-Null
  & scp -q -o BatchMode=yes "${Server}:$RemoteDir/$name" "$local.part"
  if ($LASTEXITCODE -ne 0) { Stop-WithNotice "下载 $name 时出错" }
  if ((Get-FileHash "$local.part" -Algorithm SHA256).Hash -ne $hash) { Stop-WithNotice "$name 下载后内容不对，请重试" }
  Move-Item -Force "$local.part" $local
  Write-Host "已取回 $name"
}

foreach ($kind in 'daily', 'weekly') {
  Get-ChildItem (Join-Path $LocalDir $kind) -Filter 'geo-*.tar' -ErrorAction SilentlyContinue |
    Sort-Object Name -Descending | Select-Object -Skip $Keep | Remove-Item
}

$newest = (Get-ChildItem (Join-Path $LocalDir 'daily') -Filter 'geo-daily-*.tar' | Sort-Object Name | Select-Object -Last 1).BaseName
$day = [datetime]::ParseExact($newest.Substring($newest.Length - 8), 'yyyyMMdd', $null)
if ($day -lt (Get-Date).Date.AddDays(-1)) { Stop-WithNotice "最新的备份是 $($day.ToString('yyyy-MM-dd')) 的，服务器可能没有在备份" }
Write-Host "完成，最新的备份是 $($day.ToString('yyyy-MM-dd'))"
