"""Sincronización con la app, contra un servidor HTTP local que imita las edge functions."""

import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pjud import app
from pjud.config import configurar

CAUSAS_APP = {
    "causas": [{"id": "c1", "alias": "ACME", "competencia": "civil", "tipo_busqueda": None,
                "corte": "C.A. de Santiago", "tribunal": "1º Juzgado Civil de Santiago", "libro": "C",
                "rol": 1234, "anio": 2025, "ruc": None}],
    "clientes": [{"id": "k1", "nombre": "Constructora", "rut": "76123456-0",
                  "competencias_vigiladas": ["civil", "laboral"]}],
}


class _Falso(BaseHTTPRequestHandler):
    recibido: dict = {}

    def _ok(self, cuerpo):
        datos = json.dumps(cuerpo).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(datos)

    def do_GET(self):  # noqa: N802
        assert self.headers.get("User-Agent", "").startswith("consulta-pjud/")
        if self.headers.get("x-sync-token") != "secreto":
            self.send_response(401); self.end_headers(); return
        self._ok(CAUSAS_APP)

    def do_POST(self):  # noqa: N802
        largo = int(self.headers["Content-Length"])
        _Falso.recibido = json.loads(self.rfile.read(largo))
        self._ok({"movimientos_nuevos": 2, "detectadas_nuevas": 1})

    def log_message(self, *a):
        pass


@pytest.fixture()
def servidor():
    srv = HTTPServer(("127.0.0.1", 0), _Falso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_lee_causas_y_clientes_de_la_app(servidor):
    datos = app.datos_desde_app(app._llamar("GET", "sync-causas", conexion={"url": servidor, "token": "secreto"}))
    cfg = configurar(datos)
    assert cfg.por_rol[0].app_id == "c1" and cfg.por_rol[0].tipo == "C" and cfg.por_rol[0].rol == 1234
    assert [(c.competencia, c.cliente_id, c.rut) for c in cfg.por_persona_juridica] == [
        ("civil", "k1", "76123456-0"), ("laboral", "k1", "76123456-0")]


def test_token_invalido(servidor):
    with pytest.raises(app.ErrorApp, match="401"):
        app._llamar("GET", "sync-causas", conexion={"url": servidor, "token": "otro"})


def test_mapeo_de_movimientos_pjud():
    m = app.mapear_movimiento({"Folio": "2", "Doc.": "pdf", "Etapa": "Notificación", "Trámite": "Resolución",
                               "Desc. Trámite": "Ordena notificar", "Fec. Trámite": "15/03/2025", "Foja": "2"})
    assert m["folio"] == "2" and m["tramite"] == "Resolución" and m["descripcion"] == "Ordena notificar"
    assert m["fecha_tramite"] == "2025-03-15" and m["documento_url"] is None and len(m["huella"]) == 32


def test_envio_de_resultados(servidor, monkeypatch):
    monkeypatch.setattr(app, "cargar_conexion", lambda: {"url": servidor, "token": "secreto"})
    resultados = [
        {"app_id": "c1", "competencia": "civil", "resultados": [{
            "Rol": "C-1234-2025", "Caratulado": "ACME/PÉREZ",
            "detalle": {"cabecera": {"Estado Adm.": "Sin archivar", "Etapa": "Notificación", "Ubicación": "Digital"},
                        "tablas": {"historia": [{"Folio": "1", "Trámite": "Escrito", "Desc. Trámite": "Demanda",
                                                 "Fec. Trámite": "10/03/2025"}]}}}]},
        {"app_id": "c2", "competencia": "civil", "error": "No hay opción 'X'", "resultados": []},
        {"cliente_id": "k1", "competencia": "civil", "resultados": [
            {"Rol": "C-77-2026", "Fecha": "02/05/2026", "Caratulado": "BANCO/CONSTRUCTORA", "Tribunal": "2º Civil"}]},
    ]
    r = app.enviar_resultados(resultados, datetime(2026, 12, 2, 8), datetime(2026, 12, 2, 8, 5))
    assert r == {"movimientos_nuevos": 2, "detectadas_nuevas": 1}
    env = _Falso.recibido
    c1, c2 = env["causas"]
    assert c1["caratulado"] == "ACME/PÉREZ" and c1["estado_procesal"] == "Sin archivar" and c1["ubicacion"] == "Digital"
    assert c1["movimientos"][0]["descripcion"] == "Demanda" and c1["movimientos"][0]["fecha_tramite"] == "2025-03-10"
    assert c2["error"].startswith("No hay opción")
    d = env["detectadas"][0]
    assert d["rit"] == "C-77-2026" and d["fecha_ingreso"] == "2026-05-02" and d["cliente_id"] == "k1"
