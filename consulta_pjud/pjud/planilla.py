"""Planilla Excel para ingresar las causas a vigilar, sin editar archivos de texto.

Hojas:
- "Causas": una fila por causa (búsqueda por RIT/ROL).
- "Clientes": una fila por RUT a vigilar (demandas nuevas contra clientes empresa).
- "Instrucciones": cómo llenarla.

La columna "Activa" permite pausar una causa o un cliente sin borrar la fila.
"""

from __future__ import annotations

import re
from pathlib import Path

from .config import COMPETENCIAS, ErrorConfiguracion

HOJA_CAUSAS = "Causas"
HOJA_CLIENTES = "Clientes"

COLUMNAS_CAUSAS = [
    # (encabezado, clave interna, ancho, ayuda)
    ("Nombre interno", "alias", 28, "Cómo la llama el estudio (aparece en el reporte)"),
    ("Competencia", "competencia", 14, "Elija de la lista"),
    ("Corte", "corte", 24, "Ej.: Santiago, San Miguel. Vacío en Corte Suprema"),
    ("Tribunal", "tribunal", 40, "Como en el portal. Vacío en las Cortes"),
    ("Libro / Tipo", "tipo", 12, "Ej.: C, V, O, T, Civil, Protección"),
    ("Rol", "rol", 10, "Solo el número"),
    ("Año", "anio", 8, "4 dígitos"),
    ("Activa", "activa", 9, "Sí / No"),
    ("Notas", "notas", 36, "Libre; el script no la usa"),
]

COLUMNAS_CLIENTES = [
    ("Cliente", "alias", 32, "Nombre del cliente"),
    ("RUT", "rut", 16, "Con dígito verificador, ej.: 76.123.456-0"),
    ("Competencias", "competencias", 30, "Separadas por coma, ej.: civil, laboral"),
    ("Año", "anio", 8, "Opcional: acota la búsqueda a un año"),
    ("Activa", "activa", 9, "Sí / No"),
    ("Notas", "notas", 36, "Libre; el script no la usa"),
]

_EJEMPLOS_CAUSAS = [
    ["ACME con Pérez (ejemplo)", "civil", "Santiago", "1º Juzgado Civil de Santiago", "C", 1234, 2025, "No",
     "Fila de ejemplo: cambie 'Activa' a Sí o bórrela"],
    ["Despido Juan Soto (ejemplo)", "laboral", "Santiago", "1º Juzgado de Letras del Trabajo de Santiago", "O",
     567, 2026, "No", ""],
    ["Apelación ACME (ejemplo)", "apelaciones", "Santiago", "", "Civil", 8910, 2026, "No", ""],
]
_EJEMPLOS_CLIENTES = [
    ["Constructora Ejemplo SpA (ejemplo)", "76.123.456-0", "civil, laboral", None, "No", ""],
]

_INSTRUCCIONES = [
    "CÓMO INGRESAR LAS CAUSAS",
    "",
    "Hoja «Causas»: una fila por causa que el estudio sigue.",
    "  • Competencia: elíjala de la lista desplegable.",
    "  • Corte: basta una parte del nombre (Santiago, San Miguel, Valparaíso…). Déjela vacía en la Corte Suprema.",
    "  • Tribunal: como aparece en la Consulta Unificada del portal; basta una parte inequívoca.",
    "    Déjelo vacío en causas de Corte de Apelaciones o Corte Suprema.",
    "  • Libro / Tipo: la letra del RIT (C-1234-2025 → C) o el nombre del libro en las Cortes (Civil, Protección…).",
    "  • Rol y Año: solo números (C-1234-2025 → Rol 1234, Año 2025).",
    "  • Activa: «No» pausa la causa sin borrarla (por ejemplo, cuando termina).",
    "",
    "Hoja «Clientes»: RUT de clientes empresa para detectar demandas nuevas en su contra.",
    "  • Competencias: una o varias, separadas por coma (civil, laboral, cobranza…).",
    "",
    "Las filas de ejemplo vienen con Activa = No; bórrelas o reemplácelas.",
    "Guarde la planilla (⌘S) con el mismo nombre y en la misma carpeta: config/causas.xlsx.",
    "Si un dato no calza con el portal, el reporte lo indica con la hoja y la fila, y sigue con las demás.",
    "",
    "Competencias válidas: " + ", ".join(COMPETENCIAS),
]


def _requiere_openpyxl():
    try:
        import openpyxl  # noqa: F401
    except ImportError as e:  # pragma: no cover
        raise ErrorConfiguracion("Falta la librería openpyxl: ejecute 'pip install -r requirements.txt'.") from e


def crear_plantilla(ruta: str | Path) -> Path:
    _requiere_openpyxl()
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    ruta = Path(ruta)
    if ruta.exists():
        raise ErrorConfiguracion(f"Ya existe {ruta}; no se sobrescribe. Ábrala y edítela directamente.")
    libro = Workbook()
    verde = PatternFill("solid", fgColor="3E726E")
    blanco = Font(bold=True, color="FFFFFF")

    def armar(hoja, columnas, ejemplos, validaciones):
        hoja.append([c[0] for c in columnas])
        for i, (_, _, ancho, ayuda) in enumerate(columnas, 1):
            celda = hoja.cell(row=1, column=i)
            celda.fill, celda.font = verde, blanco
            celda.alignment = Alignment(vertical="center")
            hoja.column_dimensions[celda.column_letter].width = ancho
        for fila in ejemplos:
            hoja.append(fila)
        hoja.freeze_panes = "A2"
        hoja.auto_filter.ref = f"A1:{hoja.cell(row=1, column=len(columnas)).column_letter}1"
        for clave, opciones in validaciones.items():
            col = next(i for i, c in enumerate(columnas, 1) if c[1] == clave)
            letra = hoja.cell(row=1, column=col).column_letter
            dv = DataValidation(type="list", formula1='"' + ",".join(opciones) + '"', allow_blank=True,
                                showErrorMessage=True, errorTitle="Valor no válido",
                                error="Elija un valor de la lista.")
            dv.add(f"{letra}2:{letra}1000")
            hoja.add_data_validation(dv)
        # Ayuda como comentario en cada encabezado
        from openpyxl.comments import Comment
        for i, c in enumerate(columnas, 1):
            hoja.cell(row=1, column=i).comment = Comment(c[3], "Consulta PJUD")

    causas = libro.active
    causas.title = HOJA_CAUSAS
    armar(causas, COLUMNAS_CAUSAS, _EJEMPLOS_CAUSAS,
          {"competencia": list(COMPETENCIAS), "activa": ["Sí", "No"]})
    clientes = libro.create_sheet(HOJA_CLIENTES)
    armar(clientes, COLUMNAS_CLIENTES, _EJEMPLOS_CLIENTES, {"activa": ["Sí", "No"]})
    ayuda = libro.create_sheet("Instrucciones")
    ayuda.column_dimensions["A"].width = 120
    for linea in _INSTRUCCIONES:
        ayuda.append([linea])
    ayuda["A1"].font = Font(bold=True, size=13)

    ruta.parent.mkdir(parents=True, exist_ok=True)
    libro.save(ruta)
    return ruta


def _texto(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _activa(v) -> bool:
    t = _texto(v).lower()
    return t not in ("no", "n", "0", "false", "falso")


def _filas(hoja, columnas):
    """Filas no vacías como dicts clave_interna -> valor, con su número de fila."""
    encabezados = [_texto(c.value).lower() for c in hoja[1]]
    indice = {}
    for enc, clave, _, _ in columnas:
        if enc.lower() in encabezados:
            indice[clave] = encabezados.index(enc.lower())
    faltan = [enc for enc, clave, _, _ in columnas if clave not in indice and clave != "notas"]
    if faltan:
        raise ErrorConfiguracion(f"Hoja «{hoja.title}»: faltan las columnas {faltan}. "
                                 "No cambie los encabezados de la fila 1.")
    for n, fila in enumerate(hoja.iter_rows(min_row=2, values_only=True), 2):
        registro = {clave: (fila[i] if i < len(fila) else None) for clave, i in indice.items()}
        if all(_texto(v) == "" for k, v in registro.items() if k not in ("activa", "notas")):
            continue
        yield n, registro


def leer_planilla(ruta: str | Path) -> dict:
    """Convierte la planilla a la misma estructura que el YAML (por_rol, por_persona_juridica)."""
    _requiere_openpyxl()
    from openpyxl import load_workbook

    try:
        libro = load_workbook(ruta, read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise ErrorConfiguracion(f"No se pudo abrir {ruta}: {e}. ¿Está guardada como .xlsx?") from e
    datos: dict = {"por_rol": [], "por_persona_juridica": [], "por_nombre": []}
    try:
        if HOJA_CAUSAS in libro.sheetnames:
            for n, r in _filas(libro[HOJA_CAUSAS], COLUMNAS_CAUSAS):
                if not _activa(r.get("activa")):
                    continue
                rol = re.sub(r"[^0-9]", "", _texto(r.get("rol")))
                datos["por_rol"].append({
                    "_origen": f"hoja «{HOJA_CAUSAS}», fila {n}",
                    "alias": _texto(r.get("alias")) or None,
                    "competencia": _texto(r.get("competencia")),
                    "corte": _texto(r.get("corte")) or None,
                    "tribunal": _texto(r.get("tribunal")) or None,
                    "tipo": _texto(r.get("tipo")) or None,
                    "rol": rol or _texto(r.get("rol")),
                    "anio": _texto(r.get("anio")),
                })
        if HOJA_CLIENTES in libro.sheetnames:
            for n, r in _filas(libro[HOJA_CLIENTES], COLUMNAS_CLIENTES):
                if not _activa(r.get("activa")):
                    continue
                comps = [c.strip() for c in re.split(r"[,;/]", _texto(r.get("competencias"))) if c.strip()]
                if not comps:
                    raise ErrorConfiguracion(f"hoja «{HOJA_CLIENTES}», fila {n}: indique al menos una competencia")
                for comp in comps:
                    datos["por_persona_juridica"].append({
                        "_origen": f"hoja «{HOJA_CLIENTES}», fila {n} ({comp})",
                        "competencia": comp,
                        "rut": _texto(r.get("rut")) or None,
                        "razon_social": None if _texto(r.get("rut")) else (_texto(r.get("alias")) or None),
                        "anio": _texto(r.get("anio")) or None,
                    })
    finally:
        libro.close()
    return datos
