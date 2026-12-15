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
def create_project(name: str, title: str = "", author: str = "", folios: int = 1, cols: int = 17, rows: int = 8,
                   colsize: int = 60, rowsize: int = 80, overwrite: bool = False) -> dict:
    """Crea un proyecto .qet nuevo con N folios vacíos.

    cols/rows/colsize/rowsize definen la rejilla del marco (por defecto la de QElectroTech: 17x8, 60x80 px).
    """
    path = project_path(name)
    if path.exists() and not overwrite:
        raise QetError(f"{path.name} ya existe (usa overwrite=true para reemplazarlo)")
    prj = QetProject.new(path, title or path.stem, author, cols, rows, colsize, rowsize)
    for i in range(max(0, folios)):
        prj.add_folio(title=f"Folio {i + 1}" if folios > 1 else (title or path.stem))
    prj.save()
    return {"file": path.name, "folios": len(prj.folios)}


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
                      | {"connected": (el.get("uuid"), t["uuid"]) in connected} for t in prj.terminals(el)],
    }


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
    """Comprueba el proyecto: conductores rotos, etiquetas repetidas, símbolos sin definición o sin conexiones."""
    prj = open_project(name)
    issues = prj.validate()
    return {"ok": not issues, "issues": issues}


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
