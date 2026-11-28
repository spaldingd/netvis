"""
parsers/interfaces_status.py
Parses: show interfaces status

Uses header-column offsets rather than a single regex so blank Name fields
don't cause column misalignment.
"""

import re
from models.device import Interface, PortStatus, normalise_interface_name


_HEADER_RE = re.compile(r'Port\s+Name\s+Status\s+Vlan', re.IGNORECASE)

# Known status strings from IOS
_STATUS_MAP = {
    'connected':          PortStatus.CONNECTED,
    'notconnect':         PortStatus.NOT_CONNECTED,
    'not-connect':        PortStatus.NOT_CONNECTED,
    'err-disabled':       PortStatus.ERR_DISABLED,
    'disabled':           PortStatus.DISABLED,
    'administratively down': PortStatus.DISABLED,
}


def _parse_header_offsets(header_line: str) -> dict:
    """
    Detect the start column of each field from the header line.
    Returns dict: {'Port': 0, 'Name': N, 'Status': N, 'Vlan': N, ...}
    """
    offsets = {}
    for col in ('Port', 'Name', 'Status', 'Vlan', 'Duplex', 'Speed', 'Type'):
        m = re.search(col, header_line, re.IGNORECASE)
        if m:
            offsets[col.lower()] = m.start()
    return offsets


def _slice(line: str, start: int, end: int = None) -> str:
    """Extract and strip a column slice from a fixed-width line."""
    if end is None:
        return line[start:].strip()
    return line[start:end].strip()


def parse(text: str) -> dict:
    results = {}
    in_section = False
    offsets = {}

    for raw_line in text.splitlines():
        line = raw_line.rstrip()

        if _HEADER_RE.search(line):
            offsets = _parse_header_offsets(line)
            in_section = True
            continue

        if not in_section:
            continue

        if not line.strip() or line.startswith('#'):
            in_section = False
            offsets = {}
            continue

        # Skip separator lines
        if re.match(r'^[-=]+$', line.strip()):
            continue

        # Need at minimum Port and Status offsets to parse a row
        if not offsets or 'port' not in offsets or 'status' not in offsets:
            continue

        # Extract fields positionally using header offsets
        col_order = sorted(offsets.items(), key=lambda x: x[1])
        field_values = {}
        for idx, (col_name, start) in enumerate(col_order):
            end = col_order[idx + 1][1] if idx + 1 < len(col_order) else None
            field_values[col_name] = _slice(line, start, end)

        port_raw = field_values.get('port', '')
        if not port_raw or port_raw.startswith('!'):
            continue

        name = normalise_interface_name(port_raw)
        description = field_values.get('name') or None
        status_raw  = field_values.get('status', '').lower()
        vlan_raw    = field_values.get('vlan', '')
        duplex      = field_values.get('duplex', '')
        speed       = field_values.get('speed', '')
        media_type  = field_values.get('type') or None

        status = _STATUS_MAP.get(status_raw)   # None if unrecognised -- detail parser wins
        admin_shutdown = status_raw in ('disabled', 'administratively down')

        iface = Interface(
            name=name,
            description=description,
            status=status,
            admin_shutdown=admin_shutdown,
            duplex=duplex if duplex not in ('auto', '-', 'a-auto', '') else None,
            speed=speed  if speed  not in ('auto', '-', '')           else None,
            media_type=media_type,
        )

        if vlan_raw.lower() == 'trunk':
            iface.mode = 'trunk'
        elif vlan_raw.lower() == 'routed':
            iface.mode = 'routed'
        elif vlan_raw.isdigit():
            iface.access_vlan = int(vlan_raw)

        results[name] = iface

    return results
