# Integración con agentes — capacidades reales y registro de verificación

Fuente común: el registro de harnesses (`harnesses/`). `harness_adapters.py` lo renderiza para cada agente; no se mantienen instrucciones por proveedor a mano, salvo dos párrafos breves de adaptador en `harnesses/engineering-core/agents/`.

## Fuentes consultadas (2026-12-15)

- Claude Code: documentación oficial `code.claude.com/docs/en/{settings,hooks,memory,skills}.md`.
- Codex: documentación oficial (`developers.openai.com/codex` redirige a `learn.chatgpt.com/docs`): `agents-md`, `hooks`, `build-skills`, `config-advanced`, `non-interactive-mode`; ayuda local de `codex exec --help`.
- Versiones locales: Claude Code 2.1.347 y codex-cli 0.171.0 (Windows 11).

## Matriz de capacidades

| Capacidad | Claude Code | Codex | Tipo de garantía |
| --- | --- | --- | --- |
| Instrucciones globales | `~/.claude/CLAUDE.md` (bloque gestionado) | `~/.codex/AGENTS.md` (bloque gestionado) | Orientativa |
| Instrucciones de proyecto | `CLAUDE.md` (bloque `syncode:harness`) | `AGENTS.md` (bloque `syncode:harness`) | Orientativa |
| Skills | `~/.claude/skills/<n>/SKILL.md` | `~/.agents/skills/<n>/SKILL.md` | Orientativa (carga bajo demanda) |
| Gate de fin de turno | **Soportado**: hook `Stop` en `.claude/settings.local.json`; código 2 bloquea y entrega el motivo al agente | **Parcial**: hook `Stop` en `.codex/hooks.json`; solo se ejecuta si el proyecto es de confianza **y** el usuario aprueba el hook en `/hooks` (aprobación ligada a su hash) | Restricción aplicada por el agente |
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

### Pendiente

- Verificar con una ejecución real el hook de Codex. Requiere que un usuario confíe en el proyecto y apruebe el hook en `/hooks`; esta ejecución no modifica la configuración global de Codex ni usa `--dangerously-bypass-hook-trust`.
- Verificar en Linux con agentes reales. CI ejecuta las pruebas y el self-hosting en Ubuntu, pero no los agentes.
