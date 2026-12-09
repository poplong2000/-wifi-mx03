$ErrorActionPreference = 'Continue'
$api = Join-Path $PSScriptRoot 'mifi_api.ps1'

function Query([string]$file) {
    $raw = (& $api -Method get -File $file 2>&1 | Out-String).Trim()
    if ($raw -match 'ERROR') {
        [Console]::Error.WriteLine(("  [!] {0}: {1}" -f $file, $raw))
        return $null
    }
    $start = $raw.IndexOf('{')
    if ($start -lt 0) {
        [Console]::Error.WriteLine(("  [!] {0}: 未返回 JSON" -f $file))
        return $null
    }
    try {
        return ($raw.Substring($start) | ConvertFrom-Json)
    } catch {
        [Console]::Error.WriteLine(("  [!] {0}: JSON 解析失败 - {1}" -f $file, $_.Exception.Message))
        return $null
    }
}

Write-Output "=== M03X 设备状态速查 ==="
Write-Output ""

$ProgressPreference = 'SilentlyContinue'
$devHome = Query 'homepage_info'
$sim  = Query 'mss_support_info'
$prof = Query 'wan_apn_profile_info'
$pdp  = Query 'wan_pdp_context_info'
$stat = Query 'status_info'

if ($devHome) {
    Write-Output ("SN         : " + $devHome.serial_number + "  (原厂 MF21C240509001897)")
    Write-Output ("固件 / 硬件: " + $devHome.sw_version + " / " + $devHome.hw_version)
    Write-Output ("WAN IP     : " + $devHome.wan_ip + "   运营商: " + $devHome.network_name)
    Write-Output ("IMSI/ICCID : " + $devHome.imsi + " / " + $devHome.iccid)
}
if ($sim) {
    Write-Output ("SIM        : current=" + $sim.current_sim_id + " sole=" + $sim.sole_sim_id + " switch_mode=" + $sim.switch_mode)
    foreach ($c in $sim.sim_list) {
        if ($c.sim_id -eq $sim.current_sim_id) {
            Write-Output ("在用卡     : id=" + $c.sim_id + " " + $c.sim_name + " present=" + $c.sim_present + " banned=" + $c.sim_banned)
        }
    }
}
if ($prof) {
    $def = @($prof.profile_list | Where-Object { $_.default -eq '1' })[0]
    $apn = if ($def) { $def.apn } else { '-' }
    Write-Output ("APN        : auto=" + $prof.auto_apn + " default=" + $apn)
}
if ($pdp) {
    $p = @($pdp.pdp_context_list | Where-Object { $_.default -eq '1' })[0]
    if ($p) {
        Write-Output ("PDP        : success=" + $p.success + " ipv4=" + $p.ipv4 + " gw=" + $p.v4gateway + " dns=" + $p.v4dns1 + "/" + $p.v4dns2 + " conn=" + $p.curconntime + "s")
    } else {
        Write-Output "PDP        : 无默认上下文"
    }
}
if ($stat) {
    Write-Output ("流量计数   : tx=" + $stat.tx_byte_all + " rx=" + $stat.rx_byte_all + " 信号=" + $stat.rssi + "dBm 运行=" + $stat.run_seconds + "s")
}

Write-Output ""
Write-Output "判据：SIM current/sole 一致且卡在位；APN=cmnet；PDP success=1；SN 为原厂值。"
