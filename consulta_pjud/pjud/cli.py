"""Interfaz de línea de comandos.

    python -m pjud conectar                       # vincula con la app (pregunta URL y token)
    python -m pjud correo configurar              # aviso por correo (uno por causa con novedades)
    python -m pjud plantilla                      # crea config/causas.xlsx
    python -m pjud revisar                        # valida las causas sin conectarse
    python -m pjud publica  [--config config/causas.xlsx] [--oculto]
    python -m pjud login    [--asistido]
    python -m pjud privada  [--competencias civil,laboral] [--detalle]
    python -m pjud calibrar [--privada]
    python -m pjud logout
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import __version__
from .config import COMPETENCIAS, RAIZ, ErrorConfiguracion, cargar_causas, cargar_selectores, ruta_causas_por_defecto
from .exportar import guardar_csv, guardar_json, reporte_markdown
from .historial import Historial
from .navegador import BloqueoServidor, Navegador, navegador

log = logging.getLogger("pjud")


def _salidas(resultados: list[dict], carpeta: Path, prefijo: str, avisar_correo: bool = True) -> int:
    hist = Historial(carpeta / "historial.sqlite3")
    try:
        novedades = hist.procesar(resultados)
    finally:
        hist.cerrar()
    rj = guardar_json(resultados, carpeta, prefijo)
    rc, rm = guardar_csv(resultados, carpeta, prefijo)
    rmd = reporte_markdown(resultados, novedades, carpeta)
    print(f"\nNovedades: {len(novedades)}")
    for r in (rmd, rj, rc, rm):
        print(f"  {r}")
    if avisar_correo:
        from .correo import avisar
        for linea in avisar(novedades, resultados):
            print(linea)
    # Código de salida 3 si hay novedades: útil para encadenar avisos desde cron o el Programador de tareas
    return 3 if novedades else 0


def _cargar_configuracion(a):
    """Origen de las causas: --config explícito; si no, la app (si está conectada y no se pidió --local);
    si no, la planilla o el YAML locales. Devuelve (cfg, usa_app)."""
    from .app import cargar_conexion, obtener_causas
    from .config import configurar

    if not a.config and not getattr(a, "local", False) and cargar_conexion():
        log.info("Causas desde la app «Causas PJUD»")
        datos = obtener_causas()
        yaml_local = RAIZ / "config" / "causas.yaml"
        if yaml_local.exists():
            import yaml
            datos["opciones"] = (yaml.safe_load(yaml_local.read_text(encoding="utf-8")) or {}).get("opciones")
        return configurar(datos), True
    ruta = a.config or ruta_causas_por_defecto()
    log.info("Causas desde %s", ruta)
    return cargar_causas(ruta), False


def cmd_publica(a) -> int:
    from datetime import datetime

    from .publica import ejecutar_lote

    cfg, usa_app = _cargar_configuracion(a)
    sel = cargar_selectores(a.selectores)
    total = len(cfg.por_rol) + len(cfg.por_persona_juridica) + len(cfg.por_nombre)
    if not total:
        print("No hay causas activas para consultar.")
        return 1
    inicio = datetime.now()
    hist = Historial(RAIZ / cfg.opciones.carpeta_salida / "historial.sqlite3")  # para descargar solo lo nuevo
    try:
        with navegador(visible=not a.oculto, pausa_seg=cfg.opciones.pausa_entre_consultas_seg,
                       lento_ms=a.lento) as nav:
            resultados = ejecutar_lote(nav, sel, cfg, historial=hist)
    except Exception as e:  # noqa: BLE001 - portal caído o bloqueo: se avisa por correo y se propaga
        from .correo import avisar
        for linea in avisar([], [], error_general=str(e)):
            print(linea)
        raise
    finally:
        hist.cerrar()
    codigo = _salidas(resultados, RAIZ / cfg.opciones.carpeta_salida, "publica")
    if usa_app:
        from .app import ErrorApp, enviar_resultados
        try:
            r = enviar_resultados(resultados, inicio, datetime.now())
            print(f"App actualizada: {r.get('movimientos_nuevos', 0)} movimiento(s) nuevo(s), "
                  f"{r.get('detectadas_nuevas', 0)} demanda(s) detectada(s).")
        except ErrorApp as e:
            print(f"No se pudieron enviar los resultados a la app: {e}\n"
                  "Los resultados quedaron guardados en salidas/.")
            return 6
    return codigo


def shutil_pbcopy() -> bool:
    """Vacía el portapapeles en macOS después de leer el token."""
    import shutil
    import subprocess
    if shutil.which("pbcopy"):
        subprocess.run(["pbcopy"], input="", text=True)
        return True
    return False


def cmd_conectar(a) -> int:
    import getpass

    from .app import guardar_conexion, probar_conexion

    url = a.url or input("Pegue la URL que muestra la app en «Conexión con el script» y presione Enter:\n> ")
    token = a.token or ""
    if not token:
        import shutil
        import subprocess
        if shutil.which("pbpaste"):  # macOS: se lee del portapapeles, sin pegarlo en la Terminal
            input("\nAhora, en la app, pulse el botón para COPIAR el token.\n"
                  "Luego vuelva aquí y presione solo Enter (no pegue nada)... ")
            token = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout.strip()
            if token.startswith("pjud_"):
                print(f"Token leído del portapapeles: pjud_…{token[-4:]}")
            else:
                print("El portapapeles no contiene un token (debe empezar con «pjud_»). Cópielo de nuevo en la app.")
                return 1
        else:
            token = getpass.getpass("Pegue el token (no se verá en pantalla) y presione Enter:\n> ")
    url = url.strip().strip("<>\"' ").rstrip("/")
    token = token.strip().strip("<>\"' ")
    if not url or not token:
        print("Falta la URL o el token.")
        return 1
    a.url, a.token = url, token
    conexion = {"url": url, "token": token}
    r = probar_conexion(conexion)
    ruta = guardar_conexion(a.url, a.token)
    print(f"Conectado con la app: {r['causas']} causa(s) y {r['clientes']} cliente(s) activos.\n"
          f"Conexión guardada en {ruta} (trátela como una contraseña).")
    if not a.token and shutil_pbcopy():
        print("Por seguridad, se vació el portapapeles.")
    return 0


def cmd_login(a) -> int:
    from .privada import iniciar_sesion

    sel = cargar_selectores(a.selectores)
    with navegador(visible=True, usar_sesion=True) as nav:
        iniciar_sesion(nav, sel, asistido=a.asistido, espera_max_min=a.espera)
    print("Sesión iniciada y guardada.")
    return 0


def cmd_privada(a) -> int:
    from .privada import iniciar_sesion, mis_causas, sesion_activa

    sel = cargar_selectores(a.selectores)
    comps = [c.strip() for c in a.competencias.split(",")] if a.competencias else None
    if comps and (malas := [c for c in comps if c not in COMPETENCIAS]):
        print(f"Competencias no válidas: {malas}. Use: {', '.join(COMPETENCIAS)}")
        return 1
    with navegador(visible=not a.oculto, usar_sesion=True, pausa_seg=a.pausa, lento_ms=a.lento) as nav:
        if not sesion_activa(nav, sel):
            if a.oculto:
                print("La sesión expiró. Ejecute 'python -m pjud login' (con navegador visible) y repita.")
                return 2
            iniciar_sesion(nav, sel)
        resultados = mis_causas(nav, sel, comps, abrir_detalle=a.detalle)
    return _salidas(resultados, RAIZ / "salidas", "privada")


def cmd_calibrar(a) -> int:
    from .calibrar import inventario
    from .publica import abrir_consulta_unificada

    sel = cargar_selectores(a.selectores)
    with navegador(visible=True, usar_sesion=a.privada) as nav:
        if a.privada:
            nav.pagina.goto(sel["urls"]["portal"])
        else:
            try:
                abrir_consulta_unificada(nav, sel)
            except Exception as e:  # noqa: BLE001
                print(f"Aviso: {e}\nNavegue a mano hasta la Consulta Unificada.")
        input("Deje visible el formulario que quiere inventariar (p. ej., la pestaña 'Búsqueda por RIT' "
              "con una competencia elegida) y presione Enter... ")
        ruta = inventario(nav)
    print(f"Inventario de controles: {ruta}")
    return 0


def cmd_plantilla(a) -> int:
    from .planilla import crear_plantilla

    ruta = crear_plantilla(a.ruta)
    print(f"Planilla creada: {ruta}\nÁbrala con Excel o Numbers, ingrese las causas y guárdela con el mismo nombre.")
    return 0


def cmd_revisar(a) -> int:
    cfg, usa_app = _cargar_configuracion(a)
    print(f"{'App «Causas PJUD»' if usa_app else (a.config or ruta_causas_por_defecto())}: sin errores.")
    print(f"  Causas por RIT/ROL: {len(cfg.por_rol)}")
    for c in cfg.por_rol:
        print(f"    · {c.etiqueta}")
    print(f"  Búsquedas por RUT/razón social: {len(cfg.por_persona_juridica)}")
    for c in cfg.por_persona_juridica:
        print(f"    · {c.etiqueta}")
    if cfg.por_nombre:
        print(f"  Búsquedas por nombre: {len(cfg.por_nombre)}")
    return 0


def cmd_correo(a) -> int:
    from .correo import ErrorCorreo, cargar_config, componer, configurar_interactivo, enviar, guardar_config

    if a.accion == "configurar":
        cfg = configurar_interactivo()
        print(f"Configuración guardada. Enviando un correo de prueba a {', '.join(cfg['destinatarios'])}...")
    else:
        cfg = cargar_config()
        if not cfg:
            print("Primero ejecute: python -m pjud correo configurar")
            return 1
    if a.accion in ("configurar", "prueba"):
        ejemplo = [{"consulta": "Causa de ejemplo · C-1234-2025 (1º Juzgado Civil de Santiago)", "tipo": "Movimiento nuevo",
                    "datos": {"Folio": "2", "Trámite": "Resolución", "Desc. Trámite": "Ordena notificar (EJEMPLO)",
                              "Fec. Trámite": "15/03/2025"}}]
        asunto, texto, cuerpo = componer(ejemplo, [], causa=ejemplo[0]["consulta"])
        try:
            enviar(cfg, "[PRUEBA] " + asunto, texto, cuerpo)
        except ErrorCorreo as e:
            print(f"No se pudo enviar: {e}")
            return 7
        print("Correo de prueba enviado. Revise su bandeja de entrada (y la carpeta de spam).")
    elif a.accion in ("siempre", "novedades"):
        cfg["modo"] = a.accion
        guardar_config(cfg)
        print("Se enviará correo " + ("cada día, aunque no haya novedades." if a.accion == "siempre"
                                       else "solo cuando haya novedades o errores (uno por causa)."))
    return 0


def cmd_logout(_a) -> int:
    print("Sesión local eliminada." if Navegador.borrar_sesion() else "No había sesión guardada.")
    return 0


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pjud", description="Consulta automatizada de causas en la OJV.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true", help="registro detallado")
    p.add_argument("--selectores", default=None, help="ruta alternativa a selectores.yaml")
    sub = p.add_subparsers(dest="comando", required=True)

    sp = sub.add_parser("publica", help="Consulta Unificada (sin ClaveÚnica)")
    sp.add_argument("--config", default=None,
                    help="config/causas.xlsx si existe; si no, config/causas.yaml")
    sp.add_argument("--local", action="store_true", help="usar la planilla local aunque haya conexión con la app")
    sp.add_argument("--oculto", action="store_true", help="navegador sin ventana (no podrá resolver CAPTCHA)")
    sp.add_argument("--lento", type=int, default=0, help="ms de retardo por acción (para observar)")
    sp.set_defaults(func=cmd_publica)

    sl = sub.add_parser("login", help="Ingreso con ClaveÚnica y guardado de la sesión")
    sl.add_argument("--asistido", action="store_true", help="rellena RUN y clave pedidos en la terminal")
    sl.add_argument("--espera", type=int, default=5, help="minutos máximos de espera del ingreso")
    sl.set_defaults(func=cmd_login)

    sv = sub.add_parser("privada", help="Mis Causas (requiere sesión)")
    sv.add_argument("--competencias", help=f"lista separada por comas: {','.join(COMPETENCIAS)}")
    sv.add_argument("--detalle", action="store_true", help="abre la ficha e historial de cada causa")
    sv.add_argument("--pausa", type=float, default=10.0)
    sv.add_argument("--oculto", action="store_true")
    sv.add_argument("--lento", type=int, default=0)
    sv.set_defaults(func=cmd_privada)

    sc = sub.add_parser("calibrar", help="Inventario de controles para ajustar selectores.yaml")
    sc.add_argument("--privada", action="store_true", help="calibrar con la sesión iniciada")
    sc.set_defaults(func=cmd_calibrar)

    sx = sub.add_parser("plantilla", help="Crea la planilla Excel para ingresar las causas")
    sx.add_argument("--ruta", default=str(RAIZ / "config" / "causas.xlsx"))
    sx.set_defaults(func=cmd_plantilla)

    sr = sub.add_parser("revisar", help="Valida las causas ingresadas sin conectarse al portal")
    sr.add_argument("--config", default=None)
    sr.add_argument("--local", action="store_true")
    sr.set_defaults(func=cmd_revisar)

    sk = sub.add_parser("conectar", help="Vincula el script con la app web «Causas PJUD»")
    sk.add_argument("--url", default=None, help="URL base (la muestra la app); si se omite, se pregunta")
    sk.add_argument("--token", default=None, help="token generado en la app; si se omite, se pregunta sin mostrarlo")
    sk.set_defaults(func=cmd_conectar)

    se = sub.add_parser("correo", help="Aviso por correo de los movimientos nuevos (uno por causa)")
    se.add_argument("accion", choices=["configurar", "prueba", "novedades", "siempre"],
                    help="configurar: servidor, usuario y contraseña (Llavero); prueba: envía un ejemplo; "
                         "novedades/siempre: cuándo enviar")
    se.set_defaults(func=cmd_correo)

    so = sub.add_parser("logout", help="Elimina la sesión guardada en este equipo")
    so.set_defaults(func=cmd_logout)
    return p


def main(argv: list[str] | None = None) -> int:
    a = construir_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    try:
        return a.func(a)
    except ErrorConfiguracion as e:
        print(f"Error de configuración: {e}")
        return 1
    except BloqueoServidor as e:
        print(f"Detenido: {e}")
        return 4
    except Exception as e:  # noqa: BLE001
        from .app import ErrorApp
        from .publica import PortalNoDisponible
        if isinstance(e, PortalNoDisponible):
            print(f"Portal no disponible: {e}")
            return 5
        if isinstance(e, ErrorApp):
            print(f"Error de conexión con la app: {e}")
            return 6
        raise
    except KeyboardInterrupt:
        print("\nInterrumpido por el usuario.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
