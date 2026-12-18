"""Servidor MCP para QElectroTech.

Transportes:
  stdio            -> qet-mcp                       (Claude Code / Desktop locales o en la nube)
  streamable-http  -> qet-mcp --http --port 8000    (despliegue remoto, p. ej. Cloud Run / Docker)

Variables de entorno:
  QET_WORKSPACE     carpeta de proyectos .qet (por defecto ~/qet-projects)
  QET_ELEMENTS_DIR  biblioteca de símbolos (si no existe se clona de GitHub)
  QET_MCP_TOKEN     token Bearer obligatorio en modo HTTP (recomendado)
"""

from __future__ import annotations

import argparse
import base64
import os
import re
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer

import json

from . import normativa, tableros
from .library import ElementLibrary, parse_terminals, pick_name, read_names
from .project import QetError, QetProject, rows_to_csv
from .render import render_folio_svg

INSTRUCTIONS = """\
Herramientas para crear y editar esquemas eléctricos de QElectroTech (.qet) sin la aplicación de escritorio.
Flujo típico:
1. search_elements para encontrar símbolos (en español, inglés o francés) y get_element para ver sus bornes.
2. create_project y add_folio.
3. add_element colocando cada símbolo por celda de la rejilla (p. ej. 'B3') o por píxeles, con etiqueta (K1, Q1, X1...).
4. connect para unir bornes (por nombre de borne como '13' o 'A1', o por índice '#0').
5. render_folio para revisar una vista previa SVG; validate_project, export_bom y export_wire_list para informes.
El .qet resultante se abre directamente en QElectroTech, que traza el recorrido final de los conductores.
Coordenadas: x hacia la derecha, y hacia abajo, en píxeles; la rejilla de QElectroTech es de 10 px.
Celdas: fila en letra (A-J) y columna en número desde 0, como en los planos PAT (QET_COLUMNS_FROM_ZERO=0 para desde 1).

Planos en estilo PAT (aprendido de sus planos de referencia):
- Parte de una plantilla (list_templates / save_template) para heredar cajetín con logos, rejilla 21x10 y los folios
  PORTADA, ÍNDICE y DATOS TÉCNICOS DEL EQUIPO. Luego, en orden: ACOMETIDA ELÉCTRICA, ALIMENTADORES, controlador/PLC,
  ALIMENTACIÓN 24 VDC, módulos de E/S, RELÉS DE SEGURIDAD, BORNERAS DE PASO, distribuidores/JUNCTION BOX,
  SENSORES, ACTUADORES, TORRETA SEÑALIZADORA, variadores, barreras de seguridad. Cada folio lleva un título centrado.
- Etiquetas: SP-01 seccionador principal, RP-01 repartidor, TM-01 termomagnético, PS-01 fuente, RS-01 relé de
  seguridad, VDF-01 variador, SW-01 switch, F-01 fusible, X-001 borneras, PTFIX-001 distribuidores; sensores y
  actuadores por zona (CN01S1-11, PL01S1-01, CL01PS-01, CNV12-EV-03), conectores CN-M12-02.
- Hilos: R-/S-/T-/N- fases (R-000 llegada, R-001...), TP000 tierra, F-100 0 VDC y F-101.. 24 VDC por ramal,
  A-001.. señales de E/S, STO-.. paro seguro, L1-VDF1 / PE-VDF1 salidas a motor, C-<equipo> cables de terreno
  (C-CN00S1-00), SW-01-2/PLC-01 puertos Ethernet. Variante en planos antiguos: control numerado 001, 002... y
  TP-000. Usa next_wire_number.
- Los cables que siguen en otro folio terminan en renvíos enlazados (add_folio_report), que muestran 'folio-celda'
  del otro extremo (p. ej. 5-B2); bajo cada renvío se anota a qué va (comment).
Usa analyze_project sobre un plano de referencia para ver sus convenciones exactas.

Normativa eléctrica chilena (SEC: pliegos RIC N°01-N°13, NCh Elec. 4/2003):
- cuadro_de_carga dimensiona cada circuito (corriente, termomagnético, diferencial, guardamotor, sección por
  capacidad RIC N°04 tabla 4.4 con factores fn/ft, conductor de protección RIC N°06, caída de tensión ≤ 3 % en el
  alimentador y ≤ 5 % total) y dibuja la tabla en un folio; con unifilar/multifilar genera también el unilineal y
  el multilineal del tablero. generar_unifilar y generar_multifilar los rehacen desde el último cuadro guardado.
- consultar_normativa resume las reglas (colores, secciones, caída de tensión, protecciones, motores, tableros,
  demanda) con su fuente; dimensionar_conductor resuelve un caso puntual.
- Colores RIC N°04: L1 azul, L2 negro, L3 rojo, neutro blanco, PE verde/amarillo. Los resultados son ayuda de
  diseño: el proyectista revisa y firma.
"""

mcp = MCPServer(name="qelectrotech", title="QElectroTech", instructions=INSTRUCTIONS, version="0.1.0")
library = ElementLibrary()


def workspace() -> Path:
    ws = Path(os.environ.get("QET_WORKSPACE", Path.home() / "qet-projects")).expanduser().resolve()
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def project_path(name: str) -> Path:
    name = name.strip()
    if not name:
        raise QetError("Indica el nombre del proyecto")
    if not name.endswith(".qet"):
        name += ".qet"
    ws = workspace()
    p = (ws / name).resolve()
    if not str(p).startswith(str(ws) + os.sep):
        raise QetError("El proyecto debe estar dentro del espacio de trabajo")
    return p


def open_project(name: str) -> QetProject:
    return QetProject.load(project_path(name))


def _folio_ref(folio: str | int | None):
    return None if folio in (None, "") else folio


# =================================================================== biblioteca
@mcp.tool(title="Buscar símbolos")
def search_elements(query: str, category: str = "", lang: str = "es", limit: int = 25) -> list[dict]:
    """Busca símbolos en la biblioteca oficial de QElectroTech (~9000 elementos).

    query: palabras clave, p. ej. 'contactor bobina', 'interruptor magnetotermico 3p', 'motor trifasico', 'borne'.
    category: filtra por parte de la ruta, p. ej. '10_allpole', '11_singlepole', '310_relays'.
    Devuelve la ruta del símbolo (para add_element), su nombre, categoría, tipo de enlace y número de bornes.
    """
    return library.search(query, lang=lang, limit=max(1, min(limit, 200)), category=category)


@mcp.tool(title="Explorar categorías")
def list_categories(parent: str = "", lang: str = "es") -> list[dict]:
    """Lista las categorías de la biblioteca de símbolos. parent='' para la raíz, o una ruta devuelta antes."""
    return library.categories(parent, lang)


@mcp.tool(title="Detalle de un símbolo")
def get_element(path: str, lang: str = "es") -> dict:
    """Muestra un símbolo de la biblioteca: nombre, tamaño, punto de inserción y bornes (nombre, orientación, posición)."""
    d = library.load_definition(path)
    infos = {i.get("name"): (i.text or "") for i in d.iterfind("elementInformations/elementInformation")}
    return {
        "path": library.rel(library.resolve(path)),
        "name": pick_name(read_names(d.find("names")), lang),
        "link_type": d.get("link_type", "simple"),
        "width": float(d.get("width", 0)),
        "height": float(d.get("height", 0)),
        "hotspot": [float(d.get("hotspot_x", 0)), float(d.get("hotspot_y", 0))],
        "terminals": [t.as_dict() for t in parse_terminals(d)],
        "informations": {k: v for k, v in infos.items() if v},
        "nota": "Las posiciones de los bornes son relativas al punto de inserción del símbolo.",
    }


# ==================================================================== proyectos
@mcp.tool(title="Listar proyectos")
def list_projects() -> list[dict]:
    """Lista los proyectos .qet del espacio de trabajo."""
    out = []
    for p in sorted(workspace().rglob("*.qet")):
        try:
            prj = QetProject.load(p)
            out.append({"file": str(p.relative_to(workspace())), "title": prj.root.get("title", ""),
                        "folios": len(prj.folios), "elements": len(prj.elements()), "bytes": p.stat().st_size})
        except Exception as e:  # noqa: BLE001
            out.append({"file": str(p.relative_to(workspace())), "error": str(e)})
    return out


@mcp.tool(title="Crear proyecto")
def create_project(name: str, title: str = "", author: str = "", folios: int = 1, template: str = "",
                   folio_titles: list[str] | None = None, cols: int = 21, rows: int = 10, colsize: int = 61,
                   rowsize: int = 80, overwrite: bool = False) -> dict:
    """Crea un proyecto .qet nuevo.

    template: nombre de una plantilla (list_templates). Copia su cajetín con logos, rejilla, símbolos propios y
    sus folios fijos (portada, índice, datos técnicos...); los folios nuevos se añaden detrás con el mismo cajetín.
    folio_titles: títulos de los folios nuevos (si se da, sustituye a 'folios').
    Sin plantilla, la rejilla por defecto es la de los planos PAT: 21 columnas de 61 px y 10 filas (A-J) de 80 px.
    """
    path = project_path(name)
    if path.exists() and not overwrite:
        raise QetError(f"{path.name} ya existe (usa overwrite=true para reemplazarlo)")
    if template:
        prj = QetProject.load(template_path(template))
        prj.path = path
        prj.renew_uuids()
        if title:
            prj.root.set("title", title)
    else:
        prj = QetProject.new(path, title or path.stem, author, cols, rows, colsize, rowsize)
    if folio_titles:
        titles = folio_titles
    elif template:
        titles = []
    elif folios == 1:
        titles = [title or path.stem]
    else:
        titles = [f"Folio {i + 1}" for i in range(max(0, folios))]
    for ft in titles:
        prj.add_folio(title=ft, author=author or None)
    prj.save()
    return {"file": path.name, "folios": [{"n": i, "title": d.get("title", "")} for i, d in enumerate(prj.folios, 1)]}


# ==================================================================== plantillas
def templates_dir() -> Path:
    d = workspace() / "plantillas"
    d.mkdir(exist_ok=True)
    return d


def template_path(name: str) -> Path:
    n = name.strip()
    if not n.endswith(".qet"):
        n += ".qet"
    p = (templates_dir() / n).resolve()
    if not str(p).startswith(str(templates_dir()) + os.sep):
        raise QetError("Nombre de plantilla no válido")
    if not p.is_file():
        raise QetError(f"No existe la plantilla '{name}'. Usa list_templates o save_template.")
    return p


@mcp.tool(title="Guardar plantilla")
def save_template(name: str, template: str, keep_folios: list[int] | None = None, overwrite: bool = False) -> dict:
    """Guarda un proyecto como plantilla reutilizable (cajetín con logos, rejilla, conductor por defecto y
    símbolos propios incrustados). keep_folios: folios fijos que se copian a cada proyecto nuevo, p. ej. [1, 2, 3]
    para portada, índice y datos técnicos. El resto de folios no se guarda."""
    prj = open_project(name)
    dest = templates_dir() / (template.strip().removesuffix(".qet") + ".qet")
    if dest.exists() and not overwrite:
        raise QetError(f"La plantilla {dest.stem} ya existe (usa overwrite=true)")
    prj.keep_folios(keep_folios or [])
    prj.path = dest
    prj.save()
    return {"template": dest.stem, "folios": [d.get("title", "") for d in prj.folios],
            "titleblocks": [t.get("name") for t in prj.root.iterfind("titleblocktemplates/titleblocktemplate")],
            "symbols": len(prj.embedded_symbols())}


@mcp.tool(title="Listar plantillas")
def list_templates() -> list[dict]:
    """Lista las plantillas guardadas con save_template."""
    out = []
    for p in sorted(templates_dir().glob("*.qet")):
        prj = QetProject.load(p)
        out.append({"template": p.stem, "title": prj.root.get("title", ""),
                    "folios": [d.get("title", "") for d in prj.folios]})
    return out


@mcp.tool(title="Textos del cajetín")
def get_titleblock(name: str) -> list[dict]:
    """Muestra los textos fijos de los cajetines del proyecto (n.º de plano, revisión, nombres, fechas...)."""
    return open_project(name).titleblock_texts()


@mcp.tool(title="Editar cajetín")
def set_titleblock_text(name: str, old: str, new: str, template: str = "") -> dict:
    """Reemplaza un texto fijo del cajetín, p. ej. el n.º de plano 'PAT-CP-PLN-003' por 'PAT-1300-PLN-001',
    una fecha o unas iniciales. template: limita el cambio a un cajetín concreto (get_titleblock lo muestra)."""
    prj = open_project(name)
    n = prj.replace_titleblock_text(old, new, template)
    if not n:
        raise QetError(f"No se encontró '{old}' en los cajetines (usa get_titleblock)")
    prj.save()
    return {"replaced": n}


@mcp.tool(title="Resumen del proyecto")
def get_project(name: str, folio: str = "", lang: str = "es") -> dict:
    """Devuelve folios, elementos (etiqueta, símbolo, celda, posición) y conductores de un proyecto.
    folio: opcional, número o título para ver solo ese folio."""
    prj = open_project(name)
    s = prj.summary(lang)
    if folio:
        n = prj.folio_number(prj.folio(_folio_ref(folio)))
        s["folios"] = [f for f in s["folios"] if f["number"] == n]
    return s


@mcp.tool(title="Añadir folio")
def add_folio(name: str, title: str = "", plant: str = "", location: str = "", author: str = "",
              indexrev: str = "", date: str = "") -> dict:
    """Añade un folio (hoja) al proyecto. date: 'YYYY-MM-DD', 'now' o vacío."""
    prj = open_project(name)
    d = prj.add_folio(title, plant, location, author or None, indexrev, date)
    prj.save()
    return {"folio": prj.folio_number(d), "title": title, "total": len(prj.folios)}


@mcp.tool(title="Editar folio")
def update_folio(name: str, folio: str, title: str | None = None, plant: str | None = None,
                 location: str | None = None, author: str | None = None, indexrev: str | None = None,
                 date: str | None = None) -> dict:
    """Cambia los datos del cajetín de un folio (título, instalación, ubicación, autor, revisión, fecha)."""
    prj = open_project(name)
    d = prj.folio(folio)
    prj.update_folio(d, title=title, plant=plant, location=location, author=author, indexrev=indexrev, date=date)
    prj.save()
    return {"folio": prj.folio_number(d), **{k: d.get(k) for k in ("title", "plant", "locmach", "author", "indexrev", "date")}}


@mcp.tool(title="Eliminar folio")
def remove_folio(name: str, folio: str) -> dict:
    """Elimina un folio y todo su contenido."""
    prj = open_project(name)
    d = prj.folio(folio)
    title = d.get("title", "")
    prj.remove_folio(d)
    prj.save()
    return {"removed": title, "total": len(prj.folios)}


@mcp.tool(title="Renombrar proyecto")
def set_project_title(name: str, title: str) -> dict:
    """Cambia el título del proyecto."""
    prj = open_project(name)
    prj.root.set("title", title)
    prj.save()
    return {"title": title}


# ==================================================================== elementos
@mcp.tool(title="Colocar símbolo")
def add_element(name: str, symbol: str, label: str = "", folio: str = "", cell: str = "", x: float | None = None,
                y: float | None = None, orientation: Literal[0, 1, 2, 3] = 0, comment: str = "",
                designation: str = "", manufacturer: str = "", manufacturer_reference: str = "",
                location: str = "", function: str = "") -> dict:
    """Coloca un símbolo de la biblioteca en un folio.

    symbol: ruta devuelta por search_elements.
    Posición: cell (p. ej. 'B3' = fila B, columna 3, centrado) o x/y en píxeles (se ajustan a la rejilla de 10 px).
    orientation: 0=0°, 1=90°, 2=180°, 3=270° (sentido horario).
    Devuelve el uuid y los bornes con su posición en el folio.
    """
    prj = open_project(name)
    d = prj.folio(_folio_ref(folio))
    if cell:
        px, py = prj.cell_to_xy(d, cell)
        x = px if x is None else x
        y = py if y is None else y
    if x is None or y is None:
        raise QetError("Indica cell (p. ej. 'B3') o x e y")
    info = {"comment": comment, "designation": designation, "manufacturer": manufacturer,
            "manufacturer_reference": manufacturer_reference, "location": location, "function": function}
    el = prj.add_element(library, d, symbol, x, y, label, orientation, info)
    prj.save()
    return {
        "uuid": el.get("uuid"),
        "label": label,
        "folio": prj.folio_number(d),
        "x": float(el.get("x")),
        "y": float(el.get("y")),
        "cell": prj.xy_to_cell(d, float(el.get("x")), float(el.get("y"))),
        "terminals": [{k: t[k] for k in ("index", "name", "scene_x", "scene_y", "scene_orientation")}
                      for t in prj.terminals(el)],
    }


@mcp.tool(title="Editar símbolo")
def update_element(name: str, element: str, folio: str = "", label: str | None = None, cell: str = "",
                   x: float | None = None, y: float | None = None, orientation: int | None = None,
                   comment: str | None = None, designation: str | None = None, manufacturer: str | None = None,
                   manufacturer_reference: str | None = None, location: str | None = None,
                   function: str | None = None) -> dict:
    """Mueve, gira o cambia los datos de un símbolo. element: etiqueta (K1) o uuid. Un texto vacío borra el dato."""
    prj = open_project(name)
    d, el = prj.find_element(element, prj.folio(folio) if folio else None)
    if cell:
        x, y = prj.cell_to_xy(d, cell)
    prj.move_element(el, x, y, orientation)
    info = {k: v for k, v in {"label": label, "comment": comment, "designation": designation,
                              "manufacturer": manufacturer, "manufacturer_reference": manufacturer_reference,
                              "location": location, "function": function}.items() if v is not None}
    prj.set_element_info(el, info)
    # Mantener al día las etiquetas guardadas en los conductores
    if label is not None:
        for c in d.iterfind("conductors/conductor"):
            for k in ("1", "2"):
                if c.get("element" + k) == el.get("uuid"):
                    c.set(f"element{k}_label", label)
    prj.save()
    return {"uuid": el.get("uuid"), "info": prj.element_info(el), "x": float(el.get("x")), "y": float(el.get("y")),
            "orientation": int(el.get("orientation"))}


@mcp.tool(title="Eliminar símbolo")
def remove_element(name: str, element: str, folio: str = "") -> dict:
    """Elimina un símbolo y los conductores conectados a él."""
    prj = open_project(name)
    d, el = prj.find_element(element, prj.folio(folio) if folio else None)
    n = prj.remove_element(d, el)
    prj.save()
    return {"removed": element, "conductors_removed": n}


@mcp.tool(title="Bornes de un símbolo")
def get_terminals(name: str, element: str, folio: str = "") -> dict:
    """Lista los bornes de un símbolo colocado: nombre, índice, posición en el folio y si están conectados."""
    prj = open_project(name)
    d, el = prj.find_element(element, prj.folio(folio) if folio else None)
    connected = prj.connected_terminals(d)
    return {
        "element": prj.element_label(el) or el.get("uuid"),
        "name": prj.element_name(el),
        "terminals": [{k: t[k] for k in ("index", "name", "scene_x", "scene_y", "scene_orientation")}
                      | {"connected": (el.get("uuid"), t["index"]) in connected} for t in prj.terminals(el)],
    }


@mcp.tool(title="Símbolos del proyecto")
def list_project_symbols(name: str, query: str = "") -> list[dict]:
    """Lista los símbolos ya incrustados en el proyecto, incluidos los propios (no están en la biblioteca oficial).
    Su campo 'symbol' (embed://...) sirve directamente en add_element."""
    out = open_project(name).embedded_symbols()
    q = query.lower()
    return [s for s in out if q in (s["symbol"] + " " + s["name"]).lower()] if q else out


@mcp.tool(title="Importar símbolo")
def import_symbol(name: str, from_project: str, symbol: str) -> dict:
    """Copia al proyecto un símbolo incrustado en otro proyecto o plantilla (p. ej. un símbolo propio PAT de un
    plano anterior). symbol: el 'symbol' que da list_project_symbols en el proyecto de origen."""
    prj = open_project(name)
    try:
        src = open_project(from_project)
    except QetError:
        src = QetProject.load(template_path(from_project))
    url = prj.import_symbol(src, symbol)
    prj.save()
    d = prj.embedded_definition(url)
    return {"symbol": url, "terminals": [t.as_dict() for t in parse_terminals(d)]}


@mcp.tool(title="Renvío entre folios")
def add_folio_report(name: str, from_folio: str, to_folio: str, from_cell: str = "", to_cell: str = "",
                     direction: Literal["right", "left", "down", "up"] = "right", comment: str = "",
                     from_x: float | None = None, from_y: float | None = None,
                     to_x: float | None = None, to_y: float | None = None) -> dict:
    """Crea un par de renvíos enlazados para continuar un cable en otro folio (flecha de salida en from_folio y de
    llegada en to_folio), como en los planos PAT. Cada flecha muestra la posición de la otra (p. ej. '5-B2').
    Posición de cada flecha: celda (from_cell/to_cell, p. ej. 'I14') o píxeles (from_x/from_y, to_x/to_y) para
    alinearla con un borne. direction: hacia dónde apunta la flecha de salida.
    Devuelve los uuid para conectarlos con connect."""
    prj = open_project(name)
    d1, d2 = prj.folio(from_folio), prj.folio(to_folio)
    rot = {"right": 0, "down": 1, "left": 2, "up": 3}[direction]
    def pos(d, cell, x, y):
        if x is not None and y is not None:
            return x, y
        if not cell:
            raise QetError("Indica la celda o las coordenadas x/y de cada flecha")
        return prj.cell_to_xy(d, cell)

    going = prj.add_element(library, d1, "10_electric/10_allpole/100_folio_referencing/02going_arrow.elmt",
                            *pos(d1, from_cell, from_x, from_y), "", rot, {"comment": comment})
    coming = prj.add_element(library, d2, "10_electric/10_allpole/100_folio_referencing/01coming_arrow.elmt",
                             *pos(d2, to_cell, to_x, to_y), "", rot, {"comment": comment})
    prj.link_elements(going, coming)
    prj.refresh_report_texts()
    prj.save()
    return {"going": {"uuid": going.get("uuid"), "folio": prj.folio_number(d1), "shows": prj.report_label(d2, coming)},
            "coming": {"uuid": coming.get("uuid"), "folio": prj.folio_number(d2), "shows": prj.report_label(d1, going)},
            "nota": "Conecta el cable a cada flecha con connect usando su uuid y el borne '#0'."}


@mcp.tool(title="Enlazar elementos")
def link_elements(name: str, element_a: str, element_b: str, folio_a: str = "", folio_b: str = "") -> dict:
    """Enlaza dos elementos ya colocados: renvíos de folio existentes, o bobina (maestro) con sus contactos
    (esclavos) para las referencias cruzadas. element_*: etiqueta o uuid."""
    prj = open_project(name)
    _, a = prj.find_element(element_a, prj.folio(folio_a) if folio_a else None)
    _, b = prj.find_element(element_b, prj.folio(folio_b) if folio_b else None)
    prj.link_elements(a, b)
    prj.refresh_report_texts()
    prj.save()
    return {"linked": [a.get("uuid"), b.get("uuid")]}


@mcp.tool(title="Siguiente número de hilo")
def next_wire_number(name: str, prefix: str, count: int = 1) -> dict:
    """Siguiente número de hilo libre para un prefijo, siguiendo la numeración del proyecto.
    Convención PAT: R-/S-/T-/N- fases, TP tierra, F- alimentación DC (F-100 = 0 VDC), A- señales,
    STO- paro seguro de variadores. Ej.: prefix='A-' -> 'A-034'."""
    prj = open_project(name)
    first = prj.next_wire_number(prefix)
    m = re.match(re.escape(prefix) + r"(\d+)$", first)
    n, w = int(m.group(1)), len(m.group(1))
    return {"numbers": [f"{prefix}{n + i:0{w}d}" for i in range(max(1, count))]}


@mcp.tool(title="Analizar estilo")
def analyze_project(name: str, lang: str = "es") -> dict:
    """Analiza un proyecto existente para aprender su estilo: rejilla, cajetín, folios, prefijos de etiquetas
    (TM-, PS-, RS-...) y de números de hilo (A-, F-, R-...) con ejemplos, símbolos más usados y renvíos.
    Úsalo con los planos de referencia antes de dibujar uno nuevo en el mismo estilo."""
    return open_project(name).analyze(lang)


# ================================================================== conductores
@mcp.tool(title="Conectar bornes")
def connect(name: str, from_element: str, from_terminal: str, to_element: str, to_terminal: str, folio: str = "",
            num: str = "", color: str = "", section: str = "", function: str = "", voltage: str = "",
            cable: str = "") -> dict:
    """Crea un conductor entre dos bornes del mismo folio.

    *_element: etiqueta (K1) o uuid. *_terminal: nombre del borne ('13', 'A1', 'L1') o índice ('#0', '1').
    num: número/marca del hilo; color: p. ej. 'BK', 'BU', 'GNYE'; section: p. ej. '1.5'.
    QElectroTech calcula el recorrido del conductor al abrir el proyecto.
    """
    prj = open_project(name)
    fd = prj.folio(folio) if folio else None
    d1, e1 = prj.find_element(from_element, fd)
    d2, e2 = prj.find_element(to_element, fd if fd is not None else d1)
    if d1 is not d2:
        raise QetError("Los dos elementos están en folios distintos; usa símbolos de renvoi de folio para unirlos")
    t1, t2 = prj.find_terminal(e1, from_terminal), prj.find_terminal(e2, to_terminal)
    c = prj.add_conductor(d1, e1, t1, e2, t2, num, color, section, function, voltage, cable)
    prj.save()
    return {"uuid": c.get("uuid"), "folio": prj.folio_number(d1),
            "from": f"{prj.element_label(e1)}:{t1['name'] or '#' + str(t1['index'])}",
            "to": f"{prj.element_label(e2)}:{t2['name'] or '#' + str(t2['index'])}", "num": num}


@mcp.tool(title="Conectar varios")
def connect_many(name: str, connections: list[dict], folio: str = "") -> dict:
    """Crea muchos conductores de una vez. Cada entrada: {from_element, from_terminal, to_element, to_terminal,
    y opcionalmente num, color, section, function, voltage, cable}. Se guarda solo si todas son válidas."""
    prj = open_project(name)
    fd = prj.folio(folio) if folio else None
    made = []
    for i, cn in enumerate(connections, start=1):
        try:
            d1, e1 = prj.find_element(cn["from_element"], fd)
            d2, e2 = prj.find_element(cn["to_element"], fd if fd is not None else d1)
            if d1 is not d2:
                raise QetError("elementos en folios distintos")
            t1 = prj.find_terminal(e1, cn["from_terminal"])
            t2 = prj.find_terminal(e2, cn["to_terminal"])
            prj.add_conductor(d1, e1, t1, e2, t2, cn.get("num", ""), cn.get("color", ""), cn.get("section", ""),
                              cn.get("function", ""), cn.get("voltage", ""), cn.get("cable", ""))
            made.append(f"{cn['from_element']}:{cn['from_terminal']} -> {cn['to_element']}:{cn['to_terminal']}")
        except KeyError as e:
            raise QetError(f"Conexión {i}: falta el campo {e}") from e
        except QetError as e:
            raise QetError(f"Conexión {i}: {e}. No se ha guardado ninguna conexión.") from e
    prj.save()
    return {"created": len(made), "connections": made}


@mcp.tool(title="Editar conductor")
def update_conductor(name: str, conductor: str, num: str | None = None, color: str | None = None,
                     section: str | None = None, function: str | None = None, voltage: str | None = None,
                     cable: str | None = None) -> dict:
    """Cambia los datos de un conductor. conductor: uuid o número de hilo (si es único)."""
    prj = open_project(name)
    c = _find_conductor(prj, conductor)
    for attr, val in (("num", num), ("conductor_color", color), ("conductor_section", section),
                      ("function", function), ("tension_protocol", voltage), ("cable", cable)):
        if val is not None:
            c.set(attr, val)
    prj.save()
    return {"uuid": c.get("uuid"), "num": c.get("num")}


@mcp.tool(title="Eliminar conductor")
def remove_conductor(name: str, conductor: str) -> dict:
    """Elimina un conductor (uuid o número de hilo si es único)."""
    prj = open_project(name)
    c = _find_conductor(prj, conductor)
    c.getparent().remove(c)
    prj.save()
    return {"removed": conductor}


def _find_conductor(prj: QetProject, ref: str):
    ref_s = ref.strip().strip("{}").lower()
    by_num = []
    for _, c in prj.conductors():
        if c.get("uuid", "").strip("{}").lower() == ref_s:
            return c
        if c.get("num", "").lower() == ref.strip().lower():
            by_num.append(c)
    if len(by_num) == 1:
        return by_num[0]
    if by_num:
        raise QetError(f"Hay {len(by_num)} conductores con número '{ref}': usa el uuid")
    raise QetError(f"No se encontró el conductor '{ref}'")


# ===================================================================== informes
@mcp.tool(title="Vista previa SVG")
def render_folio(name: str, folio: str = "", save: bool = True) -> dict:
    """Genera una vista previa SVG aproximada de un folio (marco, símbolos y conductores).
    Si save=true la guarda junto al proyecto como <proyecto>_folioN.svg. Devuelve el SVG."""
    prj = open_project(name)
    d = prj.folio(_folio_ref(folio))
    svg = render_folio_svg(prj, d)
    out = {"folio": prj.folio_number(d), "svg": svg}
    if save:
        p = prj.path.with_name(f"{prj.path.stem}_folio{prj.folio_number(d)}.svg")
        p.write_text(svg, "utf-8")
        out["file"] = str(p.relative_to(workspace()))
    return out


@mcp.tool(title="Validar proyecto")
def validate_project(name: str) -> dict:
    """Comprueba el proyecto. errors: conductores con extremos rotos, etiquetas repetidas en un folio, símbolos sin
    definición. warnings (por folio): renvíos sin enlazar y símbolos sin ningún conductor."""
    prj = open_project(name)
    res = prj.validate()
    return {"ok": not res["errors"], **res}


@mcp.tool(title="Lista de materiales")
def export_bom(name: str, save_csv: bool = True, lang: str = "es") -> dict:
    """Lista de materiales (etiqueta, designación, fabricante, referencia, folio, celda). Opcionalmente guarda CSV."""
    prj = open_project(name)
    rows = prj.bom_rows(lang)
    out: dict = {"rows": rows}
    if save_csv:
        p = prj.path.with_name(prj.path.stem + "_materiales.csv")
        p.write_text(rows_to_csv(rows), "utf-8-sig")
        out["file"] = str(p.relative_to(workspace()))
    return out


@mcp.tool(title="Lista de cableado")
def export_wire_list(name: str, save_csv: bool = True) -> dict:
    """Lista de conductores (número, desde/hasta con borne, color, sección...). Opcionalmente guarda CSV."""
    prj = open_project(name)
    rows = prj.wire_rows()
    out: dict = {"rows": rows}
    if save_csv:
        p = prj.path.with_name(prj.path.stem + "_cableado.csv")
        p.write_text(rows_to_csv(rows), "utf-8-sig")
        out["file"] = str(p.relative_to(workspace()))
    return out


# ============================================================ normativa chilena y tableros
def _cuadro_path(name: str, tablero: str) -> Path:
    if not re.fullmatch(r"[\w\-. ]{1,60}", tablero):
        raise QetError("Nombre de tablero no válido")
    return project_path(name).with_name(f"{project_path(name).stem}_cuadro_{tablero}.json")


def _cargar_cuadro(name: str, tablero: str) -> dict:
    p = _cuadro_path(name, tablero)
    if not p.is_file():
        raise QetError(f"No hay cuadro de carga guardado para el tablero {tablero}. Usa cuadro_de_carga primero.")
    return json.loads(p.read_text("utf-8"))


@mcp.tool(title="Cuadro de carga")
def cuadro_de_carga(name: str, circuitos: list[dict], tablero: str = "TD-01", descripcion: str = "",
                    tension_v: float = 380, alimentador: dict | None = None, metodo: str = "B1",
                    temp_servicio: Literal[70, 90] = 90, temp_ambiente: float = 30, factor_demanda: float = 1.0,
                    serie: Literal["mm2", "awg"] = "mm2", dibujar: bool = True, unifilar: bool = False,
                    multifilar: bool = False) -> dict:
    """Calcula el cuadro de carga de un tablero según la normativa chilena y lo dibuja en el proyecto.

    circuitos: lista de {descripcion, tipo, ...}. tipo: alumbrado | enchufes | mixto | fuerza | motor | vdf | reserva.
      Potencia: potencia_w (eléctrica por unidad) y cantidad, o potencia_kw / potencia_hp (en motores y vdf es la
      potencia en el eje; se divide por rendimiento, 0,9 por defecto), o corriente_a (dato de placa).
      Opcionales: circuito ('C1'), fases (1 o 3; motores 3), fase (R/S/T; si falta se equilibra solo), cos_phi,
      largo_m (para caída de tensión), metodo, temp_servicio, temp_ambiente, conductores_en_ducto, neutro,
      regimen y minutos (motores no permanentes, tabla 7.1), factor_servicio, diferencial_ma (30; 0 = sin),
      proteccion_a, curva, seccion_mm2 (forzar y verificar), guardamotor (true).
    alimentador: {largo_m, tipo ('subalimentador' o 'alimentador'), metodo, temp_servicio, temp_ambiente,
      conductores_en_ducto, proteccion_a, seccion_mm2}.
    metodo / temp_servicio / temp_ambiente: valores por defecto de los circuitos (RIC N°04 tabla 4.4: 70 °C A1, B1, E;
      90 °C A1, A2, B1, B2, D1, D2, E, F).
    dibujar: agrega un folio con la tabla; unifilar / multifilar: agrega también esos diagramas.
    Guarda el cálculo (JSON) y un CSV junto al proyecto.
    """
    prj = open_project(name)
    res = tableros.calcular_cuadro(
        {"nombre": tablero, "descripcion": descripcion, "tension_v": tension_v, "alimentador": alimentador or {},
         "metodo": metodo, "temp_servicio": temp_servicio, "temp_ambiente": temp_ambiente,
         "factor_demanda": factor_demanda, "serie": serie}, circuitos)
    jp = _cuadro_path(name, tablero)
    jp.write_text(json.dumps(res, ensure_ascii=False, indent=1), "utf-8")
    cp = jp.with_suffix(".csv")
    cp.write_text(rows_to_csv(tableros.filas_csv(res)), "utf-8-sig")
    folios: dict[str, list[int]] = {}
    if dibujar:
        folios["cuadro"] = tableros.dibujar_cuadro(prj, library, res)
    if unifilar:
        folios["unifilar"] = tableros.dibujar_unifilar(prj, library, res)
    if multifilar:
        folios["multifilar"] = tableros.dibujar_multifilar(prj, library, res)
    if folios:
        prj.refresh_report_texts()
        prj.save()
    resumen = [{k: f[k] for k in ("circuito", "descripcion", "fase", "potencia_w", "corriente_a", "conductor",
                                  "caida_total_pct", "notas")}
               | {"proteccion": f"{f['proteccion']['polos']} {f['proteccion']['in_a']} A {f['proteccion']['curva']}",
                  "diferencial": (f"{f['diferencial']['polos']} {f['diferencial']['in_a'] or ''} A "
                                  f"{f['diferencial']['ma']} mA") if f["diferencial"] else "-"}
               for f in res["circuitos"]]
    return {"tablero": res["tablero"], "circuitos": resumen, "alimentador": res["alimentador"],
            "totales": res["totales"], "notas": res["notas"], "folios": folios,
            "archivos": [str(jp.relative_to(workspace())), str(cp.relative_to(workspace()))]}


@mcp.tool(title="Generar unilineal")
def generar_unifilar(name: str, tablero: str = "TD-01", titulo: str = "") -> dict:
    """Agrega al proyecto el diagrama unilineal del tablero a partir del último cuadro_de_carga guardado: llegada
    del alimentador, protección general, barra y, por circuito, termomagnético, diferencial y salida con sus datos."""
    prj = open_project(name)
    folios = tableros.dibujar_unifilar(prj, library, _cargar_cuadro(name, tablero), titulo)
    prj.refresh_report_texts()
    prj.save()
    return {"folios": folios}


@mcp.tool(title="Generar multilineal")
def generar_multifilar(name: str, tablero: str = "TD-01", titulo: str = "") -> dict:
    """Agrega el diagrama multilineal del tablero desde el último cuadro_de_carga: barras L1 L2 L3 N PE con los
    colores del RIC N°04, protección general, termomagnéticos y diferenciales por polo, guardamotor y motor en los
    circuitos de motor. Si no caben, las barras siguen en otro folio con renvíos enlazados."""
    prj = open_project(name)
    folios = tableros.dibujar_multifilar(prj, library, _cargar_cuadro(name, tablero), titulo)
    prj.refresh_report_texts()
    prj.save()
    return {"folios": folios}


@mcp.tool(title="Consultar normativa")
def consultar_normativa(tema: Literal["", "colores", "secciones", "caida_tension", "protecciones", "motores",
                                      "tableros", "demanda", "capacidad"] = "",
                        metodo: str = "B1", temp_servicio: Literal[70, 90] = 90) -> dict:
    """Resumen de la normativa eléctrica chilena para BT con su fuente (pliegos RIC de la SEC y NCh Elec. 4/2003).
    tema vacío: todos los temas. tema='capacidad': tabla 4.4 del RIC N°04 para el método y temperatura indicados."""
    if tema == "capacidad":
        filas = []
        for s in sorted(set(normativa.SERIE_MM2) | set(normativa.SERIE_AWG)):
            it = normativa.ampacidad(s, metodo, temp_servicio)
            if it is not None:
                filas.append({"seccion": normativa.nombre_seccion(s), "corriente_a": it})
        return {"fuente": "RIC N°04 tabla 4.4", "metodo": metodo.upper(),
                "descripcion": normativa.DESCRIPCION_METODOS.get(metodo.upper(), ""), "temp_servicio": temp_servicio,
                "temp_ambiente_base": "20 °C (suelo)" if metodo.upper() in ("D1", "D2") else "30 °C",
                "tabla": filas}
    if tema:
        return {tema: normativa.REGLAS[tema]}
    return {"temas": normativa.REGLAS, "metodos_instalacion": normativa.DESCRIPCION_METODOS}


@mcp.tool(title="Dimensionar conductor")
def dimensionar_conductor(corriente_a: float, largo_m: float = 0, fases: Literal[1, 3] = 3, tension_v: float = 380,
                          metodo: str = "B1", temp_servicio: Literal[70, 90] = 90, temp_ambiente: float = 30,
                          conductores_en_ducto: int = 3, caida_max_pct: float = 3, seccion_minima: float = 1.5,
                          motor: bool = False, serie: Literal["mm2", "awg"] = "mm2") -> dict:
    """Sección mínima para una corriente según RIC N°04 (Ic = It·fn·ft) y la caída de tensión permitida.
    motor=true aplica 1,25·In (RIC N°07 5.5.2). tension_v: entre fases (3F) o fase-neutro (1F)."""
    i_dis = corriente_a * (1.25 if motor else 1)
    prot = normativa.proteccion_normalizada(i_dis)
    r = normativa.elegir_seccion(max(prot, i_dis), metodo=metodo.upper(), temp_servicio=temp_servicio,
                                 temp_ambiente=temp_ambiente, conductores=conductores_en_ducto, minima=seccion_minima,
                                 serie_=normativa.serie(serie), caida_max_pct=caida_max_pct, largo_m=largo_m,
                                 i_carga=corriente_a, fases=fases, tension_ref=tension_v)
    return {"corriente_diseno_a": round(i_dis, 2), "proteccion_a": prot, "seccion": normativa.nombre_seccion(r["seccion"]),
            "seccion_pe": normativa.nombre_seccion(normativa.seccion_pe(r["seccion"], normativa.serie(serie))),
            "capacidad_corregida_a": r["capacidad_a"], "caida_v": r["caida_v"], "caida_pct": r["caida_pct"],
            "criterio": r["criterio"],
            "factores": {"fn": normativa.factor_agrupamiento(conductores_en_ducto),
                         "ft": normativa.factor_temperatura(temp_ambiente, temp_servicio, metodo.upper())}}


# ============================================================ importar/exportar
@mcp.tool(title="Descargar proyecto")
def download_project(name: str, encoding: Literal["text", "base64"] = "text") -> dict:
    """Devuelve el contenido del .qet para guardarlo fuera del servidor (texto XML o base64)."""
    p = project_path(name)
    if not p.is_file():
        raise QetError(f"No existe {p.name}")
    data = p.read_bytes()
    return {"file": p.name, "encoding": encoding,
            "content": data.decode("utf-8") if encoding == "text" else base64.b64encode(data).decode()}


@mcp.tool(title="Subir proyecto")
def upload_project(name: str, content: str, encoding: Literal["text", "base64"] = "text",
                   overwrite: bool = False) -> dict:
    """Sube un .qet existente (contenido XML o base64) al espacio de trabajo para editarlo."""
    p = project_path(name)
    if p.exists() and not overwrite:
        raise QetError(f"{p.name} ya existe (usa overwrite=true)")
    data = content.encode("utf-8") if encoding == "text" else base64.b64decode(content)
    if not re.search(rb"<project[\s>]", data[:4096]):
        raise QetError("El contenido no parece un proyecto QElectroTech (<project>)")
    tmp = p.with_suffix(".upload")
    tmp.write_bytes(data)
    try:
        prj = QetProject.load(tmp)
    except Exception as e:  # noqa: BLE001
        tmp.unlink()
        raise QetError(f"El archivo no es un .qet válido: {e}") from e
    tmp.replace(p)
    prj = QetProject.load(p)
    return {"file": p.name, "title": prj.root.get("title", ""), "folios": len(prj.folios)}


@mcp.tool(title="Eliminar proyecto")
def delete_project(name: str) -> dict:
    """Borra un proyecto .qet del espacio de trabajo."""
    p = project_path(name)
    if not p.is_file():
        raise QetError(f"No existe {p.name}")
    p.unlink()
    return {"deleted": p.name}


# ========================================================================= main
def _http_app(path: str):
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.responses import JSONResponse

    app = mcp.streamable_http_app(
        streamable_http_path=path,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    token = os.environ.get("QET_MCP_TOKEN", "")

    async def asgi(scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/healthz":
            await JSONResponse({"ok": True})(scope, receive, send)
            return
        if token and scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            if headers.get(b"authorization", b"").decode() != f"Bearer {token}":
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await app(scope, receive, send)

    return asgi


def main() -> None:
    ap = argparse.ArgumentParser(description="Servidor MCP para QElectroTech")
    ap.add_argument("--http", action="store_true", help="usar transporte streamable-http en vez de stdio")
    ap.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    ap.add_argument("--path", default="/mcp")
    ap.add_argument("--prefetch", action="store_true", help="descargar e indexar la biblioteca y salir")
    args = ap.parse_args()

    if args.prefetch:
        print(f"{len(library.index())} símbolos indexados en {library.root}")
        return
    if not args.http:
        mcp.run("stdio")
        return
    import uvicorn

    if not os.environ.get("QET_MCP_TOKEN"):
        print("AVISO: QET_MCP_TOKEN no está definido; el servidor HTTP queda sin autenticación.")
    uvicorn.run(_http_app(args.path), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
