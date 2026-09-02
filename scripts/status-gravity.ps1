param([string]$ConfigPath, [switch]$Json)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'gravity-common.ps1')
$context = Get-GravityContext -ConfigPath $ConfigPath
$processId = Get-GravityPid -Context $context
$running = $false
$managed = $false
if ($processId) {
  $running = [bool](Get-Process -Id $processId -ErrorAction SilentlyContinue)
  if ($running) { $managed = Test-GravityManagedProcess -Context $context -ProcessId $processId }
}
$webHealthy = $managed -and (Test-GravityHealth -Context $context)
$truthy = @('1','true','yes','on')
$admsConfigured = $truthy -contains ([string]$env:GRAVITY_BIOMETRIC_ADMS_ENABLED).Trim().ToLowerInvariant()
$realOutboundConfigured = $truthy -contains ([string]$env:GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED).Trim().ToLowerInvariant()
$configAdmsHost = if ($env:GRAVITY_BIOMETRIC_ADMS_HOST) { $env:GRAVITY_BIOMETRIC_ADMS_HOST.Trim() } else { '127.0.0.1' }
$configAdmsPort = if ($env:GRAVITY_BIOMETRIC_ADMS_PORT) { [int]$env:GRAVITY_BIOMETRIC_ADMS_PORT } else { 8088 }
$statePath = Join-Path $context.RuntimeDir 'gravity.state.json'
$state = if (Test-Path -LiteralPath $statePath -PathType Leaf) { Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json } else { $null }
$admsRuntimeEnabled = [bool]($state -and $state.biometricAdmsEnabled)
$admsHost = if ($state -and $state.biometricAdmsHost) { [string]$state.biometricAdmsHost } else { $configAdmsHost }
$admsPort = if ($state -and $state.biometricAdmsPort) { [int]$state.biometricAdmsPort } else { $configAdmsPort }
$realOutboundRuntime = [bool]($state -and $state.biometricAdmsRealOutboundEnabled)
$realOutboundTargetCount = if ($state -and $null -ne $state.biometricAdmsRealOutboundTargetCount) { [int]$state.biometricAdmsRealOutboundTargetCount } else { 0 }
$admsListening = $false
if ($managed -and $admsRuntimeEnabled -and $admsPort) {
  $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $admsPort -ErrorAction SilentlyContinue)
  $admsListening = $listeners.Count -gt 0
}
$admsReady = (-not $admsConfigured) -or ($admsRuntimeEnabled -and $admsListening)
$healthy = $webHealthy -and $admsReady
$status = [pscustomobject]@{
  running=$running; managed=$managed; healthy=$healthy; pid=$processId; healthUrl=$context.HealthUrl; runtimeDir=$context.RuntimeDir
  biometricAdms=[pscustomobject]@{
    configuredEnabled=$admsConfigured; runtimeEnabled=$admsRuntimeEnabled
    host=$admsHost; port=$admsPort; listening=$admsListening
    configuredRealOutboundEnabled=$realOutboundConfigured; realOutboundEnabled=$realOutboundRuntime
    realOutboundTargetCount=$realOutboundTargetCount
  }
}
if ($Json) { $status | ConvertTo-Json -Compress -Depth 4 }
elseif ($healthy) {
  $admsText = if ($admsConfigured) { " F09 ADMS=$admsHost`:$admsPort listening=$admsListening outbound=$realOutboundRuntime targets=$realOutboundTargetCount." } else { ' F09 ADMS=disabled.' }
  Write-Host "Gravity Fitness is healthy (PID $processId) at $($context.HealthUrl).$admsText" -ForegroundColor Green
}
elseif ($running -and -not $managed) { Write-Host "PID $processId is live but is not provably owned by this Gravity checkout." -ForegroundColor Red }
elseif ($running) { Write-Host "Gravity Fitness PID $processId is running but unhealthy. F09 ADMS configured=$admsConfigured runtime=$admsRuntimeEnabled listening=$admsListening." -ForegroundColor Yellow }
else { Write-Host 'Gravity Fitness is stopped.' }
if ($healthy) { exit 0 }
if ($running) { exit 2 }
exit 1
