# Integración con agentes — capacidades reales y registro de verificación

Fuente común: el registro de harnesses (`harnesses/`). `harness_adapters.py` lo renderiza para cada agente; no se mantienen instrucciones por proveedor a mano, salvo dos párrafos breves de adaptador en `harnesses/engineering-core/agents/`.

## Fuentes consultadas (2026-12-15)

- Claude Code: documentación oficial `code.claude.com/docs/en/{settings,hooks,memory,skills}.md`.
- Codex: documentación oficial (`developers.openai.com/codex` redirige a `learn.chatgpt.com/docs`): `agents-md`, `hooks`, `build-skills`, `config-advanced`, `non-interactive-mode`; ayuda local de `codex exec --help`.
- Versiones locales: Claude Code 2.1.347 y codex-cli 0.171.0 (Windows 11) en la validación inicial; codex-cli 0.177.4 en el endurecimiento.

## Matriz de capacidades

| Capacidad | Claude Code | Codex | Tipo de garantía |
| --- | --- | --- | --- |
| Instrucciones globales | `~/.claude/CLAUDE.md` (bloque gestionado) | `~/.codex/AGENTS.md` (bloque gestionado) | Orientativa |
| Instrucciones de proyecto | `CLAUDE.md` (bloque `syncode:harness`) | `AGENTS.md` (bloque `syncode:harness`) | Orientativa |
| Skills | `~/.claude/skills/<n>/SKILL.md` | `~/.agents/skills/<n>/SKILL.md` | Orientativa (carga bajo demanda) |
| Gate de fin de turno | **Soportado**: hook `Stop` en `.claude/settings.local.json`; código 2 bloquea y entrega el motivo al agente. `onFailure: "block"` (Claude Code ≥ 2.1.295) bloquea también si el handler no arranca, falla o agota el timeout; un cliente anterior lo ignora y deja pasar | **Parcial**: hook `Stop` en `.codex/hooks.json`; solo se ejecuta si el proyecto es de confianza **y** el usuario aprueba el hook en `/hooks` (aprobación ligada a su hash). La política ante un fallo o timeout del handler no está documentada | Restricción aplicada por el agente |
| Ámbito del gate | `--project <raíz>` fijado al instalar: una sesión en un subdirectorio controla el proyecto instalado | Igual | Fijado por SYNCODE |
| Contexto de sesión (opcional, global) | `SessionStart` de usuario con `syncode hook session`: stdout se añade al contexto | `SessionStart` en `$CODEX_HOME/hooks.json`: stdout se añade como contexto de desarrollador | Orientativo; solo lectura; nunca bloquea; lo activa el usuario |
| Guard de herramientas | **Parcial**: hook `PreToolUse` (Bash, PowerShell, Write, Edit, MultiEdit, NotebookEdit). Deniega la autoaprobación de comandos y la edición de evidencias y del estado de confianza; pide confirmación al usuario para editar `.syncode/harness.json`. Funciona por patrones: no es un sandbox | **No disponible** en esta versión de SYNCODE | Restricción de mejor esfuerzo |
| Bucles de bloqueo | Bloquea una vez por ciclo (`stop_hook_active`); Claude Code limita además los bloqueos consecutivos | Igual (`stop_hook_active`) | — |

Notas:

- Claude Code lee `AGENTS.md` solo si no existe `CLAUDE.md`; por eso SYNCODE escribe su bloque en ambos archivos.
- Con `claude -p`, Claude Code trata la carpeta como de confianza y ejecuta los hooks de `.claude/settings.json` versionados. Por eso SYNCODE escribe sus hooks en `settings.local.json`, que no se versiona y contiene rutas absolutas locales.
- `.codex/hooks.json` no tiene una variante local en Codex. Contiene rutas absolutas: se recomienda no versionarlo.
- El bloque de proyecto no contiene rutas absolutas. El comando concreto (`python <instalación>/scripts/syncode.py`) figura en las instrucciones globales y en el mensaje del hook `Stop`.

## Registro de verificación

| Integración | Método | Resultado | Fecha |
| --- | --- | --- | --- |
| Claude Code lee el bloque de proyecto de `CLAUDE.md` | **Ejecución real** (`claude -p`) sobre un proyecto sintético en una carpeta temporal | Respondió `python`, el harness de dominio, que solo figuraba en el bloque | 2026-12-15 |
| Hook `Stop` de Claude Code bloquea sin evidencia | **Ejecución real** | El agente recibió el motivo, ejecutó `verify`, se registró evidencia firmada y `gate` devolvió `accepted`; además informó de los checks orientativos fallidos | 2026-12-15 |
| Hook `PreToolUse` bloquea la autoaprobación | **Ejecución real**, con permiso de Bash concedido para ese comando, de modo que solo el guard podía impedirlo | `SYNCODE guard blocked this action: approving project commands is the user's decision`; el estado de confianza siguió `not-approved` | 2026-12-15 |
| Codex lee el bloque de proyecto de `AGENTS.md` | **Ejecución real** (`codex exec --sandbox read-only --ephemeral`) | Respondió `python` | 2026-12-15 |
| Hook `Stop` de Codex | **Simulado**: el comando exacto de `.codex/hooks.json` con una carga con la forma documentada de Codex, más pruebas unitarias | Bloquea (2) ante evidencia ausente u obsoleta y permite (0) con evidencia vigente | 2026-12-15 |
| Instrucciones globales (ambos agentes) | **Simulado** (pruebas unitarias del render) | No se aplicaron al perfil real por mandato; la entrega en sí usa el mecanismo de `sync.py` ya validado en v0.3 | — |

### Defecto encontrado por la validación real

En la primera ejecución real, el hook `Stop` pedía ejecutar `syncode verify`. El agente no podía ejecutarlo, porque las instrucciones globales de esa máquina eran anteriores y no definían el comando. Corrección: el mensaje del hook incluye ahora el comando local exacto. Prueba de regresión: `test_block_message_gives_the_exact_local_verify_command`.

### Endurecimiento (SYNCODE-01-HARDENING, 2026-12-15)

| Integración | Método | Resultado |
| --- | --- | --- |
| Estado de autenticación en perfiles aislados | **Ejecución real** de `claude auth status` con `CLAUDE_CONFIG_DIR` temporal y `codex login status` con `CODEX_HOME` temporal | Claude Code 2.1.347: `loggedIn: false`. codex-cli 0.177.4: `Not logged in` (avisa de que no crea binarios auxiliares con `CODEX_HOME` dentro del TEMP del sistema). No se copiaron credenciales ni se tocó el perfil real |
| Hooks generados (`--project`, `onFailure`) | **Simulado**: pruebas del render y del handler (`tests/test_harness_global.py`, `tests/test_harness_evidence.py`) | El ámbito fijado gana a la carpeta de la sesión; un hook sin raíz utilizable bloquea con diagnóstico |
| Contexto de sesión | **Simulado**: el handler con cargas sintéticas | Imprime proyecto, harnesses y comando; sale con 0 ante cargas inválidas; no escribe |
| Carga nativa de los hooks endurecidos por ambos agentes | **Pendiente** | Requiere un perfil autenticado por su propietario |

### Pendiente y procedimiento manual

Sin un perfil autenticado no hay ejecución nativa con modelo de los hooks endurecidos. El procedimiento, para el propietario:

1. Crea un perfil nuevo y desechable: `CLAUDE_CONFIG_DIR=<carpeta nueva>` para Claude Code y `CODEX_HOME=<carpeta nueva fuera del TEMP del sistema>` para Codex. Inicia sesión en él tú mismo; no copies credenciales ni configuración del perfil real.
2. Crea un repositorio Git benigno con un `README.md`, un `app.py` y `.syncode/harness.json` con un comando de prueba (`python -c "print(1)"`). Ejecuta `syncode project apply --project <repo> --hooks` y apruébalo con `syncode trust`.
3. Claude Code: abre la carpeta, acepta la confianza y pide un cambio trivial. Registra la versión, el evento `Stop`, el motivo que llega al agente (evidencia ausente), la continuación y el resultado de `verify`. Repite iniciando en un subdirectorio, tras editar un archivo (obsoleta) y con un `verify` que salga `rejected` (vigente: termina). Renombra temporalmente el intérprete del hook para comprobar `onFailure: "block"`.
4. Codex: marca el proyecto como de confianza, revisa y aprueba el hook en `/hooks` y repite el paso 3. Registra el comportamiento ante fallo del handler, que Codex no documenta.
5. Opcional: añade el `SessionStart` de [HARNESS_GUIDE.md](HARNESS_GUIDE.md) al perfil desechable y comprueba que el contexto aparece en una sesión nueva.
6. Repite en Linux. Borra los perfiles desechables al terminar.

- Verificar en Linux con agentes reales. CI ejecuta las pruebas y el self-hosting en Ubuntu, pero no los agentes.
