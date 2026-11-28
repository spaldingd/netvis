"""
renderers/mermaid_renderer.py

Renders a Device as a Mermaid mindmap diagram.

The output is a Markdown file (.md) containing a ```mermaid fence.
It renders natively in:
  - GitHub / GitLab (push the .md file, view in browser)
  - Obsidian (with the Mermaid plugin, which ships by default)
  - VS Code (with the Markdown Preview Mermaid Support extension)
  - Notion  (paste into a /code block, set language to mermaid)
  - Any site running mermaid.js

Also outputs a standalone .html file that renders the diagram in any
browser with no server or install required.

Mermaid mindmap shape reference used here:
  root((text))    circle       -- the switch
  [text]          rectangle    -- interface nodes
  (text)          rounded box  -- neighbour nodes
  ))text((        bang/cloud   -- unused ports (distinct visual)

Mermaid mindmap limitations to be aware of:
  - No edge labels (connections are implicit by indentation)
  - No per-node colours without theme overrides
  - Node text must not contain certain special characters unescaped
  - Long lines can cause parse errors -- text is truncated defensively
"""

import os
from models.device import Device, PortStatus, PortMode


# Mermaid mindmap indent unit
_INDENT = '    '


def render(device: Device, output_dir: str) -> dict:
    os.makedirs(output_dir, exist_ok=True)

    mermaid_src = _build_mermaid(device)

    md_path   = os.path.join(output_dir, f'{device.hostname}_mindmap.md')
    html_path = os.path.join(output_dir, f'{device.hostname}_mindmap.html')

    # Markdown file (for GitHub, Obsidian, etc.)
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(_build_markdown(device, mermaid_src))

    # Standalone HTML (opens in any browser, no install)
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(_build_html(device, mermaid_src))

    return {'md': md_path, 'html': html_path}


# ---------------------------------------------------------------------------
# Mermaid source builder
# ---------------------------------------------------------------------------

def _build_mermaid(device: Device) -> str:
    lines = []
    lines.append('mindmap')

    # Root: the switch
    lines.append(f'{_INDENT}root(({_ms(device.hostname)}))')

    physical = device.physical_interfaces()

    # --- Group interfaces into categories for cleaner layout ---
    connected_trunk  = [i for i in physical if i.status == PortStatus.CONNECTED and i.mode in (PortMode.TRUNK, 'trunk')]
    connected_access = [i for i in physical if i.status == PortStatus.CONNECTED and i.mode not in (PortMode.TRUNK, 'trunk', PortMode.ROUTED, 'routed')]
    connected_routed = [i for i in physical if i.status == PortStatus.CONNECTED and i.mode in (PortMode.ROUTED, 'routed')]
    disconnected     = [i for i in physical if i.status != PortStatus.CONNECTED]

    def emit_iface(iface, depth=2):
        pad = _INDENT * depth
        lines.append(f'{pad}{_iface_node(iface)}')

        # Neighbour hangs off the interface node
        if iface.neighbor and iface.neighbor.device_name:
            nb  = iface.neighbor
            nb_pad = _INDENT * (depth + 1)
            nb_lines = _neighbor_node_lines(nb)
            for nl in nb_lines:
                lines.append(f'{nb_pad}{nl}')

    # Trunk uplinks group
    if connected_trunk:
        lines.append(f'{_INDENT * 2}[Trunk / Uplinks]')
        for iface in connected_trunk:
            emit_iface(iface, depth=3)

    # Access ports group
    if connected_access:
        lines.append(f'{_INDENT * 2}[Access Ports]')
        for iface in connected_access:
            emit_iface(iface, depth=3)

    # Routed interfaces group
    if connected_routed:
        lines.append(f'{_INDENT * 2}[Routed Interfaces]')
        for iface in connected_routed:
            emit_iface(iface, depth=3)

    # Unused / down ports — collapsed into a single group node
    if disconnected:
        lines.append(f'{_INDENT * 2}[Unused / Down - {len(disconnected)} ports]')
        for iface in disconnected:
            pad = _INDENT * 3
            badge = _status_short(iface)
            lines.append(f'{pad})){_ms(iface.short_name())} {badge}((')

    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# Node formatters
# ---------------------------------------------------------------------------

def _iface_node(iface) -> str:
    """
    Mermaid node for a single interface.
    Uses rectangular [text] shape.
    Text is multi-token but Mermaid mindmap doesn't support true multi-line
    in a node -- we use spaces and abbreviations to fit detail on one line.
    """
    parts = [iface.short_name()]

    if iface.description:
        desc = iface.description
        if len(desc) > 20:
            desc = desc[:19] + '...'
        parts.append(desc)

    detail = _mode_detail(iface)
    if detail:
        parts.append(detail)

    if iface.vrf:
        parts.append(f'vrf:{iface.vrf}')

    text = '  '.join(parts)
    return f'[{_ms(text)}]'


def _neighbor_node_lines(nb) -> list:
    """
    Mermaid node(s) for a neighbour. Uses rounded (text) shape.
    Returns a list of lines (just one node line in practice).
    """
    parts = [nb.device_name or 'Unknown']
    if nb.remote_port:
        parts.append(nb.remote_port)
    if nb.ip_address:
        parts.append(nb.ip_address)
    if nb.platform:
        plat = nb.platform
        if len(plat) > 20:
            plat = plat[:19] + '...'
        parts.append(plat)
    text = '  '.join(parts)
    return [f'({_ms(text)})']


def _mode_detail(iface) -> str:
    mode = iface.mode or ''
    if mode in (PortMode.TRUNK, 'trunk'):
        vlans = iface.raw_allowed_vlans or 'all'
        if len(vlans) > 15:
            vlans = vlans[:14] + '...'
        return f'trunk:{vlans}'
    if mode in (PortMode.ACCESS, 'access') and iface.access_vlan:
        return f'vlan:{iface.access_vlan}'
    if mode in (PortMode.ROUTED, 'routed') and iface.ip_address:
        prefix = _prefix(iface.ip_mask)
        return f'{iface.ip_address}/{prefix}'
    if mode == PortMode.PORTCHANNEL_MEMBER:
        return f'Po{iface.portchannel_group or "?"} member'
    return ''


def _status_short(iface) -> str:
    return {
        PortStatus.NOT_CONNECTED: '[down]',
        PortStatus.DISABLED:      '[admin-down]',
        PortStatus.ERR_DISABLED:  '[err-disabled]',
        'notconnect':             '[down]',
        'disabled':               '[admin-down]',
    }.get(iface.status, '')


# ---------------------------------------------------------------------------
# Output wrappers
# ---------------------------------------------------------------------------

def _build_markdown(device: Device, mermaid_src: str) -> str:
    """Wrap the Mermaid source in a full Markdown document."""
    physical = device.physical_interfaces()
    connected = sum(1 for i in physical if i.status == PortStatus.CONNECTED)
    neighbours = sum(1 for i in physical if i.neighbor)

    return f"""# {device.hostname} -- Interface Map

| | |
|---|---|
| **Total physical interfaces** | {len(physical)} |
| **Connected** | {connected} |
| **Neighbours discovered** | {neighbours} |
| **Source file** | `{device.source_file}` |

```mermaid
{mermaid_src}
```

> Generated by netvis. Renders in GitHub, GitLab, Obsidian, and any Mermaid-aware viewer.
"""


def _build_html(device: Device, mermaid_src: str) -> str:
    """
    Standalone HTML file. Loads mermaid.js from CDN and renders the diagram
    in-browser. No server or install required -- just open the file.
    """
    # Escape for embedding inside a JS string / HTML
    escaped = mermaid_src.replace('\\', '\\\\').replace('`', '\\`').replace('$', '\\$')

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{_esc_html(device.hostname)} -- Interface Map</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}

    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      background: #f0f2f5;
      color: #1a1a2e;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }}

    header {{
      background: #1a3a5c;
      color: #fff;
      padding: 14px 24px;
      display: flex;
      align-items: center;
      gap: 14px;
      box-shadow: 0 2px 6px rgba(0,0,0,0.3);
    }}
    header h1 {{
      font-size: 1.1rem;
      font-weight: 600;
      letter-spacing: 0.02em;
    }}
    header .badge {{
      background: rgba(255,255,255,0.15);
      border-radius: 4px;
      padding: 2px 8px;
      font-size: 0.78rem;
    }}

    .stats {{
      display: flex;
      gap: 10px;
      padding: 10px 24px;
      background: #fff;
      border-bottom: 1px solid #e0e0e0;
      flex-wrap: wrap;
    }}
    .stat {{
      background: #f5f5f5;
      border-radius: 6px;
      padding: 4px 12px;
      font-size: 0.8rem;
      color: #555;
    }}
    .stat strong {{ color: #1a3a5c; }}

    .diagram-container {{
      flex: 1;
      display: flex;
      align-items: flex-start;
      justify-content: center;
      padding: 24px;
      overflow: auto;
    }}

    .mermaid {{
      background: #fff;
      border-radius: 10px;
      box-shadow: 0 2px 12px rgba(0,0,0,0.08);
      padding: 24px;
      max-width: 100%;
      overflow: auto;
    }}

    .source-toggle {{
      text-align: center;
      padding: 8px;
      font-size: 0.78rem;
    }}
    .source-toggle a {{
      color: #1565c0;
      cursor: pointer;
      text-decoration: underline;
    }}
    pre.source {{
      display: none;
      margin: 0 24px 24px;
      background: #263238;
      color: #cfd8dc;
      padding: 16px;
      border-radius: 8px;
      font-size: 0.78rem;
      overflow: auto;
      white-space: pre;
    }}

    footer {{
      text-align: center;
      padding: 8px;
      font-size: 0.72rem;
      color: #9e9e9e;
      border-top: 1px solid #e0e0e0;
    }}
  </style>
</head>
<body>

<header>
  <h1>{_esc_html(device.hostname)}</h1>
  <span class="badge">Interface Map</span>
  <span class="badge">{_esc_html(device.source_file)}</span>
</header>

<div class="stats">
  <div class="stat">Physical ports: <strong>{len(device.physical_interfaces())}</strong></div>
  <div class="stat">Connected: <strong>{sum(1 for i in device.physical_interfaces() if i.status == PortStatus.CONNECTED)}</strong></div>
  <div class="stat">Neighbours: <strong>{sum(1 for i in device.physical_interfaces() if i.neighbor)}</strong></div>
</div>

<div class="diagram-container">
  <div class="mermaid" id="diagram">
{mermaid_src}
  </div>
</div>

<div class="source-toggle">
  <a onclick="toggleSource()">Show / hide Mermaid source</a>
</div>
<pre class="source" id="src">{_esc_html(mermaid_src)}</pre>

<footer>Generated by netvis &nbsp;|&nbsp; Mermaid mindmap</footer>

<script type="module">
  import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.esm.min.mjs';
  mermaid.initialize({{
    startOnLoad: true,
    theme: 'base',
    themeVariables: {{
      primaryColor:       '#bbdefb',
      primaryTextColor:   '#1a1a2e',
      primaryBorderColor: '#90caf9',
      lineColor:          '#607d8b',
      secondaryColor:     '#e8f5e9',
      tertiaryColor:      '#fff9c4',
      background:         '#ffffff',
      mainBkg:            '#1a3a5c',
      nodeBkg:            '#bbdefb',
    }}
  }});
</script>

<script>
  function toggleSource() {{
    var el = document.getElementById('src');
    el.style.display = el.style.display === 'block' ? 'none' : 'block';
  }}
</script>

</body>
</html>
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ms(text: str) -> str:
    """
    Sanitise text for Mermaid mindmap node labels.
    Mermaid is sensitive to parentheses, brackets, quotes, and backticks
    inside node text -- replace or strip them.
    """
    return (str(text)
            .replace('(', '[').replace(')', ']')
            .replace('"', "'")
            .replace('`', "'")
            .replace('\n', ' ')
            .strip())


def _esc_html(text: str) -> str:
    return (str(text)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;'))


def _prefix(mask: str) -> str:
    if not mask:
        return '?'
    try:
        return str(sum(bin(int(o)).count('1') for o in mask.split('.')))
    except Exception:
        return mask
