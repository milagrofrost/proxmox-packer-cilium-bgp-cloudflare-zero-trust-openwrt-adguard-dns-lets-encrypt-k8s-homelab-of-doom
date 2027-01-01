#!/bin/sh
# Saves one frame from each barn camera into the web folder. Cron runs this every minute.
# The camera login is in a file that only root can read, never in the repo:
#   CAMERA_USER='...'
#   CAMERA_PASSWORD='...'

env_file="${CAMERA_ENV:-/etc/barn-cameras.env}"
out="${CAMERA_DIR:-/var/www/html}"
cameras="211 212 213 214 215"

# shellcheck source=/dev/null
. "$env_file" || exit 1

snapshot() {
    tmp="$out/.cam_$1.tmp.jpg"
    # A camera that stops answering is given up on before the next run starts. ffmpeg's own messages
    # are dropped because they repeat the address, password included.
    if timeout -k 5 45 ffmpeg -nostdin -loglevel quiet -rtsp_transport tcp \
        -i "rtsp://$CAMERA_USER:$CAMERA_PASSWORD@192.168.0.$1:554/cam/realmonitor?channel=1&subtype=0" \
        -frames:v 1 -update 1 -vf scale=-1:1080 -q:v 5 -y "$tmp" 2>/dev/null; then
        # Renaming means the web page never serves half a picture.
        mv "$tmp" "$out/cam_$1.jpg"
    else
        rm -f "$tmp"
        logger -t camera-snapshots "no picture from camera $1"
    fi
}

for c in $cameras; do
    snapshot "$c" &
done
wait
