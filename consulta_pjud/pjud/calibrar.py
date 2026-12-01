"""Inventario de los controles del formulario, para ajustar config/selectores.yaml."""

from __future__ import annotations

from pathlib import Path

from .navegador import CARPETA_DIAGNOSTICO, Navegador

_JS_CONTROLES = """
() => Array.from(document.querySelectorAll('select, input, button, a[data-toggle], a[role=tab], .nav-tabs a'))
  .filter(e => e.type !== 'hidden')
  .map(e => {
    const lab = e.id ? document.querySelector(`label[for="${e.id}"]`) : null;
    return {
      etiqueta: e.tagName.toLowerCase(), id: e.id || '', name: e.name || '', tipo: e.type || '',
      texto: (lab ? lab.innerText : (e.innerText || e.value || e.placeholder || '')).trim().slice(0, 60),
      visible: !!(e.offsetWidth || e.offsetHeight),
      opciones: e.tagName === 'SELECT' ? Array.from(e.options).slice(0, 30).map(o => o.text.trim()) : []
    };
  })
"""


def inventario(nav: Navegador, nombre: str = "controles_formulario") -> Path:
    CARPETA_DIAGNOSTICO.mkdir(exist_ok=True)
    ruta = CARPETA_DIAGNOSTICO / f"{nombre}.txt"
    lineas = [f"URL: {nav.pagina.url}", ""]
    for marco in nav.pagina.frames:
        try:
            controles = marco.evaluate(_JS_CONTROLES)
        except Exception:  # noqa: BLE001
            continue
        if controles:
            lineas.append(f"== Marco: {marco.url}")
        for c in controles:
            sel = f"#{c['id']}" if c["id"] else (f"[name='{c['name']}']" if c["name"] else "")
            lineas.append(f"{'' if c['visible'] else '(oculto) '}{c['etiqueta']:<7} {sel:<28} "
                          f"tipo={c['tipo']:<10} texto={c['texto']!r}")
            if c["opciones"]:
                lineas.append(f"         opciones: {c['opciones']}")
    ruta.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    nav.diagnosticar(nombre)
    return ruta
