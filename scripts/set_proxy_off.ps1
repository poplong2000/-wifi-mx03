$ErrorActionPreference = 'Stop'

# 只关闭 WinINET 代理开关，保留已配置的代理地址，随时可以改回
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
Set-ItemProperty -Path $key -Name ProxyEnable -Value 0
$val = (Get-ItemProperty -Path $key -Name ProxyEnable -ErrorAction SilentlyContinue).ProxyEnable
Write-Output "[OK] WinINET ProxyEnable = $val"

# 同时清掉当前 PowerShell 进程里的代理环境变量，避免后续命令被宿主代理影响
foreach ($n in @('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy')) {
    if (Test-Path ("Env:" + $n)) {
        Remove-Item ("Env:" + $n) -Force -ErrorAction SilentlyContinue
    }
}
Write-Output "[OK] 当前进程内代理环境变量已清除"
Write-Output "说明：这只影响当前用户和当前进程，不动系统其他用户的设置。"
