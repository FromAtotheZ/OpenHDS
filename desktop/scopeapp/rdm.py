"""Names for what RDM (ANSI E1.20) sends as numbers: parameters, response types, NACK reasons."""

PIDS = {
    0x0001: "DISC_UNIQUE_BRANCH", 0x0002: "DISC_MUTE", 0x0003: "DISC_UN_MUTE", 0x0010: "PROXIED_DEVICES",
    0x0011: "PROXIED_DEVICE_COUNT", 0x0015: "COMMS_STATUS", 0x0020: "QUEUED_MESSAGE", 0x0030: "STATUS_MESSAGES",
    0x0031: "STATUS_ID_DESCRIPTION", 0x0032: "CLEAR_STATUS_ID", 0x0033: "SUB_DEVICE_STATUS_REPORT_THRESHOLD",
    0x0050: "SUPPORTED_PARAMETERS", 0x0051: "PARAMETER_DESCRIPTION", 0x0060: "DEVICE_INFO",
    0x0070: "PRODUCT_DETAIL_ID_LIST", 0x0080: "DEVICE_MODEL_DESCRIPTION", 0x0081: "MANUFACTURER_LABEL",
    0x0082: "DEVICE_LABEL", 0x0090: "FACTORY_DEFAULTS", 0x00A0: "LANGUAGE_CAPABILITIES", 0x00B0: "LANGUAGE",
    0x00C0: "SOFTWARE_VERSION_LABEL", 0x00C1: "BOOT_SOFTWARE_VERSION_ID", 0x00C2: "BOOT_SOFTWARE_VERSION_LABEL",
    0x00E0: "DMX_PERSONALITY", 0x00E1: "DMX_PERSONALITY_DESCRIPTION", 0x00F0: "DMX_START_ADDRESS",
    0x0120: "SLOT_INFO", 0x0121: "SLOT_DESCRIPTION", 0x0122: "DEFAULT_SLOT_VALUE", 0x0200: "SENSOR_DEFINITION",
    0x0201: "SENSOR_VALUE", 0x0202: "RECORD_SENSORS", 0x0400: "DEVICE_HOURS", 0x0401: "LAMP_HOURS",
    0x0402: "LAMP_STRIKES", 0x0403: "LAMP_STATE", 0x0404: "LAMP_ON_MODE", 0x0405: "DEVICE_POWER_CYCLES",
    0x0500: "DISPLAY_INVERT", 0x0501: "DISPLAY_LEVEL", 0x0600: "PAN_INVERT", 0x0601: "TILT_INVERT",
    0x0602: "PAN_TILT_SWAP", 0x0603: "REAL_TIME_CLOCK", 0x1000: "IDENTIFY_DEVICE", 0x1001: "RESET_DEVICE",
    0x1010: "POWER_STATE", 0x1020: "PERFORM_SELFTEST", 0x1021: "SELF_TEST_DESCRIPTION", 0x1030: "CAPTURE_PRESET",
    0x1031: "PRESET_PLAYBACK",
}
RESPONSES = {0: "ACK", 1: "ACK_TIMER", 2: "NACK", 3: "ACK_OVERFLOW"}
NACK_REASONS = {
    0: "unknown parameter", 1: "format error", 2: "hardware fault", 3: "proxy reject", 4: "write protect",
    5: "unsupported command class", 6: "data out of range", 7: "buffer full", 8: "packet size unsupported",
    9: "sub-device out of range", 10: "proxy buffer full",
}
REQUESTS = {0x10: "DISC", 0x20: "GET", 0x30: "SET"}
REPLIES = {0x11: "DISC", 0x21: "GET", 0x31: "SET"}
ACK, ACK_TIMER, NACK, ACK_OVERFLOW = 0, 1, 2, 3
DISC_UNIQUE_BRANCH, QUEUED_MESSAGE = 0x0001, 0x0020


def pid_name(pid):
    """`DEVICE_INFO`, `manufacturer AFFF` for the manufacturer range, `parameter 1234` otherwise."""
    if pid in PIDS:
        return PIDS[pid]
    return f"manufacturer {pid:04X}" if 0x8000 <= pid <= 0xFFDF else f"parameter {pid:04X}"


def pid_text(pid):
    """The name with the number where the name does not already carry it: DEVICE_INFO (0060)."""
    return f"{PIDS[pid]} ({pid:04X})" if pid in PIDS else pid_name(pid)


def is_request(header):
    return header.command_class in REQUESTS


def is_reply(header):
    return header.command_class in REPLIES


def is_broadcast(uid):
    """To every device (FFFF:FFFFFFFF) or to every device of one manufacturer (7FF1:FFFFFFFF)."""
    return uid.endswith(":FFFFFFFF")


def manufacturer(uid):
    """The ESTA manufacturer id of a UID, as it is written in it: `7FF1`."""
    return uid.partition(":")[0]


def is_branch_request(header):
    """DISC_UNIQUE_BRANCH: the one request that is answered without a break and without a header."""
    return header.command_class == 0x10 and header.pid == DISC_UNIQUE_BRANCH


def branch_reply(data):
    """The UID in a reply to DISC_UNIQUE_BRANCH, or None when the bytes are not one clean reply.

    The reply (E1.20, 7.5.3): up to seven FE, one AA, then the six UID bytes and the two bytes of
    their checksum, every byte sent twice - once with AA and once with 55 set - so that two
    devices answering at once garble each other. The checksum is the sum of the twelve UID bytes
    as sent. More bytes behind it are ignored."""
    k = 0
    while k < len(data) and k < 7 and data[k] == 0xFE:
        k += 1
    if k >= len(data) or data[k] != 0xAA or len(data) < k + 17:
        return None
    body = data[k + 1:k + 17]
    pairs = [(body[2 * i], body[2 * i + 1]) for i in range(8)]
    if any(a | 0x55 != 0xFF or b | 0xAA != 0xFF for a, b in pairs):       # AA and 55 are not set as they must be
        return None
    values = [a & b for a, b in pairs]
    if (sum(body[:12]) & 0xFFFF) != (values[6] << 8 | values[7]):
        return None
    return "%02X%02X:%02X%02X%02X%02X" % tuple(values[:6])


def timer_text(header):
    """The wait an ACK_TIMER names (its two bytes count tenths of a second): `300 ms`, or ""."""
    pd = header.parameter_data
    if header.port_or_response != ACK_TIMER or len(pd) < 2:
        return ""
    return f"{(pd[0] << 8 | pd[1]) * 100} ms"


def response_name(header):
    return RESPONSES.get(header.port_or_response, f"response {header.port_or_response:02X}")


def is_nack(header):
    return is_reply(header) and header.port_or_response == NACK


def nack_reason(header):
    """`data out of range`, or the code when it has no name; None when it is no NACK."""
    if not is_nack(header):
        return None
    pd = header.parameter_data
    if len(pd) < 2:
        return "no reason given"
    code = pd[0] << 8 | pd[1]
    return NACK_REASONS.get(code, f"reason {code:04X}")
