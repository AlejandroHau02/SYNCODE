# SYNCODE-00 — Auditoría integral y redefinición hacia Harness Engineering

Fecha: 2026-12-15 · Rama base: `main` @ `6459a01` (Desktop 0.4.0) · Rama de trabajo: `feat/syncode-harness-foundation`.

Este documento registra el estado **observado** del repositorio antes de la transformación, la línea base de validación y la clasificación de componentes. Las decisiones resultantes están en [ADR-0011](ADR-0011.md); el progreso, en [HARNESS_PROGRESS.md](HARNESS_PROGRESS.md).

## 1. Estado inicial observado

| Área | Evidencia | Observación |
| --- | --- | --- |
| Stack | `scripts/*.py` (Python stdlib, 3.10+), `desktop/` (Tauri 2 + Rust 1.100 + WebView sin frameworks, Python 3.12.10 embebido) | Sin dependencias Python de terceros. Coherente con `AGENTS.md`. |
| CLI | `sync.py` (plan/apply/recover/upgrade/specialists/approved-skills), `doctor.py`, `catalog.py`, `remove.py`, `skill_scout*.py`, `skill_registry.py`, `score_evals.py` | Varios entry points; sin CLI unificada. Contrato JSON `schemaVersion 1` (`cli_contract.py`, `docs/SYNCODE_CLI_CONTRACT.md`). |
| Instalación global | `sync.py`: bloque gestionado con marcadores en `~/.claude/CLAUDE.md` y `~/.codex/AGENTS.md`; 5 skills en `~/.claude/skills` y `~/.agents/skills`; especialistas opcionales | Dry-run por defecto, `--apply` explícito, respaldos, detección de conflictos fail-closed, planes vinculados por huella (`plan_identity.py`). |
| Transacciones | `transaction.py` (711 líneas): journal, snapshots, rollback, `--recover`, bloqueo exclusivo, lista blanca de rutas | Componente maduro y endurecido; la lista blanca de rutas y el directorio de trabajo están fijados al home. |
| Seguridad de rutas | `path_safety.is_link_or_reparse`, `sync.ensure_safe` | Rechaza symlinks, junctions y reparse points en toda la cadena de padres. |
| Catálogo | 5 skills propias (`skills/`), 5 especialistas `hub-*` (`specialists/catalog.json`), manifiesto de skills externas aprobadas (vacío) | Es un catálogo de **metodologías estáticas**: instrucciones que el modelo puede o no seguir; ninguna validación ejecutable. |
| Desktop | 6 comandos Tauri cerrados (`run_doctor`, `preview_sync`, `discard_plan`, `apply_sync`, `recover_transaction`, `read_catalog`); integridad SHA-256 compilada en el ejecutable | Consume `doctor.py`, `sync.py`, `catalog.py` vía JSON. Serde **no** rechaza campos desconocidos en la respuesta de catálogo: los campos aditivos son compatibles. |
| Pruebas | 21 módulos `tests/test_*.py`; pruebas Rust en `desktop/src-tauri/src/*.rs` | Ver línea base. |
| CI | `.github/workflows/ci.yml`: matriz Ubuntu+Windows (unittest + dry-run) y job Desktop Windows (build, NSIS, ZIP portable, smoke E2E con homes desechables, verificación de no escritura en el home real) | Acciones fijadas por SHA. |
| Evals | `evals/` (E01–E08), rúbrica y resultados manuales | Evidencia histórica de calidad de skills; no ejecutable en CI. |
| Git | `main` limpio salvo `ai-engineering-hub/` **sin seguimiento** (clon anidado y antiguo, en `#13`, con remoto local) | Cambio preexistente del usuario: **se preserva sin tocar** y nunca se añade al índice. |

## 2. Línea base de validación (antes de cualquier cambio)

| Validación | Resultado | Notas |
| --- | --- | --- |
| `python -m unittest discover -s tests` (Windows 11, Python 3.12.10) | **285 pruebas, OK, 7 omitidas** (72 s) | Las 7 omisiones requieren privilegio de symlink en Windows (preexistente; en Linux/CI se ejecutan). |
| `cargo test --locked` (desktop/src-tauri) | **Fallo de entorno** preexistente: `can't find crate for cssparser` al compilar `selectors` | Artefacto de compilación local corrupto en `target/`, no un defecto del código. Ver la sección de evidencias de HARNESS_PROGRESS para el resultado tras limpiar el artefacto. |
| Herramientas disponibles | Claude Code 2.1.347, codex-cli 0.171.0, gh autenticado, cargo/rustc 1.100 | Permiten integraciones verificadas con ejecuciones reales acotadas. |

## 3. Diagnóstico

1. **El núcleo de instalación es sólido y debe reutilizarse.** `transaction.py`, `ensure_safe`, `plan_identity` y `cli_contract` resuelven idempotencia, conflictos, respaldos, recuperación, trazabilidad y contratos. Reescribirlos sería riesgo sin beneficio.
2. **El producto distribuye texto, no harnesses.** Todo lo que SYNCODE instala son instrucciones (bloque global, skills, agentes). No existe ningún mecanismo que *compruebe* que el agente siguió esas instrucciones ni que vincule una afirmación de «terminado» a evidencia. La separación entre orientación y restricción ejecutable no existe.
3. **No hay noción de proyecto.** Todo es global; no hay descubrimiento de características del proyecto, composición por capas ni configuración por repositorio.
4. **Las integraciones con agentes usan solo instrucciones.** Claude Code y Codex 0.171 ofrecen hooks reales (verificado en documentación oficial; ver ADR-0011 §Integraciones) que SYNCODE no aprovecha.
5. **Deuda/obsolescencia:**
   - Los 5 especialistas `hub-*` son la «colección de agentes especializados» que el mandato retira; en Codex su modo de solo lectura es solo una instrucción (lo admite su propio README).
   - Skill Scout / registro de aprobaciones / instalación de skills externas (`skill_scout*.py`, `skill_registry.py`, `approved_installer.py`, ~1 000 líneas) es un embrión de marketplace con el manifiesto vacío; el marketplace queda fuera de alcance. Está acoplado a `sync.py`, `remove.py`, `catalog.py` y al paquete Desktop.
   - `core/` y `adapters/` duplican conceptualmente lo que debe ser un harness global.
   - `README.md` describe un roadmap v0.1–v0.3 de metodologías.
6. **Riesgo de seguridad nuevo a gestionar.** Introducir validadores ejecutables abre una superficie: un repositorio no debe poder declarar comandos que SYNCODE ejecute sin autorización, ni elevar sus privilegios editando su propia configuración. Herramientas como `git` también pueden ejecutar comandos configurados por el repositorio (`core.fsmonitor`), lo que exige endurecer su invocación.

## 4. Clasificación de componentes

| Componente | Decisión | Justificación (código real) |
| --- | --- | --- |
| `transaction.py` | **Refactorizar (mínimo)** | Se parametriza el ámbito (`Scope`: directorio de trabajo, bloqueo, lista blanca de rutas) para reutilizar el mismo motor en la capa de proyecto. El comportamiento del ámbito home no cambia (las pruebas existentes lo protegen). |
| `sync.py`, `doctor.py`, `remove.py`, `plan_identity.py`, `path_safety.py`, `cli_contract.py` | **Conservar** | `sync.global_block` pasa a componerse desde los harnesses globales; el resto de su comportamiento y su contrato se mantienen (Desktop depende de ellos). |
| `core/ENGINEERING_CORE.md`, `adapters/*.md` | **Sustituir** | Se trasladan al harness `engineering-core` (`harnesses/engineering-core/`), fuente única desde la que se renderizan las instrucciones de cada agente. |
| `skills/*` (5) | **Conservar** | Se convierten en componentes declarados por harnesses (`architecture`, `security`, `git`, `frontend`); siguen instalándose igual. |
| `specialists/` + `--specialists` | **Retirar del catálogo activo** | Marcados como *legacy*: dejan de recomendarse en las instrucciones globales y en Desktop se etiquetan como heredados. Se conservan Doctor, `remove.py` y la instalación explícita por compatibilidad, para que las instalaciones existentes puedan revisarse y retirarse. |
| Skill Scout, registro de aprobaciones, `--approved-skills` | **Retirar del catálogo activo (congelado)** | Se mantiene el código (está entrelazado con `sync.py`, `remove.py`, `catalog.py` y el paquete Desktop, y está probado), pero se documenta como experimental congelado y sale del recorrido principal del README. Su eliminación completa se registra como deuda para una fase posterior. |
| `evals/` | **Conservar como histórico** | Evidencia previa; los harnesses aportan ahora validación ejecutable reproducible. |
| Desktop | **Conservar + adaptar** | Consume el nuevo núcleo a través del catálogo (lista de harnesses) sin rediseño. |
| CI | **Ampliar** | Se añade validación del registro y del self-hosting en Ubuntu y Windows. |

## 5. Evaluación crítica del mandato

- **Task layer (capa de tarea):** no se implementa. No hay una necesidad presente que la justifique; las capas global → dominio → proyecto cubren los casos verificables. Se documenta como diferida.
- **Lenguaje de configuración:** JSON con esquemas estrictos validados a mano (stdlib). Se descartan YAML (dependencia) y TOML (`tomllib` no existe en 3.10 y es de solo lectura).
- **Harnesses definidos por proyectos:** no se permiten. Un proyecto solo puede *configurar* harnesses confiables del registro (activar, desactivar lo no bloqueado, ajustar parámetros, declarar comandos que requieren autorización). Así un repositorio no puede introducir código ni elevar privilegios.
- **Validadores:** los validadores integrados son funciones Python deterministas, de solo lectura y sin subprocesos. Los comandos (p. ej. pruebas) solo pueden declararse en la configuración del proyecto y **no se ejecutan** sin una autorización ligada a su hash y guardada fuera del repositorio.
- **«Garantías»:** las instrucciones son orientativas; los hooks de Claude Code son restricciones efectivas *dentro de Claude Code*; los hooks de Codex requieren la aprobación del usuario en Codex; ninguno es un sandbox frente a un proceso que se ejecuta con el mismo usuario. Esto se declara explícitamente en la matriz de capacidades.
