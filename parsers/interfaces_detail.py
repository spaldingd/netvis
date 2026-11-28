"""
parsers/interfaces_detail.py
Parses: show interfaces (verbose)
"""
import re
from models.device import Interface, PortStatus, normalise_interface_name

_IFACE_START_RE = re.compile(
    r'^(\S+(?:Ethernet|channel|Vlan|Loopback)\S*)'
    r'\s+is\s+(up|down|administratively down)'
    r'.*line protocol is\s+(up|down)', re.IGNORECASE
)
_DESC_RE   = re.compile(r'^\s+Description:\s+(.+)$')
_MAC_RE    = re.compile(r'address is ([0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4})', re.IGNORECASE)
_MTU_RE    = re.compile(r'MTU\s+(\d+)\s+bytes')
_BW_RE     = re.compile(r'BW\s+(\d+)\s+Kbit')
_SPEED_RE  = re.compile(r'(\d+(?:\.\d+)?(?:Mb|Gb|Tb))/s', re.IGNORECASE)
_DUPLEX_RE = re.compile(r'(Full|Half|auto)-duplex', re.IGNORECASE)
_MEDIA_RE  = re.compile(r'media type is\s+(.+)$', re.IGNORECASE)

def parse(text: str) -> dict:
    results = {}
    current_name = None
    current_lines = []

    def flush():
        if current_name and current_lines:
            iface = _parse_block(current_name, current_lines)
            results[iface.name] = iface

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        m = _IFACE_START_RE.match(line)
        if m:
            flush()
            current_name = normalise_interface_name(m.group(1))
            current_lines = [line]
        elif current_name:
            if line.startswith('#'):
                flush()
                current_name = None
                current_lines = []
            else:
                current_lines.append(line)
    flush()
    return results

def _parse_block(name: str, lines: list) -> Interface:
    first = lines[0]
    m = _IFACE_START_RE.match(first)
    admin_state = m.group(2).lower() if m else 'unknown'
    proto_state = m.group(3).lower() if m else 'unknown'
    admin_shutdown = 'administratively' in admin_state
    if proto_state == 'up':
        status = 'connected'
    elif admin_shutdown:
        status = 'disabled'
    else:
        status = 'notconnect'
    iface = Interface(name=name, status=status, admin_shutdown=admin_shutdown)
    full_text = '\n'.join(lines)
    m = _DESC_RE.search(full_text)
    if m:
        iface.description = m.group(1).strip()
    m = _MAC_RE.search(full_text)
    if m:
        iface.mac_address = m.group(1)
    m = _MTU_RE.search(full_text)
    if m:
        iface.mtu = int(m.group(1))
    m = _BW_RE.search(full_text)
    if m:
        iface.bandwidth_kbit = int(m.group(1))
    m = _DUPLEX_RE.search(full_text)
    if m:
        iface.duplex = m.group(1).capitalize()
    for line in lines[:5]:
        ms = _SPEED_RE.search(line)
        if ms:
            iface.speed = ms.group(0)
            break
    m = _MEDIA_RE.search(full_text)
    if m:
        iface.media_type = m.group(1).strip()
    return iface
