[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot ".")).Path
$Runtime = Join-Path $Root ".runtime"

foreach ($name in @("gateway", "simulator")) {
    $pidFile = Join-Path $Runtime "$name.pid"
    $stamp = Join-Path $Runtime "$name.start"
    if (-not (Test-Path -LiteralPath $pidFile)) { continue }
    try {
        $processId = [int](Get-Content -LiteralPath $pidFile -Raw).Trim()
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($process) {
            $line = (Get-CimInstance Win32_Process -Filter "ProcessId=$processId").CommandLine
            $pattern = if ($name -eq "gateway") { '-m uvicorn studio_backend\.main:app ' } else { '-m microduck_sim --mode standalone ' }
            if ($line -notmatch $pattern -or ((Test-Path -LiteralPath $stamp) -and
                    $process.StartTime.ToFileTimeUtc() -ne [long](Get-Content -LiteralPath $stamp -Raw))) {
                Write-Warning "PID $processId 已不属于 $name，跳过"
            } else {
                if ($name -eq "gateway" -and $line -match '--port\s+(\d+)') {
                    $port = $Matches[1]
                    try {
                        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/api/session/disconnect" -TimeoutSec 5 | Out-Null
                    } catch {
                        Write-Warning "无法确认网关已断开连接，请检查设备"
                    }
                }
                Stop-Process -InputObject $process -Force
                $process.WaitForExit(5000) | Out-Null
                Write-Host "已停止 $name，PID $processId"
            }
        }
    } catch {
        Write-Warning "停止 $name 时出现问题。$($_.Exception.Message)"
        continue
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $stamp -Force -ErrorAction SilentlyContinue
}
