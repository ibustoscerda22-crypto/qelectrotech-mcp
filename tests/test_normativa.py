"""Normativa chilena (RIC N°04/N°06/N°07, NCh Elec. 4/2003) y generación de tableros."""

import os
from pathlib import Path

import pytest
from lxml import etree

from qet_mcp import normativa as n
from qet_mcp import tableros as tb
from qet_mcp.errors import QetError


def test_tabla_4_4():
    assert n.ampacidad(2.5, "A1", 70) == 18
    assert n.ampacidad(4, "B1", 90) == 37
    assert n.ampacidad(300, "F", 90) == 736
    assert n.ampacidad(1.5, "F", 90) is None  # no aplica
    with pytest.raises(QetError):
        n.ampacidad(4, "D1", 70)


def test_factores_y_pe():
    assert n.factor_agrupamiento(3) == 1.0 and n.factor_agrupamiento(5) == 0.8 and n.factor_agrupamiento(43) == 0.5
    assert n.factor_temperatura(40, 90, "B1") == 0.91
    assert n.factor_temperatura(40, 70, "B1") == 0.87
    assert n.factor_temperatura(25, 90, "D1") == 0.96
    assert n.capacidad_corregida(4, "B1", 90, 40, 6) == pytest.approx(37 * 0.8 * 0.91)
    assert n.seccion_pe(16) == 16 and n.seccion_pe(35) == 25 and n.seccion_pe(70) == 35


def test_seccion_por_caida_de_tension():
    r = n.elegir_seccion(20, metodo="B1", temp_servicio=90, temp_ambiente=30, conductores=2, minima=2.5,
                         serie_=n.SERIE_MM2, caida_max_pct=3, largo_m=80, i_carga=18, fases=1, tension_ref=220)
    assert r["criterio"] == "caída de tensión" and r["caida_pct"] <= 3
    assert n.caida_tension(18, 80, r["seccion"], 1) == pytest.approx(2 * 0.018 * 80 * 18 / r["seccion"])


def test_cuadro_motor_y_equilibrio():
    res = tb.calcular_cuadro({"nombre": "TD-01", "alimentador": {"largo_m": 30}}, [
        {"descripcion": "Alumbrado", "tipo": "alumbrado", "potencia_w": 36, "cantidad": 20},
        {"descripcion": "Enchufes", "tipo": "enchufes", "potencia_w": 150, "cantidad": 8},
        {"descripcion": "Enchufes 2", "tipo": "enchufes", "potencia_w": 150, "cantidad": 6},
        {"descripcion": "Bomba", "tipo": "motor", "potencia_hp": 10, "largo_m": 60},
        {"descripcion": "Sin diferencial", "tipo": "motor", "potencia_kw": 1.5, "diferencial_ma": 0},
    ])
    c = {f["descripcion"]: f for f in res["circuitos"]}
    assert {c["Alumbrado"]["fase"], c["Enchufes"]["fase"], c["Enchufes 2"]["fase"]} == {"R", "S", "T"}
    assert c["Alumbrado"]["proteccion"]["in_a"] == 10 and c["Enchufes"]["proteccion"]["in_a"] == 16
    bomba = c["Bomba"]
    assert bomba["corriente_diseno_a"] == pytest.approx(bomba["corriente_a"] * 1.25, rel=1e-3)
    assert bomba["proteccion"]["curva"] == "D" and bomba["guardamotor"]
    assert bomba["capacidad_a"] >= bomba["proteccion"]["in_a"]
    assert any("asimetría" in x for x in bomba["notas"])
    assert any("FALTA diferencial" in x for x in c["Sin diferencial"]["notas"])
    a = res["alimentador"]
    assert a["seccion_mm2"] >= 2.5 and a["caida_pct"] <= 3 and a["proteccion"]["polos"] == "3P+N"
    assert all(f["caida_total_pct"] <= 5 for f in res["circuitos"])


if os.environ.get("QET_ELEMENTS_DIR"):
    from qet_mcp import server as s

    @pytest.fixture()
    def ws(tmp_path, monkeypatch):
        monkeypatch.setenv("QET_WORKSPACE", str(tmp_path))
        return tmp_path

    def test_tablero_completo(ws: Path):
        s.create_project("tab", folios=0, cols=21, rows=10, colsize=61, rowsize=80)
        circ = [{"descripcion": f"Enchufes {k}", "tipo": "enchufes", "potencia_w": 180, "cantidad": 6,
                 "largo_m": 20} for k in range(14)]
        circ += [{"descripcion": f"Motor {k}", "tipo": "motor", "potencia_kw": 2.2, "largo_m": 30} for k in range(6)]
        circ += [{"descripcion": "Ventilador", "tipo": "vdf", "potencia_kw": 7.5}]
        r = s.cuadro_de_carga("tab", circ, tablero="TDF-01", unifilar=True, multifilar=True,
                              alimentador={"largo_m": 15, "tipo": "alimentador"})
        assert r["folios"]["cuadro"] == [1]
        assert len(r["folios"]["unifilar"]) == 2 and len(r["folios"]["multifilar"]) >= 2
        v = s.validate_project("tab")
        assert v["ok"] and not v["warnings"], v
        assert (ws / "tab_cuadro_TDF-01.csv").read_text("utf-8-sig").startswith("Circuito;")
        root = etree.parse(str(ws / "tab.qet")).getroot()
        # Las barras siguen en el folio siguiente con renvíos enlazados
        types = [e.get("type") for d in root.iter("diagram") for e in d.iter("element")]
        assert sum("02going_arrow" in t for t in types) == 1 + 5  # unilineal + L1 L2 L3 N PE
        assert any(t == "embed://import/mcp/salida_circuito.elmt" for t in types)
        colores = {c.get("color") for c in root.iter("conductor")}
        assert {"#0000ff", "#000000", "#ff0000", "#00a000"} <= colores
        # Se puede rehacer el unilineal desde el cuadro guardado
        assert s.generar_unifilar("tab", "TDF-01")["folios"]
        assert s.consultar_normativa("capacidad", "E", 90)["tabla"][0]["corriente_a"] == 19
        d = s.dimensionar_conductor(30, largo_m=50, fases=3, motor=True)
        assert d["proteccion_a"] == 40 and d["caida_pct"] <= 3
