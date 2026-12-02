"""Sincronización con la app web "Causas PJUD" (Lovable).

- `obtener_causas()` lee las causas y clientes activos desde la app.
- `enviar_resultados()` devuelve movimientos, estado de cada causa y demandas
  nuevas detectadas por RUT.

La conexión (URL de las funciones y token) se guarda en sesion/app.json con
permisos 600. El token lo genera un administrador en la app, en
"Conexión con el script", y equivale a una contraseña.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from . import __version__
from .config import ErrorConfiguracion, sin_tildes
from .historial import identidad_fila, movimientos_de
from .navegador import CARPETA_SESION

ARCHIVO_CONEXION = CARPETA_SESION / "app.json"
TIMEOUT_SEG = 60
# El script se identifica con su propio nombre ante la app del estudio (Cloudflare rechaza el genérico de Python)
AGENTE = f"consulta-pjud/{__version__} (script del estudio)"


class ErrorApp(RuntimeError):
    pass


# ------------------------------------------------------------------ conexión
def guardar_conexion(url: str, token: str) -> Path:
    url = url.strip().rstrip("/")
    if not url.startswith("https://"):
        raise ErrorConfiguracion("La URL de la app debe comenzar con https://")
    CARPETA_SESION.mkdir(exist_ok=True)
    ARCHIVO_CONEXION.write_text(json.dumps({"url": url, "token": token.strip()}), encoding="utf-8")
    os.chmod(ARCHIVO_CONEXION, stat.S_IRUSR | stat.S_IWUSR)
    return ARCHIVO_CONEXION


def cargar_conexion() -> dict | None:
    if not ARCHIVO_CONEXION.exists():
        return None
    return json.loads(ARCHIVO_CONEXION.read_text(encoding="utf-8"))


def _llamar(metodo: str, funcion: str, cuerpo: dict | None = None, conexion: dict | None = None) -> dict:
    conexion = conexion or cargar_conexion()
    if not conexion:
        raise ErrorConfiguracion("No hay conexión con la app. Ejecute: python -m pjud conectar --url ... --token ...")
    datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8") if cuerpo is not None else None
    req = urllib.request.Request(f"{conexion['url']}/{funcion}", data=datos, method=metodo,
                                 headers={"x-sync-token": conexion["token"], "Content-Type": "application/json",
                                          "Accept": "application/json", "User-Agent": AGENTE})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEG) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", "replace")
        detalle = detalle if detalle.lstrip().startswith("{") else "respuesta no JSON (página de error del servidor)"
        detalle = detalle[:300]
        if e.code == 401:
            raise ErrorApp("La app rechazó el token (401). Genere uno nuevo en 'Conexión con el script'.") from e
        raise ErrorApp(f"La app respondió {e.code}: {detalle}") from e
    except urllib.error.URLError as e:
        raise ErrorApp(f"No se pudo contactar la app: {e.reason}") from e


# ------------------------------------------------------------------ lectura
def datos_desde_app(respuesta: dict) -> dict:
    """Convierte la respuesta de sync-causas a la estructura de configuración del script."""
    datos: dict = {"por_rol": [], "por_persona_juridica": [], "por_nombre": []}
    for c in respuesta.get("causas") or []:
        if c.get("ruc") and not c.get("rol"):
            continue  # búsqueda por RUC aún no soportada por el script
        nombre = c.get("alias") or f"{c.get('libro') or ''}-{c.get('rol')}-{c.get('anio')}"
        datos["por_rol"].append({
            "_origen": f"app, causa «{nombre}»",
            "app_id": c.get("id"),
            "alias": c.get("alias"),
            "competencia": c.get("competencia"),
            "tipo_busqueda": c.get("tipo_busqueda"),
            "corte": c.get("corte"),
            "tribunal": c.get("tribunal"),
            "tipo": c.get("libro"),
            "rol": c.get("rol"),
            "anio": c.get("anio"),
        })
    for k in respuesta.get("clientes") or []:
        if not k.get("rut"):
            continue
        for comp in k.get("competencias_vigiladas") or []:
            datos["por_persona_juridica"].append({
                "_origen": f"app, cliente «{k.get('nombre')}» ({comp})",
                "cliente_id": k.get("id"),
                "competencia": comp,
                "rut": k.get("rut"),
            })
    return datos


def obtener_causas() -> dict:
    return datos_desde_app(_llamar("GET", "sync-causas"))


# ------------------------------------------------------------------ envío
_CAMPOS_MOV = {
    "folio": ("folio",),
    "documento_url": ("doc", "documento"),
    "etapa": ("etapa",),
    "tramite": ("tramite",),
    "descripcion": ("desc",),
    "fecha_tramite": ("fec",),
    "foja": ("foja",),
}


def fecha_iso(valor) -> str | None:
    """'15/03/2025' → '2025-03-15'. Devuelve None si no es una fecha reconocible."""
    texto = str(valor or "").strip()
    for formato in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto[:10], formato).date().isoformat()
        except ValueError:
            continue
    return None


def _huella(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def mapear_movimiento(mov: dict, enlace: str | None = None) -> dict:
    """Encabezados del PJUD ('Folio', 'Desc. Trámite', 'Fec. Trámite'…) → campos de la app."""
    salida: dict = {}
    for k, v in mov.items():
        if k.startswith("_"):
            continue
        clave = sin_tildes(k).replace(".", "").strip()
        for campo, prefijos in _CAMPOS_MOV.items():
            if campo not in salida and any(clave.startswith(p) for p in prefijos):
                # "Trámite" no debe absorber "Desc. Trámite" ni "Fec. Trámite"
                if campo == "tramite" and clave != "tramite":
                    continue
                salida[campo] = v
                break
    doc = str(salida.get("documento_url") or "")
    if not doc.startswith("http"):
        salida["documento_url"] = enlace if (enlace and enlace.startswith("http")) else None
    salida["fecha_tramite"] = fecha_iso(salida.get("fecha_tramite"))
    salida["huella"] = _huella({k: v for k, v in mov.items() if not k.startswith("_")})
    return salida


def construir_envio(resultados: list[dict], inicio: datetime, fin: datetime) -> dict:
    causas, detectadas = [], []
    for r in resultados:
        if r.get("app_id"):
            item: dict = {"causa_id": r["app_id"], "movimientos": []}
            if r.get("error"):
                item["error"] = r["error"]
            filas = r.get("resultados") or []
            if not filas and not r.get("error"):
                item["error"] = "La consulta no arrojó resultados en el PJUD: revise los datos de la causa."
            for fila in filas[:1]:  # la búsqueda por RIT devuelve la causa buscada
                cab = (fila.get("detalle") or {}).get("cabecera") or {}
                caratulado = next((v for k, v in fila.items() if "caratul" in k.lower()), None)
                if caratulado:
                    item["caratulado"] = caratulado
                for clave, destino in (("estado", "estado_procesal"), ("etapa", "etapa"), ("ubicac", "ubicacion")):
                    valor = next((v for k, v in cab.items() if sin_tildes(k).startswith(clave)), None)
                    if valor:
                        item[destino] = valor
                for mov in movimientos_de(fila):
                    item["movimientos"].append(mapear_movimiento(mov))
            causas.append(item)
        elif r.get("cliente_id"):
            for fila in r.get("resultados") or []:
                ident = identidad_fila(fila)
                rit = next((v for k, v in fila.items() if sin_tildes(k) in ("rit", "rol", "rol/rit")), None)
                tribunal = next((v for k, v in fila.items() if "tribunal" in k.lower() or "corte" in k.lower()), None)
                caratulado = next((v for k, v in fila.items() if "caratul" in k.lower()), None)
                fecha = next((v for k, v in fila.items() if "fecha" in k.lower()), None)
                detectadas.append({
                    "cliente_id": r["cliente_id"], "competencia": r.get("competencia"),
                    "rit": rit, "tribunal": tribunal, "caratulado": caratulado, "fecha_ingreso": fecha_iso(fecha),
                    "datos": {k: v for k, v in fila.items() if k != "detalle"},
                    "huella": _huella({"cliente": r["cliente_id"], **ident}),
                })
    return {"inicio": inicio.astimezone().isoformat(), "fin": fin.astimezone().isoformat(),
            "causas": causas, "detectadas": detectadas}


def enviar_resultados(resultados: list[dict], inicio: datetime, fin: datetime) -> dict:
    return _llamar("POST", "sync-resultados", construir_envio(resultados, inicio, fin))


def probar_conexion(conexion: dict) -> dict:
    r = _llamar("GET", "sync-causas", conexion=conexion)
    return {"causas": len(r.get("causas") or []), "clientes": len(r.get("clientes") or [])}
