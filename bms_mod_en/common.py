
from __future__ import annotations
import re

def extract_styles_and_body(html: str):
    """Return (styles:list[str], body_html:str)."""
    styles = re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S|re.I)
    m = re.search(r"<body[^>]*>(.*?)</body>", html, flags=re.S|re.I)
    body = m.group(1).strip() if m else html
    return styles, body

def merge_css(css_list):
    # naive concat with simple de-dup by stripping spaces
    seen = set()
    merged = []
    for css in css_list:
        key = re.sub(r"\s+", " ", css).strip()
        if key and key not in seen:
            seen.add(key); merged.append(css)
    return "\n\n".join(merged)


def cell_color(cell_id, palette: str = "tab20"):
    """Deterministic color for a cell id so plots stay consistent."""
    try:
        idx = int(cell_id) - 1
    except Exception:
        idx = hash(str(cell_id)) if cell_id is not None else 0
    try:
        import matplotlib.pyplot as plt
    except Exception:
        return "#1f77b4"
    cmap = plt.get_cmap(palette, 20)
    return cmap(idx % cmap.N)


def cell_color(cell_id, palette: str = "tab20"):
    """Deterministic color for a cell id so colors stay consistent across plots."""
    try:
        idx = int(cell_id) - 1
    except Exception:
        idx = hash(str(cell_id)) if cell_id is not None else 0
    try:
        import matplotlib.pyplot as plt
    except Exception:
        return "#1f77b4"
    cmap = plt.get_cmap(palette, 20)
    return cmap(idx % cmap.N)
