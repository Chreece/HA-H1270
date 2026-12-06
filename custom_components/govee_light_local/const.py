"""Constants for the Govee light local H1270 extension."""

from datetime import timedelta

DOMAIN = "govee_light_local"
MANUFACTURER = "Govee"

CONF_MULTICAST_ADDRESS_DEFAULT = "239.255.255.250"
CONF_TARGET_PORT_DEFAULT = 4001
CONF_LISTENING_PORT_DEFAULT = 4002
CONF_DISCOVERY_INTERVAL_DEFAULT = 5

SCAN_INTERVAL = timedelta(seconds=5)
DEVICE_TIMEOUT = timedelta(seconds=90)
DISCOVERY_TIMEOUT = 5
INITIAL_STATE_TIMEOUT = 4.0

CONF_API_KEY = "api_key"
CONF_H1270_SCREEN_SYNC = "h1270_screen_sync"
CONF_H1270_DRAW_MODE = "h1270_draw_mode"
CONF_DRAW_MODE_LIGHTS_UNAVAILABLE = "lights_unavailable"
CONF_SCREEN_SYNC_AUTO_START = "auto_start"
CONF_SCREEN_SYNC_PORT = "port"
CONF_SCREEN_SYNC_FPS = "fps"
CONF_SCREEN_SYNC_LIGHTS_UNAVAILABLE = "lights_unavailable"
OPENAPI_BASE = "https://openapi.api.govee.com/router/api/v1"
OPENAPI_REFRESH = timedelta(seconds=30)
H1270_SKU = "H1270"

CAP_ON_OFF = "devices.capabilities.on_off"
CAP_TOGGLE = "devices.capabilities.toggle"
CAP_RANGE = "devices.capabilities.range"
CAP_MODE = "devices.capabilities.mode"
CAP_COLOR = "devices.capabilities.color_setting"
CAP_SEGMENT = "devices.capabilities.segment_color_setting"
CAP_MUSIC = "devices.capabilities.music_setting"
CAP_DYNAMIC_SCENE = "devices.capabilities.dynamic_scene"
CAP_WORK_MODE = "device.capabilities.work_mode"

ADVANCED_TOGGLE_NAMES = {
    "mainLightToggle": "Main light",
    "backgroundLightToggle": "Background light",
    "gradientToggle": "Gradient",
}

H1270_ZONE_MAIN = 0
H1270_ZONE_BACKGROUND = 1
H1270_ZONE_INSTANCE = {
    H1270_ZONE_MAIN: "mainLightToggle",
    H1270_ZONE_BACKGROUND: "backgroundLightToggle",
}

MAX_SEGMENT_ENTITIES = 32
MAX_STATUS_HISTORY = 160

# Passive H1270 protocol capture. This never causes an extra device write.
PASSIVE_CAPTURE_VERSION = 2
MAX_PT_TRANSITIONS = 128
# H1270 authenticated BLE-v2 transport, reverse-engineered from a real H1270
# Android HCI capture. v8 only uses the read-only AA00 round-trip probe.
H1270_BLE_SERVICE_UUID = "00010203-0405-0607-0809-0a0b0c0d1910"
H1270_BLE_WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
H1270_BLE_NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"
H1270_BLE_PROBE_TIMEOUT = 20.0

