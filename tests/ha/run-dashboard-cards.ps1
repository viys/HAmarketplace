param(
    [ValidateSet('storage', 'yaml')]
    [string]$Mode = 'storage',
    [string]$HubZip,
    [string]$ExtensionsZip
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = (Resolve-Path "$PSScriptRoot/../..").Path
Set-Location -LiteralPath $root
$image = 'ghcr.io/home-assistant/home-assistant@sha256:6785d1eca68747a524c156faae1b139ed415c07357386ae6fe17291986e59e82'
$name = 'sonoff-dashboard-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$port = if ($Mode -eq 'storage') { '18155' } else { '18156' }
$stage = Join-Path $root "build/dashboard-acceptance/$name"
$config = Join-Path $stage 'config'
$package = Join-Path $stage 'package'
$fixtures = Join-Path $config 'dashboard-fixture'
$component = Join-Path $config 'custom_components/sonoff_device_hub'
New-Item -ItemType Directory -Force -Path $fixtures,$component | Out-Null

# Test the package exactly as a user would install it.
if (!$HubZip) {
    $version = (Get-Content "$root/custom_components/sonoff_device_hub/manifest.json" -Raw | ConvertFrom-Json).version
    if (!(Test-Path 'frontend/node_modules/vite')) { npm ci --prefix frontend }
    npm run build --prefix frontend
    python -B tools/package/package_marketplace.py $version --output $package
    $HubZip = "$package/$version/sonoff_device_hub.zip"
}
Expand-Archive -LiteralPath $HubZip -DestinationPath $component
Copy-Item -LiteralPath "$PSScriptRoot/fixtures/dashboard_card_fixture" -Destination "$config/custom_components" -Recurse
if ($ExtensionsZip) {
    Copy-Item -LiteralPath $ExtensionsZip -Destination "$fixtures/source.zip"
} else {
    # Let the fixture select a declared module, including custom asset names.
    Copy-Item -LiteralPath "$root/extensions/dashboard/sonoff" -Destination $fixtures -Recurse
    Copy-Item -LiteralPath "$root/extensions/devices/catalog.yaml" -Destination "$fixtures/devices.yaml"
    Copy-Item -LiteralPath "$root/extensions/dashboard/catalog.yaml" -Destination $fixtures
}

$yaml = @('frontend:', 'config:', 'dashboard_card_fixture: {}')
if ($Mode -eq 'yaml') {
    $yaml += @('lovelace:', '  resource_mode: yaml', '  resources: !include dashboard-resources.yaml')
    Set-Content -LiteralPath "$config/dashboard-resources.yaml" -Value '[]'
}
Set-Content -LiteralPath "$config/configuration.yaml" -Value $yaml

# The only instance the driver can access is this freshly created loopback container.
if (docker volume ls --filter "name=^$name$" --format '{{.Name}}') { throw 'Test volume already exists' }
$id = docker create --pull never --name $name --label 'sonoff.hub.phase=dashboard-card-acceptance' --dns 127.0.0.1 -p "127.0.0.1:${port}:8123" --mount "type=volume,source=$name,target=/config" $image
try {
    docker cp "$config/." "${id}:/config/"
    docker start $id | Out-Null
    node "$PSScriptRoot/dashboard-cards.mjs" $name $port $Mode $stage
} finally {
    $owned = docker inspect --type container $id | ConvertFrom-Json
    if ($owned.Name -ne "/$name" -or $owned.Config.Image -ne $image -or
        $owned.Config.Labels.'sonoff.hub.phase' -ne 'dashboard-card-acceptance' -or $owned.Mounts.Count -ne 1 -or
        $owned.Mounts[0].Name -ne $name -or $owned.Mounts[0].Destination -ne '/config') {
        throw 'Unable to verify ownership of the Dashboard fixture'
    }
    docker logs $id 2>&1 | Set-Content -LiteralPath "$stage/home-assistant.log"
    docker rm -f $id | Out-Null
    docker volume rm $name | Out-Null
}
