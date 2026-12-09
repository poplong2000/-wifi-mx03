$ErrorActionPreference='Continue'
$PORT='COM33'
$BAUD=9600
$NEWSN='MF0000000000000000'

function Send-Cmd {
  param($sp,[string]$cmd,[int]$wait=900)
  $sp.Write($cmd+"`r")
  Start-Sleep -Milliseconds $wait
  $o=''
  while($sp.BytesToRead -gt 0){ $o+=$sp.ReadExisting(); Start-Sleep -Milliseconds 40 }
  $clean = ($o -replace '[\r\n]+',' ').Trim()
  Write-Host ("  >> " + $cmd + "  =>  " + $clean)
  return $clean
}

$sp = New-Object System.IO.Ports.SerialPort($PORT,$BAUD,'None',8,'One')
$sp.ReadTimeout=1500; $sp.WriteTimeout=1500
try { $sp.Open() } catch { Write-Host "!! PORT BUSY"; exit 1 }
Start-Sleep -Milliseconds 300
$sp.DiscardInBuffer()

$stage = 0
try {
  Write-Host "===== 0: BEFORE ====="
  Send-Cmd $sp 'AT*MRD_SN?' 700 | Out-Null
  Send-Cmd $sp 'AT+FLASHBP?' 700 | Out-Null

  Write-Host "===== 1: FLASHBP=0 ====="
  $r = Send-Cmd $sp 'AT+FLASHBP=0' 900
  if($r -notmatch 'OK'){ Write-Host "!! STEP1 FAIL"; exit 1 }
  $bp = Send-Cmd $sp 'AT+FLASHBP?' 700
  if($bp -notmatch '1,0'){ Write-Host "!! BP NOT DISABLED ($bp)"; exit 1 }
  $stage = 1

  Write-Host "===== 2: PROD=1 + VERIFY ====="
  $r = Send-Cmd $sp 'AT*PROD=1' 900
  if($r -notmatch 'OK'){ Write-Host "!! PROD=1 FAIL"; exit 1 }
  $p = Send-Cmd $sp 'AT*PROD?' 700
  if($p -notmatch '\*PROD:\s*1'){ Write-Host "!! FACTORY MODE NOT ACTIVE ($p)"; exit 1 }
  $stage = 2

  Write-Host "===== 3: DELETE OLD SN ====="
  $r = Send-Cmd $sp 'AT*MRD_SN=D' 1000
  if($r -notmatch 'OK'){ Write-Host "!! DELETE FAIL"; exit 1 }

  Write-Host "===== 4: WRITE SN=$NEWSN ====="
  $r = Send-Cmd $sp ('AT*MRD_SN=W,0,01JAN1970,' + $NEWSN) 1300
  if($r -notmatch 'OK'){ Write-Host "!! WRITE FAIL"; exit 1 }

  Write-Host "===== 5: READBACK ====="
  $rb = Send-Cmd $sp 'AT*MRD_SN?' 900
  if($rb -match [regex]::Escape($NEWSN)){ Write-Host "  READBACK OK" } else { Write-Host "  !! READBACK MISMATCH" }
} finally {
  Write-Host "===== 6: PROD=0 ====="
  Send-Cmd $sp 'AT*PROD=0' 900 | Out-Null
  Send-Cmd $sp 'AT*PROD?' 700 | Out-Null
  Write-Host "===== 7: FLASHBP=2 ====="
  Send-Cmd $sp 'AT+FLASHBP=2' 900 | Out-Null
  Send-Cmd $sp 'AT+FLASHBP?' 700 | Out-Null
  Write-Host "===== 8: RESET ====="
  Send-Cmd $sp 'AT+RESET' 600 | Out-Null
  try { $sp.Close() } catch {}
  try { $sp.Dispose() } catch {}
}
Write-Host "SEQUENCE DONE stage=$stage"
