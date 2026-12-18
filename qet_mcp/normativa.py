"""Reglas de la normativa eléctrica chilena para dimensionar circuitos de baja tensión.

Fuentes (Pliegos Técnicos Normativos RIC de la SEC, Decreto N°8 de 2019, y NCh Elec. 4/2003):
- RIC N°04: secciones mínimas (5.4), código de colores (5.32), capacidad de corriente (tabla 4.4)
  y factores de corrección por agrupamiento (tabla 4.6) y temperatura (tabla 4.7); Ic = It·fn·ft (6.2.6).
- RIC N°02: tableros (diferencial protegido por termomagnético 6.2.6, orden de barras 6.2.9,
  reserva de 25 % 6.1.16.3, rotulado 5.3).
- RIC N°05/N°10: protectores diferenciales de 30 mA.
- RIC N°06, anexo 6.7: sección del conductor de protección.
- RIC N°07: motores (1,25·In 5.5.2, tabla 7.1, grupos 5.5.5, protecciones 5.6).
- NCh Elec. 4/2003, 7.1.1.3: caída de tensión de alimentadores ≤ 3 % y total ≤ 5 % (el RIC N°03, que
  la reemplaza, no fue entregado; se mantienen esos límites como referencia).

Los cálculos son una ayuda de diseño: el proyectista revisa y firma el proyecto.
"""

from __future__ import annotations

import math

from ._ric_tablas import AWG, T70, T90, T90B
from .errors import QetError

# ------------------------------------------------------------------ datos
METODOS = {
    70: {"A1": (T70, 0), "B1": (T70, 1), "E": (T70, 2)},
    90: {"A1": (T90, 0), "A2": (T90, 1), "B1": (T90, 2), "B2": (T90, 3),
         "D1": (T90B, 0), "D2": (T90B, 1), "E": (T90B, 2), "F": (T90B, 3)},
}
DESCRIPCION_METODOS = {
    "A1": "hasta 3 conductores monopolares en ducto embutido en pared",
    "A2": "cable multiconductor en ducto embutido en pared",
    "B1": "conductores monopolares en ducto o bandeja adosada a pared",
    "B2": "cable multiconductor en ducto o bandeja adosada a pared",
    "D1": "cables en ducto enterrado (temp. del suelo)",
    "D2": "cables con cubierta directamente enterrados (temp. del suelo)",
    "E": "cable multiconductor al aire, escalerilla, canastillo o bandeja perforada",
    "F": "cables monoconductores en contacto, al aire o en escalerilla/canastillo",
}
CONDUCTORES_TIPICOS = {70: "THWN / H07Z1 / NYA", 90: "THHN / RV-K / RZ1-K"}

SERIE_MM2 = [1.5, 2.5, 4, 6, 10, 16, 25, 35, 50, 70, 95, 120, 150, 185, 240, 300]
SERIE_AWG = [2.08, 3.31, 5.26, 8.37, 13.3, 21.1, 33.6, 53.5, 67.4, 85.0, 107.2, 126.7, 152.0, 177.3, 202.7, 253.3]

# Tabla 4.6: cantidad de conductores activos en un ducto (el neutro de un circuito trifásico y el
# conductor de protección no cuentan).
def factor_agrupamiento(conductores: int) -> float:
    if conductores <= 3:
        return 1.0
    if conductores <= 6:
        return 0.8
    if conductores <= 24:
        return 0.7
    if conductores <= 42:
        return 0.6
    return 0.5


# Tabla 4.7: (hasta °C, 70 °C [A1,B1,E], 90 °C [A1,A2,B1,B2,E], 90 °C [D1,D2 temp. del suelo])
_FT = [(10, 1.22, 1.15, 1.07), (15, 1.17, 1.12, 1.04), (20, 1.12, 1.08, 1.00), (25, 1.06, 1.04, 0.96),
       (30, 1.00, 1.00, 0.93), (35, 0.94, 0.96, 0.89), (40, 0.87, 0.91, 0.85), (45, 0.79, 0.87, 0.80),
       (50, 0.71, 0.82, 0.76), (55, 0.61, 0.76, 0.71), (60, 0.50, 0.71, 0.65)]


def factor_temperatura(temp_ambiente: float, temp_servicio: int = 90, metodo: str = "B1") -> float:
    if temp_ambiente > 60:
        raise QetError("La tabla 4.7 del RIC N°04 llega hasta 60 °C de temperatura ambiente")
    col = 1 if temp_servicio == 70 else (3 if metodo in ("D1", "D2") else 2)
    for hasta, *f in _FT:
        if temp_ambiente <= hasta:
            return f[col - 1]
    return _FT[-1][col]


SECCION_MINIMA = {  # RIC N°04 5.4
    "alumbrado": 1.5, "enchufes": 2.5, "mixto": 2.5, "fuerza": 2.5, "subalimentador": 2.5, "alimentador": 4.0,
}
COLORES = {"L1": "azul", "L2": "negro", "L3": "rojo", "N": "blanco", "PE": "verde/amarillo"}  # RIC N°04 5.32
COLORES_QET = {"L1": "#0000ff", "L2": "#000000", "L3": "#ff0000", "N": "#9a9a9a", "PE": "#00a000"}
FASES = {"R": "L1", "S": "L2", "T": "L3"}

PROTECCIONES_A = [2, 4, 6, 10, 16, 20, 25, 32, 40, 50, 63, 80, 100, 125, 160, 200, 250, 320, 400, 500, 630, 800,
                  1000, 1250, 1600]
DIFERENCIALES_A = [25, 40, 63, 80, 100, 125]

# RIC N°07 tabla 7.1: factor según régimen y período de funcionamiento (5, 15, 30-60, >60 min)
FACTORES_MOTOR = {
    "breve": (1.1, 1.2, 1.5, None),
    "intermitente": (0.85, 0.85, 0.9, 1.4),
    "periodico": (0.85, 0.9, 0.95, 1.4),
    "variable": (1.1, 1.2, 1.5, 2.0),
}

RHO_CU = 0.018  # Ω·mm²/m, valor usual en Chile para el cobre en cálculos de caída de tensión
HP_KW = 0.746


# ------------------------------------------------------------------ funciones
def ampacidad(seccion: float, metodo: str = "B1", temp_servicio: int = 90) -> float | None:
    """Corriente It de la tabla 4.4 del RIC N°04 (A)."""
    metodo = metodo.upper()
    try:
        tabla, col = METODOS[int(temp_servicio)][metodo]
    except KeyError:
        validos = ", ".join(f"{t} °C: {'/'.join(m)}" for t, m in METODOS.items())
        raise QetError(f"Método de instalación no válido ({metodo} a {temp_servicio} °C). Válidos: {validos}")
    fila = tabla.get(float(seccion))
    return None if fila is None else fila[col]


def capacidad_corregida(seccion: float, metodo: str = "B1", temp_servicio: int = 90, temp_ambiente: float = 30,
                        conductores: int = 3) -> float | None:
    """Ic = It·fn·ft (RIC N°04 6.2.6)."""
    it = ampacidad(seccion, metodo, temp_servicio)
    if it is None:
        return None
    return it * factor_agrupamiento(conductores) * factor_temperatura(temp_ambiente, temp_servicio, metodo)


def serie(nombre: str = "mm2") -> list[float]:
    if nombre.lower() in ("awg", "americano"):
        return SERIE_AWG
    return SERIE_MM2


def nombre_seccion(s: float) -> str:
    s = float(s)
    txt = f"{s:g}".replace(".", ",")
    return f"{txt} mm² ({AWG[s]} AWG)" if s in AWG else f"{txt} mm²"


def seccion_pe(s: float, serie_: list[float] | None = None) -> float:
    """Sección mínima del conductor de protección de cobre (RIC N°06, anexo 6.7)."""
    serie_ = serie_ or SERIE_MM2
    if s <= 25:
        return s
    target = 25 if s <= 50 else s / 2
    return next((x for x in serie_ if x >= target - 1e-9), s)


def proteccion_normalizada(i: float) -> int:
    for p in PROTECCIONES_A:
        if p >= i - 1e-9:
            return p
    raise QetError(f"Corriente demasiado alta para elegir protección ({i:.0f} A)")


def corriente(potencia_w: float, tension_v: float, fases: int, cos_phi: float = 1.0) -> float:
    if potencia_w <= 0:
        return 0.0
    if fases == 3:
        return potencia_w / (math.sqrt(3) * tension_v * cos_phi)
    return potencia_w / (tension_v * cos_phi)


def caida_tension(corriente_a: float, largo_m: float, seccion: float, fases: int, rho: float = RHO_CU) -> float:
    """Caída de tensión en volts (sólo resistiva, criterio conservador usual): 2ρLI/S (1F) o √3ρLI/S (3F)."""
    k = math.sqrt(3) if fases == 3 else 2
    return k * rho * largo_m * corriente_a / seccion


def factor_motor(regimen: str = "permanente", minutos: float = 60) -> float:
    regimen = (regimen or "permanente").lower().replace("ó", "o").replace("í", "i")
    if regimen.startswith("perm"):
        return 1.25
    for k, f in FACTORES_MOTOR.items():
        if regimen.startswith(k[:5]):
            i = 0 if minutos <= 5 else 1 if minutos <= 15 else 2 if minutos <= 60 else 3
            v = f[i] if f[i] is not None else f[2]
            return v
    raise QetError(f"Régimen de motor no válido: {regimen} (permanente, breve, intermitente, periodico, variable)")


def elegir_seccion(i_requerida: float, *, metodo: str, temp_servicio: int, temp_ambiente: float, conductores: int,
                   minima: float, serie_: list[float], caida_max_pct: float | None = None, largo_m: float = 0,
                   i_carga: float = 0, fases: int = 1, tension_ref: float = 220, rho: float = RHO_CU) -> dict:
    """Menor sección de la serie con Ic ≥ i_requerida, ≥ mínima y con caída de tensión dentro del límite."""
    por_capacidad = por_caida = False
    for s in serie_:
        if s < minima - 1e-9:
            continue
        ic = capacidad_corregida(s, metodo, temp_servicio, temp_ambiente, conductores)
        if ic is None or ic < i_requerida:
            por_capacidad = True
            continue
        dv = caida_tension(i_carga, largo_m, s, fases, rho) if largo_m else 0.0
        pct = 100 * dv / tension_ref
        if caida_max_pct is not None and pct > caida_max_pct + 1e-9:
            por_caida = True
            continue
        criterio = "caída de tensión" if por_caida else "capacidad de corriente" if por_capacidad else "sección mínima"
        return {"seccion": s, "capacidad_a": round(ic, 1), "caida_v": round(dv, 2), "caida_pct": round(pct, 2),
                "criterio": criterio}
    raise QetError(f"Ninguna sección de la serie cumple: {i_requerida:.1f} A, método {metodo}, "
                   f"{temp_ambiente} °C, {conductores} conductores en ducto" +
                   (f", caída ≤ {caida_max_pct}% en {largo_m} m" if caida_max_pct is not None and largo_m else ""))


# ------------------------------------------------------------------ resumen consultable
REGLAS = {
    "colores": {
        "fuente": "RIC N°04 5.32 y 5.33; RIC N°02 6.2.9",
        "reglas": [
            "Fase 1 (R/L1): azul. Fase 2 (S/L2): negro. Fase 3 (T/L3): rojo.",
            "Neutro y tierra de servicio: blanco. Conductor de protección: verde o verde/amarillo.",
            "Verde o verde/amarillo sólo para conductores de protección.",
            "Sobre 21 mm² con aislación monocolor: marcar extremos y cada 5 m con el código de colores.",
            "Barras del tablero: de izquierda a derecha, de arriba abajo, de adelante hacia atrás: "
            "azul, negro, rojo (R-S-T). Hasta 160 A se acepta el color del cable como marca.",
        ],
    },
    "secciones": {
        "fuente": "RIC N°04 5.4, 6.2; RIC N°07 5.5.1; RIC N°06 anexo 6.7 y 7.11 b",
        "reglas": [
            "Secciones mínimas: alumbrado 1,5 mm²; enchufes, circuitos mixtos y subalimentadores 2,5 mm²; "
            "alimentadores 4 mm²; motores fijos de más de 3 HP 2,5 mm².",
            "Capacidad: tabla 4.4 del RIC N°04 según método de instalación (A1, A2, B1, B2, D1, D2, E, F) "
            "y temperatura de servicio (70 °C THWN/H07Z1; 90 °C THHN/RV-K/RZ1-K).",
            "Corrección: Ic = It × fn × ft. fn por cantidad de conductores activos en el ducto (tabla 4.6: "
            "4-6 → 0,8; 7-24 → 0,7; 25-42 → 0,6; >42 → 0,5); ft por temperatura ambiente sobre 30 °C, o del "
            "suelo sobre 20 °C en instalaciones enterradas (tabla 4.7).",
            "El neutro de un circuito trifásico y el conductor de protección no cuentan como activos.",
            "Conductor de protección (cobre): S ≤ 25 → igual a la fase; 25 < S ≤ 50 → 25 mm²; S > 50 → S/2. "
            "El que une la puesta a tierra con un tablero: igual a los alimentadores activos, mínimo 4 mm².",
            "Cableado interno de tableros: dimensionar como método A1 (RIC N°02 6.2.2).",
        ],
    },
    "caida_tension": {
        "fuente": "NCh Elec. 4/2003 7.1.1.3 (RIC N°03 no incluido)",
        "reglas": [
            "Alimentadores y subalimentadores: caída ≤ 3 % de la tensión nominal.",
            "Caída total al punto más desfavorable: ≤ 5 %.",
            "Cálculo usado: ΔV = 2·ρ·L·I/S (monofásico) o √3·ρ·L·I/S (trifásico), ρ = 0,018 Ω·mm²/m.",
        ],
    },
    "protecciones": {
        "fuente": "RIC N°02 6.2.4-6.2.6, 6.6.4; RIC N°05 8; RIC N°10",
        "reglas": [
            "Cada conductor queda protegido contra sobrecarga y cortocircuito: In de la protección ≤ Ic.",
            "Todo diferencial va protegido por un termomagnético aguas arriba: In del diferencial ≥ In del "
            "termomagnético, o la suma de los termomagnéticos aguas abajo ≤ In del diferencial.",
            "Protectores diferenciales de sensibilidad ≤ 30 mA para protección de personas (enchufes, "
            "alumbrado de uso general, oficinas, motores).",
            "Conexión de dispositivo a dispositivo sólo termomagnético → diferencial; un diferencial a varios "
            "termomagnéticos mediante barra o peine.",
            "Tableros en edificios de uso público grandes: general omnipolar + diferencial general 300 mA, "
            "o detección de falla de arco (IEC 62606).",
        ],
    },
    "motores": {
        "fuente": "RIC N°07 5.4.11, 5.5, 5.6",
        "reglas": [
            "Conductor de un motor de régimen permanente: capacidad ≥ 1,25 × In del motor.",
            "Otros regímenes: factor de la tabla 7.1 (breve, intermitente, periódico, variable).",
            "Grupo de motores: 1,25 × In del mayor + suma de las In de los demás.",
            "Motor ≥ 3 A: termomagnético y guardamotor dedicados.",
            "Protección de sobrecarga (motores > 1 HP): ajuste ≤ 1,25 × In con factor de servicio ≥ 1,15; "
            "≤ 1,15 × In en otro caso; en cada conductor activo.",
            "Protección de cortocircuito que soporte la corriente de partida sin operar.",
            "Todo motor con protector diferencial. Protección de asimetría obligatoria desde 5 HP.",
            "Cada motor con partidor individual y un interruptor que corte todos los conductores activos, "
            "a la vista del partidor. Parada de emergencia cercana cuando haya riesgo mecánico.",
            "CCM: protección contra sobretensiones permanentes (UNE-EN 50550) y transitorias (IEC 61643-11).",
        ],
    },
    "tableros": {
        "fuente": "RIC N°02 5.3, 6.1.16.3, 6.2",
        "reglas": [
            "Placa: marca, nombre del tablero, tipo de servicio (normal/emergencia), tensión, corriente "
            "nominal, empresa, año, grado IP.",
            "Adherir cuadro de circuitos (número y función) y diagrama unilineal actualizado.",
            "Rotular cada protección con su número de circuito y servicio.",
            "Identificar la sección de los alimentadores que llegan a la barra o a la protección general.",
            "Instalación nueva: prever 25 % de espacio de reserva por tipo de servicio (barras y riel DIN).",
            "Bandejas internas para el cableado desde 8 circuitos, ocupación máxima 50 %.",
        ],
    },
    "demanda": {
        "fuente": "NCh Elec. 4/2003 7.2.1 y tabla 7.5; RIC N°07 5.5.5",
        "reglas": [
            "La carga de un alimentador no es menor que la suma de los circuitos que sirve, con factores de "
            "demanda (permanentes) y diversidad (intermitentes).",
            "Factores de demanda de alumbrado (tabla 7.5): casa habitación 1,0 los primeros 3 kW y 0,35 sobre "
            "ese valor; hospitales 0,4 / 0,2 sobre 50 kW; hoteles 0,5 hasta 20 kW, 0,4 hasta 100 kW, 0,3 sobre "
            "100 kW; bodegas 1,0 hasta 15 kW, 0,5 sobre; otros 1,0.",
            "No se aplican factores de diversidad a subalimentadores.",
        ],
    },
}
