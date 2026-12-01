"""Salidas: JSON completo, CSV plano de causas y movimientos, y reporte Markdown de novedades."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

from .historial import identidad_fila, movimientos_de


def guardar_json(resultados: list[dict], carpeta: Path, prefijo: str) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"{prefijo}_{datetime.now():%Y%m%d_%H%M%S}.json"
    ruta.write_text(json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta


def _escribir_csv(ruta: Path, filas: list[dict]) -> None:
    columnas: list[str] = []
    for f in filas:
        for k in f:
            if k not in columnas:
                columnas.append(k)
    with ruta.open("w", newline="", encoding="utf-8-sig") as fh:  # utf-8-sig: Excel muestra bien las tildes
        w = csv.DictWriter(fh, fieldnames=columnas, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)


def guardar_csv(resultados: list[dict], carpeta: Path, prefijo: str) -> tuple[Path, Path]:
    carpeta.mkdir(parents=True, exist_ok=True)
    marca = f"{datetime.now():%Y%m%d_%H%M%S}"
    causas, movimientos = [], []
    for r in resultados:
        for fila in r.get("resultados", []):
            base = {"consulta": r["consulta"], "fecha_consulta": r["fecha_consulta"]}
            plana = {k: v for k, v in fila.items() if k != "detalle"}
            cab = (fila.get("detalle") or {}).get("cabecera") or {}
            causas.append({**base, **plana, **{f"ficha · {k}": v for k, v in cab.items()}})
            ident = " / ".join(identidad_fila(fila).values())
            for m in movimientos_de(fila):
                movimientos.append({**base, "causa": ident, **m})
        if r.get("error"):
            causas.append({"consulta": r["consulta"], "fecha_consulta": r["fecha_consulta"], "error": r["error"]})
    rc = carpeta / f"{prefijo}_causas_{marca}.csv"
    rm = carpeta / f"{prefijo}_movimientos_{marca}.csv"
    _escribir_csv(rc, causas)
    _escribir_csv(rm, movimientos)
    return rc, rm


def reporte_markdown(resultados: list[dict], novedades: list[dict], carpeta: Path) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    ahora = datetime.now()
    lineas = [f"# Reporte de consulta de causas — {ahora:%d-%m-%Y %H:%M}", ""]
    errores = [r for r in resultados if r.get("error")]
    lineas += [
        f"- Consultas ejecutadas: {len(resultados)}",
        f"- Consultas con error: {len(errores)}",
        f"- Novedades desde la ejecución anterior: {len(novedades)}",
        "",
        "## Novedades",
        "",
    ]
    if not novedades:
        lineas.append("Sin novedades (o primera ejecución: se registró la línea base).")
    for n in novedades:
        datos = "; ".join(f"{k}: {v}" for k, v in n["datos"].items() if v)
        causa = " / ".join(n.get("causa", {}).values())
        lineas.append(f"- **{n['tipo']}** · {n['consulta']}{' · ' + causa if causa else ''}  \n  {datos}")
    lineas += ["", "## Resumen por consulta", "", "| Consulta | Resultados | Estado |", "|---|---:|---|"]
    for r in resultados:
        estado = f"Error: {r['error']}" if r.get("error") else "OK"
        lineas.append(f"| {r['consulta']} | {r.get('n_resultados', 0)} | {estado.replace('|', '/')} |")
    lineas += ["", "> Información obtenida de la Oficina Judicial Virtual del Poder Judicial. "
               "Verifique plazos y resoluciones directamente en la causa antes de actuar."]
    ruta = carpeta / f"reporte_{ahora:%Y%m%d_%H%M%S}.md"
    ruta.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return ruta
