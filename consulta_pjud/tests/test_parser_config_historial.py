from pathlib import Path

import pytest

from pjud.config import ErrorConfiguracion, cargar_causas, validar_rut
from pjud.historial import Historial
from pjud.parser import buscar_tabla, clasificar_tablas_detalle, extraer_cabecera, extraer_tablas

RAIZ = Path(__file__).resolve().parent.parent

HTML = """
<table id="r"><thead><tr><th>Rol</th><th>Caratulado</th><th>Doc.</th></tr></thead>
<tbody>
 <tr><td> C-1234-2025 </td><td>ACME&nbsp;S.A. /<br>PÉREZ</td><td><a href="docs/1.pdf">pdf</a></td></tr>
 <tr><td></td><td></td><td></td></tr>
</tbody></table>
<script>var x = "<table><tr><td>no</td></tr></table>";</script>
<table><tr><th>Folio</th><th>Trámite</th><th>Fec. Trámite</th></tr><tr><td>1</td><td>Escrito</td><td>10/03/2025</td></tr></table>
"""


def test_extraer_tablas_y_enlaces():
    tablas = extraer_tablas(HTML)
    assert len(tablas) == 2
    filas = tablas[0].como_dicts()
    assert filas == [{"Rol": "C-1234-2025", "Caratulado": "ACME S.A. / PÉREZ", "Doc.": "pdf", "_enlace": "docs/1.pdf"}]
    assert buscar_tabla(tablas, "trámite").como_dicts()[0]["Fec. Trámite"] == "10/03/2025"


def test_clasificar_y_cabecera():
    t = clasificar_tablas_detalle(extraer_tablas(HTML))
    assert "historia" in t and t["historia"][0]["Trámite"] == "Escrito"
    cab = extraer_cabecera("ROL: C-1234-2025\nEstado Adm.: Sin archivar\nEtapa: Notificación demanda")
    assert cab["Estado Adm."] == "Sin archivar" and cab["Etapa"] == "Notificación demanda"


@pytest.mark.parametrize("rut,esperado", [("76.123.456-0", "76123456-0"), ("11.111.111-1", "11111111-1"),
                                          ("10.000.013-k", "10000013-K")])
def test_rut_valido(rut, esperado):
    assert validar_rut(rut) == esperado


def test_rut_invalido():
    with pytest.raises(ErrorConfiguracion):
        validar_rut("76.123.456-7")


def test_config_ejemplo_es_valida():
    cfg = cargar_causas(RAIZ / "config" / "causas.ejemplo.yaml")
    assert len(cfg.por_rol) == 3 and cfg.por_persona_juridica[0].rut == "76123456-0"
    assert cfg.opciones.pausa_entre_consultas_seg >= 5


def test_config_rechaza_competencia_y_tribunal_faltante(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("por_rol:\n  - {competencia: notarial, rol: 1, anio: 2025}\n", encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="competencia"):
        cargar_causas(p)
    p.write_text("por_rol:\n  - {competencia: civil, corte: x, rol: 1, anio: 2025}\n", encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="tribunal"):
        cargar_causas(p)


def _res(movs, filas_extra=()):
    fila = {"Rol": "C-1-2025", "Tribunal": "1º Civil", "Estado": "x",
            "detalle": {"tablas": {"historia": [{"Folio": str(i), "Trámite": t} for i, t in movs]}}}
    return [{"clave": "k", "consulta": "Causa", "resultados": [fila, *filas_extra]}]


def test_historial_linea_base_y_novedades(tmp_path):
    h = Historial(tmp_path / "h.sqlite3")
    assert h.procesar(_res([(1, "Demanda")])) == []  # línea base
    nov = h.procesar(_res([(1, "Demanda"), (2, "Resolución")], [{"Rol": "C-9-2025", "Tribunal": "2º Civil"}]))
    tipos = sorted(n["tipo"] for n in nov)
    assert tipos == ["Causa nueva", "Movimiento nuevo"]
    # cambiar un campo no identificador (Estado) no genera "causa nueva"
    r = _res([(1, "Demanda"), (2, "Resolución")])
    r[0]["resultados"][0]["Estado"] = "archivada"
    assert h.procesar(r) == []
    h.cerrar()
