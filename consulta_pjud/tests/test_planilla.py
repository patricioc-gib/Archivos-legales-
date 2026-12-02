import pytest

from pjud.config import ErrorConfiguracion, cargar_causas
from pjud.planilla import HOJA_CAUSAS, HOJA_CLIENTES, crear_plantilla

openpyxl = pytest.importorskip("openpyxl")


def test_plantilla_nueva_no_tiene_causas_activas(tmp_path):
    ruta = crear_plantilla(tmp_path / "causas.xlsx")
    cfg = cargar_causas(ruta)
    assert cfg.por_rol == [] and cfg.por_persona_juridica == []  # ejemplos vienen con Activa = No
    with pytest.raises(ErrorConfiguracion, match="no se sobrescribe"):
        crear_plantilla(ruta)


def _llenar(ruta, causas=(), clientes=()):
    libro = openpyxl.load_workbook(ruta)
    hc, hk = libro[HOJA_CAUSAS], libro[HOJA_CLIENTES]
    hc.delete_rows(2, hc.max_row)
    hk.delete_rows(2, hk.max_row)
    for f in causas:
        hc.append(list(f))
    for f in clientes:
        hk.append(list(f))
    libro.save(ruta)


def test_lee_causas_y_clientes(tmp_path):
    ruta = crear_plantilla(tmp_path / "causas.xlsx")
    _llenar(ruta,
            causas=[("ACME", "Civil", "Santiago", "1º Juzgado Civil de Santiago", "C", 1234, 2025, "Sí", ""),
                    ("Pausada", "civil", "Santiago", "2º Juzgado Civil", "C", 9, 2024, "No", ""),
                    (None, None, None, None, None, None, None, None, "fila vacía con nota"),
                    ("Protección", "apelaciones", "Santiago", None, "Protección", "12.345", 2026.0, None, "")],
            clientes=[("Constructora", "76.123.456-0", "civil, laboral", None, "Sí", "")])
    cfg = cargar_causas(ruta)
    assert [(c.alias, c.competencia, c.rol, c.anio) for c in cfg.por_rol] == [
        ("ACME", "civil", 1234, 2025), ("Protección", "apelaciones", 12345, 2026)]
    assert [(c.competencia, c.rut) for c in cfg.por_persona_juridica] == [
        ("civil", "76123456-0"), ("laboral", "76123456-0")]


def test_errores_indican_hoja_y_fila(tmp_path):
    ruta = crear_plantilla(tmp_path / "causas.xlsx")
    _llenar(ruta, causas=[("X", "civil", "Santiago", None, "C", 1, 2025, "Sí", "")])
    with pytest.raises(ErrorConfiguracion, match="hoja «Causas», fila 2: indique 'tribunal'"):
        cargar_causas(ruta)
    _llenar(ruta, clientes=[("Y", "76.123.456-7", "civil", None, "Sí", "")])
    with pytest.raises(ErrorConfiguracion, match="dígito verificador"):
        cargar_causas(ruta)
