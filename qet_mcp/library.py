"""Biblioteca de símbolos de QElectroTech (colección oficial qelectrotech-elements).

Se descarga con git la primera vez (o se usa la ruta de QET_ELEMENTS_DIR) y se
indexa en un JSON en caché para poder buscar símbolos rápidamente.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from .errors import QetError

ELEMENTS_REPO = "https://github.com/qelectrotech/qelectrotech-elements.git"
INDEX_VERSION = 2
PREFERRED_LANGS = ("es", "en", "fr")

# Orientación de bornes: letra en los .elmt -> entero en los .qet (Qet::Orientation)
ORIENTATION_TO_INT = {"n": 0, "e": 1, "s": 2, "w": 3}

# Términos habituales (España / Latinoamérica) que la biblioteca nombra de otra forma.
# Sustituyen a la palabra buscada: inclúyela en la lista si también debe buscarse tal cual.
SYNONYMS: dict[str, list[str]] = {
    "guardamotor": ["disyuntor termico magnetico", "disjoncteur moteur", "gv2"],
    "guardamotores": ["disyuntor termico magnetico", "gv2"],
    "termomagnetico": ["termico magnetico", "magneto"],
    "magnetotermico": ["termico magnetico", "magneto"],
    "automatico": ["automatico", "disyuntor"],
    "diferencial": ["diferencial", "residual", "ddr"],
    "bornera": ["borne", "clema", "terminal"],
    "regleta": ["borne", "clema", "terminal"],
    "clema": ["clema", "borne", "terminal"],
    "contactor": ["contactor", "contacteur"],
    "rele": ["rele", "relais", "relay"],
    "termico": ["termico", "thermique", "thermal"],
    "piloto": ["piloto", "voyant", "lampara", "indicador"],
    "baliza": ["voyant", "lampara", "indicador"],
    "selector": ["selector", "commutateur", "conmutador"],
    "seta": ["paro de emergencia", "arret urgence"],
    "emergencia": ["emergencia", "urgence", "emergency"],
    "fuente": ["fuente", "alimentacion", "source"],
    "variador": ["variador", "convertidor de frecuencia", "variateur"],
    "plc": ["plc", "automate", "controlador logico"],
    "fusible": ["fusible", "fuse"],
    "transformador": ["transformador", "transfo"],
    "enchufe": ["enchufe", "toma", "prise"],
    "tierra": ["tierra", "terre", "ground", "pe"],
}


def default_library_dir() -> Path:
    env = os.environ.get("QET_ELEMENTS_DIR")
    if env:
        return Path(env).expanduser().resolve()
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return cache / "qet-mcp" / "qelectrotech-elements"


def pick_name(names: dict[str, str], lang: str = "es") -> str:
    for code in (lang, *PREFERRED_LANGS):
        if names.get(code):
            return names[code]
    return next(iter(names.values()), "")


def read_names(node: etree._Element | None) -> dict[str, str]:
    if node is None:
        return {}
    return {n.get("lang", ""): (n.text or "").strip() for n in node.findall("name")}


@dataclass
class TerminalDef:
    index: int
    uuid: str | None
    name: str
    orientation: str  # n/e/s/w
    x: float
    y: float
    type: str

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "name": self.name,
            "orientation": self.orientation,
            "x": self.x,
            "y": self.y,
            "type": self.type,
        }


def parse_terminals(definition: etree._Element) -> list[TerminalDef]:
    desc = definition.find("description")
    out: list[TerminalDef] = []
    if desc is None:
        return out
    for i, t in enumerate(desc.iter("terminal")):
        out.append(
            TerminalDef(
                index=i,
                uuid=t.get("uuid"),
                name=t.get("name", ""),
                orientation=t.get("orientation", "n"),
                x=float(t.get("x", 0)),
                y=float(t.get("y", 0)),
                type=t.get("type", "Generic"),
            )
        )
    return out


class ElementLibrary:
    def __init__(self, root: Path | None = None, auto_download: bool = True):
        self.root = (root or default_library_dir()).resolve()
        self.auto_download = auto_download
        self._index: list[dict] | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ setup
    def ensure_available(self) -> None:
        if self.root.is_dir() and any(self.root.glob("*/qet_directory")):
            return
        if not self.auto_download:
            raise QetError(
                f"No se encuentra la biblioteca de símbolos en {self.root}. "
                "Define QET_ELEMENTS_DIR o habilita la descarga automática."
            )
        self.root.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", "1", "-q", ELEMENTS_REPO, str(self.root)],
            check=True,
            timeout=900,
        )

    def resolve(self, rel_path: str) -> Path:
        rel = rel_path.strip().lstrip("/")
        for prefix in ("embed://import/", "common://"):
            if rel.startswith(prefix):
                rel = rel[len(prefix):]
        path = (self.root / rel).resolve()
        if not str(path).startswith(str(self.root) + os.sep) or path.suffix != ".elmt":
            raise QetError(f"Ruta de símbolo no válida: {rel_path}")
        if not path.is_file():
            raise QetError(f"No existe el símbolo {rel}. Usa search_elements para encontrarlo.")
        return path

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    # ------------------------------------------------------------------ index
    @property
    def index_file(self) -> Path:
        return self.root / ".qet_mcp_index.json"

    def index(self) -> list[dict]:
        with self._lock:
            if self._index is not None:
                return self._index
            self.ensure_available()
            if self.index_file.is_file():
                data = json.loads(self.index_file.read_text("utf-8"))
                if data.get("version") == INDEX_VERSION:
                    self._index = data["elements"]
                    return self._index
            self._index = self._build_index()
            self.index_file.write_text(
                json.dumps({"version": INDEX_VERSION, "elements": self._index}, ensure_ascii=False),
                "utf-8",
            )
            return self._index

    def _category_names(self, directory: Path, cache: dict) -> list[str]:
        parts = []
        cur = directory
        while cur != self.root and cur != cur.parent:
            if cur not in cache:
                qd = cur / "qet_directory"
                names = {}
                if qd.is_file():
                    try:
                        names = read_names(etree.parse(str(qd)).getroot().find("names"))
                    except etree.XMLSyntaxError:
                        pass
                cache[cur] = pick_name(names) or cur.name
            parts.append(cache[cur])
            cur = cur.parent
        return list(reversed(parts))

    def _build_index(self) -> list[dict]:
        entries = []
        cat_cache: dict = {}
        parser = etree.XMLParser(remove_blank_text=True, recover=True)
        for path in sorted(self.root.rglob("*.elmt")):
            try:
                root = etree.parse(str(path), parser).getroot()
            except Exception:
                continue
            if root is None or root.tag != "definition":
                continue
            names = read_names(root.find("names"))
            infos = {
                i.get("name"): (i.text or "").strip()
                for i in root.iterfind("elementInformations/elementInformation")
            }
            entries.append(
                {
                    "path": self.rel(path),
                    "names": {k: v for k, v in names.items() if k in ("es", "en", "fr", "de", "pt")},
                    "category": " / ".join(self._category_names(path.parent, cat_cache)),
                    "link_type": root.get("link_type", "simple"),
                    "terminals": sum(1 for _ in root.iter("terminal")),
                    "manufacturer": infos.get("manufacturer", ""),
                    "reference": infos.get("manufacturer_reference", ""),
                }
            )
        return entries

    # ----------------------------------------------------------------- search
    def search(self, query: str, lang: str = "es", limit: int = 25, category: str = "") -> list[dict]:
        import unicodedata

        def norm(s: str) -> str:
            s = unicodedata.normalize("NFKD", s.lower())
            return "".join(c for c in s if not unicodedata.combining(c))

        # Cada palabra de la consulta es un grupo de alternativas (sinónimos);
        # una alternativa de varias palabras exige todas ellas.
        groups = [[alt.split() for alt in SYNONYMS.get(w, [w])] for w in norm(query).split() if w]
        cat = norm(category)
        scored = []
        for e in self.index():
            hay_names = norm(" ".join(e["names"].values()))
            hay = " ".join([hay_names, norm(e["path"]), norm(e["category"]), norm(e["manufacturer"]), norm(e["reference"])])
            if cat and cat not in norm(e["path"] + " " + e["category"]):
                continue
            score = 0
            for alts in groups:
                hits = [a for a in alts if all(x in hay for x in a)]
                if not hits:
                    break
                score += 3 if any(all(x in hay_names for x in a) for a in hits) else 1
            else:
                if "/98_graphics/" in e["path"] or "/20_manufacturers_articles/" in e["path"]:
                    score -= 1
                if "/10_allpole/" in e["path"]:
                    score += 1
                scored.append((score, e))
        scored.sort(key=lambda t: (-t[0], t[1]["path"]))
        return [
            {
                "path": e["path"],
                "name": pick_name(e["names"], lang),
                "category": e["category"],
                "link_type": e["link_type"],
                "terminals": e["terminals"],
                **({"manufacturer": e["manufacturer"]} if e["manufacturer"] else {}),
                **({"reference": e["reference"]} if e["reference"] else {}),
            }
            for _, e in scored[:limit]
        ]

    def categories(self, parent: str = "", lang: str = "es") -> list[dict]:
        self.ensure_available()
        base = (self.root / parent).resolve() if parent else self.root
        if not str(base).startswith(str(self.root)) or not base.is_dir():
            raise QetError(f"Categoría no válida: {parent}")
        out = []
        for d in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
            qd = d / "qet_directory"
            names = read_names(etree.parse(str(qd)).getroot().find("names")) if qd.is_file() else {}
            out.append(
                {
                    "path": self.rel(d),
                    "name": pick_name(names, lang) or d.name,
                    "subcategories": sum(1 for p in d.iterdir() if p.is_dir()),
                    "elements": sum(1 for _ in d.glob("*.elmt")),
                }
            )
        return out

    # ------------------------------------------------------------- definition
    def load_definition(self, rel_path: str) -> etree._Element:
        path = self.resolve(rel_path)
        parser = etree.XMLParser(remove_blank_text=True)
        return etree.parse(str(path), parser).getroot()

    def directory_names(self, rel_dir: str) -> dict[str, str]:
        qd = self.root / rel_dir / "qet_directory"
        if not qd.is_file():
            return {}
        return read_names(etree.parse(str(qd)).getroot().find("names"))
