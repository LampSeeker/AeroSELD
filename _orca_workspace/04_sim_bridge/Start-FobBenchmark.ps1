param(
    [string]$Project = (Join-Path $PSScriptRoot '../../DroneSim/DroneSim.uproject'),
    [string]$Engine = 'C:/Program Files/Epic Games/UE_5.8',
    [string]$WavDir = (Join-Path $PSScriptRoot "assets/wav"),
    [switch]$Capture,
    [switch]$CaptureHemisphere,
    [switch]$CaptureDemoWebp,
    [switch]$KoreanHud
)

$ErrorActionPreference = 'Stop'
$NetworkPlan = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'network_plan.json')).Path
$Project = (Resolve-Path -LiteralPath $Project).Path
if (($Capture -or $CaptureHemisphere -or $CaptureDemoWebp) -and -not (Test-Path -LiteralPath (Join-Path (Split-Path $Project) 'Content/Megaplant_Library'))) {
    throw 'Missing local forest assets (Content/Megaplant_Library). Pass -Project to a populated DroneSim or link packs per docs/unreal-assets.md.'
}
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
    ('-AeroNetworkPlan="{0}"' -f $NetworkPlan),
    ('-AeroWavDir="{0}"' -f [System.IO.Path]::GetFullPath($WavDir))
)
if ($KoreanHud -or $CaptureDemoWebp) { $Launch += '-AeroHudKorean' }
if ($CaptureDemoWebp) {
    $Ffmpeg = & py -3.13 -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'
    if ($LASTEXITCODE -ne 0) { throw 'Run: py -3.13 -m pip install imageio-ffmpeg' }
    $Saved = Join-Path (Split-Path $Project) 'Saved'
    $Log = Join-Path $Saved 'live-demo.log'
    $Movie = Join-Path $Saved 'live-demo.mp4'
    Remove-Item -LiteralPath $Log, $Movie -ErrorAction Ignore
    # Record at 1080p and shrink to 720p so the radar text stays sharp.
    $Launch = $Launch -replace '^-ResX=.*', '-ResX=1920' -replace '^-ResY=.*', '-ResY=1080'
    $Launch += '-AeroCaptureDemo', '-AeroDemoCycle', '-ForceRes', ('-AbsLog="{0}"' -f $Log)
    $Game = Start-Process (Join-Path $Engine 'Engine/Binaries/Win64/UnrealEditor.exe') -ArgumentList $Launch -PassThru
    Write-Host 'Recording starts about 15 s after the map opens, once the bridge (--fob) answers.'
    while (-not ($Start = Select-String -LiteralPath $Log -Pattern 'flight mode=2 pass=1 duration=([\d.]+)' -ErrorAction Ignore)) {
        if ($Game.HasExited) { throw 'The game closed before the flight started.' }
        Start-Sleep -Milliseconds 100
    }
    # Record from outside the game: saving frames inside it stalls the 5 Hz scene packets and resets the bridge.
    $Seconds = [double]$Start.Matches[0].Groups[1].Value - 1
    & $Ffmpeg -y -v error -f lavfi -i "gfxcapture=hwnd=$($Game.MainWindowHandle):capture_cursor=0:max_framerate=30" -t $Seconds -c:v h264_nvenc -preset p5 -cq 16 $Movie
    if ($LASTEXITCODE -ne 0) { throw "Recording failed ($LASTEXITCODE)." }
    $Webp = Join-Path $PSScriptRoot '../../docs/media/live-demo.webp'
    foreach ($Quality in 45, 30, 20) {
        & $Ffmpeg -y -v error -i $Movie -vf 'setpts=PTS/2.5,fps=15,scale=1280:720:flags=lanczos,tpad=stop_mode=clone:stop_duration=1' -c:v libwebp_anim -quality $Quality -loop 0 $Webp
        if ($LASTEXITCODE -ne 0) { throw "WebP encoding failed ($LASTEXITCODE)." }
        if ((Get-Item -LiteralPath $Webp).Length -le 5e6) { return "live-demo.webp: quality $Quality" }
    }
    throw 'live-demo.webp is still over 5 MB.'
}
if ($Capture -or $CaptureHemisphere) { $Launch += ('-AeroCaptureDir="{0}"' -f $PSScriptRoot) }
if ($CaptureHemisphere) { $Launch += '-AeroCaptureHemisphere' }
Start-Process (Join-Path $Engine 'Engine/Binaries/Win64/UnrealEditor.exe') -ArgumentList $Launch
