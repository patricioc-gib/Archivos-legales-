"""Extracción de tablas HTML sin dependencias externas.

Es la parte "pura" del proyecto: recibe HTML (de la página en vivo o de un
archivo guardado) y devuelve estructuras de datos. Por eso puede probarse sin
conexión y sin navegador.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_ESPACIOS = re.compile(r"\s+")


def normalizar(texto: str) -> str:
    return _ESPACIOS.sub(" ", texto or "").strip()


@dataclass
class Celda:
    texto: str = ""
    enlace: str | None = None  # primer href u onclick encontrado en la celda


@dataclass
class Tabla:
    encabezados: list[str] = field(default_factory=list)
    filas: list[list[Celda]] = field(default_factory=list)
    id: str | None = None

    def como_dicts(self) -> list[dict[str, str]]:
        """Filas como diccionarios encabezado -> texto. Agrega '_enlace' si la fila tiene uno."""
        salida = []
        for fila in self.filas:
            registro: dict[str, str] = {}
            for i, celda in enumerate(fila):
                clave = self.encabezados[i] if i < len(self.encabezados) and self.encabezados[i] else f"col_{i + 1}"
                if clave in registro:  # encabezados repetidos
                    clave = f"{clave}_{i + 1}"
                registro[clave] = celda.texto
            enlaces = [c.enlace for c in fila if c.enlace]
            if enlaces:
                registro["_enlace"] = enlaces[0]
            salida.append(registro)
        return salida


class _ParserTablas(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tablas: list[Tabla] = []
        self._pila: list[Tabla] = []  # soporta tablas anidadas
        self._fila: list[Celda] | None = None
        self._fila_es_encabezado = False
        self._celda: Celda | None = None
        self._buffer: list[str] = []
        self._en_thead = False
        self._ignorar = 0  # dentro de <script>/<style>

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._ignorar += 1
        elif tag == "table":
            self._pila.append(Tabla(id=a.get("id")))
        elif not self._pila:
            return
        elif tag == "thead":
            self._en_thead = True
        elif tag == "tr":
            self._fila = []
            self._fila_es_encabezado = self._en_thead
        elif tag in ("td", "th"):
            self._celda = Celda()
            self._buffer = []
            if tag == "th" and self._fila is not None and not self._fila:
                self._fila_es_encabezado = self._fila_es_encabezado or not self._pila[-1].encabezados
        elif self._celda is not None and self._celda.enlace is None:
            enlace = a.get("href") if a.get("href") not in (None, "#", "") else None
            enlace = enlace or a.get("onclick") or a.get("data-url")
            if enlace and not enlace.startswith("javascript:void"):
                self._celda.enlace = enlace.strip()
        if tag == "br" and self._celda is not None:
            self._buffer.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._ignorar = max(0, self._ignorar - 1)
        elif not self._pila:
            return
        elif tag in ("td", "th") and self._celda is not None:
            self._celda.texto = normalizar("".join(self._buffer))
            if self._fila is not None:
                self._fila.append(self._celda)
            self._celda = None
        elif tag == "tr" and self._fila is not None:
            tabla = self._pila[-1]
            if self._fila_es_encabezado and not tabla.encabezados:
                tabla.encabezados = [c.texto for c in self._fila]
            elif any(c.texto or c.enlace for c in self._fila):
                tabla.filas.append(self._fila)
            self._fila = None
        elif tag == "thead":
            self._en_thead = False
        elif tag == "table":
            self.tablas.append(self._pila.pop())

    def handle_data(self, data):
        if self._celda is not None and not self._ignorar:
            self._buffer.append(data)


def extraer_tablas(html: str) -> list[Tabla]:
    p = _ParserTablas()
    p.feed(html)
    p.close()
    return p.tablas


def buscar_tabla(tablas: list[Tabla], *palabras_clave: str) -> Tabla | None:
    """Primera tabla cuyos encabezados contengan TODAS las palabras clave (sin distinguir mayúsculas)."""
    claves = [k.lower() for k in palabras_clave]
    for t in tablas:
        enc = " | ".join(t.encabezados).lower()
        if all(k in enc for k in claves):
            return t
    return None


_PAR_ETIQUETA = re.compile(r"([A-ZÁÉÍÓÚÑa-záéíóúñ][\wÁÉÍÓÚÑáéíóúñ .°º/]{1,40}?)\s*:\s*(.+?)(?=\s{2,}|\s[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ .°º/]{1,40}?\s*:|$)")


def extraer_cabecera(texto: str) -> dict[str, str]:
    """Pares 'Etiqueta: valor' de la cabecera de la ficha (Estado Adm., Etapa, Ubicación, etc.)."""
    datos: dict[str, str] = {}
    for linea in (texto or "").splitlines():
        linea = linea.strip()
        if ":" not in linea or len(linea) > 300:
            continue
        for m in _PAR_ETIQUETA.finditer(linea):
            etiqueta, valor = normalizar(m.group(1)), normalizar(m.group(2))
            if valor and etiqueta not in datos:
                datos[etiqueta] = valor
    return datos


def clasificar_tablas_detalle(tablas: list[Tabla]) -> dict[str, list[dict[str, str]]]:
    """Asigna un nombre a cada tabla de la ficha según sus encabezados."""
    reglas = [
        ("historia", ("trámite",)),
        ("historia", ("tramite",)),
        ("litigantes", ("rut",)),
        ("litigantes", ("participante",)),
        ("notificaciones", ("notif",)),
        ("escritos_por_resolver", ("escrito",)),
        ("exhortos", ("exhorto",)),
    ]
    salida: dict[str, list[dict[str, str]]] = {}
    for i, t in enumerate(tablas):
        if not t.filas:
            continue
        enc = " ".join(t.encabezados).lower()
        nombre = next((n for n, claves in reglas if all(k in enc for k in claves)), f"tabla_{i + 1}")
        while nombre in salida:
            nombre += "_bis"
        salida[nombre] = t.como_dicts()
    return salida
