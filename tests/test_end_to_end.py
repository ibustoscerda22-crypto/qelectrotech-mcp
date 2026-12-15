"""Prueba completa: arranque directo de un motor trifásico en dos folios."""

import os
from pathlib import Path

import pytest
from lxml import etree

if not os.environ.get("QET_ELEMENTS_DIR"):
    pytest.skip("Define QET_ELEMENTS_DIR con la biblioteca qelectrotech-elements", allow_module_level=True)

from qet_mcp import server as s  # noqa: E402
from qet_mcp.project import QetError  # noqa: E402

BASE = "10_electric/10_allpole/"
Q3P = BASE + "200_fuses_protective_gears/12_magneto_thermal_circuit_breakers/disjoncteur_magneto-thermique.elmt"
KM = BASE + "310_relays_contactors_contacts/02_contacts_cross_referencing/02_power_contacts/com_puiss4.elmt"
MOTOR = BASE + "391_consumers_actuators/10_engines/moteur_serie_tri.elmt"
COIL = BASE + "310_relays_contactors_contacts/01_coils/bobine3.elmt"
PB_NO = BASE + "380_signaling_operating/20_push_buttons/poussoir.elmt"
PB_NC = BASE + "380_signaling_operating/20_push_buttons/poussoir_nf.elmt"


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("QET_WORKSPACE", str(tmp_path))
    return tmp_path


def test_motor_starter(ws: Path):
    s.create_project("arranque", title="Arranque directo M1", author="Test", folios=0)
    assert s.add_folio("arranque", title="Potencia")["folio"] == 1
    assert s.add_folio("arranque", title="Mando")["folio"] == 2

    q1 = s.add_element("arranque", Q3P, label="Q1", folio="1", cell="B4", manufacturer="Schneider",
                       manufacturer_reference="GV2ME10")
    assert {t["name"] for t in q1["terminals"]} == {"1", "2", "3", "4", "5", "6"}
    s.add_element("arranque", KM, label="KM1", folio="1", cell="D4")
    s.add_element("arranque", MOTOR, label="M1", folio="1", cell="F4")

    res = s.connect_many("arranque", folio="1", connections=[
        {"from_element": "Q1", "from_terminal": "2", "to_element": "KM1", "to_terminal": "#0", "num": "U1"},
        {"from_element": "Q1", "from_terminal": "4", "to_element": "KM1", "to_terminal": "#1", "num": "V1"},
        {"from_element": "Q1", "from_terminal": "6", "to_element": "KM1", "to_terminal": "#2", "num": "W1"},
    ])
    assert res["created"] == 3

    s.add_element("arranque", PB_NC, label="S1", folio="Mando", cell="B3")
    s.add_element("arranque", PB_NO, label="S2", folio="Mando", cell="D3")
    s.add_element("arranque", COIL, label="KM1", folio="Mando", cell="F3")
    s.connect("arranque", "S1", "#1", "S2", "#0", folio="Mando", num="2", color="RD", section="0.75")
    s.connect("arranque", "S2", "#1", "KM1", "#0", folio="Mando", num="3")

    with pytest.raises(QetError):  # mismo par de bornes dos veces
        s.connect("arranque", "S1", "#1", "S2", "#0", folio="Mando")
    with pytest.raises(QetError):  # KM1 existe en dos folios
        s.get_terminals("arranque", "KM1")

    prj = s.get_project("arranque")
    assert [f["title"] for f in prj["folios"]] == ["Potencia", "Mando"]
    assert prj["folios"][0]["elements"][0]["cell"] == "B4"
    assert prj["folios"][1]["conductors"][0]["from"] == "S1:#1"

    wires = s.export_wire_list("arranque")
    assert (ws / wires["file"]).is_file() and len(wires["rows"]) == 5
    bom = s.export_bom("arranque")
    assert any(r["referencia"] == "GV2ME10" for r in bom["rows"])

    svg = s.render_folio("arranque", folio="1")
    etree.fromstring(svg["svg"].encode())  # SVG bien formado
    assert (ws / svg["file"]).is_file()

    issues = s.validate_project("arranque")["warnings"]
    assert any("M1" in i for i in issues)  # motor aún sin conectar

    s.update_element("arranque", "S2", folio="Mando", label="S3")
    assert s.get_project("arranque", folio="Mando")["folios"][0]["conductors"][1]["from"] == "S3:#1"
    assert s.remove_element("arranque", "S3", folio="Mando")["conductors_removed"] == 2

    # El XML conserva la estructura que QElectroTech espera
    root = etree.parse(str(ws / "arranque.qet")).getroot()
    assert root.tag == "project" and len(root.findall("diagram")) == 2
    for c in root.iter("conductor"):
        if c.getparent().tag == "conductors" and c.getparent().getparent().tag == "diagram":
            assert c.get("element1") and c.get("terminal1").startswith("{")
    assert root.find("collection/category[@name='import']") is not None

    dl = s.download_project("arranque")
    s.upload_project("copia", dl["content"])
    assert s.get_project("copia")["title"] == "Arranque directo M1"


def test_errors_reach_client(ws: Path):
    import anyio

    s.create_project("err", folios=1)
    s.add_element("err", Q3P, label="Q1", cell="B2")

    async def call():
        return await s.mcp.call_tool("connect", {"name": "err", "from_element": "Q1", "from_terminal": "99",
                                                 "to_element": "Q1", "to_terminal": "1"})

    with pytest.raises(Exception) as exc:
        anyio.run(call)
    assert "Bornes disponibles" in str(exc.value)


def test_reports_numbering_templates(ws: Path):
    s.create_project("base", title="Base", folios=0)
    s.add_folio("base", title="PORTADA")
    s.add_folio("base", title="ACOMETIDA ELÉCTRICA.")
    s.add_folio("base", title="ALIMENTADORES")
    s.add_element("base", Q3P, label="TM-01", folio="2", cell="D7")
    rep = s.add_folio_report("base", from_folio="2", from_cell="F14", to_folio="3", to_cell="A1")
    assert rep["going"]["shows"] == "3-A1" and rep["coming"]["shows"] == "2-F14"
    s.connect("base", "TM-01", "2", rep["going"]["uuid"], "#0", folio="2", num="R-001")
    s.connect("base", "TM-01", "4", "TM-01", "6", folio="2", num="R-009")
    assert s.next_wire_number("base", "R-", 2)["numbers"] == ["R-010", "R-011"]
    assert s.next_wire_number("base", "A-")["numbers"] == ["A-001"]

    # el texto visible del renvío muestra folio-celda del otro extremo
    root = etree.parse(str(ws / "base.qet")).getroot()
    texts = {t.text for t in root.iter("text") if t.text}
    assert {"3-A1", "2-F14"} <= texts
    assert len(list(root.iter("link_uuid"))) == 2

    a = s.analyze_project("base")
    assert a["folio_reports"] == {"total": 2, "linked": 2}
    assert a["wire_number_prefixes"][0]["prefix"] == "R-"

    s.save_template("base", "mi-plantilla", keep_folios=[1])
    assert s.list_templates()[0]["folios"] == ["PORTADA"]
    out = s.create_project("nuevo", title="Nuevo", template="mi-plantilla", folio_titles=["SENSORES"])
    assert [f["title"] for f in out["folios"]] == ["PORTADA", "SENSORES"]
    assert s.get_project("nuevo")["title"] == "Nuevo"
    assert s.validate_project("base")["ok"]
