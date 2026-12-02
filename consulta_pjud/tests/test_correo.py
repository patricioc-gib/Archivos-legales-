from datetime import datetime

from pjud import correo


def _mov(causa, desc):
    return {"consulta": causa, "tipo": "Movimiento nuevo",
            "datos": {"Folio": "3", "Trámite": "Resolución", "Desc. Trámite": desc, "Fec. Trámite": "15/03/2025"}}


def test_un_correo_por_causa(monkeypatch, tmp_path):
    monkeypatch.setattr(correo, "cargar_config", lambda: {"remitente": "a@b.cl", "usuario": "a@b.cl",
                                                         "destinatarios": ["a@b.cl"], "modo": "novedades",
                                                         "servidor": "x", "puerto": 587})
    enviados = []
    monkeypatch.setattr(correo, "enviar", lambda cfg, asunto, texto, h=None, adj=None: enviados.append((asunto, texto)))
    novedades = [_mov("ACME · C-1-2025", "Ordena notificar"), _mov("ACME · C-1-2025", "Téngase presente"),
                 _mov("Soto · O-5-2026", "Cita a audiencia")]
    resultados = [{"consulta": "Pérez · C-9-2024", "error": "No hay opción 'X'"}]
    msgs = correo.avisar(novedades, resultados)
    assert len(enviados) == 3 and len(msgs) == 3
    asuntos = [a for a, _ in enviados]
    assert "ACME · C-1-2025: 2 movimiento(s) nuevo(s)" in asuntos[1] or "ACME · C-1-2025: 2 movimiento(s) nuevo(s)" in asuntos[0]
    texto_acme = next(t for a, t in enviados if "ACME" in a)
    assert "Ordena notificar" in texto_acme and "Cita a audiencia" not in texto_acme
    assert any("Pérez · C-9-2024: error en la consulta" in a for a in asuntos)


def test_sin_novedades_no_envia(monkeypatch):
    monkeypatch.setattr(correo, "cargar_config", lambda: {"modo": "novedades", "destinatarios": ["a@b.cl"]})
    monkeypatch.setattr(correo, "enviar", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no debía enviar")))
    assert correo.avisar([], [{"consulta": "x", "resultados": []}]) == ["Sin novedades ni errores: no se envió correo."]


def test_portal_caido_envia_un_aviso_general(monkeypatch):
    monkeypatch.setattr(correo, "cargar_config", lambda: {"modo": "novedades", "destinatarios": ["a@b.cl"],
                                                         "remitente": "a@b.cl", "usuario": "a@b.cl"})
    enviados = []
    monkeypatch.setattr(correo, "enviar", lambda cfg, asunto, texto, h=None, adj=None: enviados.append(asunto))
    correo.avisar([], [], error_general="Portal no disponible (404)")
    assert len(enviados) == 1 and "error en la consulta" in enviados[0]


def test_html_escapa_contenido():
    _, _, h = correo.componer([_mov("<b>x</b>", "<script>")], [], ahora=datetime(2026, 12, 2), causa="<b>x</b>")
    assert "<script>" not in h and "&lt;script&gt;" in h


def test_bloque_con_descripcion_y_adjunto(monkeypatch, tmp_path):
    pdf = tmp_path / "15-03-2025_folio3_resolucion.pdf"
    pdf.write_bytes(b"%PDF-1.4 prueba")
    monkeypatch.setattr(correo, "cargar_config", lambda: {"remitente": "a@b.cl", "usuario": "a@b.cl",
                                                         "destinatarios": ["a@b.cl"], "modo": "novedades"})
    enviados = []
    monkeypatch.setattr(correo, "enviar", lambda cfg, asunto, texto, h=None, adj=None: enviados.append((texto, h, adj)))
    mov = _mov("ACME · C-1-2025", "Ordena notificar por cédula")
    mov["archivo"] = str(pdf)
    correo.avisar([mov], [])
    texto, h, adj = enviados[0]
    assert "Descripción: Ordena notificar por cédula" in texto and "adjunto (15-03-2025_folio3_resolucion.pdf)" in texto
    assert "<b>Ordena notificar por cédula</b>" in h and adj == [str(pdf)]


def test_mensaje_incluye_adjunto_pdf(monkeypatch, tmp_path):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")
    capturado = {}

    class SMTPFalso:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def starttls(self, **k): pass
        def login(self, *a): pass
        def send_message(self, m): capturado["m"] = m

    monkeypatch.setattr(correo.smtplib, "SMTP", SMTPFalso)
    monkeypatch.setattr(correo, "leer_clave", lambda u: "x")
    cfg = {"remitente": "a@b.cl", "usuario": "a@b.cl", "destinatarios": ["a@b.cl"], "servidor": "s", "puerto": 587}
    correo.enviar(cfg, "asunto", "texto", "<p>h</p>", [str(pdf)])
    partes = [p for p in capturado["m"].iter_attachments()]
    assert len(partes) == 1 and partes[0].get_filename() == "doc.pdf" and partes[0].get_content_type() == "application/pdf"


def test_metodo_mail_usa_applescript(monkeypatch, tmp_path):
    pdf = tmp_path / "res.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")
    llamadas = []
    monkeypatch.setattr(correo, "_osascript", lambda script, args=None, timeout=120: llamadas.append((script, args)) or "")
    monkeypatch.setattr(correo.smtplib, "SMTP", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no SMTP")))
    cfg = {"metodo": "mail", "remitente": "a@b.cl", "usuario": "a@b.cl", "destinatarios": ["a@b.cl", "c@d.cl"]}
    correo.enviar(cfg, "Asunto «PJUD»", "Descripción: Ordena notificar", "<p>x</p>", [str(pdf)])
    script, args = llamadas[0]
    assert "outgoing message" in script and "send m" in script
    # los datos van como argumentos, nunca interpolados en el AppleScript
    assert args[:4] == ["Asunto «PJUD»", "Descripción: Ordena notificar", "a@b.cl", "a@b.cl,c@d.cl"]
    assert args[4] == str(pdf.resolve()) and "Ordena" not in script
