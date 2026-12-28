"""Protocol constants and status mappings for Narwal robots."""

from __future__ import annotations

DEFAULT_REGION = "cn"
DEFAULT_AREA_CODE = "86"
DEFAULT_APP_VERSION = "2.12.80"
WS_PROTOCOL_VERSION = "Av2"
AES_ECB_KEY = b"narwel_app_team0"

# Cloud REST API paths (host: https://{region}-app.narwaltech.com)
PATH_LOGIN_PHONE_PW = "/user-authentication-server/v2/login/loginByPw"
PATH_LOGIN_EMAIL_PW = "/user-authentication-server/v2/login/loginByEmail"
PATH_TOKEN_REFRESH = "/user-authentication-server/v1/token/refresh"
PATH_DEVICE_LIST = "/user-device-platform-server/device-info/getDeviceInfoList"
PATH_ROBOT_LIST = "/robot/"
PATH_ROBOT_INFO = "/robot/info/"
PATH_VERSION_CHECK = "/robot/version_checking/"
PATH_ROBOT_SCHEME = "/robot/scheme"
PATH_ROBOT_SCHEME_CURRENT = "/robot/scheme/current"
PATH_ROBOT_MAP = "/robot/pita/map"

# J1 WebSocket services
SVC_INFO_ALL = "/pita/info/all"
SVC_INFO_PUSH = "/pita/info"
SVC_MAP_PUSH = "/pita/map"
SVC_CLEAN_REPORT = "/pita/clean/report"
SVC_COMMAND = "/pita_clean_system/command"
SVC_LOCATE = "/pita/other/pos_info"
SVC_REBOOT = "/pita/other/reboot"
SVC_SET_VOLUME = "/pita/info/volume/set"
SVC_SET_LANGUAGE = "/pita/info/language/set"

# J1 /pita_clean_system/command `cmd` values
CMD_RETURN_BASE = 1
CMD_BUILD_MAP = 2
CMD_PAUSE_RESUME_OR_START_PLAN = 3
CMD_FORCE_STOP = 4
CMD_START_QUICK_CLEAN = 5
CMD_WASH_MOP = 10

# Clean modes:
# - /robot/scheme (`clean_model`): 0=sweep, 1=mop
# - /pita/info/all (`clean_mode`): 2=sweep module, 3=mop module
CLEAN_MODE_SWEEP = 0
CLEAN_MODE_MOP = 1
ROBOT_CLEAN_MODE_SWEEP = 2
ROBOT_CLEAN_MODE_MOP = 3
CLEAN_MODE_NAMES: dict[int, str] = {
    CLEAN_MODE_SWEEP: "sweep",
    CLEAN_MODE_MOP: "mop",
    ROBOT_CLEAN_MODE_SWEEP: "sweep",
    ROBOT_CLEAN_MODE_MOP: "mop",
}

# J1 robot_status code map
J1_STATUS_MAP: dict[int, str] = {
    0: "unknown",
    100: "idle",
    200: "mapping",
    201: "mapping_paused",
    202: "mapping",
    300: "cleaning",
    301: "paused",
    302: "cleaning",
    303: "paused",
    400: "returning_to_wash",
    401: "returning_to_wash_paused",
    402: "washing_mop",
    403: "washing_mop_paused",
    404: "returning_to_wash",
    405: "returning_to_wash_paused",
    406: "washing_mop",
    407: "washing_mop_paused",
    500: "drying_mop",
    600: "returning",
    601: "returning_paused",
    700: "exiting_station",
    701: "exiting_station_paused",
    800: "upgrading",
    901: "returning",
    902: "returning_paused",
    903: "charging",
    1000: "relocating",
}

# J1 error_code map
J1_ERROR_MAP: dict[int, str] = {
    0: "none",
    2001: "outside_station",
    2002: "build_map_error",
    2003: "build_map_fail",
    2004: "stuck",
    2005: "system_error",
    2006: "no_map",
    2007: "cannot_find_base",
    2008: "exit_base_fail",
    2009: "overlap_forbidden",
    2010: "cannot_connect_robot",
    2011: "recall_disabled_while_building",
    2012: "building_disabled_while_cleaning",
    2013: "repeat_operation",
    2014: "humidity_abnormal",
    2015: "operation_disabled_while_splitting",
    2016: "operation_disabled_while_building",
    2019: "outside_map",
    3001: "brush_abnormal",
    3002: "dust_box_uninstalled",
    3003: "dust_box_needs_cleaning",
    3004: "module_mismatch_in_mapping",
    3005: "clean_module_mismatch",
    3006: "low_power",
    3007: "low_power",
    3008: "suspended",
    3009: "radar_sensor_abnormal",
    3010: "bumper_sensor_abnormal",
    3011: "cliff_sensor_abnormal",
    3012: "magnetic_sensor_abnormal",
    3013: "battery_abnormal",
    3014: "wall_sensor_abnormal",
    3015: "dust_fan_abnormal",
    3016: "wheel_abnormal",
    3017: "water_overflow",
    3018: "clean_water_tank_check",
    3019: "dirty_water_tank_check",
    3020: "washboard_check",
    3021: "wheel_slip",
    3022: "station_abnormal",
    3024: "detergent_error",
    3025: "detergent_exhausted",
}

VOLUME_MODES: dict[int, str] = {
    0: "mute",
    1: "low",
    2: "medium",
    3: "high",
}

LANGUAGE_TYPES: dict[int, str] = {
    0: "chinese",
    1: "english",
}
