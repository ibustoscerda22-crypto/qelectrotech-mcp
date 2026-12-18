"""Vista previa SVG aproximada de un folio QElectroTech.

Dibuja el marco con su rejilla, los símbolos a partir de sus primitivas
(line, rect, ellipse, circle, polygon, arc, text, terminal) y los conductores
como trazos ortogonales. No es idéntico al render de QElectroTech (que recalcula
el recorrido de los conductores), pero sirve para revisar el esquema en la nube.
"""

from __future__ import annotations

import math
from xml.sax.saxutils import escape

from lxml import etree

from .project import HEADER, QetProject, first_column, rotate

COLORS = {
    "black": "#000", "white": "#fff", "red": "#d00", "green": "#080", "blue": "#00c", "gray": "#888",
    "brown": "#8b4513", "yellow": "#cc0", "cyan": "#0aa", "magenta": "#c0c", "lightgray": "#ccc",
    "orange": "#f80", "purple": "#808", "none": "none",
}
WIRE_COLORS = {"BK": "#000", "BN": "#8b4513", "RD": "#d00", "OG": "#f80", "YE": "#cc0", "GN": "#080",
               "BU": "#00c", "VT": "#808", "GY": "#888", "WH": "#999", "PK": "#e6a", "GNYE": "#6a0"}


def _style(style: str) -> dict:
    s = dict(kv.split(":", 1) for kv in style.split(";") if ":" in kv)
    stroke = COLORS.get(s.get("color", "black"), s.get("color", "#000"))
    fill = s.get("filling", "none")
    fill = "#ddd" if fill.startswith(("hor", "ver", "bdiag", "fdiag")) else COLORS.get(fill, fill)
    width = {"thin": 0.5, "normal": 1, "hight": 2, "eleve": 2}.get(s.get("line-weight", "normal"), 1)
    if s.get("line-weight") == "none":
        stroke = "none"
    dash = {"dashed": "4,2", "dotted": "1,2", "dashdotted": "4,2,1,2"}.get(s.get("line-style", "normal"))
    out = f'stroke="{stroke}" stroke-width="{width}" fill="{fill}"'
    if dash:
        out += f' stroke-dasharray="{dash}"'
    return out


def _f(el: etree._Element, k: str, d: float = 0.0) -> float:
    try:
        return float(el.get(k, d))
    except ValueError:
        return d


def _font_size(el: etree._Element, default: float = 9) -> float:
    if el.get("size"):
        return _f(el, "size", default)
    font = el.get("font", "")
    parts = font.split(",")
    if len(parts) > 1:
        try:
            return float(parts[1])
        except ValueError:
            pass
    return default


def _arc_path(x: float, y: float, w: float, h: float, start: float, angle: float) -> str:
    rx, ry = w / 2, h / 2
    cx, cy = x + rx, y + ry
    if abs(angle) >= 360:
        return f"M{cx - rx},{cy} a{rx},{ry} 0 1,0 {2 * rx},0 a{rx},{ry} 0 1,0 {-2 * rx},0"
    a0, a1 = math.radians(start), math.radians(start + angle)
    x0, y0 = cx + rx * math.cos(a0), cy - ry * math.sin(a0)
    x1, y1 = cx + rx * math.cos(a1), cy - ry * math.sin(a1)
    large = 1 if abs(angle) > 180 else 0
    sweep = 0 if angle > 0 else 1
    return f"M{x0:.2f},{y0:.2f} A{rx},{ry} 0 {large},{sweep} {x1:.2f},{y1:.2f}"


def render_definition(definition: etree._Element, label: str = "", label_pos: tuple[float, float] | None = None) -> list[str]:
    out: list[str] = []
    desc = definition.find("description")
    if desc is None:
        return out
    for p in desc:
        if not isinstance(p.tag, str):
            continue
        st = _style(p.get("style", ""))
        tag = p.tag
        if tag == "line":
            out.append(f'<line x1="{_f(p,"x1")}" y1="{_f(p,"y1")}" x2="{_f(p,"x2")}" y2="{_f(p,"y2")}" {st}/>')
        elif tag == "rect":
            out.append(f'<rect x="{_f(p,"x")}" y="{_f(p,"y")}" width="{_f(p,"width")}" height="{_f(p,"height")}" '
                       f'rx="{_f(p,"rx")}" ry="{_f(p,"ry")}" {st}/>')
        elif tag == "ellipse":
            w, h = _f(p, "width"), _f(p, "height")
            out.append(f'<ellipse cx="{_f(p,"x") + w / 2}" cy="{_f(p,"y") + h / 2}" rx="{w / 2}" ry="{h / 2}" {st}/>')
        elif tag == "circle":
            d = _f(p, "diameter")
            out.append(f'<circle cx="{_f(p,"x") + d / 2}" cy="{_f(p,"y") + d / 2}" r="{d / 2}" {st}/>')
        elif tag == "polygon":
            pts, i = [], 1
            while p.get(f"x{i}") is not None:
                pts.append(f'{_f(p, f"x{i}")},{_f(p, f"y{i}")}')
                i += 1
            kind = "polyline" if p.get("closed") == "false" else "polygon"
            out.append(f'<{kind} points="{" ".join(pts)}" {st}/>')
        elif tag == "arc":
            path = _arc_path(_f(p, "x"), _f(p, "y"), _f(p, "width"), _f(p, "height"), _f(p, "start"), _f(p, "angle"))
            arc_style = st.split(' fill="')[0] + ' fill="none"'
            out.append(f'<path d="{path}" {arc_style}/>')
        elif tag == "text":
            col = COLORS.get(p.get("color", "black"), p.get("color", "#000"))
            rot = _f(p, "rotation")
            tr = f' transform="rotate({rot} {_f(p,"x")} {_f(p,"y")})"' if rot else ""
            out.append(f'<text x="{_f(p,"x")}" y="{_f(p,"y")}" font-size="{_font_size(p)}" fill="{col}"{tr}>'
                       f'{escape(p.get("text", ""))}</text>')
        elif tag == "terminal":
            x, y = _f(p, "x"), _f(p, "y")
            o = p.get("orientation", "n")
            dx, dy = {"n": (0, 4), "s": (0, -4), "e": (-4, 0), "w": (4, 0)}.get(o, (0, 0))
            out.append(f'<line x1="{x}" y1="{y}" x2="{x + dx}" y2="{y + dy}" stroke="#00c" stroke-width="0.6"/>')
            if p.get("name"):
                out.append(f'<text x="{x + 2}" y="{y - 1}" font-size="5" fill="#00c">{escape(p.get("name"))}</text>')
    return out


def _route(p1, o1, p2, o2, stub: float = 10) -> list[tuple[float, float]]:
    vec = {"n": (0, -1), "s": (0, 1), "e": (1, 0), "w": (-1, 0)}
    a = (p1[0] + vec[o1][0] * stub, p1[1] + vec[o1][1] * stub)
    b = (p2[0] + vec[o2][0] * stub, p2[1] + vec[o2][1] * stub)
    if o1 in "ns":  # sale en vertical
        if o2 in "ew":
            pts = [p1, a, (a[0], b[1])]
        else:
            my = (a[1] + b[1]) / 2
            pts = [p1, a, (a[0], my), (b[0], my)]
    else:  # sale en horizontal
        if o2 in "ns":
            pts = [p1, a, (b[0], a[1])]
        else:
            mx = (a[0] + b[0]) / 2
            pts = [p1, a, (mx, a[1]), (mx, b[1])]
    return pts + [b, p2]


def render_folio_svg(project: QetProject, diagram: etree._Element, lang: str = "es") -> str:
    g = project.grid(diagram)
    W = HEADER + g["cols"] * g["colsize"]
    H = HEADER + g["rows"] * g["rowsize"]
    TB = 50
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-10 -10 {W + 20} {H + TB + 20}" '
             f'width="{(W + 20) * 1.2:.0f}" height="{(H + TB + 20) * 1.2:.0f}" font-family="Liberation Sans, Arial, sans-serif">',
             f'<rect x="-10" y="-10" width="{W + 20}" height="{H + TB + 20}" fill="#fff"/>']
    # Marco y rejilla
    parts.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="none" stroke="#000" stroke-width="1"/>')
    for c in range(g["cols"]):
        x = HEADER + c * g["colsize"]
        parts.append(f'<line x1="{x}" y1="0" x2="{x}" y2="{HEADER}" stroke="#000" stroke-width="0.5"/>')
        parts.append(f'<text x="{x + g["colsize"] / 2}" y="14" font-size="9" text-anchor="middle">{c + first_column()}</text>')
    for r in range(g["rows"]):
        y = HEADER + r * g["rowsize"]
        parts.append(f'<line x1="0" y1="{y}" x2="{HEADER}" y2="{y}" stroke="#000" stroke-width="0.5"/>')
        parts.append(f'<text x="10" y="{y + g["rowsize"] / 2 + 3}" font-size="9" text-anchor="middle">{chr(65 + r % 26)}</text>')
    parts.append(f'<line x1="{HEADER}" y1="0" x2="{HEADER}" y2="{H}" stroke="#000" stroke-width="0.5"/>')
    parts.append(f'<line x1="0" y1="{HEADER}" x2="{W}" y2="{HEADER}" stroke="#000" stroke-width="0.5"/>')
    # Cajetín simple
    n, total = project.folio_number(diagram), len(project.folios)
    parts.append(f'<rect x="0" y="{H}" width="{W}" height="{TB}" fill="none" stroke="#000"/>')
    cells = [("Título", diagram.get("title", "")), ("Proyecto", project.root.get("title", "")),
             ("Autor", diagram.get("author", "")), ("Fecha", diagram.get("date", "").replace("null", "")),
             ("Instalación", diagram.get("plant", "")), ("Ubicación", diagram.get("locmach", "")),
             ("Folio", f"{n}/{total}")]
    cw = W / len(cells)
    for i, (k, v) in enumerate(cells):
        x = i * cw
        parts.append(f'<line x1="{x}" y1="{H}" x2="{x}" y2="{H + TB}" stroke="#000" stroke-width="0.5"/>')
        parts.append(f'<text x="{x + 4}" y="{H + 12}" font-size="7" fill="#555">{escape(k)}</text>')
        parts.append(f'<text x="{x + 4}" y="{H + 32}" font-size="10">{escape(v)}</text>')

    # Formas de dibujo (líneas y rectángulos de tablas, recuadros)
    for sh in diagram.iterfind("shapes/shape"):
        pen = sh.find("pen")
        w = _f(pen, "widthF", 1) if pen is not None else 1
        x1, y1, x2, y2 = (_f(sh, k) for k in ("x1", "y1", "x2", "y2"))
        if sh.get("type") == "Rectangle":
            parts.append(f'<rect x="{min(x1, x2)}" y="{min(y1, y2)}" width="{abs(x2 - x1)}" height="{abs(y2 - y1)}" '
                         f'fill="none" stroke="#000" stroke-width="{max(w, 0.3)}"/>')
        elif sh.get("type") == "Line":
            parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#000" stroke-width="{max(w, 0.3)}"/>')

    # Conductores (debajo de los símbolos)
    idx = project._end_index(diagram)
    for c in diagram.iterfind("conductors/conductor"):
        a, b = project.describe_ends(diagram, c, idx)
        if "x" not in a or "x" not in b:
            continue
        segs = c.findall("segment")
        if segs:  # recorrido guardado por QElectroTech
            pts = [(a["x"], a["y"])]
            for sg in segs:
                L = _f(sg, "length")
                px, py = pts[-1]
                pts.append((px + L, py) if sg.get("orientation") == "horizontal" else (px, py + L))
            if abs(pts[-1][0] - b["x"]) + abs(pts[-1][1] - b["y"]) > 1:
                pts.append((b["x"], b["y"]))
        else:
            pts = _route((a["x"], a["y"]), a["orientation"], (b["x"], b["y"]), b["orientation"])
        col = c.get("color") or WIRE_COLORS.get((c.get("conductor_color") or "").upper().replace("-", "").replace("/", ""), "#000")
        poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        parts.append(f'<polyline points="{poly}" fill="none" stroke="{col}" stroke-width="1"/>')
        if c.get("bicolor") == "true":
            parts.append(f'<polyline points="{poly}" fill="none" stroke="{c.get("color2", "#ff0")}" '
                         f'stroke-width="1" stroke-dasharray="4 4"/>')
        label = c.get("num", "")
        if label and label != "_":
            (x0, y0), (x1, y1) = max(zip(pts, pts[1:]), key=lambda s: abs(s[0][0] - s[1][0]) + abs(s[0][1] - s[1][1]))
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            vertical = abs(x0 - x1) < abs(y0 - y1)
            tr = f' transform="rotate(-90 {mx + 3} {my})"' if vertical else ""
            parts.append(f'<text x="{mx + (3 if vertical else 0)}" y="{my - 2}" font-size="6" fill="#444" '
                         f'text-anchor="middle"{tr}>{escape(label)}</text>')

    # Símbolos
    for el in diagram.iterfind("elements/element"):
        defn = project.definition_of(el)
        x, y = float(el.get("x", 0)), float(el.get("y", 0))
        ori = int(el.get("orientation", "0") or 0)
        parts.append(f'<g transform="translate({x} {y}) rotate({90 * ori})">')
        if defn is not None:
            parts.extend(render_definition(defn))
        else:
            parts.append('<rect x="-10" y="-10" width="20" height="20" fill="none" stroke="red"/>')
        parts.append("</g>")
        info = project.element_info(el)
        link = el.find("links_uuids/link_uuid")
        if link is not None and defn is not None and defn.get("link_type") in ("next_report", "previous_report"):
            other = project.element_by_uuid(link.get("uuid"))
            if other is not None:  # QElectroTech recalcula este texto al abrir el proyecto
                info = {**info, "label": project.report_label(*other)}
        drawn_label = False
        for dt in el.iterfind("dynamic_texts/dynamic_elmt_text"):
            src = dt.get("text_from", "UserText")
            key = dt.findtext("info_name") or ""
            if src == "ElementInfo":
                text = info.get(key) if info.get(key) is not None and (key == "label" and link is not None) \
                    else (info.get(key) or (dt.findtext("text") or ""))
            elif src == "CompositeText":
                text = dt.findtext("text") or ""
            else:
                text = dt.findtext("text") or ""
            if not text.strip():
                continue
            drawn_label |= key == "label"
            lx, ly = rotate(_f(dt, "x"), _f(dt, "y"), ori)
            size = _font_size(dt)
            rot = _f(dt, "rotation") + 90 * ori
            rot = rot % 360
            tx, ty = x + lx, y + ly + size
            tr = f' transform="rotate({rot} {x + lx} {y + ly})"' if rot else ""
            weight = ' font-weight="bold"' if key == "label" else ""
            frame = dt.get("frame") == "true"
            for k, line in enumerate(text.splitlines() or [text]):
                parts.append(f'<text x="{tx + (2 if frame else 0)}" y="{ty + k * size * 1.2}" font-size="{size}"{weight}{tr}>'
                             f'{escape(line)}</text>')
            if frame:
                w = max(len(l) for l in text.splitlines() or [text]) * size * 0.6 + 4
                h = size * 1.3 * len(text.splitlines() or [text])
                parts.append(f'<rect x="{x + lx}" y="{y + ly + 1}" width="{w}" height="{h}" rx="3" fill="none" '
                             f'stroke="#000" stroke-width="0.6"{tr}/>')
        label = project.element_label(el)
        if label and not drawn_label:
            w = _f(defn, "width", 20) if defn is not None else 20
            hx = _f(defn, "hotspot_x", 10) if defn is not None else 10
            hy = _f(defn, "hotspot_y", 10) if defn is not None else 10
            lx, ly = rotate(w - hx + 4, -hy + 8, ori)
            parts.append(f'<text x="{x + lx}" y="{y + ly}" font-size="9" font-weight="bold">{escape(label)}</text>')

    # Textos sueltos del folio (títulos, notas); pueden venir en HTML enriquecido
    import re as _re
    from html import unescape as _unescape
    for inp in diagram.iterfind("inputs/input"):
        raw = inp.get("text", "")
        if "<html" in raw or "<p" in raw:
            raw = _re.sub(r"<style.*?</style>", "", raw, flags=_re.S)
            raw = _re.sub(r"<br\s*/?>|</p>", "\n", raw)
            raw = _unescape(_re.sub(r"<[^>]+>", "", raw))
        lines = [l.strip() for l in raw.strip().splitlines() if l.strip()]
        if not lines:
            continue
        size = _font_size(inp, 9)
        ix, iy, rot = _f(inp, "x"), _f(inp, "y"), _f(inp, "rotation")
        tr = f' transform="rotate({rot} {ix} {iy})"' if rot else ""
        font = (inp.get("font") or "").split(",")
        bold = ' font-weight="bold"' if len(font) > 4 and font[4].isdigit() and int(font[4]) > 50 else ""
        for k, line in enumerate(lines):
            parts.append(f'<text x="{ix}" y="{iy + size + k * size * 1.25}" font-size="{size}"{bold}{tr}>'
                         f'{escape(line)}</text>')
    parts.append("</svg>")
    return "\n".join(parts)
