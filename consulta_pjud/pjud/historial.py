"""Historial en SQLite para detectar novedades entre una ejecución y la siguiente.

Novedades que se detectan:
- causa nueva: aparece una fila de resultados (RIT/ROL) que antes no estaba
  (útil para vigilar demandas nuevas contra una persona jurídica);
- movimiento nuevo: aparece un trámite en el historial de una causa.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS vistos (
    consulta   TEXT NOT NULL,
    tipo       TEXT NOT NULL,      -- 'causa' | 'movimiento'
    huella     TEXT NOT NULL,
    datos      TEXT NOT NULL,
    primera_vez TEXT NOT NULL,
    PRIMARY KEY (consulta, tipo, huella)
);
CREATE TABLE IF NOT EXISTS ejecuciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    consultas INTEGER NOT NULL,
    novedades INTEGER NOT NULL
);
"""

_CAMPOS_IDENTIDAD = ("rit", "rol", "tribunal", "corte", "caratulado", "ruc")


def _huella(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]


def identidad_fila(fila: dict) -> dict:
    """Campos estables de una fila de resultados (excluye estado, fechas de último movimiento, etc.)."""
    ident = {k: v for k, v in fila.items()
             if not k.startswith("_") and k != "detalle" and any(c in k.lower() for c in _CAMPOS_IDENTIDAD)}
    return ident or {k: v for k, v in fila.items() if not k.startswith("_") and k != "detalle"}


def movimientos_de(fila: dict) -> list[dict]:
    tablas = (fila.get("detalle") or {}).get("tablas") or {}
    return [{k: v for k, v in m.items() if not k.startswith("_")} for m in tablas.get("historia", [])]


class Historial:
    def __init__(self, ruta: str | Path):
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(ruta))
        self.db.executescript(ESQUEMA)

    def es_nuevo(self, consulta: str, mov: dict) -> bool:
        """Sin registrar nada: ¿este movimiento sería informado como novedad?"""
        if self.es_primera_vez(consulta):
            return False  # línea base: no se informa ni se descarga
        limpio = {k: v for k, v in mov.items() if not k.startswith("_")}
        return self.db.execute("SELECT 1 FROM vistos WHERE consulta = ? AND tipo = 'movimiento' AND huella = ?",
                               (consulta, _huella(limpio))).fetchone() is None

    def es_primera_vez(self, consulta: str) -> bool:
        return self.db.execute("SELECT 1 FROM vistos WHERE consulta = ? LIMIT 1", (consulta,)).fetchone() is None

    def _registrar(self, consulta: str, tipo: str, datos: dict) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO vistos (consulta, tipo, huella, datos, primera_vez) VALUES (?, ?, ?, ?, ?)",
            (consulta, tipo, _huella(datos), json.dumps(datos, ensure_ascii=False),
             datetime.now().isoformat(timespec="seconds")))
        return cur.rowcount == 1

    def procesar(self, resultados: list[dict]) -> list[dict]:
        """Registra lo visto y devuelve las novedades. En la primera consulta de cada
        búsqueda todo se registra como línea base y no se informa como novedad."""
        novedades: list[dict] = []
        for r in resultados:
            if r.get("error"):
                continue
            consulta = r["clave"]
            linea_base = self.es_primera_vez(consulta)
            for fila in r.get("resultados", []):
                ident = identidad_fila(fila)
                if self._registrar(consulta, "causa", ident) and not linea_base:
                    novedades.append({"consulta": r["consulta"], "tipo": "Causa nueva", "datos": ident})
                archivos = (fila.get("detalle") or {}).get("archivos") or {}
                for mov in movimientos_de(fila):
                    if self._registrar(consulta, "movimiento", mov) and not linea_base:
                        nov = {"consulta": r["consulta"], "tipo": "Movimiento nuevo", "causa": ident, "datos": mov}
                        if archivos.get(_huella(mov)):
                            nov["archivo"] = archivos[_huella(mov)]
                        novedades.append(nov)
        self.db.execute("INSERT INTO ejecuciones (fecha, consultas, novedades) VALUES (?, ?, ?)",
                        (datetime.now().isoformat(timespec="seconds"), len(resultados), len(novedades)))
        self.db.commit()
        return novedades

    def cerrar(self) -> None:
        self.db.close()
