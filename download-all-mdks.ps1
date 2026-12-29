$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$root = "C:\Users\louis\Desktop\test_mods"
$forgeDir = Join-Path $root "forge"
$neoDir = Join-Path $root "neoforge"
New-Item -ItemType Directory -Force -Path $root, $forgeDir, $neoDir | Out-Null

# 1. Minecraft Forge
Write-Host "Getting Forge versions..."
$promos = (Invoke-RestMethod "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json").promos

$mcVersions = @{}
foreach ($prop in $promos.PSObject.Properties) {
    if ($prop.Name -match '^(.+)-(recommended|latest)$') {
        $mc = $Matches[1]
        $type = $Matches[2]
        if (-not $mcVersions.ContainsKey($mc) -or $type -eq 'recommended') {
            $mcVersions[$mc] = $prop.Value
        }
    }
}

foreach ($mc in ($mcVersions.Keys | Sort-Object)) {
    $ver = $mcVersions[$mc]
    $candidates = @(
        "https://maven.minecraftforge.net/net/minecraftforge/forge/$mc-$ver/forge-$mc-$ver-mdk.zip",
        "https://maven.minecraftforge.net/net/minecraftforge/forge/$mc-$ver-$mc/forge-$mc-$ver-$mc-mdk.zip",
        "https://maven.minecraftforge.net/net/minecraftforge/forge/$mc-$ver/forge-$mc-$ver-src.zip",
        "https://maven.minecraftforge.net/net/minecraftforge/forge/$mc-$ver-$mc/forge-$mc-$ver-$mc-src.zip"
    )
    $downloaded = $false
    foreach ($url in $candidates) {
        $dest = Join-Path $forgeDir ([System.IO.Path]::GetFileName($url))
        try {
            Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing -ErrorAction Stop
            Write-Host "[OK] Forge $mc -> $(Split-Path $dest -Leaf)" -ForegroundColor Green
            $downloaded = $true
            break
        } catch { }
    }
    if (-not $downloaded) {
        Write-Host "[SKIP] Forge $mc ($ver)" -ForegroundColor Yellow
    }
}

# 2. NeoForge
Write-Host "`nGetting NeoForge MDKs..."
$page = 1
while ($true) {
    $headers = @{ "User-Agent" = "mdk-fetcher" }
    $raw = Invoke-RestMethod "https://api.github.com/orgs/NeoForgeMDKs/repos?per_page=100&page=$page" -Headers $headers
    if (-not $raw -or $raw.Count -eq 0) { break }
    $repos = @($raw)
    foreach ($repo in $repos) {
        if ($repo.name -notmatch '^MDK-') { continue }
        $zipUrl = "https://github.com/NeoForgeMDKs/$($repo.name)/archive/refs/heads/$($repo.default_branch).zip"
        $dest = Join-Path $neoDir "$($repo.name).zip"
        try {
            Invoke-WebRequest -Uri $zipUrl -OutFile $dest -UseBasicParsing -ErrorAction Stop
            Write-Host "[OK] NeoForge $($repo.name)" -ForegroundColor Green
        } catch {
            Write-Host "[FAIL] NeoForge $($repo.name): $($_.Exception.Message)" -ForegroundColor Red
        }
    }
    if ($repos.Count -lt 100) { break }
    $page++
}

# 3. Fabric and Quilt
Write-Host "`nGetting Fabric and Quilt..."
Invoke-WebRequest "https://github.com/FabricMC/fabric-example-mod/archive/HEAD.zip" -OutFile (Join-Path $root "fabric-example-mod.zip") -UseBasicParsing
Write-Host "[OK] fabric-example-mod.zip" -ForegroundColor Green
Invoke-WebRequest "https://github.com/QuiltMC/quilt-template-mod/archive/HEAD.zip" -OutFile (Join-Path $root "quilt-template-mod.zip") -UseBasicParsing
Write-Host "[OK] quilt-template-mod.zip" -ForegroundColor Green

Write-Host "`nDone! Everything is in $root" -ForegroundColor Cyan
