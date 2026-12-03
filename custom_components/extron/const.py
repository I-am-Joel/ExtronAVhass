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

CONF_INPUT_NAMES = "input_names"
CONF_AUDIO_INPUT_NAMES = "audio_input_names"
CONF_OUTPUT_NAMES = "output_names"
CONF_AUDIO_OUTPUT_NAMES = "audio_output_names"
CONF_REFRESH_SECONDS = "refresh_seconds"
CONF_SHOW_ADVANCED = "show_advanced"
CONF_PRESET_DESCRIPTIONS = "preset_descriptions"

# What kind of unit a Status sensor describes (the card draws itself from this).
TYPE_MATRIX = "matrix"
TYPE_SCALER = "scaler"
TYPE_SCALING_SWITCHER = "scaling_switcher"

# Bumped only when an attribute of the Status sensor is renamed, removed or changes type.
STATUS_SCHEMA_VERSION = 1

# Deferring the reload while the Configure dialogue is open (it saves as you go).
DEFER_RELOAD_KEY = f"{DOMAIN}_defer_reload"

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
