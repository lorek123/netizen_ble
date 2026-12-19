"""Constants for the Pet Netizen BLE integration."""

from datetime import timedelta

DOMAIN = "petnetizen_ble"

CONF_ADDRESS = "address"
CONF_VERIFICATION_CODE = "verification_code"
CONF_DEVICE_TYPE = "device_type"

# Options
CONF_KEEP_CONNECTED = "keep_connected"
CONF_POLL_INTERVAL = "poll_interval"
DEFAULT_KEEP_CONNECTED = True
DEFAULT_POLL_INTERVAL = 60  # seconds
MIN_POLL_INTERVAL = 30
MAX_POLL_INTERVAL = 3600

# Default verification code (no cloud required)
DEFAULT_VERIFICATION_CODE = "00000000"

# Advertised name prefixes of the devices the library speaks to (manifest matchers too).
SUPPORTED_BLE_NAME_PREFIXES = ("DU-", "JK", "ALI")

# Device types the library refuses: they use another frame format and command table.
UNSUPPORTED_DEVICE_TYPES = ("f14b", "cp01b")

# How often the feeder clock is set even when it does not ask (it drifts, and DST moves).
TIME_SYNC_INTERVAL = timedelta(hours=24)

# Polls in a row without a connection before entities become unavailable.
UNAVAILABLE_AFTER_FAILURES = 3
