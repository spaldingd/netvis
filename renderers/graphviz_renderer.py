"""
renderers/graphviz_renderer.py

Renders a Device as a Graphviz DOT diagram using HTML-like record labels.
Each node is the device with ports listed as table rows.
Neighbour connections are shown as edges to external nodes.

Outputs:
  - <hostname>.dot  (source)
  - <hostname>.png  (rendered image)
  - <hostname>.svg  (rendered SVG)
"""

import os
import subprocess
from models.device import Device, PortStatus, PortMode


# ---------------------------------------------------------------------------
# Colour palette
# ---------------------------------------------------------------------------
COLOURS = {
    'device_header':    '#1a3a5c',   # dark navy  - device title bar
    'device_header_fg': '#ffffff',
    'connected':        '#e8f5e9',   # green tint - connected ports
    'not_connected':    '#f5f5f5',   # grey       - unused ports
    'disabled':         '#fce4ec',   # red tint   - admin disabled
    'err_disabled':     '#ff8a65',   # orange     - err-disabled
    'trunk':            '#e3f2fd',   # blue tint  - trunk ports
    'portchannel':      '#f3e5f5',   # purple tint
    'neighbor_bg':      '#fff9c4',   # yellow     - external neighbour
    'border':           '#90a4ae',
    'font':             'Helvetica',
}

STATUS_COLOUR = {
    PortStatus.CONNECTED:     COLOURS['connected'],
    PortStatus.NOT_CONNECTED: COLOURS['not_connected'],
    PortStatus.DISABLED:      COLOURS['disabled'],
    PortStatus.ERR_DISABLED:  COLOURS['err_disabled'],
}


def render(device: Device, output_dir: str) -> dict:
    """
    Generate .dot, .png, and .svg for the given device.
    Returns dict with output file paths.
    """
    os.makedirs(output_dir, exist_ok=True)

    dot_src = _build_dot(device)
    dot_path = os.path.join(output_dir, f'{device.hostname}.dot')
    png_path = os.path.join(output_dir, f'{device.hostname}.png')
    svg_path = os.path.join(output_dir, f'{device.hostname}.svg')

    # FIX: explicit UTF-8 encoding so Windows cp1252 locale doesn't cause
    # UnicodeEncodeError on any non-ASCII characters in the DOT source.
    with open(dot_path, 'w', encoding='utf-8') as f:
        f.write(dot_src)

    _run_dot(dot_path, png_path, fmt='png')
    _run_dot(dot_path, svg_path, fmt='svg')

    return {'dot': dot_path, 'png': png_path, 'svg': svg_path}


# ---------------------------------------------------------------------------
# DOT source builder
# ---------------------------------------------------------------------------

def _build_dot(device: Device) -> str:
    lines = []
    lines.append(f'// Device diagram: {device.hostname}')
    lines.append('digraph G {')
    lines.append('  graph [rankdir=LR, splines=ortho, nodesep=0.4, ranksep=1.2, fontname="Helvetica"];')
    lines.append('  node  [fontname="Helvetica", fontsize=10, shape=plaintext];')
    lines.append('  edge  [fontname="Helvetica", fontsize=9, arrowhead=none, color="#607d8b"];')
    lines.append('')

    # Main device node
    device_label = _build_device_label(device)
    lines.append(f'  "{device.hostname}" [label={device_label}];')
    lines.append('')

    # External neighbour nodes + edges
    seen_neighbors = {}
    for iface in device.physical_interfaces():
        if iface.neighbor and iface.neighbor.device_name:
            nb = iface.neighbor
            nb_id = _safe_id(nb.device_name)

            if nb_id not in seen_neighbors:
                seen_neighbors[nb_id] = nb
                nb_label = _build_neighbor_label(nb)
                lines.append(f'  "{nb_id}" [label={nb_label}];')

            # FIX: use ASCII '--' instead of Unicode '\u2194' (the arrow character
            # that caused UnicodeEncodeError on Windows cp1252 systems).
            local_port_id = _safe_id(iface.short_name())
            remote_port   = nb.remote_port or '?'
            edge_label    = f'{iface.short_name()} -- {remote_port}'
            lines.append(
                f'  "{device.hostname}":"{local_port_id}" -> "{nb_id}"'
                f' [label="{edge_label}", style=bold, color="#1565c0", fontcolor="#1565c0"];'
            )

    lines.append('}')
    return '\n'.join(lines)


def _build_device_label(device: Device) -> str:
    """Build an HTML-like table label for the main device node."""
    hdr   = COLOURS['device_header']
    hdrfg = COLOURS['device_header_fg']

    rows = []
    # Header row
    rows.append(
        f'<TR>'
        f'<TD COLSPAN="6" BGCOLOR="{hdr}" ALIGN="CENTER">'
        f'<FONT COLOR="{hdrfg}" POINT-SIZE="13"><B>{_esc(device.hostname)}</B></FONT>'
        f'</TD></TR>'
    )
    # Column headings
    rows.append(
        '<TR BGCOLOR="#b0bec5">'
        + ''.join(f'<TD><B>{h}</B></TD>' for h in ['Port', 'Description', 'Mode', 'VLAN(s)', 'VRF', 'Neighbour'])
        + '</TR>'
    )

    # One row per physical interface
    for iface in device.physical_interfaces():
        bg = _row_colour(iface)
        port_cell = f'<TD PORT="{_safe_id(iface.short_name())}" BGCOLOR="{bg}">{_esc(iface.short_name())}</TD>'

        desc   = _esc(iface.description or '')
        mode   = _mode_label(iface)
        vlans  = _vlan_label(iface)
        vrf    = _esc(iface.vrf or '')
        nb_txt = _neighbor_short(iface)

        rows.append(
            f'<TR>'
            f'{port_cell}'
            f'<TD BGCOLOR="{bg}">{desc}</TD>'
            f'<TD BGCOLOR="{bg}">{mode}</TD>'
            f'<TD BGCOLOR="{bg}">{vlans}</TD>'
            f'<TD BGCOLOR="{bg}">{vrf}</TD>'
            f'<TD BGCOLOR="{bg}">{nb_txt}</TD>'
            f'</TR>'
        )

    # SVI / routed interfaces section (if any)
    svis = device.svi_interfaces()
    if svis:
        rows.append(
            f'<TR><TD COLSPAN="6" BGCOLOR="#cfd8dc" ALIGN="LEFT">'
            f'<FONT POINT-SIZE="9"><B> SVIs / Routed Interfaces</B></FONT></TD></TR>'
        )
        for iface in svis:
            ip_str = ''
            if iface.ip_address:
                ip_str = f'{iface.ip_address}/{_mask_to_prefix(iface.ip_mask)}'
            vrf = _esc(iface.vrf or '')
            rows.append(
                f'<TR>'
                f'<TD PORT="{_safe_id(iface.short_name())}">{_esc(iface.short_name())}</TD>'
                f'<TD>{_esc(iface.description or "")}</TD>'
                f'<TD COLSPAN="2">{ip_str}</TD>'
                f'<TD>{vrf}</TD>'
                f'<TD></TD>'
                f'</TR>'
            )

    table = (
        '<<TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0" '
        'CELLPADDING="4" BGCOLOR="white" STYLE="rounded">\n'
        + '\n'.join(rows)
        + '\n</TABLE>>'
    )
    return table


def _build_neighbor_label(nb) -> str:
    """Simple box for an external neighbour device."""
    bg   = COLOURS['neighbor_bg']
    name = _esc(nb.device_name or 'Unknown')
    inner = [f'<B>{name}</B>']
    if nb.platform:
        inner.append(_esc(nb.platform))
    if nb.ip_address:
        inner.append(_esc(nb.ip_address))
    if nb.software_version:
        inner.append(_esc(nb.software_version[:40]))
    inner.append(f'<FONT POINT-SIZE="8">[{nb.protocol.upper()}]</FONT>')

    return (
        f'<<TABLE BORDER="1" CELLBORDER="0" CELLSPACING="4" BGCOLOR="{bg}" STYLE="rounded">'
        f'<TR><TD>{"<BR/>".join(inner)}</TD></TR>'
        f'</TABLE>>'
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _row_colour(iface) -> str:
    if iface.mode in (PortMode.TRUNK, 'trunk'):
        return COLOURS['trunk']
    if iface.mode == PortMode.PORTCHANNEL_MEMBER:
        return COLOURS['portchannel']
    return STATUS_COLOUR.get(iface.status, '#ffffff')


def _mode_label(iface) -> str:
    mode = iface.mode or ''
    labels = {
        PortMode.ACCESS:            'access',
        PortMode.TRUNK:             '<B>trunk</B>',
        PortMode.ROUTED:            'routed',
        PortMode.PORTCHANNEL_MEMBER: f'Po{iface.portchannel_group or "?"}',
        'trunk':                    '<B>trunk</B>',
        'access':                   'access',
        'routed':                   'routed',
    }
    return labels.get(mode, _esc(str(mode)) if mode else '')


def _vlan_label(iface) -> str:
    if iface.mode in (PortMode.TRUNK, 'trunk'):
        if iface.raw_allowed_vlans:
            txt = iface.raw_allowed_vlans
            if len(txt) > 20:
                txt = txt[:20] + '...'
            return _esc(txt)
        return 'all'
    if iface.access_vlan:
        return str(iface.access_vlan)
    return ''


def _neighbor_short(iface) -> str:
    if not iface.neighbor:
        return ''
    nb = iface.neighbor
    parts = []
    if nb.device_name:
        parts.append(_esc(nb.device_name[:25]))
    if nb.remote_port:
        parts.append(_esc(nb.remote_port))
    return '<BR/>'.join(parts)


def _mask_to_prefix(mask: str) -> str:
    if not mask:
        return '?'
    try:
        return str(sum(bin(int(o)).count('1') for o in mask.split('.')))
    except Exception:
        return mask


def _esc(text: str) -> str:
    """Escape characters that break Graphviz HTML labels."""
    return (text
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;'))


def _safe_id(name: str) -> str:
    """Make a string safe for use as a Graphviz port identifier."""
    import re
    return re.sub(r'[^a-zA-Z0-9_]', '_', name)


def _run_dot(dot_path: str, out_path: str, fmt: str):
    try:
        result = subprocess.run(
            ['dot', f'-T{fmt}', dot_path, '-o', out_path],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            print(f'  [WARN] dot renderer: {result.stderr.strip()}')
    except FileNotFoundError:
        print('  [WARN] graphviz `dot` not found -- .dot file written but image not generated')
    except subprocess.TimeoutExpired:
        print('  [WARN] dot render timed out')
