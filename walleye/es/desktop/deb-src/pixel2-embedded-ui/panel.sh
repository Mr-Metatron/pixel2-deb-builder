# Sway 1.10 applies pending output changes before replying to an IPC command.
panel_value() {
    swaymsg -rt get_outputs | jq -er --arg key "$1" '.[] | select(.name == "DSI-1" and .active) | .[$key] | tostring'
}
check_panel_value() {
    value=$(panel_value "$1") || return 1
    if [ "$value" != "$2" ]; then
        echo "DSI-1 reports $1=$value (expected $2)" >&2
        return 1
    fi
}

signal_waybar() {
    pkill "-$1" -u "$(id -u)" -x waybar || [ "$?" -eq 1 ]
}

cleanup_waybar() {
    # A paused Waybar cannot process SIGTERM and can retain its D-Bus name.
    signal_waybar CONT
    signal_waybar TERM
    if timeout 1s pidwait -u "$(id -u)" -x waybar; then
        return 0
    else
        case $? in
            1) return 0 ;;  # No matching process remains.
            124) signal_waybar KILL ;;
            *) return "$?" ;;
        esac
    fi
}

dismiss_control_center() {
    address=${DBUS_SESSION_BUS_ADDRESS:-}
    if [ -z "$address" ] && [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -S "$XDG_RUNTIME_DIR/bus" ]; then
        address=unix:path=$XDG_RUNTIME_DIR/bus
    fi
    [ -n "$address" ] || return 0
    app=org.pixel2.ServerControlCenter
    owner=$(busctl --address="$address" call org.freedesktop.DBus /org/freedesktop/DBus \
        org.freedesktop.DBus NameHasOwner s "$app")
    [ "$owner" = "b true" ] || return 0
    if [ -x /usr/local/bin/pixel2-control-center ] &&
        DBUS_SESSION_BUS_ADDRESS=$address /usr/local/bin/pixel2-control-center --hide 2>/dev/null; then
        return 0
    fi
    busctl --address="$address" --auto-start=no --expect-reply=no call \
        "$app" /org/pixel2/ServerControlCenter org.gtk.Actions Activate 'sava{sv}' dismiss 0 0
}
