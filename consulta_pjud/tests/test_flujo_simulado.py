"""Prueba de extremo a extremo con navegador real contra una página LOCAL que imita
la Consulta Unificada. Verifica la lógica del script (listas dependientes por AJAX,
espera de resultados, apertura de fichas), no los selectores del portal real."""

import os
from pathlib import Path

import pytest

from pjud.config import ConsultaJuridica, ConsultaRol, cargar_selectores
from pjud.navegador import navegador
from pjud.publica import ElementoNoEncontrado, consultar_persona_juridica, consultar_por_rol

pytest.importorskip("playwright")
FIXTURE = (Path(__file__).parent / "fixtures" / "consulta_simulada.html").resolve().as_uri()
EJECUTABLE = os.environ.get("PJUD_CHROMIUM") or ("/opt/pw-browsers/chromium"
                                                 if Path("/opt/pw-browsers/chromium").exists() else None)


@pytest.fixture()
def nav_sim():
    sel = cargar_selectores()
    sel["urls"]["inicio"] = FIXTURE
    with navegador(visible=False, pausa_seg=0.1, ejecutable=EJECUTABLE) as nav:
        nav.pausa_seg = 0.1
        from pjud.publica import abrir_consulta_unificada
        abrir_consulta_unificada(nav, sel)
        yield nav, sel


def test_consulta_por_rol_con_detalle(nav_sim):
    nav, sel = nav_sim
    c = ConsultaRol(competencia="civil", corte="Santiago", tribunal="1º Juzgado Civil de Santiago",
                    tipo="C", rol=1234, anio=2025)
    r = consultar_por_rol(nav, sel, c, abrir_detalle=True)
    assert r["n_resultados"] == 1
    fila = r["resultados"][0]
    assert fila["Caratulado"] == "ACME S.A./PÉREZ"
    det = fila["detalle"]
    assert det["cabecera"]["Estado Adm."] == "Sin archivar"
    assert [m["Desc. Trámite"] for m in det["tablas"]["historia"]] == ["Ordena notificar", "Demanda"]
    assert det["tablas"]["litigantes"][0]["Rut"] == "76123456-0"


def test_consulta_sin_resultados(nav_sim):
    nav, sel = nav_sim
    c = ConsultaRol(competencia="civil", corte="Santiago", tribunal="2º Juzgado Civil", tipo="C", rol=1, anio=2025)
    assert consultar_por_rol(nav, sel, c, abrir_detalle=True)["n_resultados"] == 0


def test_persona_juridica(nav_sim):
    nav, sel = nav_sim
    r = consultar_persona_juridica(nav, sel, ConsultaJuridica(competencia="civil", rut="76123456-0"))
    assert r["n_resultados"] == 2


def test_opcion_inexistente_falla_con_mensaje(nav_sim):
    nav, sel = nav_sim
    c = ConsultaRol(competencia="civil", corte="Punta Arenas", tribunal="x", rol=1, anio=2025)
    with pytest.raises(ElementoNoEncontrado, match="Punta Arenas"):
        from pjud import publica
        publica.elegir_opcion(nav, sel["consulta_unificada"]["rit"]["competencia"], "Civil")
        publica.elegir_opcion(nav, sel["consulta_unificada"]["rit"]["corte"], c.corte, espera_ms=1500)


def test_busquedas_sucesivas_no_leen_resultados_anteriores(nav_sim):
    nav, sel = nav_sim
    c = ConsultaRol(competencia="civil", corte="Santiago", tribunal="1º Juzgado Civil de Santiago",
                    tipo="C", rol=1234, anio=2025)
    assert consultar_por_rol(nav, sel, c, abrir_detalle=False)["n_resultados"] == 1
    r = consultar_persona_juridica(nav, sel, ConsultaJuridica(competencia="civil", rut="76123456-0"))
    assert r["n_resultados"] == 2
    vacia = ConsultaRol(competencia="civil", corte="Santiago", tribunal="2º Juzgado Civil", tipo="C", rol=1, anio=2025)
    assert consultar_por_rol(nav, sel, vacia, abrir_detalle=False)["n_resultados"] == 0


def test_falla_del_portal_se_informa_como_no_disponible():
    """Si el portal responde 404 al cargar el formulario, se informa PortalNoDisponible.
    La página se sirve por http (interceptado) porque Chromium en macOS bloquea fetch desde file://."""
    from pjud.publica import PortalNoDisponible, abrir_consulta_unificada
    portada = ("<!doctype html><meta charset='utf-8'>"
               "<button onclick=\"fetch('consultaUnificada.php').catch(()=>{})\">Consulta causas</button>"
               "<a href='#' onclick=\"fetch('consultaUnificada.php').catch(()=>{})\">Consulta Unificada</a>")
    sel = cargar_selectores()
    sel["urls"]["inicio"] = "http://portal.prueba/index.html"

    def servir(ruta):
        if ruta.request.url.endswith("consultaUnificada.php"):
            ruta.fulfill(status=404, body="no")
        else:
            ruta.fulfill(status=200, content_type="text/html; charset=utf-8", body=portada)

    with navegador(visible=False, pausa_seg=0.1, ejecutable=EJECUTABLE) as nav:
        nav.pagina.route("http://portal.prueba/**", servir)
        with pytest.raises(PortalNoDisponible, match="404"):
            abrir_consulta_unificada(nav, sel)


def test_descarga_solo_documentos_de_movimientos_nuevos(nav_sim, tmp_path, monkeypatch):
    from pathlib import Path

    import pjud.config as config
    from pjud.historial import Historial
    monkeypatch.setattr(config, "RAIZ", tmp_path)
    nav, sel = nav_sim
    c = ConsultaRol(competencia="civil", corte="Santiago", tribunal="1º Juzgado Civil de Santiago",
                    tipo="C", rol=1234, anio=2025, alias="ACME")
    hist = Historial(tmp_path / "h.sqlite3")
    r1 = consultar_por_rol(nav, sel, c, abrir_detalle=True, historial=hist)
    assert "archivos" not in r1["resultados"][0]["detalle"]  # línea base: nada se descarga
    assert hist.procesar([r1]) == []
    nav.pagina.evaluate("window.movExtra = true")  # aparece el folio 3
    r2 = consultar_por_rol(nav, sel, c, abrir_detalle=True, historial=hist)
    archivos = r2["resultados"][0]["detalle"]["archivos"]
    assert len(archivos) == 1
    ruta = Path(next(iter(archivos.values())))
    assert ruta.read_bytes().startswith(b"%PDF") and "folio3" in ruta.name
    nov = hist.procesar([r2])
    assert len(nov) == 1 and nov[0]["datos"]["Desc. Trámite"] == "Cita a audiencia" and nov[0]["archivo"] == str(ruta)
    hist.cerrar()
