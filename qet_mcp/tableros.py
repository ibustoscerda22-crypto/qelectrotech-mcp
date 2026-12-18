"""Cuadro de carga de un tablero y generación de su unilineal, multilineal y tabla en QElectroTech.

calcular_cuadro() dimensiona cada circuito según la normativa chilena (ver normativa.py) y devuelve un
diccionario que las funciones dibujar_* convierten en folios.
"""

from __future__ import annotations

import math

from lxml import etree

from . import normativa as n
from .errors import QetError
from .library import ElementLibrary
from .project import QetProject

TIPOS = ("alumbrado", "enchufes", "mixto", "fuerza", "motor", "vdf", "reserva")
COS_PHI = {"alumbrado": 0.95, "enchufes": 0.9, "mixto": 0.9, "fuerza": 0.9, "motor": 0.85, "vdf": 0.95,
           "reserva": 1.0}
PROTECCION_MINIMA = {"alumbrado": 10, "enchufes": 16, "mixto": 16}
SIMBOLOS = {
    "tm_1l": "10_electric/11_singlepole/200_fuses_protective_gears/11_circuit_breakers/disjonct-m.elmt",
    "dif_1l": "10_electric/11_singlepole/200_fuses_protective_gears/50_residual_current_circuit_breaker/rccb.elmt",
    "tm_1pn": "10_electric/10_allpole/200_fuses_protective_gears/11_circuit_breakers/disjonct-m_1fn.elmt",
    "tm_3p": "10_electric/10_allpole/200_fuses_protective_gears/11_circuit_breakers/disjonct-m_3f.elmt",
    "tm_3pn": "10_electric/10_allpole/200_fuses_protective_gears/11_circuit_breakers/disjonct-m_3fn.elmt",
    "dif_2p": "10_electric/10_allpole/200_fuses_protective_gears/50_residual_current_circuit_breaker/ddr2.elmt",
    "dif_3p": "10_electric/10_allpole/200_fuses_protective_gears/50_residual_current_circuit_breaker/ddr4.elmt",
    "dif_4p": "10_electric/10_allpole/200_fuses_protective_gears/50_residual_current_circuit_breaker/ddr5.elmt",
    "guardamotor": "10_electric/10_allpole/200_fuses_protective_gears/12_magneto_thermal_circuit_breakers/gv2p.elmt",
    "motor_3f": "10_electric/10_allpole/391_consumers_actuators/10_engines/moteur_tri.elmt",
    "nodo": "10_electric/10_allpole/114_connections/bod.elmt",
    "salida": "mcp/salida_circuito.elmt",
    "llegada": "mcp/llegada_alimentador.elmt",
    "motor_1l": "mcp/motor_unifilar.elmt",
    "renvio_sale": "10_electric/10_allpole/100_folio_referencing/02going_arrow.elmt",
    "renvio_llega": "10_electric/10_allpole/100_folio_referencing/01coming_arrow.elmt",
}


def _f(v, d=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _fmt(v: float, dec: int = 1) -> str:
    return (f"{v:.{dec}f}".rstrip("0").rstrip(".") if dec else f"{v:.0f}").replace(".", ",")


# ====================================================================== cálculo
def calcular_cuadro(tablero: dict, circuitos: list[dict]) -> dict:
    """Dimensiona circuitos y alimentador. Ver la herramienta cuadro_de_carga para los campos."""
    if not circuitos:
        raise QetError("Indica al menos un circuito")
    nombre = str(tablero.get("nombre") or "TD-01")
    v_ll = _f(tablero.get("tension_v"), 380)
    v_fn = _f(tablero.get("tension_fn_v"), 220 if v_ll == 380 else round(v_ll / math.sqrt(3)))
    serie = n.serie(tablero.get("serie", "mm2"))
    rho = _f(tablero.get("rho"), n.RHO_CU)
    dv_total_max = _f(tablero.get("caida_total_max_pct"), 5.0)
    defaults = {"metodo": str(tablero.get("metodo", "B1")).upper(),
                "temp_servicio": int(_f(tablero.get("temp_servicio"), 90)),
                "temp_ambiente": _f(tablero.get("temp_ambiente"), 30)}
    notas_tablero: list[str] = []

    filas = []
    usados = set()
    for k, c in enumerate(circuitos, 1):
        tipo = str(c.get("tipo", "fuerza")).lower()
        if tipo not in TIPOS:
            raise QetError(f"Circuito {k}: tipo '{tipo}' no válido. Usa: {', '.join(TIPOS)}")
        cid = str(c.get("circuito") or f"C{k}")
        if cid in usados:
            raise QetError(f"Circuito repetido: {cid}")
        usados.add(cid)
        es_motor = tipo in ("motor", "vdf")
        fases = int(_f(c.get("fases"), 3 if es_motor else 1))
        if fases not in (1, 3):
            raise QetError(f"{cid}: fases debe ser 1 o 3")
        cant = int(_f(c.get("cantidad"), 1)) or 1
        cos = _f(c.get("cos_phi"), COS_PHI[tipo])
        eta = _f(c.get("rendimiento"), 0.9)
        notas: list[str] = []
        # Potencia eléctrica y corriente
        p_mec = None
        if c.get("potencia_hp") is not None:
            p_mec = _f(c["potencia_hp"]) * n.HP_KW * 1000
        elif c.get("potencia_kw") is not None and es_motor:
            p_mec = _f(c["potencia_kw"]) * 1000
        if p_mec is not None:
            p_unit = p_mec / eta
        elif c.get("potencia_kw") is not None:
            p_unit = _f(c["potencia_kw"]) * 1000
        else:
            p_unit = _f(c.get("potencia_w"), 0)
        v_ref = v_ll if fases == 3 else v_fn
        if c.get("corriente_a") is not None:  # dato de placa
            i_unit = _f(c["corriente_a"])
            if not p_unit:
                p_unit = (math.sqrt(3) * v_ll if fases == 3 else v_fn) * i_unit * cos
        else:
            i_unit = n.corriente(p_unit, v_ll if fases == 3 else v_fn, fases, cos)
        p_tot, i = p_unit * cant, i_unit * cant
        if tipo == "reserva":
            p_tot = i = 0.0
        if es_motor and cant > 1:
            notas.append("Varios motores en un circuito: el RIC N°07 5.6.3.8 exige partidor individual por motor.")

        # Corriente de diseño
        if es_motor:
            f = n.factor_motor(c.get("regimen", "permanente"), _f(c.get("minutos"), 60))
            # Grupo de motores iguales: 1,25·In de uno + In del resto (RIC N°07 5.5.5)
            i_dis = i_unit * f + i_unit * (cant - 1) if cant > 1 else i * f
            if f != 1.25:
                notas.append(f"Factor de régimen {f} (RIC N°07 tabla 7.1).")
        else:
            i_dis = i * _f(c.get("factor_diseno"), 1.0)

        # Protección termomagnética
        if c.get("proteccion_a"):
            prot = int(_f(c["proteccion_a"]))
        elif tipo == "reserva":
            prot = int(_f(c.get("proteccion_a"), 16))
        else:  # mínimos usuales: 10 A alumbrado, 16 A enchufes
            prot = n.proteccion_normalizada(max(i_dis, PROTECCION_MINIMA.get(tipo, 1)))
        curva = str(c.get("curva") or ("D" if tipo == "motor" else "C"))
        neutro = bool(c.get("neutro", fases == 1 or tipo not in ("motor", "vdf", "fuerza")))
        polos_tm = "1P+N" if fases == 1 else ("3P+N" if neutro else "3P")

        # Diferencial
        dif_ma = int(_f(c.get("diferencial_ma"), 30))
        dif = None
        if dif_ma:
            if prot > n.DIFERENCIALES_A[-1]:
                dif = {"in_a": None, "ma": dif_ma, "polos": "relé + toroide",
                       "nota": "Sobre 125 A: relé diferencial con toroide"}
            else:
                dif = {"in_a": next(d for d in n.DIFERENCIALES_A if d >= prot), "ma": dif_ma,
                       "polos": "2P" if fases == 1 else ("4P" if neutro else "3P")}
            if tipo == "vdf":
                dif["tipo"] = "B"
                notas.append("Variador: diferencial tipo B (o el que indique el fabricante del VDF).")
        else:
            if tipo in ("motor", "vdf"):
                notas.append("FALTA diferencial: todo motor debe tener protector diferencial (RIC N°07 5.6.2.9).")
            elif tipo in ("enchufes", "alumbrado", "mixto"):
                notas.append("Sin diferencial: enchufes y alumbrado de uso general requieren 30 mA (RIC N°10, RIC N°05).")

        # Guardamotor y otras exigencias de motores
        guarda = None
        if tipo == "motor" and c.get("guardamotor", True):
            fs = _f(c.get("factor_servicio"), 1.0)
            tope = 1.25 if fs >= 1.15 else 1.15
            guarda = {"ajuste_a": round(i_unit, 2), "maximo_a": round(i_unit * tope, 2)}
            if i_unit >= 3:
                notas.append("Motor ≥ 3 A: termomagnético y guardamotor dedicados (RIC N°07 5.4.11).")
        if es_motor:
            kw = (p_mec or p_unit * eta) / 1000
            if kw >= 5 * n.HP_KW - 1e-6:
                notas.append("Motor ≥ 5 HP: protección de asimetría obligatoria (RIC N°07 5.6.2.8).")

        minima = n.SECCION_MINIMA.get(tipo, 2.5)
        if es_motor and (p_mec or 0) > 3 * n.HP_KW * 1000:
            minima = max(minima, 2.5)
        conductores = int(_f(c.get("conductores_en_ducto"), 2 if fases == 1 else 3))
        filas.append({
            "circuito": cid, "descripcion": str(c.get("descripcion", "")), "tipo": tipo, "cantidad": cant,
            "potencia_unit_w": round(p_unit), "potencia_w": round(p_tot), "fases": fases,
            "fase": str(c.get("fase", "")).upper() if fases == 1 else "RST", "neutro": neutro, "cos_phi": cos,
            "corriente_a": round(i, 2), "corriente_diseno_a": round(i_dis, 2),
            "proteccion": {"in_a": prot, "curva": curva, "polos": polos_tm}, "diferencial": dif,
            "guardamotor": guarda, "largo_m": _f(c.get("largo_m"), 0),
            "metodo": str(c.get("metodo", defaults["metodo"])).upper(),
            "temp_servicio": int(_f(c.get("temp_servicio"), defaults["temp_servicio"])),
            "temp_ambiente": _f(c.get("temp_ambiente"), defaults["temp_ambiente"]),
            "conductores_en_ducto": conductores, "seccion_minima": minima,
            "seccion_forzada": _f(c.get("seccion_mm2"), 0) or None, "notas": notas,
        })

    # Equilibrio de fases: los monofásicos sin fase asignada van a la fase menos cargada
    carga = {"R": 0.0, "S": 0.0, "T": 0.0}
    for f in filas:
        if f["fases"] == 3:
            for ph in carga:
                carga[ph] += f["potencia_w"] / 3
        elif f["fase"] in carga:
            carga[f["fase"]] += f["potencia_w"]
        elif f["fase"]:
            raise QetError(f"{f['circuito']}: fase '{f['fase']}' no válida (R, S o T)")
    for f in sorted((f for f in filas if f["fases"] == 1 and not f["fase"]), key=lambda f: -f["potencia_w"]):
        f["fase"] = min(carga, key=carga.get)
        carga[f["fase"]] += f["potencia_w"]

    # Alimentador: suma por fase con factor de demanda, + 25 % del motor mayor (RIC N°07 5.5.5)
    fd = _f(tablero.get("factor_demanda"), 1.0)
    i_fase = {ph: 0.0 for ph in carga}
    motores = []
    for f in filas:
        fases_de = list(carga) if f["fases"] == 3 else [f["fase"]]
        for ph in fases_de:
            i_fase[ph] += f["corriente_a"] if f["tipo"] in ("motor", "vdf") else f["corriente_a"] * fd
        if f["tipo"] in ("motor", "vdf"):
            motores.append((f["corriente_a"] / max(f["cantidad"], 1), fases_de))
    if motores:
        i_max, fases_m = max(motores)
        for ph in fases_m:
            i_fase[ph] += 0.25 * i_max
    i_alim = max(i_fase.values())
    alim_cfg = dict(tablero.get("alimentador") or {})
    alim_tipo = str(alim_cfg.get("tipo", "subalimentador"))
    hay_mono = any(f["fases"] == 1 for f in filas)
    hay_tri = any(f["fases"] == 3 for f in filas)
    alim_fases = 3 if (hay_tri or len({f["fase"] for f in filas if f["fases"] == 1}) > 1) else 1
    prot_gral = int(_f(alim_cfg.get("proteccion_a"), 0)) or n.proteccion_normalizada(max(i_alim, 1))
    prot_max_circ = max(f["proteccion"]["in_a"] for f in filas)
    if prot_gral <= prot_max_circ:
        notas_tablero.append(f"La protección general ({prot_gral} A) no supera la mayor de los circuitos "
                             f"({prot_max_circ} A): revisa la selectividad.")
    v_alim = v_ll if alim_fases == 3 else v_fn
    sel = n.elegir_seccion(
        prot_gral, metodo=str(alim_cfg.get("metodo", defaults["metodo"])).upper(),
        temp_servicio=int(_f(alim_cfg.get("temp_servicio"), defaults["temp_servicio"])),
        temp_ambiente=_f(alim_cfg.get("temp_ambiente"), defaults["temp_ambiente"]),
        conductores=int(_f(alim_cfg.get("conductores_en_ducto"), 3)),
        minima=_f(alim_cfg.get("seccion_minima"), n.SECCION_MINIMA.get(alim_tipo, 2.5)), serie_=serie,
        caida_max_pct=_f(tablero.get("caida_alimentador_max_pct"), 3.0), largo_m=_f(alim_cfg.get("largo_m"), 0),
        i_carga=i_alim, fases=alim_fases, tension_ref=v_alim, rho=rho)
    if alim_cfg.get("seccion_mm2"):
        s = _f(alim_cfg["seccion_mm2"])
        ic = n.capacidad_corregida(s, str(alim_cfg.get("metodo", defaults["metodo"])).upper(),
                                   int(_f(alim_cfg.get("temp_servicio"), defaults["temp_servicio"])),
                                   _f(alim_cfg.get("temp_ambiente"), defaults["temp_ambiente"]),
                                   int(_f(alim_cfg.get("conductores_en_ducto"), 3)))
        dv = n.caida_tension(i_alim, _f(alim_cfg.get("largo_m"), 0), s, alim_fases, rho)
        sel = {"seccion": s, "capacidad_a": round(ic or 0, 1), "caida_v": round(dv, 2),
               "caida_pct": round(100 * dv / v_alim, 2), "criterio": "indicada"}
        if ic is None or ic < prot_gral:
            notas_tablero.append(f"El alimentador de {n.nombre_seccion(s)} no queda protegido por {prot_gral} A.")
    alimentador = {
        "tipo": alim_tipo, "fases": alim_fases, "corriente_a": round(i_alim, 2),
        "corriente_por_fase_a": {k: round(v, 2) for k, v in i_fase.items()},
        "proteccion": {"in_a": prot_gral, "curva": str(alim_cfg.get("curva", "C")),
                       "polos": ("3P+N" if hay_mono else "3P") if alim_fases == 3 else "1P+N"},
        "seccion_mm2": sel["seccion"], "seccion_pe_mm2": max(n.seccion_pe(sel["seccion"], serie), 4.0),
        "capacidad_a": sel["capacidad_a"], "largo_m": _f(alim_cfg.get("largo_m"), 0),
        "caida_v": sel["caida_v"], "caida_pct": sel["caida_pct"], "criterio": sel["criterio"],
        "metodo": str(alim_cfg.get("metodo", defaults["metodo"])).upper(),
        "temp_servicio": int(_f(alim_cfg.get("temp_servicio"), defaults["temp_servicio"])),
    }
    alimentador["conductor"] = _texto_conductor(alim_fases, hay_mono or alim_fases == 1, alimentador["seccion_mm2"],
                                                alimentador["seccion_pe_mm2"], alimentador["temp_servicio"])

    # Secciones de los circuitos con el margen de caída que deja el alimentador
    margen = max(dv_total_max - sel["caida_pct"], 0.5)
    for f in filas:
        v_ref = v_ll if f["fases"] == 3 else v_fn
        if f["tipo"] == "reserva":
            s = f["seccion_forzada"] or n.SECCION_MINIMA["enchufes"]
            r = {"seccion": s, "capacidad_a": round(n.capacidad_corregida(s, f["metodo"], f["temp_servicio"],
                 f["temp_ambiente"], f["conductores_en_ducto"]) or 0, 1), "caida_v": 0, "caida_pct": 0,
                 "criterio": "reserva"}
        elif f["seccion_forzada"]:
            s = f["seccion_forzada"]
            ic = n.capacidad_corregida(s, f["metodo"], f["temp_servicio"], f["temp_ambiente"],
                                       f["conductores_en_ducto"])
            dv = n.caida_tension(f["corriente_a"], f["largo_m"], s, f["fases"], rho) if f["largo_m"] else 0
            r = {"seccion": s, "capacidad_a": round(ic or 0, 1), "caida_v": round(dv, 2),
                 "caida_pct": round(100 * dv / v_ref, 2), "criterio": "indicada"}
            req = max(f["proteccion"]["in_a"], f["corriente_diseno_a"])
            if ic is None or ic < req:
                f["notas"].append(f"La sección indicada no cumple: capacidad {r['capacidad_a']} A < {req} A.")
            if s < f["seccion_minima"]:
                f["notas"].append(f"Sección menor que la mínima ({_fmt(f['seccion_minima'])} mm², RIC N°04 5.4).")
        else:
            r = n.elegir_seccion(max(f["proteccion"]["in_a"], f["corriente_diseno_a"]), metodo=f["metodo"],
                                 temp_servicio=f["temp_servicio"], temp_ambiente=f["temp_ambiente"],
                                 conductores=f["conductores_en_ducto"], minima=f["seccion_minima"], serie_=serie,
                                 caida_max_pct=margen, largo_m=f["largo_m"], i_carga=f["corriente_a"],
                                 fases=f["fases"], tension_ref=v_ref, rho=rho)
        f.update({"seccion_mm2": r["seccion"], "seccion_pe_mm2": n.seccion_pe(r["seccion"], serie),
                  "capacidad_a": r["capacidad_a"], "caida_v": r["caida_v"], "caida_pct": r["caida_pct"],
                  "caida_total_pct": round(r["caida_pct"] + sel["caida_pct"], 2), "criterio_seccion": r["criterio"]})
        if f["caida_total_pct"] > dv_total_max:
            f["notas"].append(f"Caída total {_fmt(f['caida_total_pct'], 2)} % > {_fmt(dv_total_max)} %.")
        f["conductor"] = _texto_conductor(f["fases"], f["neutro"], f["seccion_mm2"], f["seccion_pe_mm2"],
                                          f["temp_servicio"])
        for k in ("seccion_forzada", "seccion_minima"):
            f.pop(k, None)

    p_fase = {ph: 0.0 for ph in carga}
    for f in filas:
        for ph in (list(p_fase) if f["fases"] == 3 else [f["fase"]]):
            p_fase[ph] += f["potencia_w"] / (3 if f["fases"] == 3 else 1)
    prom = sum(p_fase.values()) / 3
    deseq = 100 * (max(p_fase.values()) - min(p_fase.values())) / prom if prom and alim_fases == 3 else 0
    if deseq > 15:
        notas_tablero.append(f"Desequilibrio de fases {deseq:.0f} %: conviene repartir mejor los monofásicos.")
    notas_tablero.append("Prever 25 % de espacio de reserva en barras y riel DIN (RIC N°02 6.1.16.3).")
    notas_tablero.append("Adherir al tablero este cuadro de circuitos y el unilineal (RIC N°02 5.3.6).")
    return {
        "tablero": {"nombre": nombre, "tension_v": v_ll, "tension_fn_v": v_fn,
                    "descripcion": str(tablero.get("descripcion", "")), "factor_demanda": fd,
                    "caida_total_max_pct": dv_total_max, "rho": rho},
        "circuitos": filas,
        "alimentador": alimentador,
        "totales": {
            "potencia_instalada_w": round(sum(f["potencia_w"] for f in filas)),
            "potencia_por_fase_w": {k: round(v) for k, v in p_fase.items()},
            "desequilibrio_pct": round(deseq, 1),
            "corriente_alimentador_a": round(i_alim, 2),
        },
        "notas": notas_tablero,
    }


def _texto_conductor(fases: int, neutro: bool, s: float, pe: float, temp: int) -> str:
    vivos = (3 if fases == 3 else 1) + (1 if neutro else 0)
    return f"{vivos}x{_fmt(s)} + PE {_fmt(pe)} mm² {n.CONDUCTORES_TIPICOS.get(temp, '')}".strip()


def filas_csv(res: dict) -> list[dict]:
    out = []
    for f in res["circuitos"]:
        d = f["diferencial"]
        out.append({
            "Circuito": f["circuito"], "Descripción": f["descripcion"], "Tipo": f["tipo"], "Cant.": f["cantidad"],
            "P unit. (W)": f["potencia_unit_w"], "P total (W)": f["potencia_w"], "Fase": f["fase"],
            "I (A)": _fmt(f["corriente_a"], 2), "I diseño (A)": _fmt(f["corriente_diseno_a"], 2),
            "Protección": f"{f['proteccion']['polos']} {f['proteccion']['in_a']} A curva {f['proteccion']['curva']}",
            "Diferencial": (f"{d['polos']} {d['in_a'] or ''} A {d['ma']} mA" + (f" tipo {d['tipo']}" if d.get("tipo") else "")) if d else "-",
            "Conductor": f["conductor"], "Capacidad (A)": _fmt(f["capacidad_a"]), "Largo (m)": _fmt(f["largo_m"]),
            "ΔV (%)": _fmt(f["caida_pct"], 2), "ΔV total (%)": _fmt(f["caida_total_pct"], 2),
            "Notas": " ".join(f["notas"]),
        })
    a = res["alimentador"]
    out.append({"Circuito": "ALIM.", "Descripción": f"{a['tipo'].capitalize()} {res['tablero']['nombre']}",
                "P total (W)": res["totales"]["potencia_instalada_w"], "Fase": "RST" if a["fases"] == 3 else "",
                "I (A)": _fmt(a["corriente_a"], 2),
                "Protección": f"{a['proteccion']['polos']} {a['proteccion']['in_a']} A curva {a['proteccion']['curva']}",
                "Conductor": a["conductor"], "Capacidad (A)": _fmt(a["capacidad_a"]), "Largo (m)": _fmt(a["largo_m"]),
                "ΔV (%)": _fmt(a["caida_pct"], 2), "Notas": " ".join(res["notas"])})
    return out


# ====================================================================== dibujo: utilidades
class _Lienzo:
    """Ayuda a colocar símbolos y conductores en un folio."""

    def __init__(self, prj: QetProject, lib: ElementLibrary, diagram: etree._Element):
        self.prj, self.lib, self.d = prj, lib, diagram

    def el(self, key: str, x: float, y: float, label: str = "", info: dict | None = None, ori: int = 0):
        return self.prj.add_element(self.lib, self.d, SIMBOLOS.get(key, key), x, y, label, ori, info or {})

    def t(self, el, ref) -> dict:
        return self.prj.find_terminal(el, ref)

    def at(self, el, x: float, y: float) -> dict:
        """Borne del elemento más cercano a (x, y) del folio."""
        return min(self.prj.terminals(el), key=lambda t: abs(t["scene_x"] - x) + abs(t["scene_y"] - y))

    def wire(self, e1, t1, e2, t2, fase: str = "", num: str = "", seccion: str = ""):
        col = n.COLORES_QET.get(fase, "")
        col2 = "#ffff00" if fase == "PE" else ""
        return self.prj.add_conductor(self.d, e1, t1, e2, t2, num=num, color=n.COLORES.get(fase, ""),
                                      section=seccion, line_color=col, line_color2=col2)


def _area(prj: QetProject, d) -> tuple[float, float, float, float]:
    g = prj.grid(d)
    x0, y0 = 20, 20
    return x0, y0, x0 + g["cols"] * g["colsize"], y0 + g["rows"] * g["rowsize"]


def _nuevo_folio(prj: QetProject, titulo: str):
    d = prj.add_folio(title=titulo)
    return d


def _renvio(lz_a: _Lienzo, xa, ya, lz_b: _Lienzo, xb, yb, rot: int, comentario: str):
    going = lz_a.el("renvio_sale", xa, ya, info={"comment": comentario}, ori=rot)
    coming = lz_b.el("renvio_llega", xb, yb, info={"comment": comentario}, ori=rot)
    lz_a.prj.link_elements(going, coming)
    return going, coming


def _lineas_circuito(f: dict) -> list[str]:
    d = f["diferencial"]
    lines = [f["circuito"], f["descripcion"][:18]]
    if f["descripcion"][18:]:
        lines.append(f["descripcion"][18:36])
    if f["tipo"] != "reserva":
        lines += [f"{_fmt(f['potencia_w'] / 1000, 2)} kW  {f['fase']}",
                  f"I={_fmt(f['corriente_a'])} A"]
    lines.append(f"TM {f['proteccion']['polos']} {f['proteccion']['in_a']}A {f['proteccion']['curva']}")
    if d:
        lines.append(f"ID {d['polos']} {d['in_a'] or ''}A {d['ma']}mA" + (" B" if d.get("tipo") == "B" else ""))
    if f.get("guardamotor"):
        lines.append(f"GM {_fmt(f['guardamotor']['ajuste_a'])} A")
    lines.append(f["conductor"].split(" mm²")[0] + " mm²")
    if f["largo_m"]:
        lines.append(f"L={_fmt(f['largo_m'])} m ΔV={_fmt(f['caida_total_pct'], 2)}%")
    return lines


# ====================================================================== tabla del cuadro de carga
COLUMNAS = [("CIRC.", 46), ("DESCRIPCIÓN", 170), ("CANT.", 38), ("P UNIT. (W)", 62), ("P TOTAL (W)", 66),
            ("FASE", 38), ("I (A)", 50), ("PROTECCIÓN", 116), ("DIFERENCIAL", 120), ("CONDUCTOR", 176),
            ("L (m)", 44), ("ΔV (%)", 50), ("ΔV TOT. (%)", 62), ("OBS.", 200)]


def dibujar_cuadro(prj: QetProject, lib: ElementLibrary, res: dict, titulo: str = "") -> list[int]:
    filas = [r for r in filas_csv(res)]
    alto = 18
    folios = []
    restantes = list(filas)
    pagina = 0
    while restantes or not folios:
        pagina += 1
        d = _nuevo_folio(prj, titulo or f"CUADRO DE CARGA {res['tablero']['nombre']}")
        folios.append(prj.folio_number(d))
        x0, y0, x1, y1 = _area(prj, d)
        ancho = sum(w for _, w in COLUMNAS)
        escala = min(1.0, (x1 - x0 - 30) / ancho)
        cols = [(h, w * escala) for h, w in COLUMNAS]
        x = x0 + 15
        y = y0 + 15
        t = res["tablero"]
        prj.add_text(d, x, y, f"CUADRO DE CARGA — TABLERO {t['nombre']}" + (f" ({t['descripcion']})" if t["descripcion"] else ""),
                     size=12, bold=True)
        prj.add_text(d, x, y + 20, f"Tensión {_fmt(t['tension_v'], 0)}/{_fmt(t['tension_fn_v'], 0)} V, 50 Hz. "
                     f"Factor de demanda {_fmt(t['factor_demanda'], 2)}. Cálculo según RIC N°04, N°07 y NCh Elec. 4/2003 "
                     f"(ΔV ≤ 3 % alimentador, ≤ {_fmt(t['caida_total_max_pct'])} % total).", size=7)
        y += 42
        capacidad = int((y1 - 120 - y) // alto) - 1
        lote, restantes = restantes[:capacidad], restantes[capacidad:]
        keys = ["Circuito", "Descripción", "Cant.", "P unit. (W)", "P total (W)", "Fase", "I (A)", "Protección",
                "Diferencial", "Conductor", "Largo (m)", "ΔV (%)", "ΔV total (%)", "Notas"]
        total_w = sum(w for _, w in cols)
        prj.add_line(d, x, y, x + total_w, y + alto * (len(lote) + 1), width=1, kind="Rectangle")
        cx = x
        for h, w in cols:
            prj.add_text(d, cx + 2, y + 3, h, size=6.5, bold=True)
            cx += w
            if cx < x + total_w - 1:
                prj.add_line(d, cx, y, cx, y + alto * (len(lote) + 1), width=0.5)
        for r, fila in enumerate(lote, 1):
            yy = y + r * alto
            prj.add_line(d, x, yy, x + total_w, yy, width=1 if r == 1 or fila["Circuito"] == "ALIM." else 0.3)
            cx = x
            for (h, w), k in zip(cols, keys):
                val = str(fila.get(k, "") if fila.get(k) is not None else "")
                if k == "Notas" and val:
                    val = "Ver notas" if len(val) > 40 else val
                maxc = int(w / 4.2)
                prj.add_text(d, cx + 2, yy + 3, val[:maxc], size=6.5, bold=fila["Circuito"] == "ALIM.")
                cx += w
        # Totales y notas
        if not restantes:
            ty = y + alto * (len(lote) + 1) + 10
            tot = res["totales"]
            pf = tot["potencia_por_fase_w"]
            prj.add_text(d, x, ty, f"Potencia instalada: {_fmt(tot['potencia_instalada_w'] / 1000, 2)} kW   "
                         f"R: {_fmt(pf['R'] / 1000, 2)} kW   S: {_fmt(pf['S'] / 1000, 2)} kW   "
                         f"T: {_fmt(pf['T'] / 1000, 2)} kW   Desequilibrio: {_fmt(tot['desequilibrio_pct'])} %   "
                         f"Corriente del alimentador: {_fmt(tot['corriente_alimentador_a'])} A", size=7.5, bold=True)
            notas = list(res["notas"])
            for f in res["circuitos"]:
                notas += [f"{f['circuito']}: {x_}" for x_ in f["notas"]]
            for i, nota in enumerate(notas[:12]):
                prj.add_text(d, x, ty + 16 + i * 11, f"• {nota}", size=6.5)
    return folios


# ====================================================================== unilineal
def dibujar_unifilar(prj: QetProject, lib: ElementLibrary, res: dict, titulo: str = "") -> list[int]:
    t, a = res["tablero"], res["alimentador"]
    circuitos = res["circuitos"]
    paso = 80
    folios = []
    lz_prev = None
    bus_prev = None
    i = 0
    hoja = 0
    while i < len(circuitos):
        hoja += 1
        d = _nuevo_folio(prj, titulo or f"UNILINEAL {t['nombre']}")
        folios.append(prj.folio_number(d))
        lz = _Lienzo(prj, lib, d)
        x0, y0, x1, y1 = _area(prj, d)
        yb = y0 + 220  # barra
        prj.add_text(d, x0 + 15, y0 + 10, f"DIAGRAMA UNILINEAL — TABLERO {t['nombre']}", size=12, bold=True)
        if hoja == 1:
            xa = x0 + 90
            lleg = lz.el("llegada", xa, y0 + 70, label="")
            prj.add_text(d, xa + 12, y0 + 38,
                         f"{a['tipo'].upper()} {_fmt(t['tension_v'], 0)}/{_fmt(t['tension_fn_v'], 0)} V", size=7, bold=True)
            prj.add_text(d, xa + 12, y0 + 50, a["conductor"], size=7)
            if a["largo_m"]:
                prj.add_text(d, xa + 12, y0 + 61, f"L={_fmt(a['largo_m'])} m  ΔV={_fmt(a['caida_pct'], 2)} %", size=7)
            tm0 = lz.el("tm_1l", xa, y0 + 140, label="TM-00",
                        info={"comment": f"{a['proteccion']['polos']} {a['proteccion']['in_a']} A",
                              "designation": f"Protección general {a['proteccion']['polos']} {a['proteccion']['in_a']} A "
                                             f"curva {a['proteccion']['curva']}"})
            prj.add_text(d, xa + 70, y0 + 122, f"{a['proteccion']['polos']} {a['proteccion']['in_a']} A curva {a['proteccion']['curva']}", size=7)
            lz.wire(lleg, lz.t(lleg, "#0"), tm0, lz.at(tm0, xa, y0 + 100))
            nodo_prev = lz.el("nodo", xa, yb)
            lz.wire(tm0, lz.at(tm0, xa, y0 + 170), nodo_prev, lz.at(nodo_prev, xa, yb - 5))
            x_ini = xa + paso
        else:
            xa = x0 + 80
            going, coming = _renvio(lz_prev, bus_prev[1] + 40, yb, lz, xa - 20, yb, 0, "BARRA")
            lz_prev.wire(bus_prev[0], lz_prev.at(bus_prev[0], bus_prev[1] + 5, yb), going, lz_prev.t(going, "#0"))
            nodo_prev = lz.el("nodo", xa, yb)
            lz.wire(coming, lz.t(coming, "#0"), nodo_prev, lz.at(nodo_prev, xa - 5, yb))
            x_ini = xa + 50
        prj.add_text(d, xa + 6, yb - 16, f"BARRA {_fmt(t['tension_v'], 0)}/{_fmt(t['tension_fn_v'], 0)} V "
                     + ("3F+N+PE" if a["fases"] == 3 else "1F+N+PE"), size=7, bold=True)
        x = x_ini
        while i < len(circuitos) and x <= x1 - 70:
            f = circuitos[i]
            k = i + 1
            nodo = lz.el("nodo", x, yb)
            lz.wire(nodo_prev, lz.at(nodo_prev, x, yb), nodo, lz.at(nodo, x - 5, yb))
            tm = lz.el("tm_1l", x, yb + 90, label=f"TM-{k:02d}",
                       info={"comment": f"{f['circuito']}",
                             "designation": f"{f['proteccion']['polos']} {f['proteccion']['in_a']} A curva {f['proteccion']['curva']}"})
            lz.wire(nodo, lz.at(nodo, x, yb + 5), tm, lz.at(tm, x, yb + 50))
            prev, ybot = tm, yb + 110
            if f["diferencial"]:
                dif = f["diferencial"]
                id_ = lz.el("dif_1l", x, yb + 170, label=f"ID-{k:02d}",
                            info={"designation": f"{dif['polos']} {dif['in_a'] or ''} A {dif['ma']} mA"})
                lz.wire(prev, lz.at(prev, x, ybot), id_, lz.at(id_, x, yb + 150))
                prev, ybot = id_, yb + 190
            fin_key = "motor_1l" if f["tipo"] in ("motor", "vdf") else "salida"
            fin = lz.el(fin_key, x, yb + 270, label=f["circuito"] if fin_key == "salida" else "")
            lz.wire(prev, lz.at(prev, x, ybot), fin, lz.t(fin, "#0"), num=f["circuito"],
                    seccion=_fmt(f["seccion_mm2"]))
            for j, line in enumerate(_lineas_circuito(f)):
                prj.add_text(d, x - 34, yb + 300 + j * 10, line, size=6, bold=j == 0)
            nodo_prev = nodo
            x += paso
            i += 1
        lz_prev, bus_prev = lz, (nodo_prev, x - paso)  # la barra sigue en el folio siguiente si faltan circuitos
    return folios


# ====================================================================== multilineal
_OFFSETS = {  # posición de cada conductor respecto del eje del circuito
    "mono": {"L": -10, "N": 10, "PE": 30},
    "tri": {"L1": -20, "L2": 0, "L3": 20, "PE": 40},
    "trin": {"L1": -30, "L2": -10, "L3": 10, "N": 30, "PE": 50},
}


def dibujar_multifilar(prj: QetProject, lib: ElementLibrary, res: dict, titulo: str = "") -> list[int]:
    t, a = res["tablero"], res["alimentador"]
    circuitos = res["circuitos"]
    hay_n = any(f["neutro"] for f in circuitos)
    barras = ["L1", "L2", "L3"] + (["N"] if hay_n else []) + ["PE"]
    folios = []
    i = 0
    hoja = 0
    lz_prev = None
    ultimo = None  # {barra: (nodo, x)} del folio anterior
    while i < len(circuitos):
        hoja += 1
        d = _nuevo_folio(prj, titulo or f"MULTILINEAL {t['nombre']}")
        folios.append(prj.folio_number(d))
        lz = _Lienzo(prj, lib, d)
        x0, y0, x1, y1 = _area(prj, d)
        yb = {b: y0 + 160 + 20 * k for k, b in enumerate(barras)}
        prj.add_text(d, x0 + 15, y0 + 8, f"DIAGRAMA MULTILINEAL — TABLERO {t['nombre']}", size=12, bold=True)
        nodos: dict[str, tuple] = {}
        if hoja == 1:
            xm = x0 + 110  # protección general
            ofs = {"L1": -30, "L2": -10, "L3": 10, "N": 30} if hay_n else {"L1": -20, "L2": 0, "L3": 20}
            key = "tm_3pn" if hay_n else "tm_3p"
            tm0 = lz.el(key, xm, y0 + 120, label="TM-00",
                        info={"designation": f"Protección general {a['proteccion']['polos']} {a['proteccion']['in_a']} A "
                                             f"curva {a['proteccion']['curva']}"})
            prj.add_text(d, xm + 95, y0 + 100, f"{a['proteccion']['polos']} {a['proteccion']['in_a']} A curva "
                         f"{a['proteccion']['curva']}", size=7)
            prj.add_text(d, xm + 70, y0 + 45, f"{a['tipo'].upper()}: {a['conductor']}", size=7, bold=True)
            for b, dx in list(ofs.items()) + [("PE", (50 if hay_n else 40))]:
                lleg = lz.el("llegada", xm + dx, y0 + 70, label=b)
                if b == "PE":
                    nodo = lz.el("nodo", xm + dx, yb[b])
                    lz.wire(lleg, lz.t(lleg, "#0"), nodo, lz.at(nodo, xm + dx, yb[b] - 5), fase=b,
                            seccion=_fmt(a["seccion_pe_mm2"]))
                else:
                    lz.wire(lleg, lz.t(lleg, "#0"), tm0, lz.at(tm0, xm + dx, y0 + 90), fase=b,
                            seccion=_fmt(a["seccion_mm2"]))
                    nodo = lz.el("nodo", xm + dx, yb[b])
                    lz.wire(tm0, lz.at(tm0, xm + dx, y0 + 140), nodo, lz.at(nodo, xm + dx, yb[b] - 5), fase=b,
                            seccion=_fmt(a["seccion_mm2"]))
                nodos[b] = (nodo, xm + dx)
            x = xm + 110
        else:
            xg = max(xant for _, xant in ultimo.values()) + 30  # renvíos de salida alineados
            for b in barras:
                xa = x0 + 80
                nodo_ant, xant = ultimo[b]
                going, coming = _renvio(lz_prev, xg, yb[b], lz, xa - 20, yb[b], 0, f"BARRA {b}")
                lz_prev.wire(nodo_ant, lz_prev.at(nodo_ant, xant + 5, yb[b]), going, lz_prev.t(going, "#0"), fase=b)
                nodo = lz.el("nodo", xa, yb[b])
                lz.wire(coming, lz.t(coming, "#0"), nodo, lz.at(nodo, xa - 5, yb[b]), fase=b)
                nodos[b] = (nodo, xa)
            x = x0 + 110
        for b in barras:
            prj.add_text(d, (x0 + 4) if hoja == 1 else (x0 + 84), yb[b] - (6 if hoja == 1 else 12), b, size=7, bold=True)
        ytm, ydif, ygm, ysal = yb[barras[-1]] + 90, yb[barras[-1]] + 170, yb[barras[-1]] + 260, yb[barras[-1]] + 360
        while i < len(circuitos):
            f = circuitos[i]
            k = i + 1
            esquema = "mono" if f["fases"] == 1 else ("trin" if f["neutro"] else "tri")
            ofs = dict(_OFFSETS[esquema])
            ancho = max(ofs.values()) - min(ofs.values()) + 50
            xc = x - min(ofs.values())
            if xc + max(ofs.values()) > x1 - 60:
                break
            # conductores del circuito y la barra a la que van
            if esquema == "mono":
                fase_barra = {"R": "L1", "S": "L2", "T": "L3"}[f["fase"]]
                mapa = {"L": fase_barra, "N": "N", "PE": "PE"}
            else:
                mapa = {c: c for c in ofs}
            tm_key = {"mono": "tm_1pn", "tri": "tm_3p", "trin": "tm_3pn"}[esquema]
            tm = lz.el(tm_key, xc, ytm, label=f"TM-{k:02d}",
                       info={"comment": f["circuito"],
                             "designation": f"{f['proteccion']['polos']} {f['proteccion']['in_a']} A curva {f['proteccion']['curva']}"})
            prj.add_text(d, xc + max(ofs.values()) - 10, ytm - 48, f"{f['proteccion']['in_a']} A {f['proteccion']['curva']}", size=6)
            dif = None
            if f["diferencial"]:
                dk = {"mono": "dif_2p", "tri": "dif_3p", "trin": "dif_4p"}[esquema]
                dif = lz.el(dk, xc, ydif, label=f"ID-{k:02d}",
                            info={"designation": f"{f['diferencial']['polos']} {f['diferencial']['in_a'] or ''} A "
                                                 f"{f['diferencial']['ma']} mA"})
                prj.add_text(d, xc + max(ofs.values()) - 10, ydif - 38, f"{f['diferencial']['ma']} mA", size=6)
            gm = None
            if f.get("guardamotor") and esquema == "tri":
                gm = lz.el("guardamotor", xc, ygm, label=f"GM-{k:02d}",
                           info={"designation": f"Guardamotor ajuste {_fmt(f['guardamotor']['ajuste_a'])} A"})
            motor = None
            if f["tipo"] == "motor" and esquema == "tri":
                motor = lz.el("motor_3f", xc, ysal + 30, label=f"M-{k:02d}", info={"comment": f["descripcion"]})
            seccion = _fmt(f["seccion_mm2"])
            for cond, dx in ofs.items():
                barra = mapa[cond]
                nodo_ant, xant = nodos[barra]
                xx = xc + dx
                nodo = lz.el("nodo", xx, yb[barra])
                lz.wire(nodo_ant, lz.at(nodo_ant, xx, yb[barra]), nodo, lz.at(nodo, xx - 5, yb[barra]), fase=barra)
                nodos[barra] = (nodo, xx)
                if cond == "PE":
                    if motor is not None:
                        lz.wire(nodo, lz.at(nodo, xx, yb[barra] + 5), motor, lz.t(motor, "PE"), fase="PE",
                                seccion=_fmt(f["seccion_pe_mm2"]))
                    else:
                        sal = lz.el("salida", xx, ysal)
                        lz.wire(nodo, lz.at(nodo, xx, yb[barra] + 5), sal, lz.t(sal, "#0"), fase="PE",
                                seccion=_fmt(f["seccion_pe_mm2"]))
                    continue
                lz.wire(nodo, lz.at(nodo, xx, yb[barra] + 5), tm, lz.at(tm, xx, ytm - 30), fase=barra, seccion=seccion)
                prev, py = tm, ytm + 20
                if dif is not None:
                    lz.wire(prev, lz.at(prev, xx, py), dif, lz.at(dif, xx, ydif - 20), fase=barra, seccion=seccion)
                    prev, py = dif, ydif + 20
                if gm is not None:
                    lz.wire(prev, lz.at(prev, xx, py), gm, lz.at(gm, xx, ygm - 40), fase=barra, seccion=seccion)
                    prev, py = gm, ygm + 40
                if motor is not None:
                    lz.wire(prev, lz.at(prev, xx, py), motor, lz.at(motor, xx, ysal), fase=barra, seccion=seccion,
                            num=f"{f['circuito']}-{cond}")
                else:
                    sal = lz.el("salida", xx, ysal)
                    lz.wire(prev, lz.at(prev, xx, py), sal, lz.t(sal, "#0"), fase=barra, seccion=seccion,
                            num=f"{f['circuito']}-{cond}")
            ytx = ysal + (70 if motor is not None else 30)
            for j, line in enumerate(_lineas_circuito(f)):
                prj.add_text(d, xc + min(ofs.values()) - 8, ytx + j * 10, line, size=6, bold=j == 0)
            x += ancho
            i += 1
        lz_prev, ultimo = lz, nodos
    return folios
