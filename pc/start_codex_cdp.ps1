param(
  [ValidateRange(1, 65535)]
  [int]$Port = 9222
)

$ErrorActionPreference = 'Stop'

# This helper never closes an existing Codex window or stops its tasks. The
# user must close it explicitly, after saving drafts and finishing active work.
if (Get-Process ChatGPT -ErrorAction SilentlyContinue) {
  throw 'Codex Desktop 仍在运行。请先保存草稿、等待任务结束并自行完全退出后，再运行此脚本。'
}

$connection = New-Object System.Net.Sockets.TcpClient
$occupied = $false
try {
  $pending = $connection.BeginConnect('127.0.0.1', $Port, $null, $null)
  if ($pending.AsyncWaitHandle.WaitOne(750)) {
    $connection.EndConnect($pending)
    $occupied = $true
  } else {
    throw '无法确认本机调试端口状态，请稍后重试。'
  }
} catch {
  if (-not ($_.Exception -is [System.Net.Sockets.SocketException]) -and
      -not ($_.Exception.InnerException -is [System.Net.Sockets.SocketException])) { throw }
  # Connection refused: nothing is listening on the loopback address.
} finally {
  $connection.Close()
}
if ($occupied) { throw "本机端口 $Port 已被使用，请选择其它端口。" }

$package = Get-AppxPackage -Name 'OpenAI.Codex'
if (-not $package) { throw '未找到 Microsoft Store 版 Codex Desktop。' }
$executable = Join-Path $package.InstallLocation 'app\ChatGPT.exe'
if (-not (Test-Path -LiteralPath $executable)) { throw '未找到 Codex Desktop 程序。' }

# Chromium may require a non-default profile for a debug listener. This is a
# separate desktop profile: it may require signing in or reconfiguring UI state.
$profile = Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\StarlyCdpProfile'
$arguments = @('--remote-debugging-address=127.0.0.1', "--remote-debugging-port=$Port",
  "--user-data-dir=`"$profile`"")
Start-Process -FilePath $executable -ArgumentList $arguments -WindowStyle Normal
Write-Host "Codex Desktop 已启动，CDP 仅监听本机端口 $Port。请勿转发或开放此端口。"
if ($Port -ne 9222) {
  Write-Host "请在启动 Starly Bridge 前设置 STARLY_CODEX_CDP_PORT=$Port。"
}
