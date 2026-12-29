"""Constants for the Extron integration."""

DOMAIN = "extron"

CONF_HOST = "host"
CONF_PORT = "port"
CONF_PASSWORD = "password"
CONF_READ_ONLY = "read_only"
CONF_INPUTS = "inputs"
CONF_OUTPUTS = "outputs"
CONF_MODEL_NAME = "model_name"
CONF_UNIT_NAME = "unit_name"
CONF_KIND = "kind"
CONF_AUDIO = "audio"

KIND_IN1508 = "in1508"
KIND_DSC301 = "dsc301"
KIND_DXP = "dxp"  # the DXP DVI Pro and DXP HDMI matrices (tested on a DXP 88 HDMI)

CONF_INPUT_NAMES = "input_names"
CONF_AUDIO_INPUT_NAMES = "audio_input_names"
CONF_OUTPUT_NAMES = "output_names"
CONF_AUDIO_OUTPUT_NAMES = "audio_output_names"
CONF_REFRESH_SECONDS = "refresh_seconds"
CONF_SHOW_ADVANCED = "show_advanced"
CONF_RESTORE_ON_RECONNECT = "restore_on_reconnect"
CONF_PRESET_DESCRIPTIONS = "preset_descriptions"

# What kind of unit a Status sensor describes (the card draws itself from this).
TYPE_MATRIX = "matrix"
TYPE_SCALER = "scaler"
TYPE_SCALING_SWITCHER = "scaling_switcher"

# Bumped only when an attribute of the Status sensor is renamed, removed or changes type.
STATUS_SCHEMA_VERSION = 1

# Deferring the reload while the Configure dialogue is open (it saves as you go).
DEFER_RELOAD_KEY = f"{DOMAIN}_defer_reload"

# The DXP 88 HDMI's EDID files: 1 to 8 are the displays on the outputs, 9 to 36 factory, 37 to 40 user slots.
EDID_DEFAULT_FILE = 32  # the factory default (720p at 60 Hz, stereo); an unwritten user slot holds a copy of it
EDID_USER_SLOTS = (37, 38, 39, 40)
EDID_FACTORY = {
    9: "640x480 at 60 Hz",
    10: "640x480 at 75 Hz",
    11: "800x600 at 60 Hz",
    12: "800x600 at 75 Hz",
    13: "852x480 at 60 Hz",
    14: "852x480 at 75 Hz",
    15: "1024x768 at 60 Hz",
    16: "1024x768 at 75 Hz",
    17: "1024x852 at 60 Hz",
    18: "1024x852 at 75 Hz",
    19: "1280x768 at 60 Hz",
    20: "1280x768 at 75 Hz",
    21: "1280x1024 at 60 Hz",
    22: "1280x1024 at 75 Hz",
    23: "1365x768 at 60 Hz",
    24: "1365x768 at 75 Hz",
    25: "1366x768 at 60 Hz",
    26: "1366x768 at 75 Hz",
    27: "1400x1050 at 60 Hz",
    28: "1600x1200 at 60 Hz",
    29: "480p at 60 Hz, stereo",
    30: "576p at 50 Hz, stereo",
    31: "720p at 50 Hz, stereo",
    32: "720p at 60 Hz, stereo (default)",
    33: "1080p at 60 Hz, multi-channel",
    34: "1080i at 60 Hz, stereo",
    35: "1080p at 50 Hz, stereo",
    36: "1080p at 60 Hz, stereo",
}

DEFAULT_PORT = 23
DEFAULT_REFRESH = 60
MIN_REFRESH = 5
MAX_REFRESH = 1800

SOURCE_NONE = "None"
SOURCE_MIXED = "Mixed"

# How long a second press has to follow the first before the action is carried out.
CONFIRM_SECONDS = 10
CONFIRM_SUFFIX = "Press the button again within {seconds} seconds to confirm."

LOCK_OPTIONS = {
    0: "Off",
    1: "Mode 1 (all front-panel changes locked)",
    2: "Mode 2 (advanced functions locked)",
}
GROUP_OPTIONS = {0: "None", 1: "Group 1", 2: "Group 2", 3: "Group 3", 4: "Group 4"}

# The unit's daylight saving rules (Esc n CX).
DST_OPTIONS = {0: "Off", 1: "North America", 2: "Europe", 3: "Brazil"}
