# Makes a token that can only write to InfluxDB's speedtest bucket and puts it on the barn Pi, in
# /etc/ble-watch.env (root only), without showing it. Run from a PC with kubectl and SSH to the Pi.
param([string]$Pi = 'frost@192.168.0.250')

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$make = 'influx auth create --org homelab --description ble-watch-barn --write-bucket ' +
        '$(influx bucket list --org homelab --name speedtest --hide-headers --token "$DOCKER_INFLUXDB_INIT_ADMIN_TOKEN" | cut -f1) ' +
        '--token "$DOCKER_INFLUXDB_INIT_ADMIN_TOKEN" --json'
$token = (kubectl -n influxdb exec deploy/deploy -- sh -c $make | ConvertFrom-Json).token
if (-not $token) { throw 'No token came back.' }

"INFLUX_TOKEN=$token" | ssh $Pi 'sudo install -m 600 /dev/null /etc/ble-watch.env && tr -d "\r" | sudo tee /etc/ble-watch.env >/dev/null && sudo systemctl restart ble-watch && echo "token stored, watcher restarted"'
