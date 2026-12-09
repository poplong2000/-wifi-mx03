# M03X 蜂窝数据面卡死时的强制恢复脚本
# 症状：USB 网卡正常、设备后台能开、PDP 显示 success=1，但公网全不通、设备流量计数不动
# 原理：先用 wan_set 断开/重连蜂窝触发 PDP 真正重拨；若无效，走设备固件重启（会重建模组注册）
# 需以管理员身份运行
param([switch]$FirmwareRestart)

$ErrorActionPreference = 'Stop'
$api = Join-Path $PSScriptRoot 'mifi_api.ps1'
if (-not (Test-Path $api)) { Write-Output "缺少 mifi_api.ps1"; exit 1 }

function Api([string]$method, [string]$file, [string]$body = '') {
    if ($body) { return (& $api -Method $method -File $file -Body $body 2>$null | Out-String) }
    return (& $api -Method $method -File $file 2>$null | Out-String)
}

Write-Output "=== M03X 蜂窝数据面强制恢复 ==="
Write-Output "[1/4] 断开蜂窝 (wan_set proto=disabled)"
Api post 'wan_set' '{"proto":"disabled"}' | Out-Null
Start-Sleep -Seconds 3

Write-Output "[2/4] 重连蜂窝 (wan_set proto=cellular)"
Api post 'wan_set' '{"proto":"cellular"}' | Out-Null
Start-Sleep -Seconds 8

Write-Output "[3/4] 检查 PDP 是否换 IP 重拨"
$pdp = Api get 'wan_pdp_context_info'
if ($pdp -match '"ipv4":"([^"]+)"') { Write-Output ("    当前 WAN IP: " + $Matches[1]) }

if ($FirmwareRestart) {
    Write-Output "[4/4] 固件重启 (device_restart) —— 更强恢复，会重建模组注册"
    Api get 'device_restart' | Out-Null
    Write-Output "    已下发重启。请等待约 30-60 秒设备重新上线、PDP 自动激活后，运行一键检查.bat 验证。"
} else {
    Write-Output "[4/4] 跳过固件重启。若此时仍不通，请重跑本脚本并加 -FirmwareRestart 参数。"
}

Write-Output "=== 完成 ==="
