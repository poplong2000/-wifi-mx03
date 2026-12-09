param(
    [Parameter(Mandatory=$true)][string]$Method,
    [string]$File = "",
    [string]$Body = ""
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$base = "http://192.168.2.1"
$user = "admin"
$pass = "admin"

function Get-Md5([string]$s) {
    $md5 = [System.Security.Cryptography.MD5]::Create()
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($s)
    $hash = $md5.ComputeHash($bytes)
    return -join ($hash | ForEach-Object { $_.ToString("x2") })
}

# 1) 获取 nonce：请求 login.cgi 拿 WWW-Authenticate
$nonce = $null; $realm = $null; $qop = $null
try {
    $resp = Invoke-WebRequest -Uri "$base/login.cgi" -TimeoutSec 12 -UseBasicParsing -ErrorAction Stop
} catch {
    $resp = $_.Exception.Response
}
if ($resp -and $resp.Headers) {
    $wa = $resp.Headers['WWW-Authenticate']
    if ($wa) {
        if ($wa -match 'realm="([^"]+)"') { $realm = $Matches[1] }
        if ($wa -match 'nonce="([^"]+)"') { $nonce = $Matches[1] }
        if ($wa -match 'qop="([^"]+)"') { $qop = $Matches[1] }
    }
}
if (-not $nonce) { Write-Output "ERROR: 无法获取 nonce"; exit 1 }

# 2) 按 base.js 算法计算 Digest（注意 uri 固定 /cgi/protected.cgi）
$nc = "00000001"
$cnonce = (Get-Md5 ((Get-Random -Maximum 100000).ToString() + [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds().ToString())).Substring(0,16)
$ha1 = Get-Md5 ("$user`:$realm`:$pass")
$ha2 = Get-Md5 ("GET`:/cgi/protected.cgi")
$response = Get-Md5 ("$ha1`:$nonce`:$nc`:$cnonce`:$qop`:$ha2")
$auth = "Digest username=`"$user`", realm=`"$realm`", nonce=`"$nonce`", uri=`"/cgi/protected.cgi`", response=`"$response`", qop=$qop, nc=$nc, cnonce=`"$cnonce`""

# 3) 调用 xml_action.cgi
$ts = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$url = "$base/xml_action.cgi?method=$Method&module=duster&file=json_$File$ts"
$headers = @{ "Authorization" = $auth }
try {
    if ($Method -eq 'post') {
        $r = Invoke-WebRequest -Uri $url -Method POST -Headers $headers -Body $Body -ContentType "application/json" -TimeoutSec 20 -UseBasicParsing -ErrorAction Stop
    } else {
        $r = Invoke-WebRequest -Uri $url -Method GET -Headers $headers -TimeoutSec 20 -UseBasicParsing -ErrorAction Stop
    }
    Write-Output $r.Content
} catch {
    Write-Output ("ERROR: " + $_.Exception.Message)
    if ($_.Exception.Response) {
        try {
            $sr = New-Object System.IO.StreamReader($_.Exception.Response.GetResponseStream())
            Write-Output ("BODY: " + $sr.ReadToEnd())
        } catch {}
    }
}
