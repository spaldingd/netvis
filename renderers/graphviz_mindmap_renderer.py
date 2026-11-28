"""
renderers/graphviz_mindmap_renderer.py

Renders a Device as a radial / mindmap-style Graphviz diagram.
Structure:
    - Central node: the switch
    - First ring: one node per physical interface
    - Second ring: connected neighbour devices (where known)

Uses the `twopi` layout engine for a true radial/mindmap output.
Falls back gracefully if neighbours or config details are absent.

Outputs:
    <hostname>_mindmap.dot
    <hostname>_mindmap.png
    <hostname>_mindmap.svg
"""

import os
import subprocess
from models.device import Device, PortStatus, PortMode


# ---------------------------------------------------------------------------
# Colour palette  (intentionally distinct from the table renderer)
# ---------------------------------------------------------------------------
C = {
    # Device centre node
    'device_fill':   '#1a3a5c',
    'device_fg':     '#ffffff',
    'device_border': '#0d2137',

    # Interface nodes by status
    'connected':     '#2e7d32',   # dark green  – text colour for connected
    'not_connected': '#9e9e9e',   # grey
    'disabled':      '#c62828',   # dark red
    'err_disabled':  '#e64a19',   # deep orange

    # Interface fill by mode
    'fill_trunk':    '#bbdefb',   # light blue
    'fill_access':   '#e8f5e9',   # light green
    'fill_routed':   '#fce4ec',   # light pink
    'fill_lag':      '#ede7f6',   # light purple
    'fill_unknown':  '#f5f5f5',   # light grey
    'fill_disconn':  '#f5f5f5',

    # Neighbour nodes
    'neighbor_fill': '#fff9c4',   # light yellow
    'neighbor_border':'#f9a825',

    # Edges
    'edge_connected':   '#1565c0',
    'edge_disconnected':'#bdbdbd',
    'edge_neighbor':    '#f9a825',
}

STATUS_PRIORITY = {
    PortStatus.CONNECTED:     0,
    PortStatus.NOT_CONNECTED: 1,
    PortStatus.DISABLED:      2,
    PortStatus.ERR_DISABLED:  3,
}


def render(device: Device, output_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)

    dot_src  = _build_dot(device)
    dot_path = os.path.join(output_dir, f'{device.hostname}_mindmap.dot')
    png_path = os.path.join(output_dir, f'{device.hostname}_mindmap.png')
    svg_path = os.path.join(output_dir, f'{device.hostname}_mindmap.svg')

    with open(dot_path, 'w', encoding='utf-8') as f:
        f.write(dot_src)

    _run_dot(dot_path, png_path, fmt='png')
    _run_dot(dot_path, svg_path, fmt='svg')

    return {'dot': dot_path, 'png': png_path, 'svg': svg_path}


# ---------------------------------------------------------------------------
# DOT builder
# ---------------------------------------------------------------------------

def _build_dot(device: Device) -> str:
    lines = []
    lines.append(f'// Mindmap diagram: {device.hostname}')
    lines.append('graph G {')
    lines.append('  // twopi places the root node at the centre and radiates outward')
    lines.append('  graph [')
    lines.append('    layout=twopi,')
    lines.append('    ranksep=2.8,')
    lines.append('    overlap=false,')
    lines.append('    splines=true,')
    lines.append('    outputorder=edgesfirst,')
    lines.append(f'    label="{_esc(device.hostname)} -- Interface Map",')
    lines.append('    fontname="Helvetica", fontsize=11,')
    lines.append('    bgcolor="white"')
    lines.append('  ];')
    lines.append('  node [fontname="Helvetica", fontsize=9];')
    lines.append('  edge [fontname="Helvetica", fontsize=8];')
    lines.append('')

    # ---- Central device node ----
    dev_id = _nid(device.hostname)
    lines.append(f'  // Central device node')
    lines.append(
        f'  {dev_id} ['
        f'label="{_esc(device.hostname)}", '
        f'shape=doubleoctagon, '
        f'style="filled", '
        f'fillcolor="{C["device_fill"]}", '
        f'fontcolor="{C["device_fg"]}", '
        f'color="{C["device_border"]}", '
        f'fontsize=13, '
        f'penwidth=2.5, '
        f'root=true'
        f'];'
    )
    lines.append('')

    # ---- Interface nodes + edges to device ----
    lines.append(f'  // Interface nodes')
    physical = device.physical_interfaces()

    # Group connected first so they cluster visually
    sorted_ifaces = sorted(
        physical,
        key=lambda i: (STATUS_PRIORITY.get(i.status, 9), i.name)
    )

    seen_neighbors = {}  # neighbor_id -> Neighbor object

    for iface in sorted_ifaces:
        iface_id    = _nid(f'{device.hostname}_{iface.short_name()}')
        fill, fgcol = _iface_colours(iface)
        label       = _iface_label(iface)
        edge_col    = C['edge_connected'] if iface.status == PortStatus.CONNECTED else C['edge_disconnected']
        edge_style  = 'solid' if iface.status == PortStatus.CONNECTED else 'dashed'
        edge_width  = '2.0' if iface.status == PortStatus.CONNECTED else '0.8'

        lines.append(
            f'  {iface_id} ['
            f'label={label}, '
            f'shape=box, '
            f'style="filled,rounded", '
            f'fillcolor="{fill}", '
            f'fontcolor="{fgcol}", '
            f'color="{_darken(fill)}", '
            f'penwidth=1.2'
            f'];'
        )

        # Edge: device -- interface
        lines.append(
            f'  {dev_id} -- {iface_id} ['
            f'color="{edge_col}", '
            f'style={edge_style}, '
            f'penwidth={edge_width}'
            f'];'
        )

        # ---- Neighbour node ----
        if iface.neighbor and iface.neighbor.device_name:
            nb    = iface.neighbor
            nb_id = _nid(f'nb_{nb.device_name}')

            if nb_id not in seen_neighbors:
                seen_neighbors[nb_id] = nb
                nb_label = _neighbor_label(nb)
                lines.append(
                    f'  {nb_id} ['
                    f'label={nb_label}, '
                    f'shape=box, '
                    f'style="filled", '
                    f'fillcolor="{C["neighbor_fill"]}", '
                    f'color="{C["neighbor_border"]}", '
                    f'penwidth=1.5'
                    f'];'
                )

            # Edge: interface -- neighbour  (labelled with both port IDs)
            remote = nb.remote_port or '?'
            e_label = f'{iface.short_name()} -- {remote}'
            lines.append(
                f'  {iface_id} -- {nb_id} ['
                f'label="{_esc(e_label)}", '
                f'color="{C["edge_neighbor"]}", '
                f'style=bold, '
                f'penwidth=2.0, '
                f'fontcolor="{C["neighbor_border"]}"'
                f'];'
            )

    lines.append('}')
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# Label builders
# ---------------------------------------------------------------------------

def _iface_label(iface) -> str:
    """
    Multi-line HTML label for an interface node.
    Line 1: short name (bold)
    Line 2: description (if set)
    Line 3: mode + VLAN(s)
    Line 4: VRF (if set)
    Line 5: status badge
    """
    parts = [f'<B>{_esc(iface.short_name())}</B>']

    if iface.description:
        desc = iface.description
        if len(desc) > 22:
            desc = desc[:21] + '...'
        parts.append(_esc(desc))

    mode_vlan = _mode_vlan_str(iface)
    if mode_vlan:
        parts.append(_esc(mode_vlan))

    if iface.vrf:
        parts.append(f'<I>vrf:{_esc(iface.vrf)}</I>')

    status_str = _status_badge(iface)
    if status_str:
        parts.append(f'<FONT POINT-SIZE="7">{status_str}</FONT>')

    inner = '<BR/>'.join(parts)
    return f'<<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="1"><TR><TD ALIGN="CENTER">{inner}</TD></TR></TABLE>>'


def _neighbor_label(nb) -> str:
    parts = [f'<B>{_esc(nb.device_name or "Unknown")}</B>']
    if nb.platform:
        plat = nb.platform
        if len(plat) > 25:
            plat = plat[:24] + '...'
        parts.append(_esc(plat))
    if nb.ip_address:
        parts.append(_esc(nb.ip_address))
    parts.append(f'<FONT POINT-SIZE="7">[{nb.protocol.upper()}]</FONT>')
    inner = '<BR/>'.join(parts)
    return f'<<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="1"><TR><TD ALIGN="CENTER">{inner}</TD></TR></TABLE>>'


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------

def _iface_colours(iface):
    """Return (fill_colour, font_colour) based on status and mode."""
    if iface.status in (PortStatus.DISABLED, 'disabled'):
        return C['fill_disconn'], C['disabled']
    if iface.status == PortStatus.ERR_DISABLED:
        return C['fill_disconn'], C['err_disabled']
    if iface.status in (PortStatus.NOT_CONNECTED, 'notconnect'):
        return C['fill_disconn'], C['not_connected']

    # Connected — colour by mode
    mode = iface.mode or ''
    if mode in (PortMode.TRUNK, 'trunk'):
        return C['fill_trunk'], C['connected']
    if mode in (PortMode.ROUTED, 'routed'):
        return C['fill_routed'], C['connected']
    if mode == PortMode.PORTCHANNEL_MEMBER:
        return C['fill_lag'], C['connected']
    return C['fill_access'], C['connected']


def _darken(hex_colour: str) -> str:
    """Return a slightly darker border colour for the given fill hex."""
    _darken_map = {
        C['fill_trunk']:   '#90caf9',
        C['fill_access']:  '#a5d6a7',
        C['fill_routed']:  '#f48fb1',
        C['fill_lag']:     '#ce93d8',
        C['fill_disconn']: '#e0e0e0',
    }
    return _darken_map.get(hex_colour, '#bdbdbd')


# ---------------------------------------------------------------------------
# String helpers
# ---------------------------------------------------------------------------

def _mode_vlan_str(iface) -> str:
    mode = iface.mode or ''
    if mode in (PortMode.TRUNK, 'trunk'):
        vlans = iface.raw_allowed_vlans or 'all'
        if len(vlans) > 18:
            vlans = vlans[:17] + '...'
        return f'trunk:{vlans}'
    if mode in (PortMode.ACCESS, 'access'):
        vlan = iface.access_vlan or ''
        return f'access:{vlan}' if vlan else 'access'
    if mode in (PortMode.ROUTED, 'routed'):
        ip = iface.ip_address or ''
        mask = _prefix(iface.ip_mask)
        return f'{ip}/{mask}' if ip else 'routed'
    if mode == PortMode.PORTCHANNEL_MEMBER:
        return f'Po{iface.portchannel_group or "?"} member'
    return ''


def _status_badge(iface) -> str:
    badges = {
        PortStatus.CONNECTED:     '',           # no badge needed — colour communicates it
        PortStatus.NOT_CONNECTED: 'not connected',
        PortStatus.DISABLED:      'admin down',
        PortStatus.ERR_DISABLED:  'err-disabled',
        'notconnect':             'not connected',
        'disabled':               'admin down',
    }
    return badges.get(iface.status, '')


def _prefix(mask: str) -> str:
    if not mask:
        return '?'
    try:
        return str(sum(bin(int(o)).count('1') for o in mask.split('.')))
    except Exception:
        return mask


def _esc(text: str) -> str:
    return (str(text)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;'))


def _nid(name: str) -> str:
    """Safe Graphviz node identifier."""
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
        print('  [WARN] Graphviz `dot` not found -- install from https://graphviz.org/download/')
        print('         The .dot file has been saved and can be rendered manually.')
    except subprocess.TimeoutExpired:
        print('  [WARN] dot render timed out')
