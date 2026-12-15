"""Lectura y escritura de proyectos QElectroTech (.qet).

Un .qet es XML: <project> con <newdiagrams> (valores por defecto), uno o más
<diagram> (folios) y una <collection> con las definiciones de los símbolos
usados (embed://import/...). Este módulo genera XML que QElectroTech abre
directamente: los conductores enlazan bornes por UUID de elemento y de borne y
QElectroTech traza su recorrido al abrir el proyecto.
"""

from __future__ import annotations

import copy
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
HEADER = 20  # alto/ancho de las cabeceras de filas y columnas del marco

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
        c = int(num)
        if not (1 <= c <= g["cols"] and 1 <= r <= g["rows"]):
            raise QetError(f"La celda {cell} está fuera del marco ({g['rows']} filas x {g['cols']} columnas)")
        x = HEADER + (c - 0.5) * g["colsize"]
        y = HEADER + (r - 0.5) * g["rowsize"]
        return round(x / 10) * 10, round(y / 10) * 10

    def xy_to_cell(self, diagram: etree._Element, x: float, y: float) -> str:
        g = self.grid(diagram)
        c = int((x - HEADER) // g["colsize"]) + 1
        r = int((y - HEADER) // g["rowsize"])
        if c < 1 or r < 0 or c > g["cols"] or r >= g["rows"]:
            return "fuera"
        return f"{row_letter(r)}{c}"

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

    def embed(self, library: ElementLibrary, rel_path: str) -> tuple[str, etree._Element]:
        rel_path = library.rel(library.resolve(rel_path))
        type_url = "embed://import/" + rel_path
        existing = self.embedded_definition(type_url)
        if existing is not None:
            return type_url, existing
        definition = library.load_definition(rel_path)
        # Cada borne necesita UUID para que los conductores lo referencien.
        for i, t in enumerate(definition.iter("terminal")):
            if not t.get("uuid"):
                t.set("uuid", det_uuid(rel_path, str(i)))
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
                dyn.append(c)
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
        uid = el.get("uuid")
        removed = 0
        conds = diagram.find("conductors")
        if conds is not None:
            for c in list(conds):
                if uid in (c.get("element1"), c.get("element2")):
                    conds.remove(c)
                    removed += 1
        diagram.find("elements").remove(el)
        return removed

    # ================================================================= bornes
    def terminals(self, el: etree._Element) -> list[dict]:
        d = self.definition_of(el)
        if d is None:
            return []
        out = []
        ori = int(el.get("orientation", "0") or 0)
        ex, ey = float(el.get("x", 0)), float(el.get("y", 0))
        for t in parse_terminals(d):
            rx, ry = rotate(t.x, t.y, ori)
            o = (ORIENTATION_TO_INT.get(t.orientation, 0) + ori) % 4
            out.append({
                **t.as_dict(),
                "uuid": t.uuid,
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
    def connected_terminals(self, diagram: etree._Element) -> set[tuple[str, str]]:
        s = set()
        for c in diagram.iterfind("conductors/conductor"):
            s.add((c.get("element1"), c.get("terminal1")))
            s.add((c.get("element2"), c.get("terminal2")))
        return s

    def add_conductor(self, diagram: etree._Element, el1: etree._Element, t1: dict, el2: etree._Element, t2: dict,
                      num: str = "", color: str = "", section: str = "", function: str = "",
                      voltage: str = "", cable: str = "") -> etree._Element:
        if el1 is el2 and t1["uuid"] == t2["uuid"]:
            raise QetError("No se puede conectar un borne consigo mismo")
        for c in diagram.iterfind("conductors/conductor"):
            ends = {(c.get("element1"), c.get("terminal1")), (c.get("element2"), c.get("terminal2"))}
            if ends == {(el1.get("uuid"), t1["uuid"]), (el2.get("uuid"), t2["uuid"])}:
                raise QetError("Esos dos bornes ya están conectados")
        attrs = dict(CONDUCTOR_DEFAULTS)
        attrs.update({
            "num": num,
            "conductor_color": color,
            "conductor_section": section,
            "function": function,
            "tension_protocol": voltage,
            "cable": cable,
            "element1": el1.get("uuid"),
            "terminal1": t1["uuid"],
            "element1_label": self.element_label(el1),
            "terminalname1": t1["name"],
            "element2": el2.get("uuid"),
            "terminal2": t2["uuid"],
            "element2_label": self.element_label(el2),
            "terminalname2": t2["name"],
            "x": "0",
            "y": "0",
            "uuid": new_uuid(),
        })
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

    def describe_end(self, diagram: etree._Element, el_uuid: str, t_uuid: str) -> dict:
        for el in diagram.iterfind("elements/element"):
            if el.get("uuid") == el_uuid:
                for t in self.terminals(el):
                    if t["uuid"] == t_uuid:
                        return {"element": self.element_label(el) or el_uuid, "terminal": t["name"] or f"#{t['index']}",
                                "x": t["scene_x"], "y": t["scene_y"], "orientation": t["scene_orientation"]}
                return {"element": self.element_label(el) or el_uuid, "terminal": "?", "error": "borne no encontrado"}
        return {"element": "?", "terminal": "?", "error": "elemento no encontrado"}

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
            for c in d.iterfind("conductors/conductor"):
                a = self.describe_end(d, c.get("element1"), c.get("terminal1"))
                b = self.describe_end(d, c.get("element2"), c.get("terminal2"))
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
        for d, c in self.conductors():
            a = self.describe_end(d, c.get("element1"), c.get("terminal1"))
            b = self.describe_end(d, c.get("element2"), c.get("terminal2"))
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

    def validate(self) -> list[str]:
        issues = []
        for i, d in enumerate(self.folios, start=1):
            labels: dict[str, int] = {}
            uuids = {}
            for el in d.iterfind("elements/element"):
                uuids[el.get("uuid")] = el
                if self.definition_of(el) is None and el.get("type", "").startswith("embed://"):
                    issues.append(f"Folio {i}: el elemento {self.element_label(el) or el.get('uuid')} "
                                  f"no tiene definición embebida ({el.get('type')})")
                lab = self.element_label(el)
                if lab:
                    labels[lab] = labels.get(lab, 0) + 1
            for lab, n in labels.items():
                if n > 1:
                    issues.append(f"Folio {i}: la etiqueta '{lab}' está repetida {n} veces")
            for c in d.iterfind("conductors/conductor"):
                for k in ("1", "2"):
                    eu, tu = c.get("element" + k), c.get("terminal" + k)
                    if eu is None:
                        continue  # formato antiguo (<0.7) con ids numéricos
                    el = uuids.get(eu)
                    if el is None:
                        issues.append(f"Folio {i}: el conductor {c.get('num') or c.get('uuid')} apunta a un elemento inexistente")
                    elif tu not in {t["uuid"] for t in self.terminals(el)}:
                        issues.append(f"Folio {i}: el conductor {c.get('num') or c.get('uuid')} apunta a un borne "
                                      f"inexistente de {self.element_label(el) or eu}")
            connected = self.connected_terminals(d)
            for el in d.iterfind("elements/element"):
                free = [t for t in self.terminals(el) if (el.get("uuid"), t["uuid"]) not in connected]
                if free and len(free) == len(self.terminals(el)):
                    issues.append(f"Folio {i}: {self.element_label(el) or self.element_name(el)} no tiene ningún borne conectado")
        return issues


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
