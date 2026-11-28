"""
renderers/cytoscape_topology_renderer.py

Renders a multi-device topology as an interactive Cytoscape.js HTML file.

Node hierarchy (three tiers):
    Switch  ->  Physical interface  ->  Sub-interface

Edge types:
    device--interface       : ownership (switch owns its ports)
    interface--subinterface : ownership (port owns its sub-ifs)
    interface--interface    : inter-device link (both ends known)
    interface--neighbor     : inter-device link (one end only, CDP/LLDP)

Inter-device links are resolved by matching CDP/LLDP neighbour data against
the set of parsed devices.  When both ends are in the dataset the edge is
drawn between the two interface nodes.  When only one end is known a
placeholder neighbour node is used, as in the single-device renderer.

ID convention (globally unique, never shown to the user):
    device node   :  <hostname>
    interface node:  <hostname>__<short_name>          e.g. core-sw01__Gi0/1
    sub-if node   :  <hostname>__<short_name>          e.g. core-sw01__Gi0/1.10
    neighbor node :  nb__<sanitised_device_name>

Output:
    topology_cytoscape.html   (or <custom_name>_cytoscape.html)
"""

import os
import re
import json
from models.device import Device, PortStatus, PortMode


# ---------------------------------------------------------------------------
# Colour palette
# ---------------------------------------------------------------------------
PALETTE = {
    'device':        '#1a3a5c',
    'device_fg':     '#ffffff',
    'trunk':         '#1565c0',
    'access':        '#2e7d32',
    'routed':        '#6a1b9a',
    'subif':         '#4a148c',
    'lag':           '#4527a0',
    'lag_member':    '#7b1fa2',
    'disconnected':  '#757575',
    'disabled':      '#b71c1c',
    'err_disabled':  '#e64a19',
    'neighbor':      '#f57f17',
    'edge_ownership':'#b0bec5',
    'edge_subif':    '#9575cd',
    'edge_interlink':'#1565c0',
    'edge_neighbor': '#f57f17',
    'edge_disabled': '#e0e0e0',
    'bg':            '#f0f2f5',
    'header_bg':     '#1a3a5c',
    'header_fg':     '#ffffff',
}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def render(devices: list, output_dir: str, filename: str = 'topology') -> dict:
    """
    devices   : list of Device objects (one per parsed file)
    output_dir: where to write the HTML
    filename  : base name (no extension) for the output file
    """
    os.makedirs(output_dir, exist_ok=True)

    # Build a lookup: hostname -> Device  (both bare and FQDN variants)
    device_map = _build_device_map(devices)

    elements   = _build_elements(devices, device_map)
    vlan_list  = _collect_vlans(devices)
    vrf_list   = _collect_vrfs(devices)
    html       = _build_html(devices, elements, vlan_list, vrf_list)

    out_path = os.path.join(output_dir, f'{filename}_cytoscape.html')
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(html)

    return {'html': out_path}


# ---------------------------------------------------------------------------
# Device map helpers
# ---------------------------------------------------------------------------

def _build_device_map(devices: list) -> dict:
    """
    Return a dict that maps every plausible name variant for a device
    back to the Device object.  CDP often reports FQDNs while the
    hostname in config is a bare name — we index both.
    """
    m = {}
    for d in devices:
        m[d.hostname.lower()] = d
        # Also index the short hostname (first label of FQDN)
        short = d.hostname.split('.')[0].lower()
        m[short] = d
    return m


def _resolve_neighbor(nb, device_map: dict):
    """
    Try to resolve a Neighbor to a known Device.
    Returns the Device if found, else None.
    """
    if not nb or not nb.device_name:
        return None
    name = nb.device_name.lower()
    if name in device_map:
        return device_map[name]
    short = name.split('.')[0]
    if short in device_map:
        return device_map[short]
    return None


# ---------------------------------------------------------------------------
# Element builder
# ---------------------------------------------------------------------------

def _build_elements(devices: list, device_map: dict) -> list:
    elements = []

    # Track which inter-device edges have already been added so we
    # don't draw duplicate edges when both ends are in the dataset.
    drawn_links = set()

    # Track placeholder neighbour nodes already created
    seen_placeholders = {}   # nb_id -> True

    for device in devices:
        # ---- Device node ----
        dev_id = _nid(device.hostname)
        elements.append({
            'data': {
                'id':    dev_id,
                'label': device.hostname,
                'type':  'device',
                'detail': {
                    'Hostname':   device.hostname,
                    'Source':     device.source_file,
                    'Interfaces': str(len(device.interfaces)),
                    'Sub-ifs':    str(len(device.subinterfaces())),
                }
            }
        })

        for iface in device.physical_interfaces():
            iface_id  = _iface_nid(device, iface)
            node_type = _node_type(iface)
            vlan_ids  = _vlan_ids(iface)

            # ---- Physical interface node ----
            elements.append({
                'data': {
                    'id':     iface_id,
                    'label':  iface.short_name(),
                    'parent_device': dev_id,
                    'type':   node_type,
                    'status': iface.status or 'unknown',
                    'mode':   iface.mode or 'unknown',
                    'vlans':  vlan_ids,
                    'vrf':    iface.vrf or '',
                    'detail': _iface_detail(device, iface),
                }
            })

            # Edge: device -> physical interface (ownership)
            elements.append({
                'data': {
                    'id':     f'e_own_{iface_id}',
                    'source': dev_id,
                    'target': iface_id,
                    'type':   'ownership',
                }
            })

            # ---- Sub-interface nodes ----
            for subif in device.subinterfaces_of(iface.short_name()):
                subif_id = _iface_nid(device, subif)
                elements.append({
                    'data': {
                        'id':     subif_id,
                        'label':  subif.short_name(),
                        'parent_device': dev_id,
                        'type':   'subif',
                        'status': subif.status or 'connected',
                        'mode':   'routed',
                        'vlans':  [subif.encapsulation_dot1q] if subif.encapsulation_dot1q else [],
                        'vrf':    subif.vrf or '',
                        'detail': _iface_detail(device, subif),
                    }
                })

                # Edge: physical interface -> sub-interface (ownership)
                elements.append({
                    'data': {
                        'id':     f'e_sub_{subif_id}',
                        'source': iface_id,
                        'target': subif_id,
                        'type':   'subif_ownership',
                    }
                })

            # ---- Inter-device link resolution ----
            if not iface.neighbor:
                continue

            nb = iface.neighbor
            resolved = _resolve_neighbor(nb, device_map)

            if resolved:
                # Both ends are in our dataset.
                # Find the remote interface node ID.
                remote_iface_name = nb.remote_port
                if not remote_iface_name:
                    continue

                # Normalise the remote port name the same way the merger does
                from models.device import normalise_interface_name
                remote_norm = normalise_interface_name(remote_iface_name)
                remote_iface_obj = resolved.interfaces.get(remote_norm)
                if not remote_iface_obj:
                    # Try a case-insensitive search
                    for k, v in resolved.interfaces.items():
                        if k.lower() == remote_norm.lower():
                            remote_iface_obj = v
                            break

                if remote_iface_obj:
                    remote_id = _iface_nid(resolved, remote_iface_obj)
                else:
                    # Remote port not found in parsed data — use device node
                    remote_id = _nid(resolved.hostname)

                # Deduplicate — the same physical link appears in both devices
                link_key = tuple(sorted([iface_id, remote_id]))
                if link_key not in drawn_links:
                    drawn_links.add(link_key)
                    elements.append({
                        'data': {
                            'id':          f'e_link_{iface_id}_{remote_id}',
                            'source':      iface_id,
                            'target':      remote_id,
                            'type':        'interlink',
                            'label':       f'{iface.short_name()} -- {nb.remote_port or "?"}',
                            'protocol':    nb.protocol.upper(),
                            'local_port':  iface.short_name(),
                            'remote_port': nb.remote_port or '?',
                        }
                    })
            else:
                # Remote device not in dataset — create a placeholder
                nb_id = f'nb__{re.sub(r"[^a-zA-Z0-9]", "_", nb.device_name)}'

                if nb_id not in seen_placeholders:
                    seen_placeholders[nb_id] = True
                    elements.append({
                        'data': {
                            'id':    nb_id,
                            'label': _short_hostname(nb.device_name),
                            'type':  'neighbor',
                            'detail': {
                                'Device':       nb.device_name,
                                'Platform':     nb.platform or '—',
                                'IP address':   nb.ip_address or '—',
                                'Protocol':     nb.protocol.upper(),
                                'Capabilities': nb.capabilities or '—',
                                'Note':         'Not in parsed dataset',
                            }
                        }
                    })

                link_key = tuple(sorted([iface_id, nb_id]))
                if link_key not in drawn_links:
                    drawn_links.add(link_key)
                    elements.append({
                        'data': {
                            'id':          f'e_nb_{iface_id}',
                            'source':      iface_id,
                            'target':      nb_id,
                            'type':        'neighbor_link',
                            'label':       f'{iface.short_name()} -- {nb.remote_port or "?"}',
                            'protocol':    nb.protocol.upper(),
                            'local_port':  iface.short_name(),
                            'remote_port': nb.remote_port or '?',
                        }
                    })

    return elements


# ---------------------------------------------------------------------------
# Detail / label helpers
# ---------------------------------------------------------------------------

def _iface_detail(device: Device, iface) -> dict:
    d = {
        'Device':      device.hostname,
        'Port':        iface.short_name(),
        'Description': iface.description or '—',
        'Status':      iface.status or '—',
        'Mode':        iface.mode or '—',
        'Speed':       iface.speed or '—',
        'Duplex':      iface.duplex or '—',
        'MAC':         iface.mac_address or '—',
        'MTU':         str(iface.mtu) if iface.mtu else '—',
        'VRF':         iface.vrf or '—',
        'IP':          f'{iface.ip_address}/{_prefix(iface.ip_mask)}' if iface.ip_address else '—',
        'Admin shut':  'yes' if iface.admin_shutdown else 'no',
    }
    if iface.is_subinterface():
        d['Parent port'] = iface.parent_interface or '—'
        d['Encap VLAN']  = str(iface.encapsulation_dot1q) if iface.encapsulation_dot1q else '—'
    else:
        vlan_display = iface.raw_allowed_vlans if iface.mode in (PortMode.TRUNK, 'trunk') else (str(iface.access_vlan) if iface.access_vlan else '—')
        d['VLAN(s)']      = vlan_display
        d['LAG group']    = f'Po{iface.portchannel_group}' if iface.portchannel_group else '—'
        d['Portfast']     = 'yes' if iface.spanning_tree_portfast else 'no'
    return d


def _vlan_ids(iface) -> list:
    if iface.access_vlan:
        return [iface.access_vlan]
    return [v for v in (iface.allowed_vlans or []) if isinstance(v, int)]


def _node_type(iface) -> str:
    if iface.admin_shutdown or iface.status in (PortStatus.DISABLED, 'disabled'):
        return 'disabled'
    if iface.status == PortStatus.ERR_DISABLED:
        return 'err_disabled'
    if iface.status in (PortStatus.NOT_CONNECTED, 'notconnect'):
        return 'disconnected'
    mode = iface.mode or ''
    if mode in (PortMode.TRUNK, 'trunk'):
        return 'trunk'
    if mode in (PortMode.ROUTED, 'routed'):
        return 'routed'
    if mode == PortMode.PORTCHANNEL_MEMBER:
        return 'lag_member'
    if iface.name.startswith('Po'):
        return 'lag'
    return 'access'


def _collect_vlans(devices: list) -> list:
    vlans = set()
    for d in devices:
        for iface in d.interfaces.values():
            if iface.access_vlan:
                vlans.add(iface.access_vlan)
            vlans.update(v for v in (iface.allowed_vlans or []) if isinstance(v, int))
            if iface.encapsulation_dot1q:
                vlans.add(iface.encapsulation_dot1q)
    return sorted(vlans)


def _collect_vrfs(devices: list) -> list:
    vrfs = set()
    for d in devices:
        for iface in d.interfaces.values():
            if iface.vrf:
                vrfs.add(iface.vrf)
    return sorted(vrfs)


def _iface_nid(device: Device, iface) -> str:
    return _nid(f'{device.hostname}__{iface.short_name()}')


def _nid(name: str) -> str:
    return re.sub(r'[^a-zA-Z0-9_]', '_', name)


def _short_hostname(name: str) -> str:
    return name.split('.')[0] if '.' in name else name


def _prefix(mask: str) -> str:
    if not mask:
        return '?'
    try:
        return str(sum(bin(int(o)).count('1') for o in mask.split('.')))
    except Exception:
        return mask


def _esc(text: str) -> str:
    return (str(text)
            .replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))


# ---------------------------------------------------------------------------
# HTML builder
# ---------------------------------------------------------------------------

def _build_html(devices: list, elements: list, vlan_list: list, vrf_list: list) -> str:
    elements_json = json.dumps(elements, indent=2)
    palette_json  = json.dumps(PALETTE)
    vlans_json    = json.dumps(vlan_list)
    vrfs_json     = json.dumps(vrf_list)

    device_names  = ', '.join(d.hostname for d in devices)
    total_ifaces  = sum(len(d.physical_interfaces()) for d in devices)
    total_subifs  = sum(len(d.subinterfaces()) for d in devices)
    total_nb      = sum(1 for e in elements if e['data'].get('type') == 'neighbor')

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Topology — {_esc(device_names)}</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/cytoscape/3.28.1/cytoscape.min.js"></script>
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    background: {PALETTE['bg']};
    display: flex; flex-direction: column; height: 100vh; overflow: hidden;
    color: #212121;
  }}

  header {{
    background: {PALETTE['header_bg']}; color: {PALETTE['header_fg']};
    padding: 10px 16px; display: flex; align-items: center; gap: 10px;
    flex-shrink: 0; box-shadow: 0 2px 6px rgba(0,0,0,.35); z-index: 10;
  }}
  header h1 {{ font-size: .95rem; font-weight: 700; }}
  .pill {{
    background: rgba(255,255,255,.15); border-radius: 12px;
    padding: 2px 10px; font-size: .72rem; white-space: nowrap;
  }}
  header .spacer {{ flex: 1; }}

  #toolbar {{
    background: #fff; border-bottom: 1px solid #e0e0e0;
    padding: 6px 12px; display: flex; align-items: center; gap: 8px;
    flex-wrap: wrap; flex-shrink: 0;
  }}
  .tb-label {{
    font-size: .7rem; color: #757575; font-weight: 600;
    text-transform: uppercase; letter-spacing: .05em;
  }}
  .btn {{
    padding: 4px 11px; border-radius: 4px; border: 1px solid #ccc;
    background: #f5f5f5; cursor: pointer; font-size: .76rem; color: #333;
    transition: background .15s; white-space: nowrap;
  }}
  .btn:hover  {{ background: #e3f2fd; border-color: #90caf9; }}
  .btn.active {{ background: {PALETTE['header_bg']}; color: #fff; border-color: {PALETTE['header_bg']}; }}
  .tb-sep {{ width: 1px; background: #e0e0e0; height: 22px; margin: 0 4px; }}
  #search-box {{
    padding: 4px 9px; border: 1px solid #ccc; border-radius: 4px;
    font-size: .76rem; width: 160px; outline: none;
  }}
  #search-box:focus {{ border-color: {PALETTE['header_bg']}; }}

  /* VLAN / VRF filter bars */
  #vlan-bar, #vrf-bar {{
    background: #fafafa; border-bottom: 1px solid #eee;
    padding: 4px 12px; display: flex; align-items: center;
    gap: 6px; flex-wrap: wrap; flex-shrink: 0;
  }}
  .vlan-chip {{
    padding: 2px 9px; border-radius: 10px; background: #e3f2fd;
    border: 1px solid #90caf9; font-size: .7rem; cursor: pointer;
    color: #1565c0; font-weight: 600; transition: background .12s;
  }}
  .vlan-chip:hover  {{ background: #bbdefb; }}
  .vlan-chip.active {{ background: {PALETTE['trunk']}; color: #fff; border-color: {PALETTE['trunk']}; }}
  .vlan-chip.clear-btn {{ background: #eee; color: #555; border-color: #ccc; font-weight: 400; }}
  .vrf-chip {{
    padding: 2px 9px; border-radius: 10px; background: #f3e5f5;
    border: 1px solid #ce93d8; font-size: .7rem; cursor: pointer;
    color: #6a1b9a; font-weight: 600; transition: background .12s;
  }}
  .vrf-chip:hover  {{ background: #e1bee7; }}
  .vrf-chip.active {{ background: {PALETTE['routed']}; color: #fff; border-color: {PALETTE['routed']}; }}
  .vrf-chip.clear-btn {{ background: #eee; color: #555; border-color: #ccc; font-weight: 400; }}

  #main {{ display: flex; flex: 1; overflow: hidden; }}
  #cy   {{ flex: 1; background: #fff; }}

  /* Detail panel */
  #panel {{
    width: 290px; flex-shrink: 0; background: #fff;
    border-left: 1px solid #e0e0e0; display: flex;
    flex-direction: column; overflow: hidden; transition: width .2s;
  }}
  #panel.hidden {{ width: 0; border: none; }}
  #panel-header {{
    background: {PALETTE['header_bg']}; color: #fff; padding: 10px 14px;
    font-size: .82rem; font-weight: 600; display: flex;
    justify-content: space-between; align-items: center; flex-shrink: 0;
  }}
  #panel-close {{ cursor: pointer; font-size: 1rem; opacity: .8; }}
  #panel-close:hover {{ opacity: 1; }}
  #panel-body {{ flex: 1; overflow-y: auto; padding: 14px; }}
  .detail-row {{
    display: flex; gap: 8px; padding: 5px 0;
    border-bottom: 1px solid #f5f5f5; font-size: .78rem;
  }}
  .detail-row:last-child {{ border: none; }}
  .detail-key {{ color: #757575; width: 95px; flex-shrink: 0; font-size: .72rem; }}
  .detail-val {{ color: #212121; word-break: break-word; }}
  .detail-val.mono {{ font-family: Consolas, monospace; font-size: .72rem; }}

  /* Legend */
  #legend {{
    padding: 10px 14px; border-top: 1px solid #e0e0e0; flex-shrink: 0;
  }}
  #legend h4 {{
    font-size: .68rem; color: #9e9e9e; text-transform: uppercase;
    margin-bottom: 6px;
  }}
  .leg-row {{ display: flex; align-items: center; gap: 6px; margin-bottom: 3px; font-size: .7rem; color: #555; }}
  .leg-dot {{ width: 11px; height: 11px; border-radius: 50%; flex-shrink: 0; }}
  .leg-line {{
    width: 22px; height: 3px; flex-shrink: 0; border-radius: 2px;
  }}

  .faded      {{ opacity: 0.1 !important; }}
  .highlighted {{ outline: 3px solid #ffeb3b; }}
</style>
</head>
<body>

<header>
  <h1>Network Topology</h1>
  <span class="pill">{len(devices)} devices</span>
  <span class="pill">{total_ifaces} physical ports</span>
  <span class="pill">{total_subifs} sub-interfaces</span>
  <span class="pill">{total_nb} external neighbours</span>
  <span class="spacer"></span>
  <span style="font-size:.7rem;opacity:.6;">{_esc(device_names)}</span>
</header>

<div id="toolbar">
  <span class="tb-label">Layout</span>
  <button class="btn active" data-layout="cose">Force</button>
  <button class="btn" data-layout="breadthfirst">Hierarchy</button>
  <button class="btn" data-layout="concentric">Concentric</button>
  <button class="btn" data-layout="circle">Circle</button>
  <button class="btn" data-layout="grid">Grid</button>

  <div class="tb-sep"></div>
  <span class="tb-label">Show</span>
  <button class="btn active" data-filter="all">All</button>
  <button class="btn" data-filter="devices">Devices only</button>
  <button class="btn" data-filter="interlinks">Inter-device links</button>
  <button class="btn" data-filter="subifs">Sub-interfaces</button>

  <div class="tb-sep"></div>
  <span class="tb-label">Depth</span>
  <button class="btn active" data-depth="3">Full (3 tier)</button>
  <button class="btn" data-depth="2">Physical only</button>
  <button class="btn" data-depth="1">Devices only</button>

  <div class="tb-sep"></div>
  <input id="search-box" type="text" placeholder="Search...">
  <button class="btn" id="search-clear">x</button>
  <div class="tb-sep"></div>
  <button class="btn" id="fit-btn">Fit</button>
  <button class="btn" id="panel-toggle">Hide panel</button>
</div>

<div id="vlan-bar">
  <span class="tb-label">VLANs</span>
  <span class="vlan-chip clear-btn" id="vlan-clear">All VLANs</span>
</div>
<div id="vrf-bar">
  <span class="tb-label">VRFs</span>
  <span class="vrf-chip clear-btn" id="vrf-clear">All VRFs</span>
</div>

<div id="main">
  <div id="cy"></div>
  <div id="panel">
    <div id="panel-header">
      <span id="panel-title">Select a node</span>
      <span id="panel-close">&#x2715;</span>
    </div>
    <div id="panel-body">
      <div id="panel-type-badge" style="display:none"></div>
      <div id="panel-details"></div>
    </div>
    <div id="legend">
      <h4>Legend — Nodes</h4>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['device']}"></div> Switch / device</div>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['trunk']}"></div> Trunk port</div>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['access']}"></div> Access port</div>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['subif']}"></div> Sub-interface</div>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['routed']}"></div> Routed port</div>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['disconnected']}"></div> Not connected</div>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['disabled']}"></div> Disabled</div>
      <div class="leg-row"><div class="leg-dot" style="background:{PALETTE['neighbor']}"></div> External neighbour</div>
      <h4 style="margin-top:8px">Legend — Edges</h4>
      <div class="leg-row"><div class="leg-line" style="background:{PALETTE['edge_interlink']}"></div> Inter-device link</div>
      <div class="leg-row"><div class="leg-line" style="background:{PALETTE['edge_subif']}"></div> Sub-interface</div>
      <div class="leg-row"><div class="leg-line" style="background:{PALETTE['edge_ownership']};border-top:1px dashed #999;height:0"></div> Ownership</div>
      <div class="leg-row"><div class="leg-line" style="background:{PALETTE['edge_neighbor']}"></div> External link</div>
    </div>
  </div>
</div>

<script>
(function() {{
  const PALETTE  = {palette_json};
  const elements = {elements_json};
  const vlanList = {vlans_json};
  const vrfList  = {vrfs_json};

  const NODE_COLOUR = {{
    device:       PALETTE.device,
    trunk:        PALETTE.trunk,
    access:       PALETTE.access,
    routed:       PALETTE.routed,
    subif:        PALETTE.subif,
    lag:          PALETTE.lag,
    lag_member:   PALETTE.lag_member,
    disconnected: PALETTE.disconnected,
    disabled:     PALETTE.disabled,
    err_disabled: PALETTE.err_disabled,
    neighbor:     PALETTE.neighbor,
  }};

  const TYPE_LABEL = {{
    device:       'Switch / Device',
    trunk:        'Trunk port',
    access:       'Access port',
    routed:       'Routed port',
    subif:        'Sub-interface',
    lag:          'Port-channel',
    lag_member:   'LAG member',
    disconnected: 'Not connected',
    disabled:     'Disabled',
    err_disabled: 'Err-disabled',
    neighbor:     'External neighbour',
  }};

  // ---- Build VLAN chips ----
  const vlanBar = document.getElementById('vlan-bar');
  vlanList.forEach(v => {{
    const c = document.createElement('span');
    c.className = 'vlan-chip'; c.textContent = 'VLAN ' + v; c.dataset.vlan = v;
    vlanBar.appendChild(c);
  }});

  // ---- Build VRF chips ----
  const vrfBar = document.getElementById('vrf-bar');
  if (vrfList.length === 0) {{
    vrfBar.style.display = 'none';
  }} else {{
    vrfList.forEach(vrf => {{
      const c = document.createElement('span');
      c.className = 'vrf-chip'; c.textContent = vrf; c.dataset.vrf = vrf;
      vrfBar.appendChild(c);
    }});
  }}

  // ---- Cytoscape init ----
  const cy = cytoscape({{
    container: document.getElementById('cy'),
    elements,
    style: [
      {{
        selector: 'node',
        style: {{
          'label':            'data(label)',
          'text-valign':      'center',
          'text-halign':      'center',
          'color':            '#fff',
          'font-size':        ele => ele.data('type') === 'device' ? '11px' : '8px',
          'font-weight':      ele => ele.data('type') === 'device' ? '700' : '600',
          'font-family':      '-apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif',
          'text-wrap':        'wrap',
          'text-max-width':   '70px',
          'background-color': ele => NODE_COLOUR[ele.data('type')] || '#90a4ae',
          'width':  ele => {{ const t = ele.data('type'); return t==='device'?62 : t==='subif'?30 : t==='neighbor'?48 : 38; }},
          'height': ele => {{ const t = ele.data('type'); return t==='device'?62 : t==='subif'?30 : t==='neighbor'?48 : 38; }},
          'shape':  ele => {{
            const t = ele.data('type');
            return t==='device'?'octagon' : t==='subif'?'diamond' : t==='neighbor'?'round-rectangle' : 'ellipse';
          }},
          'border-width': 2,
          'border-color': 'rgba(255,255,255,0.2)',
          'z-index': ele => ele.data('type') === 'device' ? 10 : ele.data('type') === 'subif' ? 5 : 1,
        }}
      }},
      {{
        selector: 'edge',
        style: {{
          'width': ele => {{
            const t = ele.data('type');
            return t === 'interlink' ? 3 : t === 'neighbor_link' ? 2.5 : t === 'subif_ownership' ? 1 : 1.2;
          }},
          'line-color': ele => {{
            const t = ele.data('type');
            if (t === 'interlink')       return PALETTE.edge_interlink;
            if (t === 'neighbor_link')   return PALETTE.edge_neighbor;
            if (t === 'subif_ownership') return PALETTE.edge_subif;
            return PALETTE.edge_ownership;
          }},
          'line-style': ele => ele.data('type') === 'ownership' ? 'dashed' : 'solid',
          'curve-style': 'bezier',
          'target-arrow-shape': 'none',
          'label': ele => {{
            const t = ele.data('type');
            return (t === 'interlink' || t === 'neighbor_link') ? ele.data('label') : '';
          }},
          'font-size': '7px',
          'color': '#555',
          'text-rotation': 'autorotate',
          'text-background-opacity': 0.75,
          'text-background-color': '#fff',
          'text-background-padding': '2px',
          'z-index': ele => ele.data('type') === 'interlink' ? 10 : 1,
        }}
      }},
      {{ selector: '.faded',       style: {{ 'opacity': 0.08 }} }},
      {{ selector: '.highlighted', style: {{ 'border-width': 3, 'border-color': '#ffeb3b', 'border-opacity': 1 }} }},
      {{ selector: ':selected',    style: {{ 'border-width': 3, 'border-color': '#ffeb3b' }} }},
    ],
    layout: _layoutCfg('cose'),
    minZoom: 0.1,
    maxZoom: 5,
  }});

  // ---- Layout configs ----
  function _layoutCfg(name) {{
    const base = {{ name, animate: true, animationDuration: 500, fit: true, padding: 80 }};
    if (name === 'cose') return {{
      ...base, animate: false,
      nodeRepulsion: () => 12000,
      idealEdgeLength: ele => {{
        const t = ele.data('type');
        return t === 'interlink' ? 250 : t === 'subif_ownership' ? 60 : 100;
      }},
      edgeElasticity: () => 100,
      gravity: 0.8, numIter: 1500, initialTemp: 250, coolingFactor: 0.95, minTemp: 1,
    }};
    if (name === 'breadthfirst') return {{
      ...base, directed: true, spacingFactor: 1.4,
      roots: cy.nodes('[type = "device"]'),
    }};
    if (name === 'concentric') return {{
      ...base,
      concentric: n => {{ const t = n.data('type'); return t==='device'?4 : t==='neighbor'?1 : t==='subif'?2 : 3; }},
      levelWidth: () => 1, minNodeSpacing: 24,
    }};
    return base;
  }}

  // ---- Depth control (show/hide tiers) ----
  let currentDepth = 3;
  document.querySelectorAll('[data-depth]').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('[data-depth]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentDepth = parseInt(btn.dataset.depth);
      applyDepth(currentDepth);
    }});
  }});

  function applyDepth(depth) {{
    cy.elements().removeClass('faded');
    if (depth >= 3) return;   // show everything
    cy.nodes().forEach(n => {{
      const t = n.data('type');
      if (depth === 1 && t !== 'device' && t !== 'neighbor') {{
        n.addClass('faded'); n.connectedEdges().addClass('faded');
      }}
      if (depth === 2 && t === 'subif') {{
        n.addClass('faded'); n.connectedEdges().addClass('faded');
      }}
    }});
  }}

  // ---- Layout buttons ----
  document.querySelectorAll('[data-layout]').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('[data-layout]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      cy.layout(_layoutCfg(btn.dataset.layout)).run();
    }});
  }});

  // ---- Filter buttons ----
  let activeFilter = 'all';
  document.querySelectorAll('[data-filter]').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('[data-filter]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      activeFilter = btn.dataset.filter;
      applyFilter(activeFilter);
    }});
  }});

  function applyFilter(filter) {{
    cy.elements().removeClass('faded');
    if (filter === 'all') return;
    cy.nodes().forEach(n => {{
      const t = n.data('type');
      let keep = true;
      if (filter === 'devices')    keep = (t === 'device' || t === 'neighbor');
      if (filter === 'interlinks') keep = (t === 'device' || t === 'neighbor' ||
        n.connectedEdges('[type = "interlink"], [type = "neighbor_link"]').length > 0);
      if (filter === 'subifs')     keep = (t === 'device' || t === 'subif' || t === 'neighbor');
      if (!keep) {{ n.addClass('faded'); n.connectedEdges().addClass('faded'); }}
    }});
  }}

  // ---- VLAN chips ----
  let activeVlan = null;
  document.getElementById('vlan-clear').addEventListener('click', clearVlanHighlight);
  vlanBar.addEventListener('click', e => {{
    const chip = e.target.closest('.vlan-chip:not(.clear-btn)');
    if (!chip) return;
    const v = parseInt(chip.dataset.vlan, 10);
    if (activeVlan === v) {{ clearVlanHighlight(); return; }}
    clearVrfHighlight();
    activeVlan = v;
    document.querySelectorAll('.vlan-chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    cy.elements().removeClass('faded highlighted');
    cy.nodes().forEach(n => {{
      const vlans = n.data('vlans') || [];
      const t     = n.data('type');
      if (t === 'device' || vlans.includes(v)) {{
        n.addClass('highlighted'); n.connectedEdges().removeClass('faded');
      }} else {{
        n.addClass('faded'); n.connectedEdges().addClass('faded');
      }}
    }});
  }});
  function clearVlanHighlight() {{
    activeVlan = null;
    document.querySelectorAll('.vlan-chip').forEach(c => c.classList.remove('active'));
    cy.elements().removeClass('faded highlighted');
    applyFilter(activeFilter);
  }}

  // ---- VRF chips ----
  let activeVrf = null;
  document.getElementById('vrf-clear').addEventListener('click', clearVrfHighlight);
  vrfBar.addEventListener('click', e => {{
    const chip = e.target.closest('.vrf-chip:not(.clear-btn)');
    if (!chip) return;
    const vrf = chip.dataset.vrf;
    if (activeVrf === vrf) {{ clearVrfHighlight(); return; }}
    clearVlanHighlight();
    activeVrf = vrf;
    document.querySelectorAll('.vrf-chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    cy.elements().removeClass('faded highlighted');
    cy.nodes().forEach(n => {{
      const nodeVrf = n.data('vrf') || '';
      const t       = n.data('type');
      if (t === 'device' || nodeVrf === vrf) {{
        n.addClass('highlighted'); n.connectedEdges().removeClass('faded');
      }} else {{
        n.addClass('faded'); n.connectedEdges().addClass('faded');
      }}
    }});
  }});
  function clearVrfHighlight() {{
    activeVrf = null;
    document.querySelectorAll('.vrf-chip').forEach(c => c.classList.remove('active'));
    cy.elements().removeClass('faded highlighted');
    applyFilter(activeFilter);
  }}

  // ---- Search ----
  const searchBox = document.getElementById('search-box');
  document.getElementById('search-clear').addEventListener('click', () => {{
    searchBox.value = '';
    cy.elements().removeClass('faded highlighted');
    applyFilter(activeFilter);
  }});
  searchBox.addEventListener('input', () => {{
    const q = searchBox.value.trim().toLowerCase();
    if (!q) {{ cy.elements().removeClass('faded highlighted'); applyFilter(activeFilter); return; }}
    cy.elements().removeClass('faded highlighted');
    let found = cy.collection();
    cy.nodes().forEach(n => {{
      const d = n.data('detail') || {{}};
      const text = Object.values(d).join(' ').toLowerCase() + ' ' + (n.data('label') || '').toLowerCase();
      if (text.includes(q)) found = found.union(n);
    }});
    if (found.length > 0) {{
      cy.elements().addClass('faded');
      found.removeClass('faded').addClass('highlighted');
      found.connectedEdges().removeClass('faded');
      found.connectedEdges().connectedNodes().removeClass('faded');
      if (found.length === 1) cy.animate({{ zoom: {{ level: 2.2, position: found[0].position() }}, duration: 400 }});
    }}
  }});

  // ---- Fit ----
  document.getElementById('fit-btn').addEventListener('click', () => cy.fit(80));

  // ---- Panel toggle ----
  const panel = document.getElementById('panel');
  const panelToggle = document.getElementById('panel-toggle');
  panelToggle.addEventListener('click', () => {{
    panel.classList.toggle('hidden');
    panelToggle.textContent = panel.classList.contains('hidden') ? 'Show panel' : 'Hide panel';
  }});
  document.getElementById('panel-close').addEventListener('click', () => {{
    panel.classList.add('hidden'); panelToggle.textContent = 'Show panel';
  }});

  // ---- Node click -> detail panel ----
  cy.on('tap', 'node', evt => {{
    const node = evt.target;
    const data = node.data();
    const type = data.type || 'unknown';

    panel.classList.remove('hidden');
    panelToggle.textContent = 'Hide panel';
    document.getElementById('panel-title').textContent = data.label || data.id;

    const badge = document.getElementById('panel-type-badge');
    badge.textContent = TYPE_LABEL[type] || type;
    badge.style.cssText = `display:inline-block;padding:2px 8px;border-radius:10px;
      font-size:.68rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;
      margin-bottom:12px;color:#fff;background:${{NODE_COLOUR[type] || '#90a4ae'}}`;

    const det = document.getElementById('panel-details');
    det.innerHTML = '';
    const detail = data.detail || {{}};
    Object.entries(detail).forEach(([k, v]) => {{
      if (!v || v === '—') return;
      const mono = ['MAC','IP','VLAN(s)','Encap VLAN','IP address'].includes(k);
      const row = document.createElement('div');
      row.className = 'detail-row';
      row.innerHTML = `<span class="detail-key">${{esc(k)}}</span>
                       <span class="detail-val${{mono?' mono':''}}">${{esc(String(v))}}</span>`;
      det.appendChild(row);
    }});
  }});

  cy.on('tap', evt => {{
    if (evt.target === cy) cy.elements().removeClass('highlighted');
  }});

  function esc(s) {{
    return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }}
}})();
</script>
</body>
</html>
"""
