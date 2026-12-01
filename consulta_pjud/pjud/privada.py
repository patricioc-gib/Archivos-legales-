"""Causas propias o reservadas: ingreso con ClaveÚnica y consulta de "Mis Causas".

Cómo se maneja la autenticación
--------------------------------
ClaveÚnica es una credencial personal e intransferible del Estado. El script:

1. Abre la portada de la OJV en un navegador VISIBLE y pulsa "Clave Única".
2. El usuario ingresa su RUN y su clave en la página oficial de ClaveÚnica
   (modo manual, por defecto). En el modo asistido el script solo rellena el RUN
   y la clave que el usuario escribe en la terminal (no se almacenan en disco);
   el envío del formulario y cualquier verificación adicional los hace el usuario.
3. Al volver a la OJV con la sesión iniciada, guarda las cookies en
   sesion/estado_ojv.json (permisos 600) para reutilizarlas mientras la sesión
   del Poder Judicial siga vigente. Cuando expira, se vuelve a pedir el ingreso.

Nunca se intenta resolver ni saltar un CAPTCHA, ni se guarda la clave.
"""

from __future__ import annotations

import getpass
import logging
import os
from datetime import datetime

from playwright.sync_api import TimeoutError as PWTimeout

from .config import COMPETENCIAS
from .navegador import Navegador
from .parser import clasificar_tablas_detalle, extraer_cabecera, extraer_tablas

log = logging.getLogger("pjud")


class SesionNoIniciada(RuntimeError):
    pass


def sesion_activa(nav: Navegador, sel: dict) -> bool:
    pagina = nav.pagina
    pagina.goto(sel["urls"]["portal"], wait_until="domcontentloaded")
    nav.verificar_bloqueo()
    try:
        pagina.locator(sel["privada"]["marcador_sesion"]).first.wait_for(timeout=8_000)
        return True
    except PWTimeout:
        return False


def iniciar_sesion(nav: Navegador, sel: dict, asistido: bool = False, espera_max_min: int = 5) -> None:
    """Lleva al usuario a ClaveÚnica y espera a que vuelva autenticado a la OJV."""
    pv = sel["privada"]
    pagina = nav.pagina
    if nav.usar_sesion and sesion_activa(nav, sel):
        log.info("La sesión guardada sigue vigente.")
        return
    if not nav.visible:
        raise SesionNoIniciada("El ingreso con ClaveÚnica requiere el navegador visible (quite --oculto).")

    pagina.goto(sel["urls"]["inicio"], wait_until="domcontentloaded")
    nav.verificar_bloqueo()
    pagina.locator(pv["boton_claveunica"]).first.click()
    try:
        pagina.wait_for_url(f"**{pv['dominio_claveunica']}**", timeout=30_000)
    except PWTimeout:
        log.warning("No se detectó la redirección a ClaveÚnica; continúe manualmente en el navegador.")

    if asistido:
        run = os.environ.get("PJUD_RUN") or input("RUN (ej. 12345678-9): ").strip()
        clave = getpass.getpass("Clave Única (no se muestra ni se guarda): ")
        try:
            pagina.fill(pv["claveunica_run"], run, timeout=15_000)
            pagina.fill(pv["claveunica_clave"], clave, timeout=5_000)
        except PWTimeout:
            log.warning("No se encontraron los campos de ClaveÚnica; complete el ingreso a mano.")
        finally:
            del clave
        print(">>> Revise los datos en el navegador y pulse 'Autenticar' usted mismo.")
    else:
        print(">>> Ingrese con su ClaveÚnica en la ventana del navegador.")

    print(f">>> El script esperará hasta {espera_max_min} minutos a que vuelva a la Oficina Judicial Virtual.")
    try:
        pagina.locator(pv["marcador_sesion"]).first.wait_for(timeout=espera_max_min * 60_000)
    except PWTimeout as e:
        nav.diagnosticar("login_no_completado")
        raise SesionNoIniciada("No se completó el ingreso dentro del plazo.") from e
    nav.verificar_bloqueo()
    nav.guardar_sesion()


def mis_causas(nav: Navegador, sel: dict, competencias: list[str] | None = None,
               abrir_detalle: bool = False) -> list[dict]:
    """Recorre las pestañas de "Mis Causas" y devuelve las causas de cada competencia."""
    pv = sel["privada"]
    cu = sel["consulta_unificada"]
    pagina = nav.pagina
    if not sesion_activa(nav, sel):
        raise SesionNoIniciada("La sesión no está iniciada o expiró. Ejecute: python -m pjud login")
    pagina.locator(pv["menu_mis_causas"]).first.click()
    pagina.wait_for_load_state("domcontentloaded")

    salida: list[dict] = []
    for comp in competencias or list(pv["pestanas_mis_causas"]):
        selector = pv["pestanas_mis_causas"].get(comp)
        if not selector:
            log.warning("Competencia sin selector configurado: %s", comp)
            continue
        log.info("Mis Causas · %s", COMPETENCIAS.get(comp, comp))
        nav.esperar_turno()
        registro = {"tipo_busqueda": "mis_causas", "consulta": f"Mis Causas · {COMPETENCIAS.get(comp, comp)}",
                    "clave": f"mis_causas|{comp}", "fecha_consulta": datetime.now().isoformat(timespec="seconds"),
                    "resultados": []}
        try:
            pagina.locator(selector).first.click()
            pagina.wait_for_timeout(2_500)  # la tabla se llena por AJAX
            nav.verificar_bloqueo()
            panel = pagina.locator(".tab-pane.active, .tab-pane.show").first
            html = panel.evaluate("p => p.outerHTML") if panel.count() else pagina.content()
            tablas = [t for t in extraer_tablas(html) if t.filas]
            filas = tablas[0].como_dicts() if tablas else []
            if abrir_detalle and filas:
                enlaces = panel.locator(cu["enlace_detalle_en_fila"])
                for i in range(min(len(filas), enlaces.count())):
                    nav.esperar_turno()
                    enlaces.nth(i).click()
                    try:
                        modal = pagina.locator(cu["modal_detalle"]).first
                        modal.wait_for(state="visible", timeout=30_000)
                        pagina.wait_for_timeout(1_500)
                        filas[i]["detalle"] = {
                            "cabecera": extraer_cabecera(modal.inner_text()),
                            "tablas": clasificar_tablas_detalle(extraer_tablas(modal.evaluate("m => m.outerHTML"))),
                        }
                    except PWTimeout:
                        filas[i]["detalle"] = {"error": "La ficha no abrió dentro del plazo"}
                    finally:
                        pagina.keyboard.press("Escape")
                        pagina.wait_for_timeout(500)
            registro["resultados"] = filas
        except Exception as e:  # noqa: BLE001
            nav.diagnosticar(f"mis_causas_{comp}")
            registro["error"] = str(e)
        registro["n_resultados"] = len(registro["resultados"])
        salida.append(registro)
    nav.guardar_sesion()  # renueva cookies
    return salida
