# Harness Foundation — registro de ejecución recuperable

Punto de recuperación tras interrupciones o pérdida de contexto. Actualizar antes de operaciones significativas y al cerrar cada bloque.

## Objetivo

Transformar SYNCODE en una infraestructura local-first de Harness Engineering (SYNCODE-00 + SYNCODE-01) sin romper las capacidades existentes. Decisiones: [ADR-0011](ADR-0011.md). Auditoría: [HARNESS_AUDIT.md](HARNESS_AUDIT.md).

## Cómo reanudar

1. `git checkout feat/syncode-harness-foundation && git log --oneline main..HEAD`
2. Leer la tabla de bloques y la «Próxima acción».
3. Validar: `python -m unittest discover -s tests` y `python scripts/syncode.py verify --project . --home <home temporal>` (self-hosting).
4. No tocar `ai-engineering-hub/` (clon anidado sin seguimiento, preexistente del usuario).

## Bloques

| Bloque | Estado | Commit | Evidencia |
| --- | --- | --- | --- |
| SYNCODE-00 Auditoría y plan | Completado | `251bdf8` | Línea base: 285 pruebas OK, 7 omitidas (symlinks en Windows) |
| B1 Fundamentos y migración | Completado | `251bdf8`, `4893cdf` | `core/` y `adapters/` migrados a `harnesses/engineering-core/` (`git mv`); especialistas y Skill Scout fuera del catálogo activo |
| B2 Harness Registry | Completado | `4893cdf` | 9 harnesses con lock SHA-256; `tests/test_harness_registry.py` |
| B3 Harness Runtime | Completado | `4893cdf` | Resolución, composición, verify, evidencia y gate; `test_harness_runtime.py` y `test_harness_evidence.py` |
| B4 Integración con agentes | Completado (Codex Stop: simulado) | `4893cdf`, `e357cb3` | Ejecuciones reales de Claude Code 2.1.347 y Codex 0.171.0 ([HARNESS_AGENTS.md](HARNESS_AGENTS.md)) |
| B5 Ciclo de vida | Completado | `b7a405b`, `4893cdf` | Transacciones parametrizadas por `Scope`; `test_harness_project.py` (idempotencia, conflictos, recuperación, desinstalación, enlaces) |
| B6 CLI, Desktop, self-hosting | Completado (Rust: validado solo en CI) | `4893cdf`, `e357cb3` | Self-hosting `accepted`; catálogo Desktop con harnesses; CI con lock y self-hosting |
| Documentación | Completado | `430989f` | README, guía, agentes, contrato CLI, ADR, INSTALL |
| Revisión independiente y correcciones | Completado | `61c7c8a` | 2 revisores de solo lectura; 1 crítico, 3 altos y varios medios corregidos con pruebas adversariales (`tests/test_harness_security.py`) |
| PR | Borrador abierto (#22, sin fusionar) | | CI sobre `61c7c8a`: ver el PR |
| Auditoría de hardening (Codex) | Recibida | `58f4893` | [HARNESS_HARDENING_AUDIT.md](HARNESS_HARDENING_AUDIT.md): GO condicionado (arquitectura), NO-GO (fusión) |
| H-A Inventario e identidad (HD-01, HD-02, HD-10) | Completado | `ec5afb5` | P1 reproducidos antes/después; `tests/test_harness_integrity.py` |
| H-B Procesos, salida y aprobaciones (HD-03, HD-04, HD-05) | Completado | `65d4468` | `tests/test_harness_process.py`, `ApprovalIdentityTests` |
| H-C Respaldos y ciclo de vida (HD-07, HD-08) | Completado | `012580e` | `tests/test_harness_lifecycle.py` |
| H-D Global Harness y contratos (HD-06, HD-09, HD-10, HD-11) | Completado (E2E nativa de agentes pendiente) | `4fce50d`, `2b9a32d` | `tests/test_harness_global.py`; matriz de 7 fixtures |
| Revisión independiente de la remediación | Completado | `4b1879b` | 8 hallazgos reproducidos y corregidos con regresión |
| Resultado de la remediación | Completado | ver PR | [HARNESS_HARDENING_RESULT.md](HARNESS_HARDENING_RESULT.md) |
| Revalidación independiente (Codex) | Recibida: NO-GO por RV-01 | `0257750` | [HARNESS_HARDENING_REVALIDATION.md](HARNESS_HARDENING_REVALIDATION.md) |
| Cierre de integridad de evidencias (RV-01..RV-05) | Completado | `0dbc413` y siguientes | Reproducciones antes/después; `tests/test_harness_binding.py`, `OwnershipRecoveryTests`, `DrainCancellationTests`; revisión transversal independiente |
| Release gate independiente (Codex) | Recibido: núcleo GO, fusión GO condicionado (RG-01) | `a101f3c` | [HARNESS_RELEASE_GATE.md](HARNESS_RELEASE_GATE.md) |
| Cierre de RG-01 | Completado | `88fa69f` | Reproducciones antes/después; `FailedIntentTests` (8) con controles de mutación |

## Métricas medidas (Windows 11, Python 3.12, 2026-12-15)

| Métrica | Valor | Método |
| --- | --- | --- |
| Pruebas | 462 OK, 9 omitidas tras el endurecimiento (389 en `61c7c8a`; línea base 285 OK, 7 omitidas) | `python -m unittest discover -s tests` |
| Duración de la suite | 90–109 s | 5 ejecuciones completas |
| `verify --no-commands` sobre SYNCODE (validadores integrados) | 3,0 s tras el endurecimiento (1,6–1,9 s antes; relectura de la vista completa) | 3 ejecuciones |
| Self-hosting completo (incluye la suite como comando) | `accepted` y gate `accepted` en `61c7c8a`; comando de pruebas 105,91 s | `syncode verify --project .` con home temporal |
| `gate` | 0,9 s | 1 ejecución |
| Determinismo de `resolve` | JSON idéntico byte a byte en 2 ejecuciones | `sha256sum` |
| Tamaño | 2 544 líneas nuevas de núcleo (7 módulos) y 1 099 de pruebas de harness | `wc -l` |
| Omisiones | 9 pruebas que requieren crear symlinks (privilegio no disponible en Windows sin modo desarrollador) | — |

No se miden tasas de éxito de agentes: no hay muestra suficiente para una cifra honesta.

## Decisiones pendientes

Ninguna bloqueante. Para el propietario: licencia; si se versiona `.codex/hooks.json` en proyectos (contiene rutas locales).

## Fallos identificados

- Entorno: `cargo test` local falla con `can't find crate for cssparser/phf` incluso tras un `cargo clean` completo; `target/debug/deps` no llega a crearse, lo que se atribuye al sandbox de la sesión. No se eludió. Rust (catálogo y bundle) se valida en el job Windows de CI.
- Detectado por self-hosting: una verificación concurrente con escrituras en el árbol devolvió `incomplete` («files changed while verifying»), que es el comportamiento correcto; repetida sin escrituras, `accepted`.
- Detectado por ejecución real de Claude Code: el mensaje del hook `Stop` no daba un comando ejecutable; corregido en `e357cb3` con una prueba de regresión.

- Detectado por la revisión independiente (corregido en `61c7c8a`): un ejecutable plantado en el repositorio podía ejecutarse en Windows, porque se buscaba primero en el directorio actual. Esta sesión no era vulnerable, porque Claude Code define `NoDefaultCurrentDirectoryInExePath`, pero un entorno normal sí.

## Próxima acción

El [release gate independiente](HARNESS_RELEASE_GATE.md) sobre `0a429b5` dio GO al núcleo y condicionó la fusión a RG-01. RG-01 está [cerrado](HARNESS_HARDENING_RESULT.md#cierre-de-rg-01-intención-de-propiedad-tras-un-fallo). Pendiente, a cargo del propietario:

- La E2E nativa de los hooks con perfiles autenticados.
- La decisión de fusión.
