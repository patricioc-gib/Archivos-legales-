"""Ciclo de vida del navegador, sesión persistente, pausas de cortesía y diagnóstico.

Principios de diseño (deliberados, no limitaciones):
- Navegador visible por defecto: cualquier desafío (CAPTCHA, ClaveÚnica, aviso
  del WAF) lo resuelve una persona; el script nunca intenta eludirlo.
- Sin técnicas de ocultamiento ni suplantación de navegador.
- Una consulta a la vez, con pausa mínima entre consultas.
"""

from __future__ import annotations

import logging
import os
import stat
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

from .config import RAIZ

log = logging.getLogger("pjud")

CARPETA_SESION = RAIZ / "sesion"
ARCHIVO_SESION = CARPETA_SESION / "estado_ojv.json"
CARPETA_DIAGNOSTICO = RAIZ / "diagnostico"

# Textos con que el WAF del Poder Judicial rechaza una solicitud
MARCAS_BLOQUEO = ("La URL solicitada ha sido rechazada", "Request Rejected", "Su numero de soporte es")


class BloqueoServidor(RuntimeError):
    """El portal rechazó la solicitud (WAF). No se reintenta automáticamente."""


class Navegador:
    def __init__(self, visible: bool = True, usar_sesion: bool = False, pausa_seg: float = 10.0,
                 ejecutable: str | None = None, lento_ms: int = 0):
        self.visible = visible
        self.usar_sesion = usar_sesion
        self.pausa_seg = pausa_seg
        self.ejecutable = ejecutable or os.environ.get("PJUD_CHROMIUM") or None
        self.lento_ms = lento_ms
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self.contexto: BrowserContext | None = None
        self.pagina: Page | None = None
        self._ultima_consulta = 0.0

    # ---------------------------------------------------------------- ciclo
    def abrir(self) -> Page:
        self._pw = sync_playwright().start()
        opciones = {"headless": not self.visible, "slow_mo": self.lento_ms}
        if self.ejecutable:
            opciones["executable_path"] = self.ejecutable
        self._browser = self._pw.chromium.launch(**opciones)
        kwargs = {"locale": "es-CL", "timezone_id": "America/Santiago", "accept_downloads": True}
        if self.usar_sesion and ARCHIVO_SESION.exists():
            kwargs["storage_state"] = str(ARCHIVO_SESION)
            log.info("Usando sesión guardada en %s", ARCHIVO_SESION)
        self.contexto = self._browser.new_context(**kwargs)
        self.contexto.set_default_timeout(30_000)
        self.pagina = self.contexto.new_page()
        return self.pagina

    def cerrar(self) -> None:
        for cosa in (self.contexto, self._browser):
            try:
                if cosa:
                    cosa.close()
            except Exception:  # noqa: BLE001 - cierre de mejor esfuerzo
                pass
        if self._pw:
            self._pw.stop()

    # ---------------------------------------------------------------- sesión
    def guardar_sesion(self) -> Path:
        CARPETA_SESION.mkdir(exist_ok=True)
        self.contexto.storage_state(path=str(ARCHIVO_SESION))
        os.chmod(ARCHIVO_SESION, stat.S_IRUSR | stat.S_IWUSR)  # 600: solo el usuario
        log.info("Sesión guardada en %s (contiene cookies: trátela como una contraseña)", ARCHIVO_SESION)
        return ARCHIVO_SESION

    @staticmethod
    def borrar_sesion() -> bool:
        if ARCHIVO_SESION.exists():
            ARCHIVO_SESION.unlink()
            return True
        return False

    # ---------------------------------------------------------------- cortesía
    def esperar_turno(self) -> None:
        """Respeta la pausa mínima entre consultas."""
        transcurrido = time.monotonic() - self._ultima_consulta
        if self._ultima_consulta and transcurrido < self.pausa_seg:
            espera = self.pausa_seg - transcurrido
            log.debug("Pausa de cortesía: %.1f s", espera)
            time.sleep(espera)
        self._ultima_consulta = time.monotonic()

    # ---------------------------------------------------------------- controles
    def verificar_bloqueo(self) -> None:
        try:
            texto = self.pagina.inner_text("body", timeout=5_000)
        except Exception:  # noqa: BLE001
            return
        if any(m in texto for m in MARCAS_BLOQUEO):
            self.diagnosticar("bloqueo_waf")
            raise BloqueoServidor(
                "El portal del Poder Judicial rechazó la solicitud (firewall de aplicaciones). "
                "No se reintentará automáticamente. Espere unos minutos, aumente la pausa entre "
                "consultas y ejecute el script desde una conexión habitual (no desde servidores en la nube)."
            )

    def intervencion_humana(self, motivo: str) -> None:
        """Detiene el script hasta que una persona resuelva algo en el navegador visible."""
        if not self.visible:
            raise RuntimeError(f"Se requiere intervención humana ({motivo}), pero el navegador está oculto. "
                               "Ejecute sin --oculto.")
        print(f"\n>>> ACCIÓN REQUERIDA: {motivo}")
        input(">>> Resuélvalo en la ventana del navegador y presione Enter aquí para continuar... ")

    def detectar_captcha_visible(self) -> bool:
        """reCAPTCHA v2 visible (casilla o desafío de imágenes). El v3 invisible no requiere acción."""
        for frame in self.pagina.frames:
            url = frame.url or ""
            if "recaptcha" in url and ("bframe" in url or "anchor" in url):
                try:
                    if frame.frame_element().is_visible():
                        return True
                except Exception:  # noqa: BLE001
                    continue
        return False

    def diagnosticar(self, nombre: str) -> Path:
        """Guarda captura y HTML para revisar qué vio el script."""
        CARPETA_DIAGNOSTICO.mkdir(exist_ok=True)
        base = CARPETA_DIAGNOSTICO / f"{datetime.now():%Y%m%d_%H%M%S}_{nombre}"
        try:
            self.pagina.screenshot(path=f"{base}.png", full_page=True)
            Path(f"{base}.html").write_text(self.pagina.content(), encoding="utf-8")
            log.warning("Diagnóstico guardado: %s.png / .html", base)
        except Exception as e:  # noqa: BLE001
            log.warning("No se pudo guardar el diagnóstico: %s", e)
        return base


@contextmanager
def navegador(**kwargs):
    nav = Navegador(**kwargs)
    try:
        nav.abrir()
        yield nav
    finally:
        nav.cerrar()
