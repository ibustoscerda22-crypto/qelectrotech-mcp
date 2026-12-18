"""Lectura y escritura de proyectos QElectroTech (.qet).

Un .qet es XML: <project> con <newdiagrams> (valores por defecto), uno o más
<diagram> (folios) y una <collection> con las definiciones de los símbolos
usados (embed://import/...). Este módulo genera XML que QElectroTech abre
directamente: los conductores enlazan bornes por UUID de elemento y de borne y
QElectroTech traza su recorrido al abrir el proyecto.
"""

from __future__ import annotations

import copy
import math
import os
import csv
import io
import re
import uuid as uuidlib
from datetime import date
from pathlib import Path

from lxml import etree

from .errors import QetError
from .library import ORIENTATION_TO_INT, ElementLibrary, parse_terminals, pick_name, read_names

QET_VERSION = "0.90"  # versiones antiguas comparan como número: "0.100" se leería como 0.1
TERMINAL_SIZE = 4  # Terminal::terminalSize en QElectroTech
MCP_PREFIX = "mcp/"  # símbolos propios del MCP
SYMBOLS_DIR = Path(__file__).parent / "simbolos"
HEADER = 20  # alto/ancho de las cabeceras de filas y columnas del marco


def first_column() -> int:
    """Número de la primera columna: 0 como en QElectroTech 0.9 (y los planos PAT), 1 en versiones nuevas."""
    return 0 if os.environ.get("QET_COLUMNS_FROM_ZERO", "1").lower() in ("1", "true", "yes", "si", "sí") else 1

ELEMENT_INFO_KEYS = (
    "label",
    "comment",
    "description",
    "designation",
    "manufacturer",
    "manufacturer_reference",
    "supplier",
    "quantity",
    "unity",
    "location",
    "function",
    "auxiliary1",
)

CONDUCTOR_DEFAULTS = {
    "bicolor": "false",
    "bus": "",
    "cable": "",
    "color2": "#000000",
    "condsize": "1",
    "conductor_color": "",
    "conductor_section": "",
    "dash-size": "1",
    "displaytext": "1",
    "formula": "",
    "function": "",
    "horizontal-alignment": "AlignBottom",
    "horizrotatetext": "0",
    "num": "",
    "numsize": "7",
    "onetextperfolio": "0",
    "tension_protocol": "",
    "text_color": "#000000",
    "type": "multi",
    "vertical-alignment": "AlignRight",
    "vertirotatetext": "270",
    "freezeLabel": "false",
}


def new_uuid() -> str:
    return "{" + str(uuidlib.uuid4()) + "}"


def det_uuid(*parts: str) -> str:
    return "{" + str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, "qet-mcp:" + ":".join(parts))) + "}"


def _sub(parent: etree._Element, tag: str, attrib: dict | None = None, text: str | None = None) -> etree._Element:
    el = etree.SubElement(parent, tag, {k: str(v) for k, v in (attrib or {}).items()})
    if text is not None:
        el.text = text
    return el


def rotate(x: float, y: float, orientation: int) -> tuple[float, float]:
    """Rotación horaria de 90° * orientation (eje Y hacia abajo, como Qt)."""
    for _ in range(orientation % 4):
        x, y = -y, x
    return x, y


def row_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


class QetProject:
    def __init__(self, path: Path, root: etree._Element):
        self.path = path
        self.root = root

    # ============================================================ creación/IO
    @classmethod
    def new(cls, path: Path, title: str, author: str = "", cols: int = 17, rows: int = 8,
            colsize: int = 60, rowsize: int = 80) -> "QetProject":
        root = etree.Element("project", title=title, version=QET_VERSION, uuid=new_uuid())
        props = _sub(root, "properties")
        _sub(props, "property", {"name": "saveddate", "show": "1"}, date.today().strftime("%d/%m/%Y"))
        nd = _sub(root, "newdiagrams")
        _sub(nd, "border", {"cols": cols, "colsize": colsize, "displaycols": "true",
                            "displayrows": "true", "rows": rows, "rowsize": rowsize})
        _sub(nd, "inset", {"author": author, "auto_page_num": "", "date": "null", "displayAt": "bottom",
                           "filename": "", "folio": "%id/%total", "indexrev": "", "locmach": "",
                           "plant": "", "title": "", "version": QET_VERSION})
        _sub(nd, "conductors", {**CONDUCTOR_DEFAULTS, "num": "_"})
        _sub(nd, "report", {"label": "%f-%l%c"})
        _sub(nd, "xrefs")
        _sub(nd, "conductors_autonums", {"auto_break_conductors": "false", "current_autonum": "",
                                         "freeze_new_conductors": "false"})
        _sub(nd, "folio_autonums")
        _sub(nd, "element_autonums", {"current_autonum": "", "freeze_new_elements": "false"})
        coll = _sub(root, "collection")
        cat = _sub(coll, "category", {"name": "import"})
        names = _sub(cat, "names")
        for lang, text in (("es", "Elementos importados"), ("en", "Imported elements"), ("fr", "Éléments importés")):
            _sub(names, "name", {"lang": lang}, text)
        return cls(path, root)

    @classmethod
    def load(cls, path: Path) -> "QetProject":
        if not path.is_file():
            raise QetError(f"No existe el proyecto {path.name}")
        parser = etree.XMLParser(remove_blank_text=True, huge_tree=True)
        root = etree.parse(str(path), parser).getroot()
        if root.tag != "project":
            raise QetError(f"{path.name} no es un proyecto QElectroTech")
        return cls(path, root)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = etree.tostring(self.root, pretty_print=True, encoding="unicode")
        tmp = self.path.with_suffix(".qet.tmp")
        tmp.write_text(data, "utf-8")
        tmp.replace(self.path)

    # ================================================================ folios
    @property
    def folios(self) -> list[etree._Element]:
        return sorted(self.root.findall("diagram"), key=lambda d: int(d.get("order", "0") or 0))

    def folio(self, ref: int | str | None) -> etree._Element:
        folios = self.folios
        if not folios:
            raise QetError("El proyecto no tiene folios. Usa add_folio primero.")
        if ref in (None, ""):
            if len(folios) == 1:
                return folios[0]
            raise QetError("Indica el folio (número desde 1 o título).")
        if isinstance(ref, int) or str(ref).isdigit():
            i = int(ref)
            if not 1 <= i <= len(folios):
                raise QetError(f"Folio {i} fuera de rango (1-{len(folios)})")
            return folios[i - 1]
        for d in folios:
            if d.get("title", "").lower() == str(ref).lower():
                return d
        raise QetError(f"No hay ningún folio titulado '{ref}'")

    def folio_number(self, diagram: etree._Element) -> int:
        return self.folios.index(diagram) + 1

    def add_folio(self, title: str = "", plant: str = "", location: str = "", author: str | None = None,
                  indexrev: str = "", date_str: str = "") -> etree._Element:
        nd = self.root.find("newdiagrams")
        border = nd.find("border") if nd is not None else None
        inset = nd.find("inset") if nd is not None else None
        b = dict(border.attrib) if border is not None else {}
        cols, rows = int(b.get("cols", 17)), int(b.get("rows", 8))
        colsize, rowsize = int(b.get("colsize", 60)), int(b.get("rowsize", 80))
        last = self.folios[-1] if self.folios else None
        if last is not None:  # mismo marco y cajetín que el resto del proyecto
            cols, rows = int(last.get("cols", cols)), int(last.get("rows", rows))
            colsize, rowsize = int(float(last.get("colsize", colsize))), int(float(last.get("rowsize", rowsize)))
        order = max([int(d.get("order", 0) or 0) for d in self.root.findall("diagram")] + [0]) + 1
        dval = "null"
        if date_str:
            dval = "now" if date_str == "now" else re.sub(r"\D", "", date_str)[:8]
        attrs = {
            "title": title,
            "author": author if author is not None else (inset.get("author", "") if inset is not None else ""),
            "folio": "%id/%total",
            "date": dval,
            "plant": plant,
            "locmach": location,
            "indexrev": indexrev,
            "filename": "",
            "auto_page_num": "",
            "displayAt": "bottom",
            "order": order,
            "cols": cols,
            "colsize": colsize,
            "displaycols": b.get("displaycols", "true"),
            "rows": rows,
            "rowsize": rowsize,
            "displayrows": b.get("displayrows", "true"),
            "height": rows * rowsize + HEADER,
            "freezeNewConductor": "false",
            "freezeNewElement": "false",
            "version": QET_VERSION,
            "uuid": new_uuid(),
        }
        src = last if last is not None else inset
        if src is not None:
            for k in ("titleblocktemplate", "titleblocktemplateCollection", "auto_page_num"):
                if src.get(k):
                    attrs[k] = src.get(k)
            if last is not None and author is None:
                attrs["author"] = last.get("author", "")
        d = etree.Element("diagram", {k: str(v) for k, v in attrs.items()})
        _sub(d, "defaultconductor", {**CONDUCTOR_DEFAULTS, "num": "_"})
        _sub(d, "elements")
        _sub(d, "conductors")
        _sub(d, "inputs")
        coll = self.root.find("collection")
        if coll is not None:
            coll.addprevious(d)
        else:
            self.root.append(d)
        return d

    def update_folio(self, diagram: etree._Element, **fields: str) -> None:
        mapping = {"title": "title", "author": "author", "plant": "plant", "location": "locmach",
                   "indexrev": "indexrev", "filename": "filename"}
        for key, val in fields.items():
            if val is None:
                continue
            if key == "date":
                diagram.set("date", "now" if val == "now" else (re.sub(r"\D", "", val)[:8] or "null"))
            elif key in mapping:
                diagram.set(mapping[key], val)

    def remove_folio(self, diagram: etree._Element) -> None:
        self.root.remove(diagram)
        for i, d in enumerate(self.folios, start=1):
            d.set("order", str(i))

    def grid(self, diagram: etree._Element) -> dict:
        return {
            "cols": int(diagram.get("cols", 17)),
            "rows": int(diagram.get("rows", 8)),
            "colsize": float(diagram.get("colsize", 60)),
            "rowsize": float(diagram.get("rowsize", 80)),
        }

    def cell_to_xy(self, diagram: etree._Element, cell: str) -> tuple[float, float]:
        """Celda tipo 'B3' (fila letra, columna número) -> centro en píxeles."""
        m = re.fullmatch(r"\s*([A-Za-z]+)\s*(\d+)\s*", cell) or re.fullmatch(r"\s*(\d+)\s*([A-Za-z]+)\s*", cell)
        if not m:
            raise QetError(f"Celda no válida '{cell}'. Usa formato fila+columna, p. ej. 'B3'.")
        a, b = m.groups()
        letters, num = (a, b) if a.isalpha() else (b, a)
        r = 0
        for ch in letters.upper():
            r = r * 26 + (ord(ch) - 64)
        g = self.grid(diagram)
        c = int(num) - first_column()  # índice de columna desde 0
        if not (0 <= c < g["cols"] and 1 <= r <= g["rows"]):
            last = first_column() + g["cols"] - 1
            raise QetError(f"La celda {cell} está fuera del marco (filas A-{row_letter(g['rows'] - 1)}, "
                           f"columnas {first_column()}-{last})")
        x = HEADER + (c + 0.5) * g["colsize"]
        y = HEADER + (r - 0.5) * g["rowsize"]
        return round(x / 10) * 10, round(y / 10) * 10

    def xy_to_cell(self, diagram: etree._Element, x: float, y: float) -> str:
        g = self.grid(diagram)
        # Como BorderTitleBlock::convertPosition: ceil(), así un punto sobre una línea de la rejilla
        # pertenece a la celda anterior.
        c = max(math.ceil((x - HEADER) / g["colsize"]) - 1, 0) if x >= HEADER else -1
        r = max(math.ceil((y - HEADER) / g["rowsize"]) - 1, 0) if y >= HEADER else -1
        if c < 0 or r < 0 or c >= g["cols"] or r >= g["rows"]:
            return "fuera"
        return f"{row_letter(r)}{c + first_column()}"

    # ===================================================== colección embebida
    def _collection_root(self) -> etree._Element:
        coll = self.root.find("collection")
        if coll is None:
            coll = _sub(self.root, "collection")
        imp = None
        for c in coll.findall("category"):
            if c.get("name") == "import":
                imp = c
        if imp is None:
            imp = _sub(coll, "category", {"name": "import"})
        return imp

    def embedded_definition(self, type_url: str) -> etree._Element | None:
        if not type_url.startswith("embed://"):
            return None
        parts = type_url[len("embed://"):].split("/")
        node = self.root.find("collection")
        if node is None:
            return None
        for p in parts[:-1]:
            nxt = None
            for c in node.findall("category"):
                if c.get("name") == p:
                    nxt = c
                    break
            if nxt is None:
                return None
            node = nxt
        for e in node.findall("element"):
            if e.get("name") == parts[-1]:
                return e.find("definition")
        return None

    def embedded_symbols(self) -> list[dict]:
        out = []

        def walk(node, prefix):
            for c in node.findall("category"):
                walk(c, prefix + [c.get("name")])
            for e in node.findall("element"):
                d = e.find("definition")
                if d is None:
                    continue
                out.append({"symbol": "embed://" + "/".join(prefix + [e.get("name")]),
                            "name": pick_name(read_names(d.find("names"))),
                            "link_type": d.get("link_type", "simple"),
                            "terminals": len(list(d.iter("terminal")))})

        coll = self.root.find("collection")
        if coll is not None:
            walk(coll, [])
        return out

    def import_symbol(self, other: "QetProject", type_url: str) -> str:
        """Copia la definición de un símbolo incrustado en otro proyecto (p. ej. símbolos propios PAT)."""
        if self.embedded_definition(type_url) is not None:
            return type_url
        src = other.embedded_definition(type_url)
        if src is None:
            raise QetError(f"El proyecto de origen no contiene {type_url}")
        parts = type_url[len("embed://"):].split("/")
        node = self.root.find("collection")
        if node is None:
            node = _sub(self.root, "collection")
        src_node = other.root.find("collection")
        for p in parts[:-1]:
            src_node = next((c for c in src_node.findall("category") if c.get("name") == p), None) \
                if src_node is not None else None
            nxt = next((c for c in node.findall("category") if c.get("name") == p), None)
            if nxt is None:
                nxt = _sub(node, "category", {"name": p})
                names = src_node.find("names") if src_node is not None else None
                if names is not None:
                    nxt.append(copy.deepcopy(names))
            node = nxt
        holder = _sub(node, "element", {"name": parts[-1]})
        holder.append(copy.deepcopy(src))
        return type_url

    @staticmethod
    def ensure_terminal_uuids(definition: etree._Element, key: str) -> None:
        # Cada borne necesita UUID para que los conductores lo referencien.
        for i, t in enumerate(definition.iter("terminal")):
            if not t.get("uuid"):
                t.set("uuid", det_uuid(key, str(i)))

    def embed(self, library: ElementLibrary, rel_path: str) -> tuple[str, etree._Element]:
        if rel_path.startswith("embed://"):
            existing = self.embedded_definition(rel_path)
            if existing is None:
                raise QetError(f"El proyecto no contiene el símbolo {rel_path}. Usa list_project_symbols.")
            # No se tocan definiciones existentes: sin UUID se conecta por id (formato antiguo).
            return rel_path, existing
        if self.embedded_definition("embed://import/" + rel_path.strip("/")) is not None:
            url = "embed://import/" + rel_path.strip("/")
            return url, self.embedded_definition(url)
        if rel_path.startswith(MCP_PREFIX):
            return self.embed_mcp_symbol(rel_path)
        rel_path = library.rel(library.resolve(rel_path))
        type_url = "embed://import/" + rel_path
        existing = self.embedded_definition(type_url)
        if existing is not None:  # ya incrustado (p. ej. por QElectroTech): se usa tal cual
            return type_url, existing
        definition = library.load_definition(rel_path)
        self.ensure_terminal_uuids(definition, rel_path)
        node = self._collection_root()
        parts = rel_path.split("/")
        for depth, p in enumerate(parts[:-1]):
            nxt = None
            for c in node.findall("category"):
                if c.get("name") == p:
                    nxt = c
                    break
            if nxt is None:
                nxt = _sub(node, "category", {"name": p})
                names = library.directory_names("/".join(parts[: depth + 1]))
                if names:
                    n = _sub(nxt, "names")
                    for lang, text in names.items():
                        _sub(n, "name", {"lang": lang}, text)
            node = nxt
        holder = _sub(node, "element", {"name": parts[-1]})
        holder.append(definition)
        return type_url, definition

    def embed_mcp_symbol(self, rel_path: str) -> tuple[str, etree._Element]:
        """Símbolos propios del MCP (qet_mcp/simbolos), p. ej. 'mcp/salida_circuito.elmt'."""
        name = rel_path[len(MCP_PREFIX):]
        path = SYMBOLS_DIR / name
        if "/" in name or not path.is_file():
            disponibles = ", ".join(MCP_PREFIX + p.name for p in sorted(SYMBOLS_DIR.glob("*.elmt")))
            raise QetError(f"No existe el símbolo {rel_path}. Disponibles: {disponibles}")
        type_url = "embed://import/" + rel_path
        existing = self.embedded_definition(type_url)
        if existing is not None:
            return type_url, existing
        definition = etree.parse(str(path), etree.XMLParser(remove_blank_text=True)).getroot()
        self.ensure_terminal_uuids(definition, rel_path)
        node = self._collection_root()
        cat = next((c for c in node.findall("category") if c.get("name") == "mcp"), None)
        if cat is None:
            cat = _sub(node, "category", {"name": "mcp"})
            names = _sub(cat, "names")
            _sub(names, "name", {"lang": "es"}, "Símbolos qelectrotech-mcp")
            _sub(names, "name", {"lang": "en"}, "qelectrotech-mcp symbols")
        holder = _sub(cat, "element", {"name": name})
        holder.append(definition)
        return type_url, definition

    # ============================================================== dibujo libre
    def add_text(self, diagram: etree._Element, x: float, y: float, text: str, size: float = 8,
                 bold: bool = False, rotation: float = 0) -> etree._Element:
        """Texto suelto del folio (QElectroTech lo guarda como <input>). (x, y) es la esquina superior izquierda."""
        inputs = diagram.find("inputs")
        if inputs is None:
            inputs = _sub(diagram, "inputs")
        weight = 75 if bold else 50
        return _sub(inputs, "input", {"x": _num(x), "y": _num(y), "rotation": _num(rotation), "text": text,
                                      "font": f"Arial,{_num(size)},-1,5,{weight},0,0,0,0,0,Normal"})

    def add_line(self, diagram: etree._Element, x1: float, y1: float, x2: float, y2: float,
                 width: float = 1, kind: str = "Line") -> etree._Element:
        """Línea o rectángulo (kind='Rectangle') de dibujo, sin significado eléctrico."""
        shapes = diagram.find("shapes")
        if shapes is None:
            shapes = _sub(diagram, "shapes")
        attrs = {"x1": _num(x1), "y1": _num(y1), "x2": _num(x2), "y2": _num(y2), "type": kind,
                 "z": "0", "is_movable": "1", "closed": "0"}
        if kind == "Rectangle":
            attrs.update({"rx": "0", "ry": "0"})
        sh = _sub(shapes, "shape", attrs)
        _sub(sh, "pen", {"style": "SolidLine", "color": "#000000", "widthF": _num(width)})
        _sub(sh, "brush", {"style": "NoBrush", "color": "#000000"})
        return sh

    # ============================================================== elementos
    @staticmethod
    def element_info(el: etree._Element) -> dict[str, str]:
        return {
            i.get("name"): (i.text or "")
            for i in el.iterfind("elementInformations/elementInformation")
        }

    def element_label(self, el: etree._Element) -> str:
        return self.element_info(el).get("label", "")

    def elements(self, diagram: etree._Element | None = None) -> list[tuple[etree._Element, etree._Element]]:
        diagrams = [diagram] if diagram is not None else self.folios
        out = []
        for d in diagrams:
            for el in d.iterfind("elements/element"):
                out.append((d, el))
        return out

    def find_element(self, ref: str, diagram: etree._Element | None = None) -> tuple[etree._Element, etree._Element]:
        ref_s = str(ref).strip()
        matches = []
        for d, el in self.elements(diagram):
            if el.get("uuid", "").strip("{}").lower() == ref_s.strip("{}").lower():
                return d, el
            if self.element_label(el).lower() == ref_s.lower():
                matches.append((d, el))
        if not matches:
            raise QetError(f"No se encontró el elemento '{ref}'" + (" en ese folio" if diagram is not None else ""))
        if len(matches) > 1:
            where = ", ".join(f"folio {self.folio_number(d)}" for d, _ in matches)
            raise QetError(f"Hay varios elementos '{ref}' ({where}): indica el folio o usa su uuid")
        return matches[0]

    def definition_of(self, el: etree._Element) -> etree._Element | None:
        return self.embedded_definition(el.get("type", ""))

    def element_name(self, el: etree._Element, lang: str = "es") -> str:
        d = self.definition_of(el)
        if d is None:
            return el.get("type", "").rsplit("/", 1)[-1]
        return pick_name(read_names(d.find("names")), lang)

    def add_element(self, library: ElementLibrary, diagram: etree._Element, rel_path: str, x: float, y: float,
                    label: str = "", orientation: int = 0, info: dict[str, str] | None = None) -> etree._Element:
        if label and any(self.element_label(e) == label for _, e in self.elements(diagram)):
            raise QetError(f"Ya existe un elemento con etiqueta '{label}' en este folio")
        type_url, definition = self.embed(library, rel_path)
        orientation = int(orientation) % 4
        x, y = round(float(x) / 10) * 10, round(float(y) / 10) * 10
        z = 10 + len(diagram.findall("elements/element"))
        el = etree.Element("element", {
            "type": type_url,
            "uuid": new_uuid(),
            "x": str(x),
            "y": str(y),
            "z": str(z),
            "orientation": str(orientation),
            "prefix": "",
            "freezeLabel": "false",
            "is_movable": "1",
        })
        # QElectroTech exige que los id de borne sean únicos en todo el folio:
        # descarta al cargar los elementos cuyos id ya usó otro elemento.
        next_id = 1 + max([int(t.get("id", -1)) for t in diagram.iterfind("elements/element/terminals/terminal")
                           if t.get("id", "").lstrip("-").isdigit()] + [-1])
        terms = _sub(el, "terminals")
        for t in parse_terminals(definition):
            o = ORIENTATION_TO_INT.get(t.orientation, 0)
            dx, dy = {0: (0, TERMINAL_SIZE), 1: (-TERMINAL_SIZE, 0), 2: (0, -TERMINAL_SIZE), 3: (TERMINAL_SIZE, 0)}[o]
            _sub(terms, "terminal", {"id": next_id + t.index, "x": _num(t.x + dx), "y": _num(t.y + dy),
                                     "orientation": o})
        _sub(el, "inputs")
        infos = _sub(el, "elementInformations")
        all_info = {"label": label, **(info or {})}
        for k, v in all_info.items():
            if v:
                _sub(infos, "elementInformation", {"name": k, "show": "1"}, str(v))
        _sub(el, "properties")
        dyn = _sub(el, "dynamic_texts")
        desc = definition.find("description")
        if desc is not None:
            for dt in desc.findall("dynamic_text"):
                c = copy.deepcopy(dt)
                c.tag = "dynamic_elmt_text"
                c.set("uuid", new_uuid())
                # Flecha de llegada: QElectroTech sitúa el texto 'AlignRight' desde su borde izquierdo, encima
                # de la flecha; se corre a la izquierda para que se lea.
                if definition.get("link_type") == "previous_report" and c.get("Halignment") == "AlignRight" \
                        and (c.findtext("info_name") or "") == "label":
                    c.set("x", _num(float(c.get("x", 0)) - 32))
                dyn.append(c)
        # Símbolos antiguos sin texto de etiqueta: se añade uno, como hace QElectroTech, para que se vea
        # la etiqueta (o, en un renvío, el 'folio-celda' del otro extremo).
        if not any((dt.findtext("info_name") or "") == "label" for dt in dyn.findall("dynamic_elmt_text")):
            link_type = definition.get("link_type", "simple")
            is_report = link_type in ("next_report", "previous_report")
            if label or is_report:
                w = float(definition.get("width", 20))
                hx, hy = float(definition.get("hotspot_x", 10)), float(definition.get("hotspot_y", 10))
                if is_report:
                    tx, ty = (10, -10) if link_type == "next_report" else (-50, -10)
                else:
                    tx, ty = w - hx + 4, -hy
                dt = _sub(dyn, "dynamic_elmt_text", {
                    "uuid": new_uuid(), "text_from": "ElementInfo", "x": _num(tx), "y": _num(ty), "rotation": "0",
                    "keep_visual_rotation": "true" if is_report else "false", "frame": "true" if is_report else "false",
                    "font": "Arial,9,-1,5,50,0,0,0,0,0,Normal", "Halignment": "AlignLeft", "Valignment": "AlignTop",
                    "text_width": "-1"})
                _sub(dt, "text", text=label)
                _sub(dt, "info_name", text="label")
        _sub(el, "texts_groups")
        diagram.find("elements").append(el)
        return el

    def set_element_info(self, el: etree._Element, info: dict[str, str]) -> None:
        infos = el.find("elementInformations")
        if infos is None:
            infos = etree.SubElement(el, "elementInformations")
        for k, v in info.items():
            node = None
            for i in infos.findall("elementInformation"):
                if i.get("name") == k:
                    node = i
            if v in (None, ""):
                if node is not None:
                    infos.remove(node)
                continue
            if node is None:
                node = _sub(infos, "elementInformation", {"name": k, "show": "1"})
            node.text = str(v)

    def move_element(self, el: etree._Element, x: float | None, y: float | None, orientation: int | None) -> None:
        if x is not None:
            el.set("x", str(round(float(x) / 10) * 10))
        if y is not None:
            el.set("y", str(round(float(y) / 10) * 10))
        if orientation is not None:
            el.set("orientation", str(int(orientation) % 4))

    def remove_element(self, diagram: etree._Element, el: etree._Element) -> int:
        removed = 0
        conds = diagram.find("conductors")
        if conds is not None:
            for c in list(conds):
                if any(end and end[0] is el for end in self.conductor_ends(diagram, c)):
                    conds.remove(c)
                    removed += 1
        diagram.find("elements").remove(el)
        return removed

    # ================================================================= bornes
    def terminals(self, el: etree._Element) -> list[dict]:
        """Bornes de un elemento colocado.

        uuid: el del borne en la definición (formato actual de conexión).
        id: el número de borne guardado en el elemento (formato antiguo, usado
        por QElectroTech cuando la definición no da UUID a sus bornes).
        """
        d = self.definition_of(el)
        if d is None:
            return []
        inst = {}
        for it in el.iterfind("terminals/terminal"):
            try:
                inst[(round(float(it.get("x"))), round(float(it.get("y"))), int(it.get("orientation")))] = int(it.get("id"))
            except (TypeError, ValueError):
                pass
        out = []
        ori = int(el.get("orientation", "0") or 0)
        ex, ey = float(el.get("x", 0)), float(el.get("y", 0))
        for t in parse_terminals(d):
            rx, ry = rotate(t.x, t.y, ori)
            o_def = ORIENTATION_TO_INT.get(t.orientation, 0)
            o = (o_def + ori) % 4
            dx, dy = {0: (0, TERMINAL_SIZE), 1: (-TERMINAL_SIZE, 0), 2: (0, -TERMINAL_SIZE), 3: (TERMINAL_SIZE, 0)}[o_def]
            out.append({
                **t.as_dict(),
                "uuid": t.uuid,
                "id": inst.get((round(t.x + dx), round(t.y + dy), o_def)),
                "scene_x": ex + rx,
                "scene_y": ey + ry,
                "scene_orientation": "nesw"[o],
            })
        return out

    def find_terminal(self, el: etree._Element, ref: str | int) -> dict:
        terms = self.terminals(el)
        if not terms:
            raise QetError(f"El elemento '{self.element_label(el) or el.get('uuid')}' no tiene bornes")
        ref_s = str(ref).strip()
        named = [t for t in terms if t["name"] and t["name"].lower() == ref_s.lower()]
        if len(named) == 1:
            return named[0]
        if ref_s.startswith("#") and ref_s[1:].isdigit():
            ref_s = ref_s[1:]
        if ref_s.isdigit() and int(ref_s) < len(terms) and not named:
            return terms[int(ref_s)]
        desc = ", ".join(f"#{t['index']}" + (f"={t['name']}" if t["name"] else "") + f"({t['orientation']})" for t in terms)
        raise QetError(f"Borne '{ref}' no encontrado. Bornes disponibles: {desc}")

    # ============================================================ conductores
    def _end_index(self, diagram: etree._Element) -> tuple[dict, dict]:
        by_uuid, by_id = {}, {}
        for el in diagram.iterfind("elements/element"):
            for t in self.terminals(el):
                if t["uuid"]:
                    by_uuid[(el.get("uuid"), t["uuid"])] = (el, t)
                if t["id"] is not None:
                    by_id[str(t["id"])] = (el, t)
        return by_uuid, by_id

    def conductor_ends(self, diagram: etree._Element, c: etree._Element, index: tuple | None = None) -> list:
        """[(elemento, borne) | None, (elemento, borne) | None] para los dos extremos del conductor."""
        by_uuid, by_id = index or self._end_index(diagram)
        ends = []
        for k in ("1", "2"):
            if c.get("element" + k):
                ends.append(by_uuid.get((c.get("element" + k), c.get("terminal" + k))))
            else:
                ends.append(by_id.get(c.get("terminal" + k, "")))
        return ends

    def connected_terminals(self, diagram: etree._Element) -> set[tuple[str, int]]:
        idx = self._end_index(diagram)
        s = set()
        for c in diagram.iterfind("conductors/conductor"):
            for end in self.conductor_ends(diagram, c, idx):
                if end:
                    s.add((end[0].get("uuid"), end[1]["index"]))
        return s

    def add_conductor(self, diagram: etree._Element, el1: etree._Element, t1: dict, el2: etree._Element, t2: dict,
                      num: str = "", color: str = "", section: str = "", function: str = "",
                      voltage: str = "", cable: str = "", line_color: str = "",
                      line_color2: str = "") -> etree._Element:
        if el1 is el2 and t1["index"] == t2["index"]:
            raise QetError("No se puede conectar un borne consigo mismo")
        idx = self._end_index(diagram)
        want = {(el1.get("uuid"), t1["index"]), (el2.get("uuid"), t2["index"])}
        for c in diagram.iterfind("conductors/conductor"):
            ends = {(e[0].get("uuid"), e[1]["index"]) for e in self.conductor_ends(diagram, c, idx) if e}
            if ends == want:
                raise QetError("Esos dos bornes ya están conectados")
        attrs = dict(CONDUCTOR_DEFAULTS)
        # Si la plantilla del proyecto define el conductor por defecto, se respeta.
        dc = diagram.find("defaultconductor")
        if dc is not None:
            attrs.update({k: v for k, v in dc.attrib.items() if k in CONDUCTOR_DEFAULTS and k != "num"})
        attrs.update({"num": num, "conductor_color": color, "conductor_section": section, "function": function,
                      "tension_protocol": voltage, "cable": cable})
        for k, el, t in (("1", el1, t1), ("2", el2, t2)):
            if t["uuid"]:
                attrs["element" + k] = el.get("uuid")
                attrs["terminal" + k] = t["uuid"]
            elif t["id"] is not None:  # formato antiguo: id numérico del borne en el folio
                attrs["terminal" + k] = str(t["id"])
            else:
                raise QetError(f"El borne #{t['index']} de {self.element_label(el) or el.get('uuid')} no tiene "
                               "identificador; abre y guarda el proyecto en QElectroTech e inténtalo de nuevo")
            attrs[f"element{k}_label"] = self.element_label(el)
            attrs["terminalname" + k] = t["name"]
        if line_color:  # color del trazo en QElectroTech
            attrs["color"] = line_color
            if line_color2:  # p. ej. verde/amarillo del conductor de protección
                attrs.update({"bicolor": "true", "color2": line_color2, "dash-size": "2"})
        attrs.update({"x": "0", "y": "0", "uuid": new_uuid()})
        c = etree.Element("conductor", attrs)
        _sub(c, "sequentialNumbers")
        conds = diagram.find("conductors")
        if conds is None:
            conds = _sub(diagram, "conductors")
        conds.append(c)
        return c

    def conductors(self, diagram: etree._Element | None = None) -> list[tuple[etree._Element, etree._Element]]:
        diagrams = [diagram] if diagram is not None else self.folios
        return [(d, c) for d in diagrams for c in d.iterfind("conductors/conductor")]

    def describe_ends(self, diagram: etree._Element, c: etree._Element, index: tuple | None = None) -> list[dict]:
        out = []
        for end in self.conductor_ends(diagram, c, index):
            if end is None:
                out.append({"element": "?", "terminal": "?", "error": "extremo no encontrado"})
                continue
            el, t = end
            name = self.element_label(el) or self.element_name(el)
            link = el.find("links_uuids/link_uuid")
            defn = self.definition_of(el)
            if link is not None and defn is not None and defn.get("link_type") in ("next_report", "previous_report"):
                other = self.element_by_uuid(link.get("uuid"))
                if other is not None:
                    name = f"renvío {self.report_label(*other)}"
            out.append({"element": name, "uuid": el.get("uuid"),
                        "terminal": t["name"] or f"#{t['index']}", "x": t["scene_x"], "y": t["scene_y"],
                        "orientation": t["scene_orientation"]})
        return out

    # ============================================================== informes
    def summary(self, lang: str = "es") -> dict:
        folios = []
        for i, d in enumerate(self.folios, start=1):
            els = []
            for el in d.iterfind("elements/element"):
                info = self.element_info(el)
                els.append({
                    "label": info.get("label", ""),
                    "name": self.element_name(el, lang),
                    "uuid": el.get("uuid"),
                    "cell": self.xy_to_cell(d, float(el.get("x", 0)), float(el.get("y", 0))),
                    "x": float(el.get("x", 0)),
                    "y": float(el.get("y", 0)),
                    "orientation": int(el.get("orientation", 0) or 0),
                    "symbol": el.get("type", "").replace("embed://import/", ""),
                    **{k: v for k, v in info.items() if k != "label" and v},
                })
            conds = []
            idx = self._end_index(d)
            for c in d.iterfind("conductors/conductor"):
                a, b = self.describe_ends(d, c, idx)
                conds.append({
                    "num": c.get("num", ""),
                    "from": f"{a['element']}:{a['terminal']}",
                    "to": f"{b['element']}:{b['terminal']}",
                    **{k: c.get(attr) for k, attr in (("color", "conductor_color"), ("section", "conductor_section"),
                                                      ("function", "function"), ("voltage", "tension_protocol"),
                                                      ("cable", "cable")) if c.get(attr)},
                    "uuid": c.get("uuid"),
                })
            folios.append({
                "number": i,
                "title": d.get("title", ""),
                "plant": d.get("plant", ""),
                "location": d.get("locmach", ""),
                "grid": self.grid(d),
                "elements": els,
                "conductors": conds,
            })
        return {"title": self.root.get("title", ""), "version": self.root.get("version", ""),
                "file": self.path.name, "folios": folios}

    def bom_rows(self, lang: str = "es") -> list[dict]:
        rows = []
        for d, el in self.elements():
            info = self.element_info(el)
            defn = self.definition_of(el)
            link = defn.get("link_type", "simple") if defn is not None else ""
            if link in ("next_report", "previous_report", "thumbnail"):
                continue
            rows.append({
                "folio": self.folio_number(d),
                "celda": self.xy_to_cell(d, float(el.get("x", 0)), float(el.get("y", 0))),
                "etiqueta": info.get("label", ""),
                "designacion": info.get("designation", "") or self.element_name(el, lang),
                "fabricante": info.get("manufacturer", ""),
                "referencia": info.get("manufacturer_reference", ""),
                "cantidad": info.get("quantity", "1") or "1",
                "comentario": info.get("comment", ""),
                "ubicacion": info.get("location", "") or d.get("locmach", ""),
            })
        return rows

    def wire_rows(self) -> list[dict]:
        rows = []
        cache: dict = {}
        for d, c in self.conductors():
            if id(d) not in cache:
                cache[id(d)] = self._end_index(d)
            a, b = self.describe_ends(d, c, cache[id(d)])
            rows.append({
                "folio": self.folio_number(d),
                "numero": c.get("num", ""),
                "desde": a["element"],
                "borne_desde": a["terminal"],
                "hasta": b["element"],
                "borne_hasta": b["terminal"],
                "color": c.get("conductor_color", ""),
                "seccion": c.get("conductor_section", ""),
                "funcion": c.get("function", ""),
                "tension": c.get("tension_protocol", ""),
                "cable": c.get("cable", ""),
            })
        return rows

    def validate(self) -> dict:
        """errors: fallos que rompen el esquema. warnings: avisos agrupados por folio."""
        issues: list[str] = []
        warnings: list[str] = []
        for i, d in enumerate(self.folios, start=1):
            labels: dict[str, int] = {}
            uuids = {}
            for el in d.iterfind("elements/element"):
                uuids[el.get("uuid")] = el
                if self.definition_of(el) is None and el.get("type", "").startswith("embed://"):
                    issues.append(f"Folio {i}: el elemento {self.element_label(el) or el.get('uuid')} "
                                  f"no tiene definición embebida ({el.get('type')})")
                lab = self.element_label(el).strip()
                # Números de borne o de punto (1, 2, 13...) se repiten legítimamente en borneras
                if lab and not re.fullmatch(r"[\d.,/ ]+|n\.?c\.?|[+-]|GND|PE|N|0 ?VDC|24 ?VDC", lab, re.I):
                    labels[lab] = labels.get(lab, 0) + 1
            for lab, n in labels.items():
                if n > 1:
                    warnings.append(f"Folio {i}: la etiqueta '{lab}' está repetida {n} veces")
            idx = self._end_index(d)
            for c in d.iterfind("conductors/conductor"):
                for k, end in zip(("1", "2"), self.conductor_ends(d, c, idx)):
                    if end is None:
                        issues.append(f"Folio {i}: el conductor {c.get('num') or c.get('uuid')} tiene el extremo {k} "
                                      "sin borne válido")
            connected = self.connected_terminals(d)
            linked = {u.get("uuid") for u in self.root.iter("link_uuid")}
            loose: dict[str, int] = {}
            unlinked: list[str] = []
            for el in d.iterfind("elements/element"):
                terms = self.terminals(el)
                defn = self.definition_of(el)
                link_type = defn.get("link_type", "simple") if defn is not None else ""
                if link_type in ("next_report", "previous_report") and el.find("links_uuids/link_uuid") is None \
                        and el.get("uuid") not in linked:
                    unlinked.append(self.xy_to_cell(d, float(el.get("x", 0)), float(el.get("y", 0))))
                elif terms and not any((el.get("uuid"), t["index"]) in connected for t in terms):
                    name = self.element_label(el) or self.element_name(el)
                    loose[name] = loose.get(name, 0) + 1
            if unlinked:
                warnings.append(f"Folio {i}: {len(unlinked)} renvío(s) sin enlazar con otro folio en "
                                + ", ".join(sorted(set(unlinked))))
            if loose:
                warnings.append(f"Folio {i}: {sum(loose.values())} símbolo(s) sin ningún conductor: "
                                + ", ".join(f"{k} x{v}" if v > 1 else k for k, v in sorted(loose.items())))
        return {"errors": issues, "warnings": warnings}

    # ======================================================= enlaces y renvíos
    def link_elements(self, a: etree._Element, b: etree._Element) -> None:
        """Enlaza dos elementos (renvío de folio salida<->llegada, o maestro<->esclavo)."""
        for x, y in ((a, b), (b, a)):
            links = x.find("links_uuids")
            if links is None:
                links = etree.Element("links_uuids")
                anchor = x.find("inputs")
                if anchor is not None:
                    anchor.addnext(links)
                else:
                    x.insert(0, links)
            if y.get("uuid") not in {u.get("uuid") for u in links.findall("link_uuid")}:
                _sub(links, "link_uuid", {"uuid": y.get("uuid")})

    def element_by_uuid(self, uuid: str) -> tuple[etree._Element, etree._Element] | None:
        for d, el in self.elements():
            if el.get("uuid") == uuid:
                return d, el
        return None

    def report_label(self, target_diagram: etree._Element, target: etree._Element) -> str:
        """Texto de un renvío, como la fórmula por defecto de QElectroTech %f-%l%c: folio-fila columna."""
        cell = self.xy_to_cell(target_diagram, float(target.get("x", 0)), float(target.get("y", 0)))
        return f"{self.folio_number(target_diagram)}-{cell}"

    def refresh_report_texts(self) -> None:
        """Actualiza el texto visible de los renvíos enlazados (QElectroTech también lo recalcula al abrir)."""
        for d, el in self.elements():
            link = el.find("links_uuids/link_uuid")
            defn = self.definition_of(el)
            if link is None or defn is None or defn.get("link_type") not in ("next_report", "previous_report"):
                continue
            other = self.element_by_uuid(link.get("uuid"))
            if other is None:
                continue
            label = self.report_label(*other)
            for dt in el.iterfind("dynamic_texts/dynamic_elmt_text"):
                if (dt.findtext("info_name") or "") == "label":
                    txt = dt.find("text")
                    if txt is None:
                        txt = etree.SubElement(dt, "text")
                    txt.text = label

    # ================================================================ análisis
    def analyze(self, lang: str = "es") -> dict:
        """Perfil de estilo del proyecto: rejilla, cajetín, folios, prefijos de etiquetas e hilos, símbolos."""
        from collections import Counter, defaultdict

        label_prefix: dict[str, list[str]] = defaultdict(list)
        wire_prefix: dict[str, list[str]] = defaultdict(list)
        symbols: Counter = Counter()
        grids: Counter = Counter()
        reports = linked = 0
        for d in self.folios:
            g = self.grid(d)
            grids[f"{g['cols']}x{int(g['colsize'])} / {g['rows']}x{int(g['rowsize'])}"] += 1
            for el in d.iterfind("elements/element"):
                symbols[el.get("type", "")] += 1
                lab = self.element_label(el).strip()
                if lab:
                    m = re.match(r"^([^\d]*?)[\s-]*\d", lab)
                    label_prefix[(m.group(1) if m else lab).strip() or "(numérico)"].append(lab)
                defn = self.definition_of(el)
                if defn is not None and defn.get("link_type") in ("next_report", "previous_report"):
                    reports += 1
                    linked += el.find("links_uuids/link_uuid") is not None
            for c in d.iterfind("conductors/conductor"):
                num = (c.get("num") or "").strip()
                if num and num != "_":
                    m = re.match(r"^(.*?)(\d+)", num)
                    wire_prefix[m.group(1) if m else num].append(num)

        def summarize(groups: dict[str, list[str]], top: int) -> list[dict]:
            out = []
            for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:top]:
                uniq = sorted(set(v))
                out.append({"prefix": k, "count": len(v), "distinct": len(uniq), "examples": uniq[:6]})
            return out

        sym = []
        for type_url, n in symbols.most_common(25):
            defn = self.embedded_definition(type_url)
            sym.append({"symbol": type_url, "count": n,
                        "name": pick_name(read_names(defn.find("names")), lang) if defn is not None else ""})
        tbs = Counter(d.get("titleblocktemplate", "(por defecto)") for d in self.folios)
        return {
            "title": self.root.get("title", ""),
            "folios": [{"n": i, "title": d.get("title", "")} for i, d in enumerate(self.folios, start=1)],
            "grid": dict(grids),
            "titleblock_templates": dict(tbs),
            "element_label_prefixes": summarize(label_prefix, 30),
            "wire_number_prefixes": summarize(wire_prefix, 30),
            "top_symbols": sym,
            "folio_reports": {"total": reports, "linked": linked},
            "totals": {"elements": len(self.elements()), "conductors": len(self.conductors())},
        }

    def next_wire_number(self, prefix: str, start: int = 1) -> str:
        """Siguiente número libre para un prefijo (A- -> A-034), con el mismo relleno de ceros que el proyecto."""
        pat = re.compile(re.escape(prefix) + r"(\d+)$")
        used, width = set(), 3
        for _, c in self.conductors():
            m = pat.match((c.get("num") or "").strip())
            if m:
                used.add(int(m.group(1)))
                width = len(m.group(1))
        n = max(used | {start - 1}) + 1
        return f"{prefix}{n:0{width}d}"

    # =============================================================== plantillas
    def keep_folios(self, numbers: list[int]) -> None:
        keep = {self.folios[n - 1] for n in numbers if 1 <= n <= len(self.folios)}
        for d in list(self.folios):
            if d not in keep:
                self.root.remove(d)
        for i, d in enumerate(self.folios, start=1):
            d.set("order", str(i))

    def renew_uuids(self) -> None:
        """Nuevos UUID de proyecto y folios, para que una copia no se confunda con el original."""
        if self.root.get("uuid"):
            self.root.set("uuid", new_uuid())
        for d in self.folios:
            if d.get("uuid"):
                d.set("uuid", new_uuid())

    def titleblock_texts(self) -> list[dict]:
        out = []
        for tb in self.root.iterfind("titleblocktemplates/titleblocktemplate"):
            for f in tb.iter("field"):
                for tr in f.iterfind("value/translation"):
                    if (tr.text or "").strip():
                        out.append({"template": tb.get("name"), "row": f.get("row"), "col": f.get("col"),
                                    "label": " ".join((x.text or "") for x in f.iterfind("label/translation")).strip(),
                                    "value": tr.text})
        return out

    def replace_titleblock_text(self, old: str, new: str, template: str = "") -> int:
        n = 0
        for tb in self.root.iterfind("titleblocktemplates/titleblocktemplate"):
            if template and tb.get("name") != template:
                continue
            for tr in tb.iterfind(".//field/value/translation"):
                if tr.text and old in tr.text:
                    tr.text = tr.text.replace(old, new)
                    n += 1
        return n


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)


def rows_to_csv(rows: list[dict], delimiter: str = ";") -> str:
    buf = io.StringIO()
    if not rows:
        return ""
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()), delimiter=delimiter)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()
