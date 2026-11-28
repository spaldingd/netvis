"""
renderers/cytoscape_renderer.py

Renders a Device as a fully interactive Cytoscape.js HTML file.

Features:
  - Switchable layouts: concentric, breadthfirst, cose, circle, grid
  - Click any node to open a detail panel showing all port data
  - Filter buttons: show all / connected only / by mode (trunk/access/routed)
  - VLAN highlight: click a VLAN badge to highlight all ports carrying that VLAN
  - Search: type a port name, description, or neighbour to pan/highlight
  - Colour-coded by port status and mode, matching the other renderers
  - Fully self-contained HTML, no server, no install, opens by double-click

Output:
  <hostname>_cytoscape.html
"""

import os
import json
import re
from models.device import Device, PortStatus, PortMode


# ---------------------------------------------------------------------------
# Colour palette (CSS values inlined into the HTML)
# ---------------------------------------------------------------------------
PALETTE = {
    # Node fills
    'device':        '#1a3a5c',
    'trunk':         '#1565c0',
    'access':        '#2e7d32',
    'routed':        '#6a1b9a',
    'lag':           '#4527a0',
    'lag_member':    '#7b1fa2',
    'disconnected':  '#757575',
    'disabled':      '#b71c1c',
    'err_disabled':  '#e64a19',
    'neighbor':      '#f57f17',

    # Text
    'device_text':   '#ffffff',
    'node_text':     '#ffffff',
    'neighbor_text': '#ffffff',

    # Edges
    'edge_connected':   '#90a4ae',
    'edge_disconnected':'#e0e0e0',
    'edge_neighbor':    '#f57f17',
    'edge_lag':         '#7b1fa2',

    # UI
    'bg':            '#f0f2f5',
    'panel_bg':      '#ffffff',
    'header_bg':     '#1a3a5c',
    'header_fg':     '#ffffff',
}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def render(device: Device, output_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)

    elements  = _build_elements(device)
    vlan_list = _collect_vlans(device)
    vrf_list  = _collect_vrfs(device)
    html = _build_html(device, elements, vlan_list, vrf_list)

    html_path = os.path.join(output_dir, f'{device.hostname}_cytoscape.html')
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(html)

    return {'html': html_path}


# ---------------------------------------------------------------------------
# Element builder  (Device model -> Cytoscape element dicts)
# ---------------------------------------------------------------------------

def _build_elements(device: Device) -> list:
    elements = []

    # ---- Central device node ----
    elements.append({
        'data': {
            'id':    device.hostname,
            'label': device.hostname,
            'type':  'device',
            'detail': {
                'Hostname':    device.hostname,
                'Source file': device.source_file,
                'Platform':    device.platform or '—',
                'IOS version': device.ios_version or '—',
                'Interfaces':  str(len(device.interfaces)),
            }
        }
    })

    seen_neighbors = {}   # device_name -> neighbor_node_id

    for iface in device.physical_interfaces():
        iface_id = f'{device.hostname}__{iface.short_name()}'
        node_type = _node_type(iface)

        # Build VLAN list for this interface
        if iface.mode in (PortMode.TRUNK, 'trunk'):
            vlan_display = iface.raw_allowed_vlans or 'all'
            vlan_ids = iface.allowed_vlans or []
        elif iface.access_vlan:
            vlan_display = str(iface.access_vlan)
            vlan_ids = [iface.access_vlan]
        else:
            vlan_display = '—'
            vlan_ids = []

        detail = {
            'Port':         iface.short_name(),
            'Description':  iface.description or '—',
            'Status':       iface.status or '—',
            'Mode':         iface.mode or '—',
            'VLAN(s)':      vlan_display,
            'Speed':        iface.speed or '—',
            'Duplex':       iface.duplex or '—',
            'MAC':          iface.mac_address or '—',
            'MTU':          str(iface.mtu) if iface.mtu else '—',
            'VRF':          iface.vrf or '—',
            'IP':           f'{iface.ip_address}/{_prefix(iface.ip_mask)}' if iface.ip_address else '—',
            'Portfast':     'yes' if iface.spanning_tree_portfast else 'no',
            'LAG group':    f'Po{iface.portchannel_group}' if iface.portchannel_group else '—',
            'Admin shut':   'yes' if iface.admin_shutdown else 'no',
        }

        elements.append({
            'data': {
                'id':        iface_id,
                'label':     iface.short_name(),
                'parent_device': device.hostname,
                'type':      node_type,
                'status':    iface.status or 'unknown',
                'mode':      iface.mode or 'unknown',
                'vlans':     vlan_ids,
                'vrf':       iface.vrf or '',
                'detail':    detail,
            }
        })

        # Edge: device -> interface
        edge_type = 'connected' if iface.status == PortStatus.CONNECTED else 'disconnected'
        if iface.mode == PortMode.PORTCHANNEL_MEMBER:
            edge_type = 'lag'

        elements.append({
            'data': {
                'id':     f'e_{iface_id}',
                'source': device.hostname,
                'target': iface_id,
                'type':   edge_type,
            }
        })

        # ---- Neighbour node + edge ----
        if iface.neighbor and iface.neighbor.device_name:
            nb = iface.neighbor
            nb_id = f'nb__{re.sub(r"[^a-zA-Z0-9]", "_", nb.device_name)}'

            if nb_id not in seen_neighbors:
                seen_neighbors[nb_id] = nb
                nb_detail = {
                    'Device':     nb.device_name,
                    'Platform':   nb.platform or '—',
                    'IP address': nb.ip_address or '—',
                    'Protocol':   nb.protocol.upper(),
                    'Capabilities': nb.capabilities or '—',
                    'Software':   nb.software_version or '—',
                }
                elements.append({
                    'data': {
                        'id':     nb_id,
                        'label':  _short_hostname(nb.device_name),
                        'type':   'neighbor',
                        'detail': nb_detail,
                    }
                })

            # Edge: interface -> neighbour
            remote_port = nb.remote_port or '?'
            elements.append({
                'data': {
                    'id':     f'e_nb_{iface_id}',
                    'source': iface_id,
                    'target': nb_id,
                    'type':   'neighbor',
                    'label':  f'{iface.short_name()} -- {remote_port}',
                    'local_port':  iface.short_name(),
                    'remote_port': remote_port,
                    'protocol':    nb.protocol.upper(),
                }
            })

    return elements


def _collect_vlans(device: Device) -> list:
    vlans = set()
    for iface in device.physical_interfaces():
        if iface.access_vlan:
            vlans.add(iface.access_vlan)
        vlans.update(iface.allowed_vlans or [])
    return sorted(v for v in vlans if isinstance(v, int))


def _collect_vrfs(device: Device) -> list:
    vrfs = set()
    for iface in device.interfaces.values():   # include SVIs
        if iface.vrf:
            vrfs.add(iface.vrf)
    return sorted(vrfs)


# ---------------------------------------------------------------------------
# HTML builder
# ---------------------------------------------------------------------------

def _build_html(device: Device, elements: list, vlan_list: list, vrf_list: list) -> str:
    elements_json = json.dumps(elements, indent=2)
    palette_json  = json.dumps(PALETTE)
    vlans_json    = json.dumps(vlan_list)
    vrfs_json     = json.dumps(vrf_list)
    hostname_js   = json.dumps(device.hostname)

    # Summary stats for header bar
    physical   = device.physical_interfaces()
    connected  = sum(1 for i in physical if i.status == PortStatus.CONNECTED)
    neighbours = sum(1 for i in physical if i.neighbor)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{_esc(device.hostname)} — Cytoscape View</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/cytoscape/3.28.1/cytoscape.min.js"></script>
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}

  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    background: {PALETTE['bg']};
    display: flex;
    flex-direction: column;
    height: 100vh;
    overflow: hidden;
    color: #212121;
  }}

  /* ---- Header ---- */
  header {{
    background: {PALETTE['header_bg']};
    color: {PALETTE['header_fg']};
    padding: 10px 16px;
    display: flex;
    align-items: center;
    gap: 12px;
    flex-shrink: 0;
    box-shadow: 0 2px 6px rgba(0,0,0,.35);
    z-index: 10;
  }}
  header h1 {{ font-size: 1rem; font-weight: 700; letter-spacing: .03em; }}
  .stat-pill {{
    background: rgba(255,255,255,.15);
    border-radius: 12px;
    padding: 2px 10px;
    font-size: .75rem;
    white-space: nowrap;
  }}
  header .spacer {{ flex: 1; }}

  /* ---- Toolbar ---- */
  #toolbar {{
    background: #fff;
    border-bottom: 1px solid #e0e0e0;
    padding: 6px 12px;
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    flex-shrink: 0;
  }}
  .tb-label {{
    font-size: .72rem;
    color: #757575;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: .05em;
    margin-right: 2px;
  }}
  .btn {{
    padding: 4px 11px;
    border-radius: 4px;
    border: 1px solid #ccc;
    background: #f5f5f5;
    cursor: pointer;
    font-size: .78rem;
    color: #333;
    transition: background .15s, border-color .15s;
    white-space: nowrap;
  }}
  .btn:hover  {{ background: #e3f2fd; border-color: #90caf9; }}
  .btn.active {{ background: {PALETTE['header_bg']}; color: #fff; border-color: {PALETTE['header_bg']}; }}

  .tb-sep {{ width: 1px; background: #e0e0e0; height: 22px; margin: 0 4px; }}

  #search-box {{
    padding: 4px 9px;
    border: 1px solid #ccc;
    border-radius: 4px;
    font-size: .78rem;
    width: 170px;
    outline: none;
  }}
  #search-box:focus {{ border-color: {PALETTE['header_bg']}; }}

  /* ---- VLAN / VRF filter bars ---- */
  #vlan-bar, #vrf-bar {{
    background: #fafafa;
    border-bottom: 1px solid #eeeeee;
    padding: 4px 12px;
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    flex-shrink: 0;
  }}
  /* VLAN chips — blue */
  .vlan-chip {{
    padding: 2px 9px;
    border-radius: 10px;
    background: #e3f2fd;
    border: 1px solid #90caf9;
    font-size: .72rem;
    cursor: pointer;
    color: #1565c0;
    font-weight: 600;
    transition: background .12s;
  }}
  .vlan-chip:hover   {{ background: #bbdefb; }}
  .vlan-chip.active  {{ background: {PALETTE['trunk']}; color: #fff; border-color: {PALETTE['trunk']}; }}
  .vlan-chip.clear-btn {{ background: #eeeeee; color: #555; border-color: #ccc; font-weight: 400; }}

  /* VRF chips — purple, matching the routed port colour */
  .vrf-chip {{
    padding: 2px 9px;
    border-radius: 10px;
    background: #f3e5f5;
    border: 1px solid #ce93d8;
    font-size: .72rem;
    cursor: pointer;
    color: #6a1b9a;
    font-weight: 600;
    transition: background .12s;
  }}
  .vrf-chip:hover   {{ background: #e1bee7; }}
  .vrf-chip.active  {{ background: {PALETTE['routed']}; color: #fff; border-color: {PALETTE['routed']}; }}
  .vrf-chip.clear-btn {{ background: #eeeeee; color: #555; border-color: #ccc; font-weight: 400; }}

  /* ---- Main area ---- */
  #main {{
    display: flex;
    flex: 1;
    overflow: hidden;
  }}

  /* ---- Graph canvas ---- */
  #cy {{
    flex: 1;
    background: #fff;
  }}

  /* ---- Detail panel ---- */
  #panel {{
    width: 280px;
    flex-shrink: 0;
    background: {PALETTE['panel_bg']};
    border-left: 1px solid #e0e0e0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    transition: width .2s;
  }}
  #panel.hidden {{ width: 0; border: none; }}

  #panel-header {{
    background: {PALETTE['header_bg']};
    color: #fff;
    padding: 10px 14px;
    font-size: .85rem;
    font-weight: 600;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-shrink: 0;
  }}
  #panel-close {{
    cursor: pointer;
    font-size: 1rem;
    line-height: 1;
    opacity: .8;
  }}
  #panel-close:hover {{ opacity: 1; }}

  #panel-body {{
    flex: 1;
    overflow-y: auto;
    padding: 14px;
  }}

  #panel-type {{
    display: inline-block;
    padding: 2px 8px;
    border-radius: 10px;
    font-size: .7rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: .05em;
    margin-bottom: 12px;
    color: #fff;
  }}

  .detail-row {{
    display: flex;
    gap: 8px;
    padding: 5px 0;
    border-bottom: 1px solid #f5f5f5;
    font-size: .8rem;
  }}
  .detail-row:last-child {{ border: none; }}
  .detail-key {{
    color: #757575;
    width: 90px;
    flex-shrink: 0;
    font-size: .75rem;
  }}
  .detail-val {{ color: #212121; word-break: break-word; }}
  .detail-val.mono {{ font-family: "Consolas", monospace; font-size: .75rem; }}

  /* ---- Legend ---- */
  #legend {{
    padding: 10px 14px;
    border-top: 1px solid #e0e0e0;
    flex-shrink: 0;
  }}
  #legend h4 {{ font-size: .72rem; color: #9e9e9e; text-transform: uppercase; margin-bottom: 6px; }}
  .legend-row {{
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 3px;
    font-size: .72rem;
    color: #555;
  }}
  .legend-dot {{
    width: 11px; height: 11px;
    border-radius: 50%;
    flex-shrink: 0;
  }}

  /* ---- Highlighted / faded states (applied via Cytoscape classes) ---- */
</style>
</head>
<body>

<header>
  <h1>{_esc(device.hostname)}</h1>
  <span class="stat-pill">{len(physical)} ports</span>
  <span class="stat-pill">{connected} connected</span>
  <span class="stat-pill">{neighbours} neighbours</span>
  <span class="spacer"></span>
  <span style="font-size:.72rem;opacity:.6;">{_esc(device.source_file)}</span>
</header>

<div id="toolbar">
  <span class="tb-label">Layout</span>
  <button class="btn active" data-layout="concentric">Concentric</button>
  <button class="btn" data-layout="breadthfirst">Hierarchy</button>
  <button class="btn" data-layout="cose">Force</button>
  <button class="btn" data-layout="circle">Circle</button>
  <button class="btn" data-layout="grid">Grid</button>

  <div class="tb-sep"></div>
  <span class="tb-label">Filter</span>
  <button class="btn active" data-filter="all">All</button>
  <button class="btn" data-filter="connected">Connected</button>
  <button class="btn" data-filter="trunk">Trunk</button>
  <button class="btn" data-filter="access">Access</button>
  <button class="btn" data-filter="neighbor">Neighbours</button>

  <div class="tb-sep"></div>
  <input id="search-box" type="text" placeholder="Search port / description...">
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
      <div id="panel-type-badge"></div>
      <div id="panel-details"></div>
    </div>
    <div id="legend">
      <h4>Legend</h4>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['device']}"></div> Switch</div>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['trunk']}"></div> Trunk port</div>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['access']}"></div> Access port</div>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['routed']}"></div> Routed port</div>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['lag']}"></div> Port-channel</div>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['disconnected']}"></div> Not connected</div>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['disabled']}"></div> Disabled</div>
      <div class="legend-row"><div class="legend-dot" style="background:{PALETTE['neighbor']}"></div> Neighbour device</div>
    </div>
  </div>
</div>

<script>
(function() {{
  const PALETTE   = {palette_json};
  const elements  = {elements_json};
  const vlanList  = {vlans_json};
  const vrfList   = {vrfs_json};
  const HOSTNAME  = {hostname_js};

  // ---- Node colour by type ----
  const NODE_COLOUR = {{
    device:      PALETTE.device,
    trunk:       PALETTE.trunk,
    access:      PALETTE.access,
    routed:      PALETTE.routed,
    lag:         PALETTE.lag,
    lag_member:  PALETTE.lag_member,
    disconnected:PALETTE.disconnected,
    disabled:    PALETTE.disabled,
    err_disabled:PALETTE.err_disabled,
    neighbor:    PALETTE.neighbor,
  }};

  // ---- Build VLAN chips ----
  // ---- Build VLAN chips ----
  const vlanBar = document.getElementById('vlan-bar');
  vlanList.forEach(v => {{
    const chip = document.createElement('span');
    chip.className = 'vlan-chip';
    chip.textContent = 'VLAN ' + v;
    chip.dataset.vlan = v;
    vlanBar.appendChild(chip);
  }});

  // ---- Build VRF chips ----
  const vrfBar = document.getElementById('vrf-bar');
  if (vrfList.length === 0) {{
    // No VRFs on this device — hide the bar entirely
    vrfBar.style.display = 'none';
  }} else {{
    vrfList.forEach(vrf => {{
      const chip = document.createElement('span');
      chip.className = 'vrf-chip';
      chip.textContent = vrf;
      chip.dataset.vrf = vrf;
      vrfBar.appendChild(chip);
    }});
  }}

  // ---- Init Cytoscape ----
  const cy = cytoscape({{
    container: document.getElementById('cy'),
    elements:  elements,
    style: [
      {{
        selector: 'node',
        style: {{
          'label':            'data(label)',
          'text-valign':      'center',
          'text-halign':      'center',
          'color':            '#ffffff',
          'font-size':        '9px',
          'font-family':      '-apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif',
          'font-weight':      '600',
          'text-wrap':        'wrap',
          'text-max-width':   '72px',
          'background-color': ele => NODE_COLOUR[ele.data('type')] || '#90a4ae',
          'width':  ele => ele.data('type') === 'device'   ? 64 :
                           ele.data('type') === 'neighbor' ? 52 : 42,
          'height': ele => ele.data('type') === 'device'   ? 64 :
                           ele.data('type') === 'neighbor' ? 52 : 42,
          'shape':  ele => ele.data('type') === 'device'   ? 'octagon' :
                           ele.data('type') === 'neighbor' ? 'round-rectangle' : 'ellipse',
          'border-width':  2,
          'border-color':  'rgba(255,255,255,0.25)',
          'z-index':        ele => ele.data('type') === 'device' ? 10 : 1,
        }}
      }},
      {{
        selector: 'node[type = "device"]',
        style: {{
          'font-size': '11px',
          'font-weight': '700',
        }}
      }},
      {{
        selector: 'edge',
        style: {{
          'width':             1.5,
          'line-color':        ele => {{
            const t = ele.data('type');
            if (t === 'neighbor')     return PALETTE.edge_neighbor;
            if (t === 'lag')          return PALETTE.edge_lag;
            if (t === 'disconnected') return PALETTE.edge_disconnected;
            return PALETTE.edge_connected;
          }},
          'line-style':        ele => ele.data('type') === 'disconnected' ? 'dashed' : 'solid',
          'curve-style':       'bezier',
          'target-arrow-shape':'none',
          'label':             ele => ele.data('type') === 'neighbor' ? ele.data('label') : '',
          'font-size':         '7px',
          'color':             '#666',
          'text-rotation':     'autorotate',
          'text-background-opacity': 0.7,
          'text-background-color':   '#ffffff',
          'text-background-padding': '2px',
        }}
      }},
      // Faded state (for filtering / VLAN highlight)
      {{
        selector: '.faded',
        style: {{
          'opacity': 0.12,
        }}
      }},
      // Highlighted state
      {{
        selector: '.highlighted',
        style: {{
          'border-width': 3,
          'border-color': '#ffeb3b',
          'border-opacity': 1,
        }}
      }},
      // Selected
      {{
        selector: ':selected',
        style: {{
          'border-width': 3,
          'border-color': '#ffeb3b',
        }}
      }},
    ],
    layout: _layoutConfig('concentric'),
    minZoom: 0.2,
    maxZoom: 4,
  }});

  // ---- Layout configs ----
  function _layoutConfig(name) {{
    const base = {{ name, animate: true, animationDuration: 400, fit: true, padding: 60 }};
    if (name === 'concentric') {{
      return {{
        ...base,
        concentric: node => {{
          const t = node.data('type');
          if (t === 'device')   return 3;
          if (t === 'neighbor') return 1;
          return 2;
        }},
        levelWidth: () => 1,
        minNodeSpacing: 28,
      }};
    }}
    if (name === 'breadthfirst') {{
      return {{
        ...base,
        directed: true,
        roots: '#' + CSS.escape(HOSTNAME),
        spacingFactor: 1.3,
      }};
    }}
    if (name === 'cose') {{
      return {{
        ...base,
        animate: false,
        nodeRepulsion: () => 8000,
        idealEdgeLength: () => 80,
        edgeElasticity: () => 100,
        gravity: 1,
        numIter: 1000,
        initialTemp: 200,
        coolingFactor: 0.95,
        minTemp: 1.0,
      }};
    }}
    return base;
  }}

  // ---- Layout buttons ----
  document.querySelectorAll('[data-layout]').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('[data-layout]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      cy.layout(_layoutConfig(btn.dataset.layout)).run();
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
      let keep = false;
      if (filter === 'connected') keep = (t === 'device' || n.data('status') === 'connected' || t === 'neighbor');
      if (filter === 'trunk')     keep = (t === 'device' || t === 'trunk' || t === 'neighbor');
      if (filter === 'access')    keep = (t === 'device' || t === 'access');
      if (filter === 'neighbor')  keep = (t === 'device' || t === 'neighbor' ||
                                          n.connectedEdges('[type = "neighbor"]').length > 0);
      if (!keep) {{
        n.addClass('faded');
        n.connectedEdges().addClass('faded');
      }}
    }});
  }}

  // ---- VLAN chips ----
  let activeVlan = null;
  document.getElementById('vlan-clear').addEventListener('click', () => {{
    clearVlanHighlight();
  }});

  vlanBar.addEventListener('click', e => {{
    const chip = e.target.closest('.vlan-chip:not(.clear-btn)');
    if (!chip) return;
    const v = parseInt(chip.dataset.vlan, 10);
    if (activeVlan === v) {{
      clearVlanHighlight();
    }} else {{
      // Clear any active VRF selection first so they don't conflict
      clearVrfHighlight();
      activeVlan = v;
      document.querySelectorAll('.vlan-chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      highlightVlan(v);
    }}
  }});

  function highlightVlan(vlan) {{
    cy.elements().removeClass('faded highlighted');
    cy.nodes().forEach(n => {{
      const vlans = n.data('vlans') || [];
      const t     = n.data('type');
      if (t === 'device' || vlans.includes(vlan)) {{
        n.addClass('highlighted');
        n.connectedEdges().removeClass('faded');
      }} else {{
        n.addClass('faded');
        n.connectedEdges().addClass('faded');
      }}
    }});
  }}

  function clearVlanHighlight() {{
    activeVlan = null;
    document.querySelectorAll('.vlan-chip').forEach(c => c.classList.remove('active'));
    cy.elements().removeClass('faded highlighted');
    applyFilter(activeFilter);
  }}

  // ---- VRF chips ----
  let activeVrf = null;

  document.getElementById('vrf-clear').addEventListener('click', () => {{
    clearVrfHighlight();
  }});

  vrfBar.addEventListener('click', e => {{
    const chip = e.target.closest('.vrf-chip:not(.clear-btn)');
    if (!chip) return;
    const vrf = chip.dataset.vrf;
    if (activeVrf === vrf) {{
      clearVrfHighlight();
    }} else {{
      // Clear any active VLAN selection first so they don't conflict
      clearVlanHighlight();
      activeVrf = vrf;
      document.querySelectorAll('.vrf-chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      highlightVrf(vrf);
    }}
  }});

  function highlightVrf(vrf) {{
    cy.elements().removeClass('faded highlighted');
    cy.nodes().forEach(n => {{
      const nodeVrf = n.data('vrf') || '';
      const t       = n.data('type');
      if (t === 'device' || nodeVrf === vrf) {{
        n.addClass('highlighted');
        n.connectedEdges().removeClass('faded');
      }} else {{
        n.addClass('faded');
        n.connectedEdges().addClass('faded');
      }}
    }});
  }}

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
    if (!q) {{
      cy.elements().removeClass('faded highlighted');
      applyFilter(activeFilter);
      return;
    }}
    cy.elements().removeClass('faded highlighted');
    let found = cy.collection();
    cy.nodes().forEach(n => {{
      const d = n.data('detail') || {{}};
      const searchable = [
        n.data('label') || '',
        d['Description'] || '',
        d['Device'] || '',
        d['IP address'] || '',
        d['VLAN(s)'] || '',
        d['VRF'] || '',
      ].join(' ').toLowerCase();
      if (searchable.includes(q)) {{
        found = found.union(n);
      }}
    }});
    if (found.length > 0) {{
      cy.elements().addClass('faded');
      found.removeClass('faded').addClass('highlighted');
      found.connectedEdges().removeClass('faded');
      found.connectedEdges().connectedNodes().removeClass('faded');
      if (found.length === 1) cy.animate({{ zoom: {{ level: 1.8, position: found[0].position() }}, duration: 350 }});
    }}
  }});

  // ---- Fit button ----
  document.getElementById('fit-btn').addEventListener('click', () => cy.fit(60));

  // ---- Panel toggle ----
  const panel = document.getElementById('panel');
  const panelToggle = document.getElementById('panel-toggle');
  panelToggle.addEventListener('click', () => {{
    panel.classList.toggle('hidden');
    panelToggle.textContent = panel.classList.contains('hidden') ? 'Show panel' : 'Hide panel';
  }});
  document.getElementById('panel-close').addEventListener('click', () => {{
    panel.classList.add('hidden');
    panelToggle.textContent = 'Show panel';
  }});

  // ---- Node click -> detail panel ----
  const TYPE_LABELS = {{
    device:      'Switch',
    trunk:       'Trunk port',
    access:      'Access port',
    routed:      'Routed port',
    lag:         'Port-channel',
    lag_member:  'LAG member',
    disconnected:'Not connected',
    disabled:    'Disabled',
    err_disabled:'Err-disabled',
    neighbor:    'Neighbour device',
  }};

  cy.on('tap', 'node', evt => {{
    const node   = evt.target;
    const data   = node.data();
    const detail = data.detail || {{}};
    const type   = data.type   || 'unknown';

    // Make panel visible
    panel.classList.remove('hidden');
    panelToggle.textContent = 'Hide panel';

    document.getElementById('panel-title').textContent = data.label || data.id;

    const badge = document.getElementById('panel-type-badge');
    badge.textContent  = TYPE_LABELS[type] || type;
    badge.style.background = NODE_COLOUR[type] || '#90a4ae';
    badge.id = 'panel-type-badge';
    badge.className = '';
    badge.style.cssText = `display:inline-block;padding:2px 8px;border-radius:10px;
      font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;
      margin-bottom:12px;color:#fff;background:${{NODE_COLOUR[type] || '#90a4ae'}}`;

    const detailDiv = document.getElementById('panel-details');
    detailDiv.innerHTML = '';
    Object.entries(detail).forEach(([k, v]) => {{
      if (!v || v === '—') return;
      const row = document.createElement('div');
      row.className = 'detail-row';
      const isMono = ['MAC','IP','VLAN(s)','LAG group'].includes(k);
      row.innerHTML = `<span class="detail-key">${{_escHtml(k)}}</span>
                       <span class="detail-val${{isMono ? ' mono' : ''}}">${{_escHtml(String(v))}}</span>`;
      detailDiv.appendChild(row);
    }});
  }});

  // Click on background -> deselect
  cy.on('tap', evt => {{
    if (evt.target === cy) {{
      cy.elements().removeClass('highlighted');
    }}
  }});

  // ---- Helpers ----
  function _escHtml(s) {{
    return String(s)
      .replace(/&/g,'&amp;').replace(/</g,'&lt;')
      .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }}

}})();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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
    # Port-channels themselves
    if iface.name.startswith('Po'):
        return 'lag'
    return 'access'


def _prefix(mask: str) -> str:
    if not mask:
        return '?'
    try:
        return str(sum(bin(int(o)).count('1') for o in mask.split('.')))
    except Exception:
        return mask


def _short_hostname(name: str) -> str:
    """Strip domain suffix for display: core-sw01.example.com -> core-sw01"""
    return name.split('.')[0] if '.' in name else name


def _esc(text: str) -> str:
    return (str(text)
            .replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))
