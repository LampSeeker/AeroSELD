param(
    [string]$Project = (Join-Path $PSScriptRoot '../../DroneSim/DroneSim.uproject'),
    [string]$Engine = 'C:/Program Files/Epic Games/UE_5.8',
    [switch]$Capture,
    [switch]$CaptureHemisphere
)

$ErrorActionPreference = 'Stop'
$NetworkPlan = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'network_plan.json')).Path
$Project = (Resolve-Path -LiteralPath $Project).Path
$Source = (Resolve-Path (Join-Path $PSScriptRoot '../../DroneSim/Plugins/AeroAcoustics')).Path
$Destination = Join-Path (Split-Path $Project) 'Plugins/AeroAcoustics'
if ($Source -ne $Destination) {
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $Source 'AeroAcoustics.uplugin') -Destination $Destination -Force
    Copy-Item -LiteralPath (Join-Path $Source 'Source') -Destination $Destination -Recurse -Force
}
& (Join-Path $Engine 'Engine/Build/BatchFiles/Build.bat') UnrealEditor Win64 Development "-Project=$Project" -WaitMutex
if ($LASTEXITCODE -ne 0) { throw "Unreal build failed ($LASTEXITCODE)." }

$Launch = @(
    ('"{0}"' -f $Project),
    '/Game/FOB/Maps/L_MountainFOB?game=/Script/AeroAcoustics.BenchmarkMode',
    '-game', '-windowed', '-ResX=1600', '-ResY=900', '-nosplash',
    ('-AeroNetworkPlan="{0}"' -f $NetworkPlan)
)
if ($Capture -or $CaptureHemisphere) { $Launch += ('-AeroCaptureDir="{0}"' -f $PSScriptRoot) }
if ($CaptureHemisphere) { $Launch += '-AeroCaptureHemisphere' }
Start-Process (Join-Path $Engine 'Engine/Binaries/Win64/UnrealEditor.exe') -ArgumentList $Launch
