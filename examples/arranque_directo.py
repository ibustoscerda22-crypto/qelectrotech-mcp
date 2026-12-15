"""Ejemplo: arranque directo de un motor trifásico (potencia + mando) usando las herramientas del MCP.

Ejecutar:  QET_WORKSPACE=./proyectos python examples/arranque_directo.py
"""
from qet_mcp import server as s

B = "10_electric/10_allpole/"
P = "arranque_directo"

s.create_project(P, title="Arranque directo M1", author="QET MCP", folios=0, overwrite=True)
s.add_folio(P, title="Potencia", plant="Planta 1", location="Tablero TG")
s.add_folio(P, title="Mando", plant="Planta 1", location="Tablero TG")

# --- Folio 1: potencia
s.add_element(P, B + "110_network_supplies/src_3ppe.elmt", label="L", folio="1", cell="A2")
s.add_element(P, B + "200_fuses_protective_gears/12_magneto_thermal_circuit_breakers/disjoncteur_magneto-thermique.elmt",
              label="Q1", folio="1", cell="C4", manufacturer="Schneider", manufacturer_reference="GV2ME10")
s.add_element(P, B + "310_relays_contactors_contacts/02_contacts_cross_referencing/02_power_contacts/com_puiss4.elmt",
              label="KM1", folio="1", cell="E4", manufacturer="Schneider", manufacturer_reference="LC1D09")
s.add_element(P, B + "391_consumers_actuators/10_engines/moteur_serie_tri.elmt", label="M1", folio="1", cell="G4",
              designation="Motor bomba 4 kW")
s.connect_many(P, folio="1", connections=[
    dict(from_element=a, from_terminal=b, to_element=c, to_terminal=d, num=n, section="2.5", color="BK")
    for a, b, c, d, n in [
        ("L", "L1", "Q1", "1", "L1"), ("L", "L2", "Q1", "3", "L2"), ("L", "L3", "Q1", "5", "L3"),
        ("Q1", "2", "KM1", "#0", "U1"), ("Q1", "4", "KM1", "#2", "V1"), ("Q1", "6", "KM1", "#4", "W1"),
        ("KM1", "#1", "M1", "#2", "U2"), ("KM1", "#3", "M1", "#1", "V2"), ("KM1", "#5", "M1", "#0", "W2"),
    ]])

# --- Folio 2: mando
s.add_element(P, B + "380_signaling_operating/20_push_buttons/poussoir_nf.elmt", label="S1", folio="2", cell="C3")
s.add_element(P, B + "380_signaling_operating/20_push_buttons/poussoir.elmt", label="S2", folio="2", cell="E3")
s.add_element(P, B + "310_relays_contactors_contacts/01_coils/bobine3.elmt", label="KM1", folio="2", cell="G3")
s.connect(P, "S1", "#1", "S2", "#0", folio="2", num="2", color="RD", section="0.75")
s.connect(P, "S2", "#1", "KM1", "#0", folio="2", num="3", color="RD", section="0.75")

print(s.validate_project(P))
print(s.render_folio(P, "1")["file"], s.render_folio(P, "2")["file"])
print(s.export_bom(P)["file"], s.export_wire_list(P)["file"])
