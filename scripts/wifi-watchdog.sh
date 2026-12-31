#!/usr/bin/env bash
# Recover the Pi's network when Wi-Fi drops and NetworkManager gives up.
# Run by wifi-watchdog.timer. Escalates: reconnect, reload the driver, reboot.
set -uo pipefail

IFACE="${WIFI_IFACE:-wlan0}"
RUN_DIR="${RUNTIME_DIRECTORY:-/run/wifi-watchdog}"
STATE_DIR="${STATE_DIRECTORY:-/var/lib/wifi-watchdog}"
FALLBACK_HOSTS="${WATCHDOG_HOSTS:-1.1.1.1 8.8.8.8}"
RECONNECT_AT=2
RELOAD_AT=4
REBOOT_AT=7
REBOOT_INTERVAL="${WATCHDOG_REBOOT_INTERVAL:-21600}"  # At most one reboot per 6 hours.

FAILS_FILE="$RUN_DIR/failures"
REBOOT_FILE="$STATE_DIR/last-reboot"
mkdir -p "$RUN_DIR" "$STATE_DIR"

read_number() {
    local value
    value="$(cat "$1" 2>/dev/null)"
    [[ "$value" =~ ^[0-9]+$ ]] && echo "$value" || echo 0
}

# Healthy if any gateway (Wi-Fi or Ethernet) or a public address replies.
# A broadband outage alone is not a failure while the router still answers.
online() {
    local host
    for host in $(ip -4 route show default | awk '$2 == "via" {print $3}' | sort -u) $FALLBACK_HOSTS; do
        ping -c 2 -W 3 "$host" >/dev/null 2>&1 && return 0
    done
    return 1
}

reconnect() {
    nmcli radio wifi on
    nmcli --wait 45 device connect "$IFACE"
}

reload_driver() {
    modprobe -r brcmfmac_wcc 2>/dev/null
    modprobe -r brcmfmac
    sleep 2
    modprobe brcmfmac
    sleep 8
    reconnect
}

fails="$(read_number "$FAILS_FILE")"

if online; then
    if (( fails > 0 )); then
        echo "Network is back after $fails failed check(s)"
    fi
    echo 0 > "$FAILS_FILE"
    exit 0
fi

fails=$(( fails + 1 ))
echo "$fails" > "$FAILS_FILE"
echo "Network check failed ($fails in a row)"

if (( fails >= REBOOT_AT )); then
    now="$(date +%s)"
    since=$(( now - $(read_number "$REBOOT_FILE") ))
    # A negative value means the clock moved back, so ignore the old timestamp.
    if (( since < 0 || since >= REBOOT_INTERVAL )); then
        # Without a saved timestamp the reboot limit cannot work, so do not reboot.
        if echo "$now" > "$REBOOT_FILE"; then
            echo "Still offline: rebooting"
            sync
            systemctl reboot
            exit 0
        fi
        echo "Cannot record the reboot time, so not rebooting" >&2
    else
        echo "Still offline, but already rebooted recently: reconnecting instead"
    fi
fi

if (( fails == RELOAD_AT || fails == RELOAD_AT + 1 )); then
    echo "Reloading the Wi-Fi driver"
    reload_driver
elif (( fails >= RECONNECT_AT )); then
    echo "Reconnecting $IFACE"
    reconnect
fi
exit 0
