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
| Evidencia | Resultado de `verify`, firmado con HMAC y vinculado a **todas** las condiciones de sus resultados: configuración, harnesses, política de inventario y reglas de exclusión, commit `HEAD`, versión de Python, comandos con sus ejecutables resueltos y la huella del contenido de **la misma vista** que leyeron los validadores. Cada commit exige volver a verificar. |
| Aceptación | `accepted` (todos los obligatorios en `passed`) · `rejected` (algún obligatorio en `failed`) · `incomplete` (algún obligatorio en `error`, `blocked`, `unsupported` o `skipped`, nada verificado, inventario incompleto o archivos cambiados durante la verificación). Si un obligatorio no aplica a tu proyecto (p. ej. `node` activado sin `package.json`), desactívalo o rebájalo explícitamente. |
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

Un lanzador estable para la sesión (el intérprete y el script van como argumentos separados):

```powershell
function syncode { python C:/ruta/a/SYNCODE/scripts/syncode.py @args }   # PowerShell
```

```bash
syncode() { python /ruta/a/SYNCODE/scripts/syncode.py "$@"; }             # bash/zsh
```

```powershell
syncode inspect                         # solo lectura, sin init: proyecto, harnesses, hallazgos
syncode resolve --project .             # qué harnesses se aplican y por qué
syncode project init --project .        # crea .syncode/harness.json (no sobrescribe)
# edita .syncode/harness.json y declara tus comandos de prueba
syncode trust --project .               # muestra los comandos, el ejecutable resuelto y la huella
syncode trust --project . --approve <huella>   # decisión del usuario, nunca del agente
syncode verify --project .              # ejecuta validadores y registra evidencia
syncode gate --project .                # ¿sigue aceptada para los archivos actuales?
```

`syncode diagnose` muestra el lanzador exacto de esta instalación.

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
- La aprobación cubre el orden de los comandos, su id, tipo, argv, timeout, severidad y el ejecutable resuelto (`trust` lo muestra como `runs:`): cambiar cualquiera, también el PATH que lo resuelve, exige aprobar de nuevo. No cubre el contenido de ese ejecutable, de los scripts del proyecto ni de sus dependencias, y el comando hereda tu entorno. Revocar gobierna ejecuciones futuras; la evidencia ya registrada no cambia.
- Salida: durante la ejecución solo se retiene una cola acotada (64 KiB por flujo, sin archivos temporales); se guardan los últimos 4000 caracteres, con los secretos reconocibles enmascarados **antes** de recortar.
- Procesos: el árbol de procesos queda contenido desde el arranque (Job Object en Windows; grupo de procesos en POSIX). Al agotar el timeout se detiene todo el árbol; los procesos que sigan vivos después de que el comando termine se detienen y se informan. Si SYNCODE no puede contener el árbol antes de ejecutar, o no puede confirmar que se detuvo, el resultado es `error`.
- `verify` resuelve los comandos una sola vez: esa resolución se compara con la aprobación, queda en la evidencia y es la que se ejecuta. Un cambio del PATH durante la verificación la vuelve `incomplete`; después, el gate devuelve `stale`.
- Un comando que modifica archivos del proyecto, aunque los restaure después, vuelve la verificación `incomplete`. Ignora los archivos generados en un `.gitignore` versionado.
- Un secreto de ejemplo intencionado puede marcarse en su línea con `syncode: allow-secret`. La marca solo cuenta en un archivo idéntico al de `HEAD` (no puede añadirla sin commit quien introduce el secreto) y nunca en un proyecto sin Git; la evidencia informa las ubicaciones suprimidas.

### Integración en el repositorio (opcional)

```powershell
syncode project plan  --project . --hooks     # vista previa con huella del plan
syncode project apply --project . --hooks --expect-plan <huella>   # aplica exactamente ese plan
syncode project status --project .
syncode project uninstall --project .         # vista previa con huella
syncode project uninstall --project . --apply --expect-plan <huella>
syncode project recover --project .           # tras una interrupción
```

- `CLAUDE.md` y `AGENTS.md` reciben un bloque `<!-- syncode:harness:start/end -->` sin rutas absolutas (versionable). Cada byte fuera del bloque se conserva, incluidos los finales de línea CRLF o mixtos; el bloque adopta el estilo del archivo. Excepción: a un archivo sin salto de línea final se le añade uno, que permanece tras `uninstall`.
- `--hooks` añade el gate `Stop` y el guard `PreToolUse` en `.claude/settings.local.json`, y el gate `Stop` en `.codex/hooks.json`. Los hooks llevan `--project <raíz>`: una sesión iniciada en un subdirectorio controla este proyecto. Los de Claude Code declaran `onFailure: "block"`. Codex los ejecuta solo tras aprobarlos en `/hooks`. Sin `--hooks`, los archivos de hooks no se leen ni se modifican.
- `--expect-plan` rechaza la aplicación (`stale-plan`) si el plan cambió desde la revisión; bajo el bloqueo del proyecto se vuelve a calcular y comparar antes de escribir.
- Idempotente; detecta conflictos (JSON inválido, marcadores repetidos, enlaces simbólicos, cambios concurrentes con `lock-busy`) sin escribir nada; operaciones interrumpidas recuperables (`transaction-pending` hasta `project recover`).
- Respaldos de los archivos modificados: en `~/.syncode/projects/<clave>/backups/`, fuera del árbol de trabajo (no aparecen en `git status` ni en el inventario). El journal y las preimágenes de una operación en curso viven en `.syncode/transaction` solo mientras dura (ignorado por Git y excluido del inventario) para poder recuperar desde el propio proyecto.
- `uninstall` elimina un archivo solo si SYNCODE lo creó (registro en `~/.syncode/projects/<clave>/project.json`) y no queda nada más en él; un archivo vacío preexistente se conserva y se informa (`KEEP`). Un hook ajeno se conserva aunque mencione `syncode.py`.
- Propiedad recuperable: la intención se registra antes de tocar el proyecto y se completa bajo el mismo bloqueo; si una operación se interrumpe después del commit, `project status` muestra `pending-recovery` y `project recover` la completa o la descarta según los bytes de los archivos. Mientras haya una intención pendiente, `plan`, `apply` y `uninstall` responden `transaction-pending`. La recuperación nunca borra: si un archivo que iba a eliminarse sigue presente, lo conserva, deja de reclamarlo y lo informa (`KEEP`).
- Respaldos `*.bak.*` en el árbol creados por versiones anteriores: `project status` los lista; nunca se mueven ni se borran. Revísalos y decide (pueden contener ajustes personales).

### Diagnóstico

`syncode diagnose --project .` informa: lanzador del runtime, integridad del registro, estado de la instalación global (Doctor), archivos gestionados del proyecto, cobertura del inventario, respaldos (privados y heredados en el árbol), aprobación de comandos, veredicto del gate y transacciones pendientes.

### Global Harness: qué se aplica sin `project init`

| Capa | Qué ocurre | Requiere |
| --- | --- | --- |
| Instrucciones globales | `sync.py --apply` escribe el bloque gestionado en `~/.claude/CLAUDE.md` y `~/.codex/AGENTS.md`; el agente lo carga en cualquier proyecto. Orientativo. | Instalación global (una vez) |
| Runtime disponible | `syncode inspect`, `resolve`, `verify` y `gate` funcionan en cualquier carpeta. `inspect` asciende hasta la configuración de SYNCODE o el repositorio Git más cercanos. | El lanzador (arriba) |
| Validaciones automáticas | Ninguna por defecto. Opcional: el contexto de sesión (abajo), solo lectura y no bloqueante. Un gate `Stop` bloqueante solo se instala por proyecto con `project apply --hooks`. | Consentimiento explícito |
| Políticas efectivas | Validadores integrados y bloqueados dentro de una invocación del runtime. Los comandos del proyecto solo se ejecutan con la aprobación del usuario; la aceptación exige comandos de prueba declarados. | `init` + `trust` para `accepted` |

`syncode inspect` resuelve los harnesses, ejecuta los validadores integrados (solo leen archivos) y consulta el gate. Nunca ejecuta comandos del proyecto (aunque estén aprobados), no registra evidencia y no escribe nada. Informa que no se ejecutaron pruebas y que la aceptación la decide `verify`.

**Contexto de sesión opcional.** `syncode hook session` imprime el proyecto, sus harnesses, el estado de la evidencia y el comando de verificación; siempre sale con 0, no ejecuta validadores ni comandos y no escribe. Para activarlo en tu perfil, añádelo tú mismo (SYNCODE no modifica configuraciones globales):

```jsonc
// ~/.claude/settings.json  →  "hooks"
"SessionStart": [{"matcher": "startup|resume", "hooks": [{"type": "command",
  "command": "python C:/ruta/a/SYNCODE/scripts/syncode.py hook session", "timeout": 30}]}]
```

```jsonc
// $CODEX_HOME/hooks.json (por defecto ~/.codex/hooks.json)  →  "hooks"
"SessionStart": [{"hooks": [{"type": "command",
  "command": "python C:/ruta/a/SYNCODE/scripts/syncode.py hook session", "timeout": 30}]}]
```

Claude Code retiene los hooks hasta aceptar la confianza de la carpeta; Codex exige revisar el hook en `/hooks`. Para retirarlo, borra esa entrada. Un gate `Stop` global no se ofrece: bloquearía todos los repositorios, también los que no declaran pruebas.

## 4. Seguridad y cadena de confianza

| Superficie | Control |
| --- | --- |
| Definiciones de harness | Solo las incluidas en SYNCODE. `REGISTRY.lock.json` fija el SHA-256 de cada archivo (`registry-integrity`). Se rechazan enlaces y referencias fuera del directorio del harness. |
| Configuración de proyecto | Esquema cerrado, límites de tamaño; no puede definir harnesses, ni código, ni elevar privilegios. |
| Comandos | Solo con aprobación del usuario, guardada en `~/.syncode/trust.json` (fuera del repositorio) y ligada a la ruta del proyecto y al SHA-256 de los comandos. Sin shell; timeout; salida acotada. |
| Git | Ejecutable buscado fuera del proyecto; invocación de solo lectura endurecida (`core.fsmonitor=false`, `core.untrackedCache=false`, `core.hooksPath=`, `--no-optional-locks`, `--work-tree` fijo, sin configuración de sistema) para que la configuración del repositorio no pueda ejecutar comandos. |
| Inventario | Archivos versionados presentes más los no versionados que no excluye un `.gitignore`. Un `.gitignore` (en cualquier grafía de mayúsculas) solo cuenta si es idéntico (salvo CRLF) a su versión en `HEAD`: uno sin commit, modificado, solo en el índice (también *skip-worktree* ausente del disco) o ilegible deja el inventario **incompleto** (sin `accepted`). Submódulos y repositorios anidados se cuentan y no se escanean. `.git/info/exclude` y `core.excludesFile` nunca ocultan archivos. Sin Git se recorre todo salvo carpetas de dependencias/compilación (`node_modules`, `.venv`, `target`…), repositorios anidados y enlaces (registrados, nunca seguidos); si Git falla en un repositorio, el recorrido se marca incompleto. |
| Evidencia | HMAC-SHA256 con clave local `~/.syncode/evidence.key`; ligada al proyecto y a una única vista validada; nunca se versiona. No protege frente a un proceso del mismo usuario que lea la clave. |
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
| L1 | Lock del registro, esquemas, compilación de Python | `python scripts/syncode.py harness lock --check` · `verify --no-commands --no-record`: ningún validador integrado en `failed` o `error` (un orientativo que no aplica, como `python.pyproject` sin `pyproject.toml`, sale `skipped`); el resultado global es `incomplete` porque los comandos del proyecto quedan `blocked` a propósito |
| L2 | Pruebas unitarias del componente afectado | `python -m unittest tests.test_harness_runtime` (etc.) |
| L3 | Integración: suite completa, ciclo de vida en proyectos sintéticos | `python -m unittest discover -s tests` |
| L4 | Self-hosting, CI Ubuntu+Windows, compilación Desktop, agentes reales | `syncode verify --project .` (aprobado) · CI · [HARNESS_AGENTS.md](HARNESS_AGENTS.md) |

## 7. Limitaciones conocidas

- La capa de tarea no existe (no hubo una necesidad presente).
- `python.syntax` compila con el intérprete que ejecuta SYNCODE: sintaxis más nueva que ese intérprete aparece como fallo.
- `python.pyproject` es `unsupported` en Python 3.10 (sin `tomllib`).
- El inventario se limita a 20 000 archivos y 512 MiB; por encima, la verificación es `incomplete`.
- La detección de secretos usa patrones de alta confianza; no sustituye un escáner dedicado. Escanea todo el texto (sin límite de tamaño, en streaming); los binarios se omiten por política y se cuentan; un archivo ilegible es `error`. `frontend.html-lang` es orientativo.
- Coherencia de la vista: SYNCODE compara la vista antes y después (contenido, tamaño y fecha de modificación) y vincula cada lectura a su hash. Un proceso del mismo usuario que modifique un archivo y restaure sus bytes **y** su fecha mientras se verifica no es detectable; SYNCODE no es un sandbox frente a procesos con tus privilegios.
- Con Git, el inventario es la vista de Git: un junction o enlace que Git no lista (Windows) no forma parte del proyecto y su destino no se escanea.
- Los hooks contienen rutas absolutas de la instalación local; mover SYNCODE exige volver a ejecutar `project apply --hooks`. Un cliente de Claude Code anterior a 2.1.295 ignora `onFailure` y deja pasar un hook que no arranca.
- Los ejecutables de un entorno virtual dentro del proyecto no se encuentran por nombre: decláralos con su ruta relativa.
