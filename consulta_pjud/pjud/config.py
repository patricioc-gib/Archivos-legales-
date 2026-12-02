"""Carga y validación de la configuración (causas a consultar y selectores)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

COMPETENCIAS = {
    "suprema": "Corte Suprema",
    "apelaciones": "Corte Apelaciones",
    "civil": "Civil",
    "laboral": "Laboral",
    "penal": "Penal",
    "cobranza": "Cobranza",
    "familia": "Familia",
}

RAIZ = Path(__file__).resolve().parent.parent


class ErrorConfiguracion(ValueError):
    pass


def sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn").lower().strip()


def validar_rut(rut: str) -> str:
    """Valida el dígito verificador (módulo 11) y devuelve el RUT normalizado '12345678-K'."""
    limpio = re.sub(r"[^0-9kK]", "", rut or "").upper()
    if len(limpio) < 2:
        raise ErrorConfiguracion(f"RUT inválido: {rut!r}")
    cuerpo, dv = limpio[:-1], limpio[-1]
    suma, factor = 0, 2
    for d in reversed(cuerpo):
        suma += int(d) * factor
        factor = 2 if factor == 7 else factor + 1
    esperado = {11: "0", 10: "K"}.get(11 - suma % 11, str(11 - suma % 11))
    if dv != esperado:
        raise ErrorConfiguracion(f"RUT {rut!r}: dígito verificador incorrecto (debería ser {esperado})")
    return f"{int(cuerpo)}-{dv}"


@dataclass
class ConsultaRol:
    competencia: str
    rol: int
    anio: int
    tipo: str | None = None
    corte: str | None = None
    tribunal: str | None = None
    alias: str | None = None
    tipo_busqueda: str | None = None  # Corte Suprema / Apelaciones: "Recurso ..." o "Expediente de 1ª Instancia"
    app_id: str | None = None         # id de la causa en la app "Causas PJUD", si viene de ahí

    @property
    def clave(self) -> str:
        partes = [self.competencia, self.corte or "", self.tribunal or "", self.tipo or "", f"{self.rol}-{self.anio}"]
        return "|".join(sin_tildes(p) for p in partes)

    @property
    def etiqueta(self) -> str:
        rit = f"{self.tipo + '-' if self.tipo else ''}{self.rol}-{self.anio}"
        lugar = self.tribunal or self.corte or COMPETENCIAS[self.competencia]
        return f"{self.alias + ' · ' if self.alias else ''}{rit} ({lugar})"


@dataclass
class ConsultaJuridica:
    competencia: str
    rut: str | None = None
    razon_social: str | None = None
    anio: int | None = None
    corte: str | None = None
    tribunal: str | None = None
    cliente_id: str | None = None     # id del cliente en la app "Causas PJUD", si viene de ahí

    @property
    def etiqueta(self) -> str:
        return f"Persona jurídica {self.razon_social or ''} {self.rut or ''} [{self.competencia}]".replace("  ", " ")


@dataclass
class ConsultaNombre:
    competencia: str
    nombres: str = ""
    apellido_paterno: str = ""
    apellido_materno: str = ""
    anio: int | None = None
    corte: str | None = None
    tribunal: str | None = None

    @property
    def etiqueta(self) -> str:
        return f"Persona {self.nombres} {self.apellido_paterno} {self.apellido_materno} [{self.competencia}]".replace("  ", " ")


@dataclass
class Opciones:
    pausa_entre_consultas_seg: float = 10.0
    abrir_detalle: bool = True
    carpeta_salida: str = "salidas"


@dataclass
class ConfigCausas:
    opciones: Opciones = field(default_factory=Opciones)
    por_rol: list[ConsultaRol] = field(default_factory=list)
    por_persona_juridica: list[ConsultaJuridica] = field(default_factory=list)
    por_nombre: list[ConsultaNombre] = field(default_factory=list)


def _competencia(valor: Any, donde: str) -> str:
    c = sin_tildes(str(valor or ""))
    if c not in COMPETENCIAS:
        raise ErrorConfiguracion(f"{donde}: competencia {valor!r} no válida. Use una de: {', '.join(COMPETENCIAS)}")
    return c


def _entero(valor: Any, donde: str, campo: str, obligatorio: bool = True) -> int | None:
    if valor in (None, ""):
        if obligatorio:
            raise ErrorConfiguracion(f"{donde}: falta '{campo}'")
        return None
    try:
        return int(str(valor).strip())
    except ValueError as e:
        raise ErrorConfiguracion(f"{donde}: '{campo}' debe ser numérico (recibido {valor!r})") from e


def ruta_causas_por_defecto() -> Path:
    """La planilla Excel tiene preferencia; si no existe, se usa el YAML."""
    planilla = RAIZ / "config" / "causas.xlsx"
    return planilla if planilla.exists() else RAIZ / "config" / "causas.yaml"


def cargar_causas(ruta: str | Path) -> ConfigCausas:
    ruta = Path(ruta)
    if not ruta.exists():
        raise ErrorConfiguracion(
            f"No existe {ruta}. Cree la planilla con 'python -m pjud plantilla' "
            "(o copie config/causas.ejemplo.yaml como config/causas.yaml).")
    if ruta.suffix.lower() in (".xlsx", ".xlsm"):
        from .planilla import leer_planilla
        datos = leer_planilla(ruta)
        # Las opciones generales siguen viniendo del YAML, si existe
        yaml_opciones = ruta.with_name("causas.yaml")
        if yaml_opciones.exists():
            datos["opciones"] = (yaml.safe_load(yaml_opciones.read_text(encoding="utf-8")) or {}).get("opciones")
    else:
        datos = yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}
    return configurar(datos)


def configurar(datos: dict) -> ConfigCausas:
    """Valida los datos (vengan del YAML o de la planilla) y arma la configuración."""
    cfg = ConfigCausas()

    op = datos.get("opciones") or {}
    cfg.opciones = Opciones(
        pausa_entre_consultas_seg=max(5.0, float(op.get("pausa_entre_consultas_seg", 10))),
        abrir_detalle=bool(op.get("abrir_detalle", True)),
        carpeta_salida=str(op.get("carpeta_salida", "salidas")),
    )

    for i, c in enumerate(datos.get("por_rol") or [], 1):
        donde = c.get("_origen") or f"por_rol #{i}"
        comp = _competencia(c.get("competencia"), donde)
        if comp != "suprema" and not c.get("corte"):
            raise ErrorConfiguracion(f"{donde}: indique 'corte' (jurisdicción de la Corte de Apelaciones)")
        if comp in ("civil", "laboral", "penal", "cobranza", "familia") and not c.get("tribunal"):
            raise ErrorConfiguracion(f"{donde}: indique 'tribunal'")
        cfg.por_rol.append(ConsultaRol(
            competencia=comp,
            rol=_entero(c.get("rol"), donde, "rol"),
            anio=_entero(c.get("anio"), donde, "anio"),
            tipo=str(c["tipo"]) if c.get("tipo") else None,
            corte=c.get("corte"),
            tribunal=c.get("tribunal"),
            alias=c.get("alias"),
            tipo_busqueda=c.get("tipo_busqueda"),
            app_id=c.get("app_id"),
        ))

    for i, c in enumerate(datos.get("por_persona_juridica") or [], 1):
        donde = c.get("_origen") or f"por_persona_juridica #{i}"
        if not c.get("rut") and not c.get("razon_social"):
            raise ErrorConfiguracion(f"{donde}: indique 'rut' o 'razon_social'")
        cfg.por_persona_juridica.append(ConsultaJuridica(
            competencia=_competencia(c.get("competencia"), donde),
            rut=validar_rut(str(c["rut"])) if c.get("rut") else None,
            razon_social=c.get("razon_social"),
            anio=_entero(c.get("anio"), donde, "anio", obligatorio=False),
            corte=c.get("corte"),
            tribunal=c.get("tribunal"),
            cliente_id=c.get("cliente_id"),
        ))

    for i, c in enumerate(datos.get("por_nombre") or [], 1):
        donde = c.get("_origen") or f"por_nombre #{i}"
        if not c.get("apellido_paterno"):
            raise ErrorConfiguracion(f"{donde}: 'apellido_paterno' es obligatorio")
        cfg.por_nombre.append(ConsultaNombre(
            competencia=_competencia(c.get("competencia"), donde),
            nombres=c.get("nombres") or "",
            apellido_paterno=c.get("apellido_paterno") or "",
            apellido_materno=c.get("apellido_materno") or "",
            anio=_entero(c.get("anio"), donde, "anio", obligatorio=False),
            corte=c.get("corte"),
            tribunal=c.get("tribunal"),
        ))
    return cfg


def cargar_selectores(ruta: str | Path | None = None) -> dict:
    ruta = Path(ruta) if ruta else RAIZ / "config" / "selectores.yaml"
    return yaml.safe_load(ruta.read_text(encoding="utf-8"))
