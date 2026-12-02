"""Aviso por correo (SMTP) con los movimientos nuevos y los errores de cada ejecución.

Configuración en sesion/correo.json (permisos 600): servidor, puerto, usuario,
remitente, destinatarios y modo ('novedades' = solo si hay novedades o errores;
'siempre'). La contraseña NO se guarda en ese archivo:
- macOS: en el Llavero (servicio "consulta-pjud-smtp"), con la herramienta
  `security` del sistema;
- otros sistemas: variable de entorno PJUD_SMTP_CLAVE.
"""

from __future__ import annotations

import html
import json
import os
import shutil
import smtplib
import ssl
import stat
import subprocess
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .config import ErrorConfiguracion
from .navegador import CARPETA_SESION

ARCHIVO_CORREO = CARPETA_SESION / "correo.json"
SERVICIO_LLAVERO = "consulta-pjud-smtp"

PROVEEDORES = {
    "1": ("Gmail / Google Workspace", "smtp.gmail.com", 587),
    "2": ("Outlook / Microsoft 365", "smtp.office365.com", 587),
}


class ErrorCorreo(RuntimeError):
    pass


# ------------------------------------------------------------------ configuración
def cargar_config() -> dict | None:
    if not ARCHIVO_CORREO.exists():
        return None
    return json.loads(ARCHIVO_CORREO.read_text(encoding="utf-8"))


def guardar_config(cfg: dict) -> None:
    CARPETA_SESION.mkdir(exist_ok=True)
    ARCHIVO_CORREO.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(ARCHIVO_CORREO, stat.S_IRUSR | stat.S_IWUSR)


def guardar_clave_llavero(usuario: str) -> None:
    """Pide la contraseña con el diálogo del propio comando `security` (no pasa por Python)."""
    if not shutil.which("security"):
        raise ErrorConfiguracion("Sin Llavero de macOS: defina la variable de entorno PJUD_SMTP_CLAVE.")
    print("\nmacOS le pedirá la contraseña de aplicación dos veces (no se verá al escribirla ni pegarla).")
    r = subprocess.run(["security", "add-generic-password", "-U", "-a", usuario, "-s", SERVICIO_LLAVERO,
                        "-l", "Consulta PJUD - correo", "-w"])
    if r.returncode != 0:
        raise ErrorConfiguracion("No se pudo guardar la contraseña en el Llavero.")


def leer_clave(usuario: str) -> str:
    if os.environ.get("PJUD_SMTP_CLAVE"):
        return os.environ["PJUD_SMTP_CLAVE"]
    if shutil.which("security"):
        r = subprocess.run(["security", "find-generic-password", "-a", usuario, "-s", SERVICIO_LLAVERO, "-w"],
                           capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    raise ErrorCorreo("No se encontró la contraseña del correo. Ejecute: python -m pjud correo configurar")


# ------------------------------------------------------------------ app Mail (macOS)
_APPLESCRIPT_ENVIAR = """
on run argv
    set asunto to item 1 of argv
    set cuerpo to item 2 of argv
    set remitente to item 3 of argv
    set destinos to item 4 of argv
    tell application "Mail"
        set m to make new outgoing message with properties {subject:asunto, content:cuerpo & return & return, visible:false}
        if remitente is not "" then set sender of m to remitente
        set AppleScript's text item delimiters to ","
        set lista to text items of destinos
        set AppleScript's text item delimiters to ""
        repeat with d in lista
            tell m to make new to recipient at end of to recipients with properties {address:(d as text)}
        end repeat
        if (count of argv) > 4 then
            repeat with i from 5 to count of argv
                set archivo to (POSIX file (item i of argv)) as alias
                tell content of m to make new attachment with properties {file name:archivo} at after last paragraph
            end repeat
            delay 2
        end if
        send m
    end tell
end run
"""

_APPLESCRIPT_CUENTAS = """
tell application "Mail"
    set salida to {}
    repeat with c in accounts
        if enabled of c then set salida to salida & (email addresses of c)
    end repeat
    set AppleScript's text item delimiters to linefeed
    return salida as text
end tell
"""


def _osascript(script: str, args: list[str] | None = None, timeout: int = 120) -> str:
    if not shutil.which("osascript"):
        raise ErrorCorreo("La app Mail solo está disponible en macOS.")
    r = subprocess.run(["osascript", "-", *(args or [])], input=script, capture_output=True, text=True,
                       timeout=timeout)
    if r.returncode != 0:
        err = r.stderr.strip()
        if "-1743" in err or "not allowed" in err.lower() or "no está autorizado" in err.lower():
            raise ErrorCorreo("macOS no autorizó al script a usar Mail. Abra Configuración del Sistema → "
                              "Privacidad y seguridad → Automatización y permita el control de «Mail».")
        raise ErrorCorreo(f"Mail no pudo enviar el correo: {err[:300]}")
    return r.stdout.strip()


def cuentas_mail() -> list[str]:
    return [l.strip() for l in _osascript(_APPLESCRIPT_CUENTAS, timeout=60).splitlines() if l.strip()]


def enviar_con_mail(cfg: dict, asunto: str, texto: str, adjuntos: list[str]) -> None:
    _osascript(_APPLESCRIPT_ENVIAR,
               [asunto, texto, cfg.get("remitente") or "", ",".join(cfg["destinatarios"]), *adjuntos])


def configurar_interactivo(destinatario_sugerido: str | None = None) -> dict:
    print("¿Cómo se envían los avisos?")
    for k, (nombre, _, _) in PROVEEDORES.items():
        print(f"  {k}) {nombre} (SMTP, con contraseña de aplicación)")
    print("  3) Otro servidor SMTP")
    if shutil.which("osascript"):
        print("  4) App Mail de este Mac (sin contraseña; recomendado en macOS)")
    op = input("Elija una opción: ").strip()
    if op == "4":
        print("Consultando las cuentas de Mail (macOS puede pedirle autorizar el acceso; acepte)...")
        cuentas = cuentas_mail()
        if not cuentas:
            raise ErrorConfiguracion("Mail no tiene cuentas activas. Agregue su cuenta en Mail → Ajustes → Cuentas.")
        for i, c in enumerate(cuentas, 1):
            print(f"  {i}) {c}")
        elegida = input("Enviar desde la cuenta número [1]: ").strip() or "1"
        remitente = cuentas[int(elegida) - 1] if elegida.isdigit() and 0 < int(elegida) <= len(cuentas) else cuentas[0]
        sugerido = destinatario_sugerido or remitente
        dest = input(f"Enviar los avisos a [{sugerido}]: ").strip() or sugerido
        cfg = {"metodo": "mail", "remitente": remitente, "usuario": remitente,
               "destinatarios": [d.strip() for d in dest.split(",") if d.strip()], "modo": "novedades"}
        guardar_config(cfg)
        return cfg
    if op in PROVEEDORES:
        _, servidor, puerto = PROVEEDORES[op]
    else:
        servidor = input("Servidor SMTP (ej. mail.miestudio.cl): ").strip()
        puerto = int(input("Puerto [587]: ").strip() or 587)
    usuario = input("Usuario (su dirección de correo completa): ").strip()
    sugerido = destinatario_sugerido or usuario
    dest = input(f"Enviar los avisos a [{sugerido}]: ").strip() or sugerido
    cfg = {
        "servidor": servidor, "puerto": puerto, "usuario": usuario, "remitente": usuario,
        "destinatarios": [d.strip() for d in dest.split(",") if d.strip()],
        "modo": "novedades",
    }
    guardar_clave_llavero(usuario)
    guardar_config(cfg)
    return cfg


# ------------------------------------------------------------------ contenido
def campos_movimiento(datos: dict) -> dict:
    """Encabezados del historial del PJUD → campos con nombre fijo."""
    g = {str(k).lower().replace(".", "").strip(): v for k, v in datos.items()}

    def buscar(*prefijos, exacto=None):
        if exacto and exacto in g:
            return g[exacto]
        return next((v for k, v in g.items() if any(k.startswith(p) for p in prefijos)), "")
    return {"fecha": buscar("fec"), "tramite": buscar(exacto="trámite") or buscar(exacto="tramite"),
            "descripcion": buscar("desc"), "etapa": buscar("etapa"), "folio": buscar("folio"),
            "foja": buscar("foja")}


MAX_ADJUNTOS_MB = 15
def _fecha(texto: str | None) -> str:
    try:
        return datetime.fromisoformat(str(texto)[:10]).strftime("%d-%m-%Y")
    except ValueError:
        return str(texto or "")


def componer(novedades: list[dict], resultados: list[dict], error_general: str | None = None,
             ahora: datetime | None = None, causa: str | None = None) -> tuple[str, str, str]:
    """Devuelve (asunto, texto, html). Con `causa`, el correo trata solo de esa causa."""
    ahora = ahora or datetime.now()
    movs = [n for n in novedades if n["tipo"] == "Movimiento nuevo"]
    causas_nuevas = [n for n in novedades if n["tipo"] == "Causa nueva"]
    errores = [r for r in resultados if r.get("error")]
    partes = []
    if movs:
        partes.append(f"{len(movs)} movimiento(s) nuevo(s)")
    if causas_nuevas:
        partes.append(f"{len(causas_nuevas)} causa(s) nueva(s)")
    if errores or error_general:
        partes.append("con errores" if partes else "error en la consulta")
    titulo = f" · {causa}" if causa else ""
    asunto = f"PJUD {ahora:%d-%m-%Y}{titulo}: " + (", ".join(partes) if partes else "sin novedades")

    encabezado = f"Causa: {causa}" if causa else "Consulta de causas"
    lineas = [f"{encabezado} — consulta del {ahora:%d-%m-%Y %H:%M}", ""]
    bloques = [f"<p><b>{html.escape(encabezado)}</b><br>Consulta del {ahora:%d-%m-%Y %H:%M}</p>"]
    if error_general:
        lineas += ["NO SE PUDO COMPLETAR LA CONSULTA", error_general, ""]
        bloques.append(f"<p style='color:#a40000'><b>No se pudo completar la consulta.</b><br>"
                       f"{html.escape(error_general)}</p>")
    if movs:
        lineas.append("MOVIMIENTOS NUEVOS")
        bloques.append("<h3 style='color:#3E726E'>Movimientos nuevos</h3>")
        for n in movs:
            c = campos_movimiento(n["datos"])
            adjunto = os.path.basename(n["archivo"]) if n.get("archivo") else None
            if not causa:
                lineas.append(f"Causa: {n['consulta']}")
            lineas += [f"  Fecha:       {c['fecha']}",
                       f"  Trámite:     {c['tramite']}",
                       f"  Descripción: {c['descripcion']}",
                       f"  Etapa:       {c['etapa']}",
                       f"  Folio/foja:  {c['folio']} / {c['foja']}",
                       f"  Documento:   {'adjunto (' + adjunto + ')' if adjunto else 'sin documento descargable'}", ""]
            filas = "".join(
                f"<tr><td style='color:#666;width:110px'>{k}</td><td>{html.escape(str(v))}</td></tr>"
                for k, v in (("Fecha", c["fecha"]), ("Trámite", c["tramite"]), ("Etapa", c["etapa"]),
                             ("Folio / foja", f"{c['folio']} / {c['foja']}"),
                             ("Documento", f"adjunto: {adjunto}" if adjunto else "sin documento descargable")))
            bloques.append(
                "<div style='border-left:4px solid #3E726E;padding:8px 12px;margin:10px 0;background:#f6f8f8'>"
                + (f"<div style='color:#666'>{html.escape(n['consulta'])}</div>" if not causa else "")
                + f"<div style='font-size:15px;margin:4px 0'><b>{html.escape(str(c['descripcion']) or '(sin descripción)')}</b></div>"
                + f"<table style='font-size:13px'>{filas}</table></div>")
    if causas_nuevas:
        lineas.append("CAUSAS NUEVAS DETECTADAS (búsqueda por RUT)")
        bloques.append("<h3 style='color:#3E726E'>Causas nuevas detectadas</h3><ul>")
        for n in causas_nuevas:
            detalle = " / ".join(str(v) for v in n["datos"].values() if v)
            lineas.append(f"- {n['consulta']}: {detalle}")
            bloques.append(f"<li><b>{html.escape(n['consulta'])}</b>: {html.escape(detalle)}</li>")
        bloques.append("</ul>")
        lineas.append("")
    if errores:
        lineas.append("CONSULTAS CON ERROR")
        bloques.append("<h3 style='color:#a40000'>Consultas con error</h3><ul>")
        for r in errores:
            lineas.append(f"- {r['consulta']}: {r['error']}")
            bloques.append(f"<li><b>{html.escape(r['consulta'])}</b>: {html.escape(str(r['error']))}</li>")
        bloques.append("</ul>")
        lineas.append("")
    aviso = ("Aviso automático. Verifique plazos, resoluciones y notificaciones directamente en la "
             "carpeta electrónica antes de actuar.")
    lineas.append(aviso)
    bloques.append(f"<p style='color:#666;font-size:12px'>{aviso}</p>")
    cuerpo_html = "<div style='font-family:Arial,sans-serif;color:#404040'>" + "".join(bloques) + "</div>"
    return asunto, "\n".join(lineas), cuerpo_html


# ------------------------------------------------------------------ envío
def enviar(cfg: dict, asunto: str, texto: str, cuerpo_html: str | None = None,
           adjuntos: list[str] | None = None) -> None:
    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = cfg["remitente"]
    msg["To"] = ", ".join(cfg["destinatarios"])
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=cfg["remitente"].split("@")[-1])
    msg.set_content(texto)
    if cfg.get("metodo") == "mail":
        permitidos, total = [], 0
        for ruta in adjuntos or []:
            tam = os.path.getsize(ruta) if os.path.exists(ruta) else 0
            if tam and total + tam <= MAX_ADJUNTOS_MB * 1024 * 1024:
                permitidos.append(os.path.abspath(ruta))
                total += tam
        enviar_con_mail(cfg, asunto, texto, permitidos)
        return
    if cuerpo_html:
        msg.add_alternative(cuerpo_html, subtype="html")
    total = 0
    for ruta in adjuntos or []:
        try:
            datos = open(ruta, "rb").read()
        except OSError:
            continue
        if total + len(datos) > MAX_ADJUNTOS_MB * 1024 * 1024:
            break  # el resto queda en salidas/documentos
        total += len(datos)
        nombre = os.path.basename(ruta)
        subtipo = "pdf" if datos[:4] == b"%PDF" or nombre.lower().endswith(".pdf") else "octet-stream"
        msg.add_attachment(datos, maintype="application", subtype=subtipo, filename=nombre)
    clave = leer_clave(cfg["usuario"])
    contexto = ssl.create_default_context()
    try:
        if int(cfg["puerto"]) == 465:
            with smtplib.SMTP_SSL(cfg["servidor"], 465, context=contexto, timeout=60) as s:
                s.login(cfg["usuario"], clave)
                s.send_message(msg)
        else:
            with smtplib.SMTP(cfg["servidor"], int(cfg["puerto"]), timeout=60) as s:
                s.starttls(context=contexto)
                s.login(cfg["usuario"], clave)
                s.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise ErrorCorreo(
            "El servidor rechazó el usuario o la contraseña. En Gmail/Google Workspace use una «contraseña de "
            "aplicación» (requiere verificación en dos pasos); en Microsoft 365, el administrador debe habilitar "
            "«SMTP autenticado» para su buzón.") from e
    except (smtplib.SMTPException, OSError) as e:
        raise ErrorCorreo(f"No se pudo enviar el correo: {e}") from e


def agrupar_por_causa(novedades: list[dict], resultados: list[dict]) -> list[tuple[str, list[dict], list[dict]]]:
    """[(causa, novedades_de_la_causa, resultados_con_error_de_la_causa)], en el orden de la consulta."""
    orden: list[str] = []
    grupos: dict[str, tuple[list, list]] = {}

    def _g(nombre):
        if nombre not in grupos:
            grupos[nombre] = ([], [])
            orden.append(nombre)
        return grupos[nombre]

    for r in resultados:
        if r.get("error"):
            _g(r["consulta"])[1].append(r)
    for n in novedades:
        _g(n["consulta"])[0].append(n)
    return [(c, *grupos[c]) for c in orden]


def avisar(novedades: list[dict], resultados: list[dict], error_general: str | None = None) -> list[str]:
    """Envía UN correo por cada causa con novedades o error (o uno general si la consulta
    completa falló). Devuelve mensajes para el registro."""
    cfg = cargar_config()
    if not cfg:
        return ["Correo no configurado (python -m pjud correo configurar)."]
    if error_general:
        envios = [(None, [], [], error_general)]
    else:
        envios = [(c, nov, err, None) for c, nov, err in agrupar_por_causa(novedades, resultados)]
        if not envios and cfg.get("modo") == "siempre":
            envios = [(None, [], [], None)]
    if not envios:
        return ["Sin novedades ni errores: no se envió correo."]
    mensajes = []
    for causa, nov, err, general in envios:
        asunto, texto, cuerpo_html = componer(nov, err, general, causa=causa)
        adjuntos = [n["archivo"] for n in nov if n.get("archivo")]
        try:
            enviar(cfg, asunto, texto, cuerpo_html, adjuntos)
            mensajes.append(f"Correo enviado a {', '.join(cfg['destinatarios'])}: «{asunto}»")
        except ErrorCorreo as e:
            mensajes.append(f"AVISO: no se pudo enviar «{asunto}»: {e}")
            if "rechazó el usuario" in str(e):
                break  # no insistir con credenciales malas
    return mensajes
