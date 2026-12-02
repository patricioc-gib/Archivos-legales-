# Consulta automatizada de causas — Oficina Judicial Virtual (PJUD)

Script en Python con Playwright que consulta de forma periódica las causas del
estudio en la Oficina Judicial Virtual (OJV) del Poder Judicial. Guarda los
resultados en JSON y CSV y genera un reporte con las **novedades** desde la
ejecución anterior (causas nuevas y movimientos nuevos del historial).

| Modalidad | Fuente | Autenticación | Comando |
|---|---|---|---|
| Causas públicas | Consulta Unificada de Causas | No requiere | `python -m pjud publica` |
| Causas propias o reservadas | "Mis Causas" de la OJV | ClaveÚnica del abogado | `python -m pjud login` y luego `python -m pjud privada` |

---

## 1. Instalación (en su propio equipo)

```bash
cd consulta_pjud
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
python -m pjud plantilla      # crea config/causas.xlsx para ingresar las causas
```

Requisitos: Python 3.10 o superior.

> **Importante.** Ejecute el script desde la conexión habitual del estudio. El
> cortafuegos del Poder Judicial rechaza las solicitudes que vienen de
> servidores en la nube. El script **no** intenta eludir ese rechazo: cuando
> lo detecta, se detiene y lo informa.

## 2. Ingreso de las causas: planilla Excel

La forma más simple es una planilla. Créela una vez:

```bash
python -m pjud plantilla        # crea config/causas.xlsx
```

Ábrala con Excel o Numbers. Tiene tres hojas:

- **Causas**: una fila por causa, con las columnas Nombre interno,
  Competencia (lista desplegable), Corte, Tribunal, Libro / Tipo, Rol, Año,
  Activa (Sí/No) y Notas. Para el RIT C-1234-2025, escriba Libro `C`, Rol
  `1234` y Año `2025`. Con «Activa = No» la causa queda pausada sin borrarla.
- **Clientes**: los RUT de clientes empresa que quiere vigilar, para detectar
  demandas nuevas en su contra. En «Competencias» puede indicar varias,
  separadas por coma (`civil, laboral`).
- **Instrucciones**: cómo llenar cada columna.

Guárdela con el mismo nombre y luego compruebe que quedó bien, sin
conectarse al portal:

```bash
python -m pjud revisar
```

Si hay un error, el mensaje indica la hoja y la fila (por ejemplo, «hoja
«Causas», fila 7: indique 'tribunal'»).

Detalles de la planilla:

- Los textos de corte y tribunal se comparan sin distinguir mayúsculas ni
  tildes, y basta con que coincida una parte. Por ejemplo, `Santiago`
  encuentra «C.A. de Santiago». Si el texto no aparece en el portal, el
  reporte lo informa con las opciones disponibles y el script sigue con las
  demás causas.
- Con RUT, la búsqueda usa la pestaña «Búsqueda por Rut Persona Jurídica»,
  que es exacta. El RUT se valida con el dígito verificador.
- Si existe `config/causas.xlsx`, el script la usa. Si no existe, usa
  `config/causas.yaml`.

**Alternativa en texto (YAML).** Copie `config/causas.ejemplo.yaml` como
`config/causas.yaml`. Admite además búsquedas por nombre de persona natural
(`por_nombre`) y por razón social sin RUT. En ese archivo, la sección
`opciones` fija la pausa entre consultas (10 s por defecto, mínimo 5 s), y
rige también cuando las causas se ingresan en la planilla.

### Alternativa recomendada: app web «Causas PJUD»

Las causas y los clientes también pueden gestionarse en la app web «Causas
PJUD», construida en Lovable. Desde ella se pueden ingresar, editar,
pausar y eliminar causas, y revisar los movimientos y las demandas nuevas
detectadas, incluso desde el celular. Para vincular el script con la app:

1. En la app, un administrador entra a **Conexión con el script** y genera
   un token. El token se muestra una sola vez.
2. En el computador del estudio, ejecute:
   ```bash
   python -m pjud conectar
   ```
   El comando pide la URL. Luego, en macOS, pide copiar el token en la app y
   presionar Enter: lo lee del portapapeles (sin pegarlo en la Terminal) y
   después vacía el portapapeles. En otros sistemas lo pide sin mostrarlo.
   La conexión se guarda en `sesion/app.json`, con permisos 600.

Desde entonces, `python -m pjud publica` lee las causas activas desde la app
y, al terminar, le envía el estado de cada causa, los movimientos nuevos y
las demandas detectadas por RUT. Los archivos de `salidas/` se siguen
generando como respaldo local. Para usar la planilla local aunque exista la
conexión, agregue `--local`.

## 3. Uso

### Causas públicas

```bash
python -m pjud publica            # navegador visible (recomendado)
python -m pjud publica --oculto   # sin ventana; no podrá atender un CAPTCHA
```

### Causas privadas o reservadas (ClaveÚnica)

```bash
python -m pjud login              # se abre el navegador; usted ingresa con su ClaveÚnica
python -m pjud login --asistido   # el script pide RUN y clave en la terminal y los escribe en el formulario;
                                  # usted revisa y pulsa "Autenticar"
python -m pjud privada --competencias civil,laboral --detalle
python -m pjud logout             # borra la sesión guardada en este equipo
```

Cómo funciona el ingreso:

1. El script abre la portada de la OJV y pulsa "Clave Única".
2. **Usted** se autentica en la página oficial de ClaveÚnica. La clave nunca
   se guarda en disco. En el modo asistido se escribe en el formulario y se
   descarta de la memoria.
3. Al volver a la OJV, las cookies de la sesión se guardan en
   `sesion/estado_ojv.json` con permisos 600, y se reutilizan mientras el
   Poder Judicial mantenga vigente la sesión. Cuando expira, `privada` vuelve a
   pedir el ingreso. En modo `--oculto`, en cambio, termina con el código 2.

### Resultados

En `salidas/` se generan estos archivos:

- `reporte_AAAAMMDD_HHMMSS.md`: novedades y resumen por consulta.
- `publica_*.json` / `privada_*.json`: todo lo extraído, incluidas la cabecera
  de la ficha (estado administrativo, etapa, ubicación), el historial, los
  litigantes y las notificaciones.
- `*_causas_*.csv` y `*_movimientos_*.csv`: separados por `;` y con
  codificación UTF-8 con BOM, para abrirlos directamente en Excel.
- `historial.sqlite3`: la memoria que permite detectar novedades. La primera
  ejecución de cada consulta solo registra la línea base.

Códigos de salida: `0` sin novedades · `3` hay novedades · `1` error de
configuración · `2` sesión expirada · `4` bloqueo del servidor · `5` el
portal no está entregando la Consulta Unificada (falla del PJUD; reintente
más tarde) · `6` no se pudo contactar la app «Causas PJUD» · `7` falló el correo de
prueba.

### Aviso por correo (uno por causa)

Después de cada consulta, el script envía **un correo por cada causa** que
tenga movimientos nuevos o un error. Cada movimiento aparece con su fecha,
trámite, **descripción**, etapa, folio y foja, y **con el documento
adjunto** (normalmente la resolución en PDF) cuando el portal lo ofrece.
Solo se descargan los documentos de los movimientos nuevos, y se guardan
también en `salidas/documentos/<causa>/`. Si el portal no está disponible,
llega un único aviso general.

```bash
python -m pjud correo configurar   # proveedor, usuario y destinatarios; envía un correo de prueba
python -m pjud correo prueba       # reenvía el correo de prueba
python -m pjud correo siempre      # un correo diario aunque no haya novedades
python -m pjud correo novedades    # (por defecto) solo con novedades o errores
```

En macOS, la opción más simple es **«App Mail de este Mac»**: el correo
sale desde la cuenta ya configurada en Mail, sin contraseñas. La primera vez,
macOS pide autorizar que el script controle Mail.

Con SMTP, la contraseña se guarda en el **Llavero de macOS** y nunca en
archivos del proyecto. En Gmail o Google Workspace se usa una *contraseña de aplicación*,
que exige tener activada la verificación en dos pasos. En Microsoft 365, el
administrador debe habilitar «SMTP autenticado» para el buzón. Los adjuntos
de un correo suman como máximo 15 MB.

## 4. Ejecución programada

**Windows (Programador de tareas):** cree una tarea diaria con la siguiente acción:

```
Programa:  C:\ruta\consulta_pjud\.venv\Scripts\python.exe
Argumentos: -m pjud publica
Iniciar en: C:\ruta\consulta_pjud
```

**macOS / Linux (cron)**, de lunes a viernes a las 07:40:

```
40 7 * * 1-5 cd /ruta/consulta_pjud && .venv/bin/python -m pjud publica >> salidas/cron.log 2>&1
```

Para la modalidad privada sin supervisión, use `privada --oculto`. Si la
sesión expiró, el script termina con el código 2 y basta con volver a ejecutar
`login`.

## 5. Calibración de selectores (cuando el portal cambia)

El Poder Judicial modifica la OJV sin previo aviso. Todos los selectores están
en `config/selectores.yaml`, de modo que se corrigen sin tocar el código:

```bash
python -m pjud calibrar            # Consulta Unificada
python -m pjud calibrar --privada  # Mis Causas, con la sesión iniciada
```

El comando genera `diagnostico/controles_formulario.txt` con el id, el name,
el texto y las opciones de cada control visible. Copie el selector correcto en
el YAML. Además, cuando una consulta falla, el script guarda en `diagnostico/`
una captura de pantalla y el HTML de la página.

> **Estado de verificación (02-12-2026).** Los campos de los formularios de
> búsqueda por RIT, por nombre y por RUT de persona jurídica se verificaron
> contra el portal real. Falta confirmar con una causa real la tabla de
> resultados, la ficha de la causa y la sección "Mis Causas" (selectores
> `tabla_resultados`, `enlace_detalle_en_fila`, `modal_detalle` y `privada`).
> La lógica del script está probada contra una página local que imita el
> portal (`tests/`).

## 6. Marco normativo y límites de uso

El script se diseñó para operar dentro del marco que sigue. Conviene que todo
el equipo lo conozca.

1. **Publicidad de las actuaciones judiciales.** Los actos de los tribunales
   son públicos, salvo las excepciones legales (art. 9 del Código Orgánico de
   Tribunales). La Ley N° 20.886 de Tramitación Digital hace consultable la
   carpeta electrónica. Ese es el fundamento de la modalidad pública.
2. **Causas reservadas.** Las causas de familia (art. 15 de la Ley N° 19.968),
   las actuaciones secretas de la investigación penal (art. 182 del Código
   Procesal Penal) y las demás que la ley declara reservadas solo son
   accesibles para los intervinientes autenticados. Por eso la modalidad
   privada usa exclusivamente la ClaveÚnica del abogado patrocinante o
   apoderado y únicamente lee "Mis Causas", es decir, las causas a las que esa
   persona ya tiene acceso legítimo.
3. **ClaveÚnica es personal e intransferible.** Cada abogado debe ejecutar
   `login` con su propia credencial y en su propio equipo. No se debe
   centralizar la ClaveÚnica de otras personas ni compartir el archivo
   `sesion/estado_ojv.json`, que equivale a una sesión abierta.
4. **Ley N° 21.459 sobre delitos informáticos.** El art. 2 sanciona el acceso a
   un sistema informático sin autorización o excediéndola, superando barreras
   técnicas o medidas tecnológicas de seguridad. Por eso el script **no
   resuelve ni elude CAPTCHA**, no oculta su condición de navegador
   automatizado y no reintenta tras un rechazo del cortafuegos. Ante cualquier
   desafío, detiene la ejecución y pide la intervención de una persona.
5. **Datos personales de terceros.** Los resultados contienen RUT, nombres y
   datos procesales de litigantes. Rigen la Ley N° 19.628 y la Ley N° 21.719,
   que la reforma y entra en vigencia el 1 de diciembre de 2026. Use la
   información solo para el seguimiento de las causas encomendadas, mantenga
   `salidas/` en un almacenamiento con acceso restringido y elimine lo que ya
   no sea necesario. Por la misma razón, `salidas/`, `diagnostico/` y
   `sesion/` están excluidas de git.
6. **Carga del servicio público.** El script consulta una causa a la vez y
   respeta una pausa mínima entre consultas. No lo use para descargas masivas
   ni para perfilar personas.

El reporte es una herramienta de alerta y no sustituye la revisión de la causa.
Los plazos deben computarse siempre sobre la resolución y la notificación
efectivas en la carpeta electrónica.

## 7. Estructura

```
consulta_pjud/
├── config/
│   ├── causas.xlsx           # planilla de causas (se crea con "plantilla"; no se versiona)
│   ├── causas.ejemplo.yaml   # alternativa en texto
│   └── selectores.yaml       # selectores del portal (ajustables)
├── pjud/
│   ├── cli.py                # comandos
│   ├── navegador.py          # navegador, sesión, pausas, detección de bloqueo/CAPTCHA, diagnóstico
│   ├── publica.py            # Consulta Unificada (RIT/ROL, persona jurídica, nombre)
│   ├── privada.py            # ClaveÚnica y Mis Causas
│   ├── parser.py             # extracción de tablas y cabeceras (sin dependencias)
│   ├── historial.py          # SQLite y detección de novedades
│   ├── exportar.py           # JSON, CSV y reporte Markdown
│   └── calibrar.py           # inventario de controles del formulario
└── tests/                    # pruebas unitarias y flujo completo contra una página simulada
```

Pruebas: `pip install -r requirements-dev.txt && pytest -q`.
