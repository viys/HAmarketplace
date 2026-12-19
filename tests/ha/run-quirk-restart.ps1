# Exercise an isolated C3 lifecycle across HA process restarts with no radio.
param([string]$HubZip)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Join-Path $PSScriptRoot '../..')
$name = 'sonoff-hub-c3-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$image = 'ghcr.io/home-assistant/home-assistant@sha256:6785d1eca68747a524c156faae1b139ed415c07357386ae6fe17291986e59e82'
$stage = "build/p0-c3/ha-sandbox/$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Force "$stage/custom_components/quirk_restart_fixture", "$stage/custom_components/sonoff_device_hub", "$stage/c3-quirks" | Out-Null
Copy-Item tests/ha/fixtures/quirk_restart_fixture/*.py, tests/ha/fixtures/quirk_restart_fixture/*.json "$stage/custom_components/quirk_restart_fixture"
if (!$HubZip) {
    $hubVersion = (Get-Content custom_components/sonoff_device_hub/manifest.json -Raw | ConvertFrom-Json).version
    if (!(Test-Path 'frontend/node_modules/vite')) {
        npm ci --prefix frontend
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npm run build --prefix frontend
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $hubOutput = 'build/p0-c3/hub-under-test'
    python -B tools/package/package_marketplace.py $hubVersion --output $hubOutput
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $HubZip = "$hubOutput/$hubVersion/sonoff_device_hub.zip"
}
Expand-Archive -LiteralPath $HubZip -DestinationPath "$stage/custom_components/sonoff_device_hub" -Force
[IO.File]::WriteAllLines((Join-Path $PWD "$stage/configuration.yaml"), [string[]]@('frontend:', 'config:', 'zha:', '  custom_quirks_path: /config/c3-quirks', 'quirk_restart_fixture: {}'))
$container = docker ps -a --filter "name=^/$name$" --format '{{.Names}}'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$volume = docker volume ls --filter "name=^$name$" --format '{{.Name}}'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($container -or $volume) { throw "C3 fixture target already exists: $name" }
$id = docker create --pull never --name $name --label sonoff.hub.phase=p0-c3 --dns 127.0.0.1 --publish 127.0.0.1:18130:8123 --mount "type=volume,source=$name,target=/config" -e PYTHONDONTWRITEBYTECODE=1 $image
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
try {
    foreach ($entry in @('custom_components', 'c3-quirks', 'configuration.yaml')) {
        docker cp "$stage/$entry" "${name}:/config/$entry"
        if ($LASTEXITCODE -ne 0) { throw "Could not stage $entry" }
    }
    docker start $name
    if ($LASTEXITCODE -ne 0) { throw 'Unable to start the C3 HA fixture' }
    node tests/ha/quirk-restart.mjs $name 2>&1 | Tee-Object build/p0-c3/ha-c3.log
    $testCode = $LASTEXITCODE
} finally {
    docker logs $name 2>&1 | Out-File build/p0-c3/ha-service.log -Encoding utf8
    $owned = docker inspect --type container $id | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $owned.Name -ne "/$name" -or $owned.Config.Image -ne $image -or
        $owned.Config.Labels.'sonoff.hub.phase' -ne 'p0-c3' -or $owned.Mounts.Count -ne 1 -or
        $owned.Mounts[0].Name -ne $name -or $owned.Mounts[0].Destination -ne '/config') {
        throw 'Unable to verify ownership of the C3 cleanup target'
    }
    docker rm --force $id
    if ($LASTEXITCODE -ne 0) { throw 'Unable to remove the C3 test container' }
    docker volume rm $name
    if ($LASTEXITCODE -ne 0) { throw 'Unable to remove the C3 test volume' }
}
exit $testCode
