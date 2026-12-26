[CmdletBinding()]
param(
    [string]$PythonPath = "",
    [ValidateRange(1, 65535)][int]$SimulatorPort = 9877,
    [ValidateRange(1, 65535)][int]$GatewayPort = 8765,
    [switch]$NoBuild,
    [switch]$NoBrowser,
    [switch]$NoInstall
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot ".")).Path
$Runtime = Join-Path $Root ".runtime"
$Logs = Join-Path $Runtime "logs"
New-Item -ItemType Directory -Force -Path $Runtime, $Logs | Out-Null

function Write-Step([string]$Message) {
    Write-Host "[Microduck] $Message" -ForegroundColor Cyan
}

function Resolve-Python {
    param([string]$Requested)
    if ($Requested) {
        return (Resolve-Path -LiteralPath $Requested).Path
    }
    $uv = Get-ChildItem "$env:APPDATA\uv\python\cpython-3.12.*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending
    $known = @(
        "$Root\.venv\Scripts\python.exe"
        if ($env:VIRTUAL_ENV) { "$env:VIRTUAL_ENV\Scripts\python.exe" }
        if ($uv) { $uv.FullName }
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    )
    foreach ($candidate in $known) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        try {
            $candidate = & $launcher.Source -3.12 -c "import sys; print(sys.executable)" 2>$null
            if ($candidate -and (Test-Path -LiteralPath $candidate.Trim())) { return $candidate.Trim() }
        } catch {}
    }
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) { return $python.Source }
    throw "找不到 Python。请安装 Python 3.12，或使用 -PythonPath 指定 python.exe。"
}

function Test-TcpPort([string]$HostName, [int]$Port) {
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        $ok = $async.AsyncWaitHandle.WaitOne(250)
        if ($ok -and $client.Connected) { $client.EndConnect($async); $client.Close(); return $true }
        $client.Close()
    } catch {}
    return $false
}

function Wait-TcpPort([string]$HostName, [int]$Port, [int]$TimeoutSeconds, $Process) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($Process.HasExited) { throw "进程已退出，请查看 $Logs" }
        if (Test-TcpPort $HostName $Port) { return }
        Start-Sleep -Milliseconds 250
    }
    throw "端口 $Port 在 $TimeoutSeconds 秒内没有就绪。请查看 $Logs。"
}

function Get-RunningPid([string]$Name) {
    $file = Join-Path $Runtime "$Name.pid"
    if (-not (Test-Path -LiteralPath $file)) { return $null }
    try {
        $processId = [int](Get-Content -LiteralPath $file -Raw).Trim()
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        $stamp = Join-Path $Runtime "$Name.start"
        if ($process -and (!(Test-Path -LiteralPath $stamp) -or
                $process.StartTime.ToFileTimeUtc() -eq [long](Get-Content -LiteralPath $stamp -Raw))) {
            return $processId
        }
    } catch {}
    Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    return $null
}

function Start-ServiceProcess([string]$Name, [string]$FilePath, [string[]]$Arguments, [string]$WorkingDirectory) {
    $stdout = Join-Path $Logs "$Name.out.log"
    $stderr = Join-Path $Logs "$Name.err.log"
    $process = Start-Process -FilePath $FilePath -ArgumentList $Arguments -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    $started.Add($process)
    Set-Content -LiteralPath (Join-Path $Runtime "$Name.pid") -Value $process.Id -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $Runtime "$Name.start") -Value ($process.StartTime.ToFileTimeUtc()) -Encoding ASCII
    Write-Step "$Name 已启动，PID $($process.Id)"
    return $process
}

if ($SimulatorPort -eq $GatewayPort) { throw "网关与模拟器不能使用相同端口" }
if ((Get-RunningPid "simulator") -or (Get-RunningPid "gateway")) {
    throw "本目录已有服务运行，请先执行 .\stop_microduck.ps1"
}
if ((Test-TcpPort "127.0.0.1" $SimulatorPort) -or (Test-TcpPort "127.0.0.1" $GatewayPort)) {
    throw "端口 $SimulatorPort 或 $GatewayPort 已被占用，请修改端口参数后重试"
}
$python = Resolve-Python $PythonPath
Write-Step "$(& $python --version 2>&1)"
& $python -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))"
if ($LASTEXITCODE -ne 0) { throw "需要 Python 3.12，请使用 -PythonPath 指定解释器" }

if (-not $NoInstall) {
    try {
        & $python -c "import mujoco, onnxruntime, fastapi, uvicorn, colorama, websockets, pydantic, sherpa_onnx; assert hasattr(mujoco,'MjSpec') and hasattr(pydantic.BaseModel,'model_dump')" 2>$null
        if ($LASTEXITCODE -ne 0) { throw "missing dependencies" }
    } catch {
        Write-Step "正在安装 Python 依赖"
        & $python -m pip install -r (Join-Path $Root "requirements.txt")
        if ($LASTEXITCODE -ne 0) { throw "Python 依赖安装失败" }
    }
    Write-Step "检查离线中文语音模型"
    & $python (Join-Path $Root "tools\setup_voice_model.py")
    if ($LASTEXITCODE -ne 0) { Write-Step "语音模型暂不可用，上位机和模拟器仍会启动；联网后可再次运行此脚本安装" }
}

$frontend = Join-Path $Root "microduck_studio\frontend"
if (-not $NoBuild) {
    if (-not (Test-Path -LiteralPath (Join-Path $frontend "node_modules"))) {
        if ($NoInstall) { throw "缺少前端依赖，请首次启动时去掉 -NoInstall" }
        Write-Step "正在安装前端依赖"
        Push-Location $frontend
        try { & npm.cmd ci --no-audit --no-fund; if ($LASTEXITCODE -ne 0) { throw "npm ci 失败" } } finally { Pop-Location }
    }
    Write-Step "正在构建三维上位机"
    Push-Location $frontend
    try { & npm.cmd run build; if ($LASTEXITCODE -ne 0) { throw "前端构建失败" } } finally { Pop-Location }
}

if (!(Test-Path -LiteralPath (Join-Path $frontend "dist\index.html"))) {
    throw "找不到编译后的页面，请去掉 -NoBuild 后启动"
}

$oldPath, $oldPort = $env:PYTHONPATH, $env:MCS_SIM_PORT
$started = [System.Collections.Generic.List[System.Diagnostics.Process]]::new()
try {
    $env:PYTHONPATH = "$Root\microduck_sim\src;$Root\microduck_studio\backend\src;$Root\assets\vendor\bam"
    $env:MCS_SIM_PORT = "$SimulatorPort"
    $simArgs = @("-m", "microduck_sim", "--mode", "standalone", "--host", "127.0.0.1", "--port", "$SimulatorPort")
    $sim = Start-ServiceProcess "simulator" $python $simArgs $Root
    Wait-TcpPort "127.0.0.1" $SimulatorPort 30 $sim
    $gatewayArgs = @("-m", "uvicorn", "studio_backend.main:app", "--host", "127.0.0.1", "--port", "$GatewayPort")
    $gateway = Start-ServiceProcess "gateway" $python $gatewayArgs $Root
    Wait-TcpPort "127.0.0.1" $GatewayPort 20 $gateway
    $targets = Invoke-RestMethod -Uri "http://127.0.0.1:$GatewayPort/api/targets" -TimeoutSec 5
    if ($targets[0].port -ne $SimulatorPort) { throw "网关连接参数校验失败" }
} catch {
    foreach ($process in $started) {
        if (!$process.HasExited) { Stop-Process -InputObject $process -Force -ErrorAction SilentlyContinue }
    }
    throw
} finally {
    $env:PYTHONPATH = $oldPath
    $env:MCS_SIM_PORT = $oldPort
}

$url = "http://127.0.0.1:$GatewayPort"
Write-Host ""
Write-Host "Microduck 已启动" -ForegroundColor Green
Write-Host "模拟器 127.0.0.1:$SimulatorPort" -ForegroundColor DarkGray
Write-Host "上位机 $url" -ForegroundColor Green
Write-Host "日志目录 $Logs" -ForegroundColor DarkGray
Write-Host "停止命令 .\stop_microduck.ps1" -ForegroundColor DarkGray
if (-not $NoBrowser) { Start-Process $url }
