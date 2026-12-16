param(
    [ValidateSet('storage', 'yaml')]
    [string]$Mode = 'storage'
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$extensions = (Resolve-Path "$root/extensions").Path
$name = 'sonoff-dashboard-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$port = if ($Mode -eq 'storage') { '18155' } else { '18156' }
$stage = Join-Path $root "build/dashboard-acceptance/$name"
$config = Join-Path $stage 'config'
$package = Join-Path $stage 'package'
$fixtures = Join-Path $config 'dashboard-fixture'
$component = Join-Path $config 'custom_components/sonoff_device_hub'
$asset = Join-Path $fixtures 'trv-schedule-card.js'
New-Item -ItemType Directory -Force -Path $fixtures,$component | Out-Null

# Test the package exactly as a user would install it.
$version = (Get-Content "$root/custom_components/sonoff_device_hub/manifest.json" -Raw | ConvertFrom-Json).version
npm ci --prefix "$root/frontend"
npm run build --prefix "$root/frontend"
python -B "$root/tools/package/package_marketplace.py" $version --output $package
Expand-Archive -LiteralPath "$package/$version/sonoff_device_hub.zip" -DestinationPath $component
Copy-Item -LiteralPath "$PSScriptRoot/fixtures/dashboard_card_fixture" -Destination "$config/custom_components" -Recurse
Copy-Item -LiteralPath "$extensions/dashboard/upstream/trv-schedule-card.json" -Destination "$fixtures/card.json"
Copy-Item -LiteralPath "$extensions/devices/trv-zbl.json" -Destination "$fixtures/device.json"
# Tip-fetch model: fixture ships live Release bytes; digests are computed at install time.
$uri = "https://github.com/ifi-smarthome/trv-schedule-card/releases/latest/download/trv-schedule-card.js"
Invoke-WebRequest -Uri $uri -UserAgent 'SONOFF-Device-Hub-review' -OutFile $asset

$yaml = @('default_config:', 'dashboard_card_fixture:')
if ($Mode -eq 'yaml') {
    $yaml += @('lovelace:', '  resource_mode: yaml', '  resources: !include dashboard-resources.yaml')
    Set-Content -LiteralPath "$config/dashboard-resources.yaml" -Value '[]'
}
Set-Content -LiteralPath "$config/configuration.yaml" -Value $yaml

# The only instance the driver can access is this freshly created loopback container.
docker volume create $name | Out-Null
try {
    docker create --name $name --label 'sonoff.hub.phase=dashboard-card-acceptance' -p "127.0.0.1:${port}:8123" -v "${name}:/config" ghcr.io/home-assistant/home-assistant:stable | Out-Null
    docker cp "$config/." "${name}:/config/"
    docker start $name | Out-Null
    node "$PSScriptRoot/dashboard-cards.mjs" $name $port $Mode $stage
} finally {
    if ((docker ps -a --filter "name=^/$name$" --format '{{.Names}}') -eq $name) {
        docker logs $name 2>&1 | Set-Content -LiteralPath "$stage/home-assistant.log"
    }
    docker rm -f $name | Out-Null
    docker volume rm $name | Out-Null
}
