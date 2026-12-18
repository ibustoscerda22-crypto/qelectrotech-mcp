# QElectroTech MCP

Servidor [MCP](https://modelcontextprotocol.io) para crear y editar esquemas eléctricos de
[QElectroTech](https://qelectrotech.org) (`.qet`) desde Claude u otro cliente MCP, sin la aplicación
de escritorio. Funciona en local, en una sesión de Claude Code en la nube o desplegado como servicio HTTP.

Los `.qet` generados se abren directamente en QElectroTech, que traza el recorrido final de los conductores.

## Qué puede hacer

| Área | Herramientas |
|---|---|
| Biblioteca de símbolos (~9000, colección oficial) | `search_elements`, `list_categories`, `get_element` |
| Proyectos | `create_project`, `list_projects`, `get_project`, `set_project_title`, `delete_project` |
| Folios (hojas) | `add_folio`, `update_folio` (cajetín), `remove_folio` |
| Símbolos | `add_element` (por celda `B3` o píxeles), `update_element`, `remove_element`, `get_terminals` |
| Conductores | `connect`, `connect_many`, `update_conductor`, `remove_conductor` |
| Revisión e informes | `render_folio` (vista previa SVG), `validate_project`, `export_bom` (lista de materiales CSV), `export_wire_list` (lista de cableado CSV) |
| Renvíos y enlaces | `add_folio_report` (par de flechas enlazadas entre folios, muestran `folio-celda`), `link_elements` |
| Estilo y numeración | `analyze_project` (aprende las convenciones de un plano), `next_wire_number` |
| Plantillas | `save_template`, `list_templates`, `create_project(template=...)`, `get_titleblock`, `set_titleblock_text` |
| Símbolos propios | `list_project_symbols` (símbolos incrustados en el proyecto, utilizables en `add_element`), `import_symbol` (copia un símbolo propio desde otro plano o plantilla) |
| Normativa chilena y tableros | `cuadro_de_carga` (cálculo + tabla en un folio), `generar_unifilar`, `generar_multifilar`, `consultar_normativa`, `dimensionar_conductor` |
| Intercambio | `download_project`, `upload_project` |

La búsqueda entiende español, inglés y francés, y términos habituales como *guardamotor*,
*termomagnético*, *bornera* o *seta*.

## Instalación

```bash
pip install git+<url-de-este-repositorio>
```

o, desde una copia local:

```bash
pip install -e .
```

La primera vez descarga la biblioteca oficial de símbolos (`qelectrotech-elements`, ~130 MB) con `git`
y la indexa. Para hacerlo por adelantado:

```bash
qet-mcp --prefetch
```

### Variables de entorno

| Variable | Uso | Por defecto |
|---|---|---|
| `QET_WORKSPACE` | carpeta donde se guardan los proyectos `.qet`, SVG y CSV | `~/qet-projects` |
| `QET_ELEMENTS_DIR` | biblioteca de símbolos (si no existe, se clona) | `~/.cache/qet-mcp/qelectrotech-elements` |
| `QET_MCP_TOKEN` | token obligatorio en modo HTTP (`Authorization: Bearer …`) | sin token |
| `QET_COLUMNS_FROM_ZERO` | numerar columnas desde 0 (como QElectroTech 0.9 y los planos PAT); `0` para desde 1 | `1` |

## Uso con Claude Code (local o en la nube)

El repositorio incluye `.mcp.json`: al abrir Claude Code en esta carpeta el servidor `qelectrotech`
queda disponible y guarda los proyectos en `./proyectos`. Para añadirlo a mano:

```bash
claude mcp add qelectrotech -e QET_WORKSPACE=$HOME/qet-projects -- qet-mcp
```

En sesiones de Claude Code en la nube, instala el paquete y precarga la biblioteca en el script de
configuración del entorno, para que cada sesión empiece lista:

```bash
pip install -e qelectrotech-mcp && qet-mcp --prefetch
```

## Despliegue como servicio HTTP (nube)

```bash
docker build -t qet-mcp .
```

```bash
docker run -p 8080:8080 -e QET_MCP_TOKEN=<token-largo-y-secreto> -v qet-data:/data qet-mcp
```

- Endpoint MCP: `http://<host>:8080/mcp` (transporte *streamable HTTP*); salud: `/healthz`.
- La imagen ya trae la biblioteca de símbolos indexada.
- Los proyectos se guardan en `/data`: monta un volumen persistente (en Cloud Run, un volumen de
  Cloud Storage; en una VM, un disco).

Conectar Claude Code al servicio:

```bash
claude mcp add --transport http qelectrotech https://<host>/mcp --header "Authorization: Bearer <token>"
```

> Los conectores personalizados de claude.ai piden OAuth; este servidor usa un token Bearer simple,
> pensado para Claude Code, la API o clientes propios.

## Planos al estilo PAT

El servidor se ajustó con planos reales de PAT (proyectos PAT-CP, PAT-1045, PAT-1125, PAT-1246 y PAT-1262):

- **Plantilla**: `save_template` sobre un plano PAT guarda su cajetín (con logos), la rejilla 21×10 de 61×80 px
  y los folios fijos (PORTADA, ÍNDICE, DATOS TÉCNICOS DEL EQUIPO). `create_project(template=...)` arranca un
  plano nuevo desde ahí y `set_titleblock_text` cambia el n.º de plano, revisión, nombres o fechas.
- **Orden de folios** habitual: acometida, alimentadores, controlador/PLC, alimentación 24 VDC, módulos de E/S,
  relés de seguridad, borneras de paso, junction box, sensores, actuadores, torreta, variadores, barreras.
- **Etiquetas**: SP-01, RP-01, TM-01, PS-01, RS-01, VDF-01, SW-01, F-01, X-001, PTFIX-001; dispositivos de
  terreno por zona (CN01S1-11, PL01S1-01, CNV12-EV-03).
- **Hilos**: R/S/T/N-000.., TP000, F-100 (0 VDC) y F-101.. (24 VDC), A-001.. (señales), STO-.., L1-VDF1,
  C-<equipo> para cables. `next_wire_number` da el siguiente libre.
- **Renvíos** enlazados entre folios con la etiqueta `folio-celda` del otro extremo (`5-A1`), como en sus planos.
- Lee y escribe los dos formatos de conexión que usa QElectroTech (por UUID y por id numérico) y respeta los
  símbolos propios ya incrustados en los proyectos.

Las plantillas se guardan en `$QET_WORKSPACE/plantillas/`, fuera del repositorio.

## Tableros según la normativa chilena

`cuadro_de_carga` recibe los circuitos de un tablero (alumbrado, enchufes, fuerza, motores, variadores, reservas)
y calcula para cada uno:

- corriente (1F a 220 V, 3F a 380 V), corriente de diseño (motores 1,25·In o factor de la tabla 7.1 del RIC N°07);
- termomagnético normalizado (curva D en motores), diferencial de 30 mA (tipo B en variadores) y guardamotor;
- sección por capacidad de corriente (RIC N°04 tabla 4.4, métodos A1-F, 70/90 °C, con factores de agrupamiento
  y temperatura), sección mínima por tipo de circuito y conductor de protección (RIC N°06 anexo 6.7);
- caída de tensión: alimentador ≤ 3 % y total ≤ 5 % (NCh Elec. 4/2003 7.1.1.3);
- reparto de monofásicos entre R, S y T, corriente del alimentador (con 25 % del motor mayor) y avisos
  (asimetría desde 5 HP, motor sin diferencial, desequilibrio, reserva del 25 % del RIC N°02).

Dibuja la tabla en un folio y, con `unifilar=true` / `multifilar=true`, el unilineal (barra, protecciones y
salidas con sus datos) y el multilineal (barras L1 L2 L3 N PE con los colores del RIC N°04: azul, negro, rojo,
blanco, verde/amarillo; termomagnéticos y diferenciales por polo; guardamotor y motor). Si no caben en un folio,
las barras siguen en el siguiente con renvíos enlazados. Guarda el cálculo en JSON y CSV junto al proyecto.

`consultar_normativa` resume las reglas usadas con su fuente (colores, secciones, caída de tensión, protecciones,
motores, tableros, demanda y la tabla de capacidad por método). Los cálculos son una ayuda de diseño: el
proyectista revisa y firma. Los pliegos RIC N°03 (alimentadores y demanda) y N°18 (presentación de proyectos)
no se incorporaron todavía.

## Ejemplo

`examples/arranque_directo.py` crea un arranque directo de motor (folio de potencia con red, guardamotor,
contactor y motor; folio de mando con pulsadores y bobina), lo valida y exporta vistas previas y listas.

```bash
QET_WORKSPACE=./proyectos python examples/arranque_directo.py
```

Pidiéndoselo a Claude: *«Crea un proyecto con el arranque estrella-triángulo del motor M2: potencia en el
folio 1 y mando en el 2, cables de 2,5 mm² negros, y dame la lista de cableado.»*

## Notas y límites

- Coordenadas en píxeles (x a la derecha, y hacia abajo), ajustadas a la rejilla de 10 px. Las celdas
  (`B3` = fila B, columna 3) numeran las columnas desde 0, como QElectroTech 0.9 y los planos PAT
  (`QET_COLUMNS_FROM_ZERO=0` para empezar en 1, como las versiones recientes).
- El archivo se marca como versión 0.90: lo abren sin avisos QElectroTech 0.9 y las versiones
  posteriores. Comprobado abriendo los proyectos generados en QElectroTech 0.9.
- Los conductores se guardan sin recorrido; QElectroTech lo calcula al abrir. La vista previa SVG
  usa un trazado ortogonal aproximado.
- Un conductor une dos bornes del mismo folio; para seguir en otro folio usa `add_folio_report`.
- La vista previa SVG usa el recorrido guardado de los conductores cuando existe; si no, uno ortogonal aproximado.

## Pruebas

```bash
QET_ELEMENTS_DIR=~/.cache/qet-mcp/qelectrotech-elements pytest
```

## Licencia

GPL-2.0-or-later, como QElectroTech. Los símbolos que se incrustan en los proyectos proceden de la
colección oficial `qelectrotech-elements` (licencia en su repositorio).

## Capturas

Proyecto generado por `examples/arranque_directo.py`, abierto en QElectroTech 0.9 (izquierda) y la vista
previa SVG del MCP (derecha):

<img src="docs/qelectrotech_folio1.png" height="420"> <img src="docs/vista_previa_folio1.png" height="420">
