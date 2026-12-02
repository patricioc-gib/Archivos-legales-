"""Consulta Unificada de Causas (acceso público, sin ClaveÚnica)."""

from __future__ import annotations

import logging
from datetime import datetime

from playwright.sync_api import TimeoutError as PWTimeout

from .config import COMPETENCIAS, ConsultaJuridica, ConsultaNombre, ConsultaRol, sin_tildes
from .navegador import BloqueoServidor, Navegador
from .parser import buscar_tabla, clasificar_tablas_detalle, extraer_cabecera, extraer_tablas

log = logging.getLogger("pjud")


class ElementoNoEncontrado(RuntimeError):
    pass


class PortalNoDisponible(RuntimeError):
    """El portal responde, pero no entrega la Consulta Unificada (falla del servidor del PJUD)."""


# ------------------------------------------------------------------ utilidades
def elegir_opcion(nav: Navegador, selector: str, texto: str, espera_ms: int = 15_000) -> str:
    """Elige en un <select> la opción cuyo texto contiene `texto` (sin tildes ni mayúsculas).

    Espera a que la opción aparezca, porque las listas de corte y tribunal se
    cargan por AJAX después de elegir la competencia.
    """
    pagina = nav.pagina
    objetivo = sin_tildes(texto)
    limite = datetime.now().timestamp() + espera_ms / 1000
    opciones: list[dict] = []
    while datetime.now().timestamp() < limite:
        try:
            opciones = pagina.eval_on_selector(
                selector, "s => Array.from(s.options).map(o => ({v: o.value, t: o.textContent.trim()}))")
        except Exception:  # noqa: BLE001 - el select aún no existe
            opciones = []
        exactas = [o for o in opciones if sin_tildes(o["t"]) == objetivo]
        parciales = [o for o in opciones if objetivo in sin_tildes(o["t"])]
        elegida = (exactas or parciales or [None])[0]
        if elegida and elegida["v"] not in ("", "0", "-1"):
            pagina.select_option(selector, value=elegida["v"])
            log.debug("%s := %s", selector, elegida["t"])
            return elegida["t"]
        pagina.wait_for_timeout(500)
    disponibles = ", ".join(o["t"] for o in opciones[:40]) or "(lista vacía o selector inexistente)"
    nav.diagnosticar("opcion_no_encontrada")
    raise ElementoNoEncontrado(f"No hay opción que contenga {texto!r} en {selector}. Disponibles: {disponibles}")


def _rellenar(nav: Navegador, selector: str, valor) -> None:
    if valor in (None, ""):
        return
    try:
        nav.pagina.fill(selector, str(valor), timeout=10_000)
    except PWTimeout as e:
        nav.diagnosticar("campo_no_encontrado")
        raise ElementoNoEncontrado(f"No se encontró el campo {selector}. Ejecute 'python -m pjud calibrar'.") from e


def _clic(nav: Navegador, selector: str) -> None:
    try:
        nav.pagina.locator(selector).first.click(timeout=10_000)
    except PWTimeout as e:
        nav.diagnosticar("clic_fallido")
        raise ElementoNoEncontrado(f"No se encontró {selector}. Ejecute 'python -m pjud calibrar'.") from e


# ------------------------------------------------------------------ navegación
def cerrar_avisos(nav: Navegador, sel: dict) -> list[str]:
    """Cierra los avisos emergentes de la portada y devuelve su texto (se registra en el log)."""
    selector = sel["acceso_invitado"].get("cerrar_avisos")
    textos: list[str] = []
    if not selector:
        return textos
    pagina = nav.pagina
    pagina.wait_for_timeout(1_500)  # los avisos aparecen con una animación
    for _ in range(5):
        boton = pagina.locator(selector).first
        if not boton.count():
            break
        try:
            modal = boton.locator("xpath=ancestor::div[contains(@class,'modal')][1]")
            textos.append(" ".join(modal.inner_text(timeout=2_000).split())[:500])
        except Exception:  # noqa: BLE001
            pass
        boton.click()
        pagina.wait_for_timeout(800)
    for t in textos:
        log.info("Aviso del portal: %s", t)
    return textos


def abrir_consulta_unificada(nav: Navegador, sel: dict) -> None:
    pagina = nav.pagina
    pagina.goto(sel["urls"]["inicio"], wait_until="domcontentloaded")
    nav.verificar_bloqueo()
    cu = sel["consulta_unificada"]
    pestana = pagina.locator(cu["pestana_rit"]).first
    if pestana.count() and pestana.is_visible():
        return  # ya estamos en la consulta
    # El formulario se carga por AJAX desde consultaUnificada.php; se vigila su respuesta
    # para distinguir una falla del portal de un selector desactualizado.
    errores_formulario: list[int] = []

    def _vigilar(respuesta) -> None:
        if "consultaUnificada" in respuesta.url and respuesta.status >= 400:
            errores_formulario.append(respuesta.status)

    pagina.on("response", _vigilar)
    try:
        cerrar_avisos(nav, sel)
        _clic(nav, sel["acceso_invitado"]["boton_consulta_causas"])
        pagina.wait_for_load_state("domcontentloaded")
        nav.verificar_bloqueo()
        try:
            pagina.locator(cu["pestana_rit"]).first.wait_for(timeout=15_000)
            return
        except PWTimeout:
            nav.verificar_bloqueo()  # el rechazo del WAF llega tras una redirección
        enlace = pagina.locator(sel["acceso_invitado"]["enlace_consulta_unificada"])
        if enlace.count():
            enlace.first.click()  # "Consulta Unificada" del menú lateral
            try:
                pagina.locator(cu["pestana_rit"]).first.wait_for(timeout=20_000)
                return
            except PWTimeout:
                pass
        nav.diagnosticar("consulta_unificada_no_abre")
        if errores_formulario:
            raise PortalNoDisponible(
                f"El portal del Poder Judicial no está entregando la Consulta Unificada "
                f"(respuesta {errores_formulario[-1]} del servidor). Es una falla del portal, no del script: "
                "reintente más tarde.")
        raise ElementoNoEncontrado("No se pudo abrir la Consulta Unificada. Revise diagnostico/.")
    finally:
        pagina.remove_listener("response", _vigilar)


_JS_MARCAR_VIEJOS = """([selTabla, vacio]) => {
    document.querySelectorAll(selTabla).forEach(t => t.querySelectorAll('tbody tr')
        .forEach(tr => tr.setAttribute('data-pjud-viejo', '1')));
    document.querySelectorAll('body *').forEach(e => {
        if (e.children.length === 0 && (e.textContent || '').includes(vacio)) e.setAttribute('data-pjud-viejo', '1');
    });
}"""

_JS_HAY_RESPUESTA_NUEVA = """([selTabla, vacio]) => {
    for (const t of document.querySelectorAll(selTabla))
        if (t.querySelector('tbody tr:not([data-pjud-viejo])')) return true;
    for (const e of document.querySelectorAll('body *'))
        if (e.children.length === 0 && !e.hasAttribute('data-pjud-viejo') && (e.textContent || '').includes(vacio)
            && (e.offsetWidth || e.offsetHeight)) return true;
    return false;
}"""


def _marcar_resultados_previos(nav: Navegador, cu: dict) -> None:
    """Marca filas y avisos ya presentes para no confundirlos con la respuesta de la nueva búsqueda."""
    nav.pagina.evaluate(_JS_MARCAR_VIEJOS, [cu["tabla_resultados"], cu["sin_resultados_texto"]])


def _esperar_resultados(nav: Navegador, cu: dict) -> list[dict]:
    """Espera la tabla de resultados (o el aviso de búsqueda vacía) de la búsqueda recién enviada."""
    pagina = nav.pagina
    arg = [cu["tabla_resultados"], cu["sin_resultados_texto"]]
    for intento in range(3):
        try:
            pagina.wait_for_function(_JS_HAY_RESPUESTA_NUEVA, arg=arg, timeout=30_000)
            break
        except PWTimeout:
            nav.verificar_bloqueo()
            if nav.detectar_captcha_visible():
                nav.intervencion_humana("El portal pide verificar que no es un robot (reCAPTCHA).")
                continue
            if intento == 0:
                # El portal pudo haber reutilizado el mismo elemento (p. ej., mismo aviso de
                # "sin resultados"); se acepta el estado actual, con advertencia.
                log.warning("No se detectó un cambio en la tabla de resultados; se usa lo que muestra la página.")
                nav.diagnosticar("respuesta_sin_cambios")
                break
    nav.verificar_bloqueo()
    tabla = pagina.locator(cu["tabla_resultados"]).first
    if not tabla.count() or not tabla.locator("tbody tr").count():
        return []
    tablas = extraer_tablas(tabla.evaluate("t => t.outerHTML"))
    filas = tablas[0].como_dicts() if tablas else []
    if len(filas) == 1 and cu["sin_resultados_texto"] in " ".join(filas[0].values()):
        return []  # DataTables muestra "sin resultados" como una fila de la tabla
    return filas


CARPETA_DOCUMENTOS = "documentos"
_SELECTOR_DOC = ("a[href*='.pdf'], a[href*='docu'], a[onclick*='docu'], a:has(i[class*='pdf']), "
                 "a:has(img), form button, form input[type='submit'], form input[type='image'], a[href]")


def _nombre_seguro(texto: str, largo: int = 60) -> str:
    import re
    return re.sub(r"[^\w.-]+", "_", texto, flags=re.UNICODE).strip("_")[:largo] or "documento"


def _descargar_documento(nav: Navegador, fila_dom, destino_dir, base: str):
    """Descarga el documento de una fila del historial. Devuelve la ruta o None.
    Acepta las dos formas del portal: descarga directa o apertura en una pestaña nueva."""
    from pathlib import Path
    enlace = fila_dom.locator(_SELECTOR_DOC).first
    if not enlace.count():
        return None
    Path(destino_dir).mkdir(parents=True, exist_ok=True)
    contexto = nav.contexto
    paginas_antes = set(contexto.pages)
    try:
        with nav.pagina.expect_download(timeout=20_000) as info:
            enlace.click()
        descarga = info.value
        nombre = _nombre_seguro(descarga.suggested_filename or "documento.pdf", 80)
        ruta = Path(destino_dir) / f"{base}_{nombre}"
        descarga.save_as(str(ruta))
        return str(ruta)
    except PWTimeout:
        nuevas = [p for p in contexto.pages if p not in paginas_antes]
        for pestana in nuevas:
            try:
                pestana.wait_for_load_state("load", timeout=15_000)
                resp = contexto.request.get(pestana.url, timeout=30_000)
                tipo = resp.headers.get("content-type", "")
                if resp.ok and ("pdf" in tipo or resp.body()[:4] == b"%PDF"):
                    ruta = Path(destino_dir) / f"{base}.pdf"
                    ruta.write_bytes(resp.body())
                    return str(ruta)
            except Exception:  # noqa: BLE001
                pass
            finally:
                pestana.close()
    except Exception as e:  # noqa: BLE001
        log.warning("No se pudo descargar el documento (%s): %s", base, e)
    return None


def _documentos_nuevos(nav: Navegador, modal, historia: list[dict], es_nuevo, etiqueta: str) -> dict:
    """Descarga los documentos de los movimientos nuevos. Devuelve {huella_movimiento: ruta}."""
    from .config import RAIZ
    from .historial import _huella
    if not es_nuevo or not historia:
        return {}
    tabla = None
    for t in modal.locator("table").all():
        if "trámite" in t.inner_text().lower() or "tramite" in t.inner_text().lower():
            tabla = t
            break
    if tabla is None:
        return {}
    filas_dom = tabla.locator("tbody tr")
    archivos = {}
    carpeta = RAIZ / "salidas" / CARPETA_DOCUMENTOS / _nombre_seguro(etiqueta)
    for mov in historia:
        limpio = {k: v for k, v in mov.items() if not k.startswith("_")}
        if not es_nuevo(limpio):
            continue
        folio = next((v for k, v in limpio.items() if k.lower().startswith("folio")), "")
        fecha = next((v for k, v in limpio.items() if k.lower().startswith("fec")), "")
        # la fila del DOM se busca por su contenido (folio y fecha), no por posición
        candidata = filas_dom.filter(has_text=str(fecha)) if fecha else filas_dom
        if folio:
            candidata = candidata.filter(has_text=str(folio))
        if not candidata.count():
            continue
        base = _nombre_seguro(f"{str(fecha).replace('/', '-')}_folio{folio}")
        ruta = _descargar_documento(nav, candidata.first, carpeta, base)
        if ruta:
            archivos[_huella(limpio)] = ruta
            log.info("    Documento descargado: %s", ruta)
    return archivos


def _abrir_detalles(nav: Navegador, cu: dict, n_filas: int, filtro_rol: str | None = None,
                    es_nuevo=None, etiqueta: str = "causa") -> list[dict | None]:
    """Abre la ficha de cada fila de resultados y extrae cabecera e historial."""
    pagina = nav.pagina
    detalles: list[dict | None] = []
    filas = pagina.locator(cu["tabla_resultados"]).first.locator("tbody tr")
    for i in range(min(n_filas, filas.count())):
        fila = filas.nth(i)
        if filtro_rol and filtro_rol not in fila.inner_text():
            detalles.append(None)
            continue
        enlace = fila.locator(cu["enlace_detalle_en_fila"])
        if not enlace.count():
            detalles.append(None)
            continue
        nav.esperar_turno()
        enlace.first.click()
        try:
            modal = pagina.locator(cu["modal_detalle"]).first
            modal.wait_for(state="visible", timeout=30_000)
            pagina.wait_for_timeout(1_500)  # las pestañas internas se completan por AJAX
            nav.verificar_bloqueo()
            html = modal.evaluate("m => m.outerHTML")
            texto = modal.inner_text()
            tablas = clasificar_tablas_detalle(extraer_tablas(html))
            detalle = {"cabecera": extraer_cabecera(texto), "tablas": tablas}
            try:
                archivos = _documentos_nuevos(nav, modal, tablas.get("historia", []), es_nuevo, etiqueta)
                if archivos:
                    detalle["archivos"] = archivos
            except Exception as e:  # noqa: BLE001 - un documento no debe frustrar la consulta
                log.warning("    No se pudieron descargar documentos: %s", e)
            detalles.append(detalle)
        except PWTimeout:
            nav.diagnosticar(f"detalle_fila_{i + 1}")
            detalles.append({"error": "La ficha no abrió dentro del plazo"})
        finally:
            cerrar = pagina.locator(cu["cerrar_modal"])
            if cerrar.count():
                cerrar.first.click()
            else:
                pagina.keyboard.press("Escape")
            pagina.wait_for_timeout(500)
    return detalles


def _resultado(tipo: str, etiqueta: str, clave: str, filas: list[dict], detalles: list | None) -> dict:
    if detalles:
        for fila, det in zip(filas, detalles):
            if det:
                fila["detalle"] = det
    return {
        "tipo_busqueda": tipo,
        "consulta": etiqueta,
        "clave": clave,
        "fecha_consulta": datetime.now().isoformat(timespec="seconds"),
        "n_resultados": len(filas),
        "resultados": filas,
    }


# ------------------------------------------------------------------ búsquedas
_TIPO_BUSQUEDA_DEFECTO = {"suprema": "Recurso Corte Suprema", "apelaciones": "Recurso Corte Apelaciones"}


def _visible(nav: Navegador, selector: str) -> bool:
    loc = nav.pagina.locator(selector).first
    return bool(loc.count()) and loc.is_visible()


def _corte_y_tribunal(nav: Navegador, s: dict, corte: str | None, tribunal: str | None) -> None:
    if corte:
        elegir_opcion(nav, s["corte"], corte)
    if tribunal:
        elegir_opcion(nav, s["tribunal"], tribunal)


def _buscar(nav: Navegador, cu: dict, selector_boton: str) -> list[dict]:
    nav.esperar_turno()
    _marcar_resultados_previos(nav, cu)
    _clic(nav, selector_boton)
    return _esperar_resultados(nav, cu)


def consultar_por_rol(nav: Navegador, sel: dict, c: ConsultaRol, abrir_detalle: bool = True,
                      historial=None) -> dict:
    cu = sel["consulta_unificada"]
    s = cu["rit"]
    _clic(nav, cu["pestana_rit"])
    elegir_opcion(nav, s["competencia"], COMPETENCIAS[c.competencia])
    if c.competencia in _TIPO_BUSQUEDA_DEFECTO:
        tipo_bus = c.tipo_busqueda or _TIPO_BUSQUEDA_DEFECTO[c.competencia]
        sel_tb = s.get(f"tipo_busqueda_{c.competencia}")
        if sel_tb and _visible(nav, sel_tb):
            elegir_opcion(nav, sel_tb, tipo_bus)
        elif s.get("tipo_busqueda_suprema") and _visible(nav, s["tipo_busqueda_suprema"]):
            elegir_opcion(nav, s["tipo_busqueda_suprema"], tipo_bus)
    _corte_y_tribunal(nav, s, c.corte, c.tribunal)
    if c.tipo:
        elegir_opcion(nav, s["tipo"], c.tipo)
    _rellenar(nav, s["rol"], c.rol)
    _rellenar(nav, s["anio"], c.anio)
    filas = _buscar(nav, cu, s["buscar"])
    es_nuevo = (lambda mov: historial.es_nuevo(c.clave, mov)) if historial else None
    detalles = (_abrir_detalles(nav, cu, len(filas), filtro_rol=str(c.rol), es_nuevo=es_nuevo, etiqueta=c.etiqueta)
                if (abrir_detalle and filas) else None)
    return _resultado("rol", c.etiqueta, c.clave, filas, detalles)


def consultar_persona_juridica(nav: Navegador, sel: dict, c: ConsultaJuridica, abrir_detalle: bool = False) -> dict:
    """Con RUT usa la pestaña "Búsqueda por Rut Persona Jurídica"; solo con razón social,
    la pestaña "Búsqueda por Nombre" con la opción "Persona Jurídica"."""
    cu = sel["consulta_unificada"]
    if c.rut:
        s = cu["juridica"]
        cuerpo, dv = c.rut.split("-")
        _clic(nav, cu["pestana_juridica"])
        elegir_opcion(nav, s["competencia"], COMPETENCIAS[c.competencia])
        _corte_y_tribunal(nav, s, c.corte, c.tribunal)
        _rellenar(nav, s["rut"], cuerpo)
        _rellenar(nav, s["dv"], dv)
        _rellenar(nav, s["anio"], c.anio)
    else:
        s = cu["nombre"]
        _clic(nav, cu["pestana_nombre"])
        nav.pagina.locator(s["radio_juridica"]).first.check()
        elegir_opcion(nav, s["competencia"], COMPETENCIAS[c.competencia])
        _corte_y_tribunal(nav, s, c.corte, c.tribunal)
        _rellenar(nav, s["razon_social"], c.razon_social)
        _rellenar(nav, s["anio_juridica"], c.anio)
    filas = _buscar(nav, cu, s["buscar"])
    detalles = _abrir_detalles(nav, cu, len(filas)) if (abrir_detalle and filas) else None
    clave = f"juridica|{c.competencia}|{c.rut or sin_tildes(c.razon_social or '')}"
    return _resultado("persona_juridica", c.etiqueta, clave, filas, detalles)


def consultar_por_nombre(nav: Navegador, sel: dict, c: ConsultaNombre, abrir_detalle: bool = False) -> dict:
    cu = sel["consulta_unificada"]
    s = cu["nombre"]
    _clic(nav, cu["pestana_nombre"])
    if s.get("radio_natural") and nav.pagina.locator(s["radio_natural"]).count():
        nav.pagina.locator(s["radio_natural"]).first.check()
    elegir_opcion(nav, s["competencia"], COMPETENCIAS[c.competencia])
    _corte_y_tribunal(nav, s, c.corte, c.tribunal)
    _rellenar(nav, s["nombres"], c.nombres)
    _rellenar(nav, s["apellido_paterno"], c.apellido_paterno)
    _rellenar(nav, s["apellido_materno"], c.apellido_materno)
    _rellenar(nav, s["anio"], c.anio)
    filas = _buscar(nav, cu, s["buscar"])
    detalles = _abrir_detalles(nav, cu, len(filas)) if (abrir_detalle and filas) else None
    clave = "nombre|" + "|".join(sin_tildes(x) for x in (c.competencia, c.nombres, c.apellido_paterno, c.apellido_materno))
    return _resultado("nombre", c.etiqueta, clave, filas, detalles)


def ejecutar_lote(nav: Navegador, sel: dict, cfg, historial=None) -> list[dict]:
    """Ejecuta todas las consultas de la configuración; un error en una no detiene las demás,
    salvo un bloqueo del servidor, que detiene todo el lote."""
    salida: list[dict] = []
    abrir_consulta_unificada(nav, sel)
    trabajos = (
        [(consultar_por_rol, c, cfg.opciones.abrir_detalle) for c in cfg.por_rol]
        + [(consultar_persona_juridica, c, False) for c in cfg.por_persona_juridica]
        + [(consultar_por_nombre, c, False) for c in cfg.por_nombre]
    )
    for i, (funcion, consulta, detalle) in enumerate(trabajos, 1):
        log.info("[%d/%d] %s", i, len(trabajos), consulta.etiqueta)
        try:
            r = (funcion(nav, sel, consulta, detalle, historial=historial) if funcion is consultar_por_rol
                 else funcion(nav, sel, consulta, detalle))
            log.info("    %d resultado(s)", r["n_resultados"])
        except BloqueoServidor:
            raise
        except Exception as e:  # noqa: BLE001 - se registra y se sigue con la siguiente
            log.error("    Error: %s", e)
            r = {"tipo_busqueda": funcion.__name__, "consulta": consulta.etiqueta,
                 "clave": getattr(consulta, "clave", consulta.etiqueta),
                 "fecha_consulta": datetime.now().isoformat(timespec="seconds"),
                 "error": str(e), "n_resultados": 0, "resultados": []}
            try:
                abrir_consulta_unificada(nav, sel)  # vuelve a un estado conocido
            except Exception:  # noqa: BLE001
                pass
        # Identificadores de la app "Causas PJUD", para devolverle los resultados
        r["competencia"] = consulta.competencia
        r["app_id"] = getattr(consulta, "app_id", None)
        r["cliente_id"] = getattr(consulta, "cliente_id", None)
        salida.append(r)
    return salida
