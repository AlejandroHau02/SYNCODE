# SYNCODE Harness Foundation — guía de uso y mantenimiento

SYNCODE 0.5.0 proporciona **harnesses**: entornos reutilizables que combinan instrucciones para los agentes, validadores ejecutables, políticas y evidencias. Funciona sin Desktop y con Python 3.10+ (stdlib). Arquitectura y decisiones: [ADR-0011](ADR-0011.md). Agentes: [HARNESS_AGENTS.md](HARNESS_AGENTS.md).

```text
harnesses/<id>/harness.json   registro confiable y versionado (+ REGISTRY.lock.json)
        │
        ▼
harness_runtime   discover → resolve → compose → verify ──► evidencia firmada ──► gate
        │                                                        ▲
        ├── harness_adapters ── instrucciones y hooks por agente │
        └── harness_project ─── ciclo de vida en el proyecto     │
syncode.py (CLI) · sync.py/doctor.py (instalación global) · Desktop (catálogo)
```

## 1. Conceptos

| Concepto | Qué es |
| --- | --- |
| Harness | Paquete versionado: instrucciones (comunes y por agente), skills, validadores con severidad (`required`/`advisory`) y bloqueo (`locked`), parámetros, dependencias, conflictos y compatibilidad. |
| Capa | `global` (siempre) → `domain` (cuando el proyecto coincide con `appliesWhen` o lo activa) → `project` (`.syncode/harness.json`). |
| Validador integrado | Función de SYNCODE determinista, de solo lectura, sin subprocesos ni ejecución de código del proyecto. |
| Comando de proyecto | Validador declarado por el proyecto (pruebas, linters). Solo se ejecuta con la aprobación del usuario. |
| Evidencia | Resultado de `verify`, firmado con HMAC y vinculado a la huella de los archivos, la configuración y los harnesses. |
| Aceptación | `accepted` (todos los obligatorios en `passed`) · `rejected` (algún obligatorio en `failed`) · `incomplete` (algún obligatorio en `error`, `blocked`, `unsupported` o `skipped`, nada verificado, o archivos cambiados durante la verificación). Si un obligatorio no aplica a tu proyecto (p. ej. `node` activado sin `package.json`), desactívalo o rebájalo explícitamente. |
| Gate | `accepted`, `rejected`, `incomplete`, `stale` (algo cambió después de verificar), `no-evidence` o `invalid` (evidencia corrupta, alterada, de otro proyecto o de otra máquina). |

### Harnesses incluidos

| Id | Capa | Validadores (★ obligatorio, 🔒 bloqueado) |
| --- | --- | --- |
| engineering-core | global | — (principios y protocolo de verificación) |
| architecture | global | `architecture.decision-records` |
| testing | global | ★ `testing.declared` |
| security | global | ★🔒 `security.secrets`, ★🔒 `security.env-files` |
| git | global | `git.repository`, ★ `git.conflict-markers` |
| documentation | global | `docs.readme`, `docs.agent-instructions` |
| python | domain (`pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt` o `*.py`) | ★ `python.syntax`, `python.pyproject` |
| node | domain (`package.json` en la raíz) | ★ `node.package-json`, `node.test-script` |
| frontend | domain (`*.html`, `*.jsx`, `*.tsx`, `*.vue`, `*.svelte`) | `frontend.html-lang` |

## 2. Instalación

```powershell
git clone https://github.com/AlejandroHau02/ai-engineering-hub.git
cd ai-engineering-hub
python scripts/sync.py --target both            # vista previa, no escribe
python scripts/sync.py --target both --apply    # instrucciones globales + skills, con respaldo
```

Las instrucciones globales se generan desde los harnesses globales e incluyen el comando de verificación de **esta** instalación. Si se actualizó SYNCODE, el mismo comando propone un `UPDATE` del bloque, con respaldo. `python scripts/syncode.py sync …` y `… doctor …` reenvían a esos scripts.

## 3. Uso en un proyecto

```powershell
$S = "python C:/ruta/a/SYNCODE/scripts/syncode.py"
& $S resolve --project .          # qué harnesses se aplican y por qué
& $S project init --project .     # crea .syncode/harness.json (no sobrescribe)
# edita .syncode/harness.json y declara tus comandos de prueba
& $S trust --project .            # muestra los comandos y su huella
& $S trust --project . --approve <huella>   # decisión del usuario, nunca del agente
& $S verify --project .           # ejecuta validadores y registra evidencia
& $S gate --project .             # ¿sigue aceptada para los archivos actuales?
```

Códigos de salida: `0` éxito/aceptado; `3` no aceptado (`rejected`, `incomplete`, `stale`, `no-evidence`, `invalid`); `1` error. Todos los comandos aceptan `--format json` (contrato `schemaVersion 1`, ver [SYNCODE_CLI_CONTRACT.md](SYNCODE_CLI_CONTRACT.md)).

### `.syncode/harness.json` (no confiable, validado estrictamente)

```json
{
  "schemaVersion": 1,
  "syncode": ">=0.5.0 <1.0.0",
  "harnesses": {"enable": ["node"], "disable": ["documentation"]},
  "params": {"python": {"maxFiles": 10000}},
  "checks": {"docs.readme": {"severity": "required"}},
  "commands": [
    {"id": "unit", "kind": "test", "run": ["python", "-m", "pytest", "-q"], "timeout": 900}
  ]
}
```

Reglas:

- Todo campo es opcional salvo `schemaVersion`. Un id, check o parámetro desconocido es un error (`harness-unknown`), nunca se ignora.
- Activar y desactivar el mismo harness es contradictorio (`project-config-invalid`).
- Un validador `locked`, o un harness que lo contiene, no puede desactivarse ni rebajarse, y los parámetros de ese harness no pueden modificarse (`policy-locked`).
- No se puede desactivar una dependencia requerida (`harness-conflict`).
- `commands[].run` es un argv literal sin shell. Un nombre sin ruta (`python`, `npm`) se busca solo en entradas absolutas del PATH **fuera** del proyecto (no en el directorio actual ni en un `.venv` del proyecto); para un ejecutable del proyecto, declara su ruta relativa (`[".venv/Scripts/python", …]`). En Windows, un `.cmd`/`.bat` debe declararse explícitamente (`["cmd", "/c", …]`); de lo contrario el resultado es `unsupported`.
- La aprobación cubre id, tipo, argv, timeout y severidad: cambiar cualquiera exige aprobar de nuevo. La salida guardada es el final (4000 caracteres) con los secretos reconocibles enmascarados; al agotar el timeout se detiene todo el árbol de procesos.
- Un comando que modifica archivos del proyecto vuelve la verificación `incomplete`. Ignora los archivos generados en `.gitignore`.
- Un secreto de ejemplo intencionado puede marcarse en su línea con `syncode: allow-secret`; la evidencia informa cuántos se suprimieron.

### Integración en el repositorio (opcional)

```powershell
& $S project plan  --project . --hooks        # vista previa
& $S project apply --project . --hooks        # CLAUDE.md, AGENTS.md y hooks locales
& $S project status --project .
& $S project uninstall --project . --apply    # elimina solo el contenido de SYNCODE
& $S project recover --project .              # tras una interrupción
```

- `CLAUDE.md` y `AGENTS.md` reciben un bloque `<!-- syncode:harness:start/end -->` sin rutas absolutas (versionable); el resto del archivo se conserva.
- `--hooks` añade el gate `Stop` y el guard `PreToolUse` en `.claude/settings.local.json`, y el gate `Stop` en `.codex/hooks.json`. Codex lo ejecutará solo tras aprobarlo en `/hooks`.
- Idempotente; modificaciones con respaldo `.bak.*`; detecta conflictos (JSON inválido, marcadores repetidos, enlaces simbólicos, cambios concurrentes) sin escribir nada; operaciones interrumpidas recuperables (`transaction-pending` hasta `project recover`).
- `uninstall` elimina un archivo solo si no queda nada más en él.

### Diagnóstico

`syncode diagnose --project .` informa: integridad del registro, estado de la instalación global (Doctor), archivos gestionados del proyecto, aprobación de comandos, veredicto del gate y transacciones pendientes.

## 4. Seguridad y cadena de confianza

| Superficie | Control |
| --- | --- |
| Definiciones de harness | Solo las incluidas en SYNCODE. `REGISTRY.lock.json` fija el SHA-256 de cada archivo (`registry-integrity`). Se rechazan enlaces y referencias fuera del directorio del harness. |
| Configuración de proyecto | Esquema cerrado, límites de tamaño; no puede definir harnesses, ni código, ni elevar privilegios. |
| Comandos | Solo con aprobación del usuario, guardada en `~/.syncode/trust.json` (fuera del repositorio) y ligada a la ruta del proyecto y al SHA-256 de los comandos. Sin shell; timeout; salida acotada. |
| Git | Ejecutable buscado fuera del proyecto; invocación de solo lectura endurecida (`core.fsmonitor=false`, `core.hooksPath=`, `--no-optional-locks`, `--work-tree` fijo, sin configuración de sistema) para que la configuración del repositorio no pueda ejecutar comandos. El inventario solo respeta los `.gitignore` versionados: `.git/info/exclude` y `core.excludesFile` no ocultan archivos a los escaneos. |
| Evidencia | HMAC-SHA256 con clave local `~/.syncode/evidence.key`; ligada al proyecto; nunca se versiona. No protege frente a un proceso del mismo usuario que lea la clave. |
| Agente | El gate `Stop` sigue activo aunque se borre `.syncode/harness.json`. El guard de Claude Code bloquea `trust --approve` y la edición de evidencias; es de mejor esfuerzo (un script intermedio puede evadirlo). |

## 5. Mantener y ampliar harnesses

1. Crea `harnesses/<id>/harness.json` (esquema en `scripts/harness_registry.py`, `MANIFEST_KEYS`) y sus `instructions.md`.
2. Los validadores nuevos se implementan en `scripts/harness_checks.py` (`BUILTINS`), con pruebas positivas y negativas.
3. Regenera el lock **deliberadamente**: `python scripts/syncode.py harness lock`, y revisa el diff.
4. `python -m unittest discover -s tests` y `python scripts/syncode.py harness lock --check`.

Los proyectos no pueden aportar harnesses. Una capacidad nueva entra en el registro mediante revisión de código.

## 6. Niveles de validación (desarrollo de SYNCODE)

| Nivel | Qué | Comando |
| --- | --- | --- |
| L1 | Lock del registro, esquemas, compilación de Python | `python scripts/syncode.py harness lock --check` · `verify --no-commands --no-record`: todos los validadores integrados deben salir `passed`; el resultado global es `incomplete` porque los comandos del proyecto quedan `blocked` a propósito |
| L2 | Pruebas unitarias del componente afectado | `python -m unittest tests.test_harness_runtime` (etc.) |
| L3 | Integración: suite completa, ciclo de vida en proyectos sintéticos | `python -m unittest discover -s tests` |
| L4 | Self-hosting, CI Ubuntu+Windows, compilación Desktop, agentes reales | `syncode verify --project .` (aprobado) · CI · [HARNESS_AGENTS.md](HARNESS_AGENTS.md) |

## 7. Limitaciones conocidas

- La capa de tarea no existe (no hubo una necesidad presente).
- `python.syntax` compila con el intérprete que ejecuta SYNCODE: sintaxis más nueva que ese intérprete aparece como fallo.
- `python.pyproject` es `unsupported` en Python 3.10 (sin `tomllib`).
- El inventario se limita a 20 000 archivos y 512 MiB; por encima, la verificación es `incomplete`.
- La detección de secretos usa patrones de alta confianza; no sustituye un escáner dedicado.
- Los hooks contienen rutas absolutas de la instalación local; mover SYNCODE exige volver a ejecutar `project apply --hooks`.
- `project apply`/`uninstall` dejan respaldos `*.bak.<fecha>-<id>` junto a `CLAUDE.md`, `AGENTS.md` y los archivos de hooks; aparecen como archivos sin seguimiento (añade `*.bak.*` a tu `.gitignore` o bórralos tras revisar).
- `project apply` crea `.syncode/.gitignore` antes de comprobar si el plan sigue vigente; un plan rechazado puede dejar ese archivo (inocuo, sin otros cambios).
- Los ejecutables de un entorno virtual dentro del proyecto no se encuentran por nombre: decláralos con su ruta relativa.
