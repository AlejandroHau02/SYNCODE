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
| SYNCODE-00 Auditoría y plan | Completado | (este commit) | Línea base: 285 pruebas OK, 7 omitidas (symlinks en Windows) |
| B1 Fundamentos y migración | Pendiente | | |
| B2 Harness Registry | Pendiente | | |
| B3 Harness Runtime | Pendiente | | |
| B4 Integración con agentes | Pendiente | | |
| B5 Ciclo de vida | Pendiente | | |
| B6 CLI, Desktop, self-hosting | Pendiente | | |
| Revisión final y PR | Pendiente | | |

## Decisiones pendientes

Ninguna bloqueante.

## Fallos identificados

- Preexistente (entorno): `cargo test` local falla con `can't find crate` por artefactos corruptos en `desktop/src-tauri/target/`; se ejecuta un `cargo clean` completo.

## Próxima acción

B1/B2: crear `harnesses/` (engineering-core migrado desde `core/` y `adapters/`), esquema y registro con lock de integridad.
