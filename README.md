# SYNCODE

**Infraestructura local-first de ingeniería agéntica basada en Harness Engineering** para Claude Code, Codex y futuros agentes.

*Un mismo criterio. Diferentes inteligencias. Evidencia antes que afirmaciones.*

Estado: **0.5.0 — Harness Foundation** (rama `feat/syncode-harness-foundation`). Python 3.10+ (stdlib); sin servicios externos ni telemetría. El repositorio y los marcadores conservan el identificador técnico `ai-engineering-hub` por compatibilidad con instalaciones existentes. Repositorio público, separado de cualquier empleador.

## Qué es un harness en SYNCODE

Un harness no es un prompt: es un paquete **versionado y verificable** que combina:

- **instrucciones** para cada agente, renderizadas desde una única fuente;
- **validadores ejecutables**, deterministas y de solo lectura, más los comandos del proyecto aprobados por el usuario;
- **políticas**: severidad, bloqueo de controles de seguridad no desactivables, dependencias, conflictos y compatibilidad;
- **evidencia** firmada y vinculada al estado exacto del código, con un **gate** que distingue `accepted`, `rejected`, `incomplete`, `stale`, `no-evidence` e `invalid`.

Las instrucciones orientan; los validadores comprueban; los hooks de los agentes, donde existen, aplican. La [matriz de garantías](docs/ADR-0011.md#matriz-de-garantías) dice qué protege cada mecanismo y qué no.

## Inicio rápido

```powershell
# 1. Instrucciones globales y skills para Claude Code y Codex (vista previa; luego --apply)
python scripts/sync.py --target both
python scripts/sync.py --target both --apply

# 2. En cualquier proyecto
python <SYNCODE>/scripts/syncode.py resolve --project .   # harnesses aplicados y por qué
python <SYNCODE>/scripts/syncode.py project init --project .
python <SYNCODE>/scripts/syncode.py trust --project .     # el usuario aprueba los comandos
python <SYNCODE>/scripts/syncode.py verify --project .    # validación + evidencia
python <SYNCODE>/scripts/syncode.py gate --project .

# 3. Opcional: instrucciones y hooks del agente dentro del repositorio
python <SYNCODE>/scripts/syncode.py project apply --project . --hooks
```

Guía completa: [docs/HARNESS_GUIDE.md](docs/HARNESS_GUIDE.md) · Agentes: [docs/HARNESS_AGENTS.md](docs/HARNESS_AGENTS.md) · Instalación y rollback: [docs/INSTALL.md](docs/INSTALL.md).

## Componentes

| Componente | Descripción |
| --- | --- |
| [Harness Registry](harnesses/) | 9 harnesses (6 globales: engineering-core, architecture, testing, security, git y documentation; 3 de dominio: python, node y frontend) con lock de integridad SHA-256. |
| Harness Runtime (`scripts/harness_*.py`) | Descubrimiento, resolución con dependencias, ciclos, conflictos y versiones; composición global → dominio → proyecto; validación; evidencia; gate. Independiente de la UI. |
| [CLI `syncode`](scripts/syncode.py) | `harness`, `discover`, `resolve`, `verify`, `gate`, `trust`, `project`, `diagnose`, `hook`; reenvía `sync` y `doctor`. |
| [Instalador global](scripts/sync.py) | Dry-run por defecto, transacciones con respaldo y recuperación, planes vinculados por huella. El bloque global se genera desde los harnesses globales. |
| [Doctor](scripts/doctor.py) | Diagnóstico de la instalación global, sin escrituras. |
| [Skills](skills/) | architecture-review, ux-ui, backend-engineering, code-review y application-security-audit, declaradas por los harnesses que las usan. |
| [SYNCODE Desktop](desktop/README.md) | App de Windows (Tauri + Python embebido): diagnóstico, sincronización, recuperación y catálogo, que muestra ahora los harnesses. Consume el mismo núcleo. |

## Self-hosting

SYNCODE se desarrolla con su propio harness ([`.syncode/harness.json`](.syncode/harness.json)): `syncode verify --project .` ejecuta la suite completa y la comprobación del lock como comandos aprobados, junto con los validadores globales y de dominio. CI (Ubuntu y Windows) repite esa verificación en un home aislado.

## Principios de seguridad

- El instalador y el runtime no ejecutan código de terceros. Los validadores integrados no ejecutan código del proyecto (Python se compila, no se ejecuta).
- Un repositorio no puede definir harnesses, desactivar políticas bloqueadas ni aprobar sus propios comandos: la aprobación vive en `~/.syncode/`, fuera del repositorio.
- Las instrucciones personales fuera de los bloques gestionados se conservan; todo cambio tiene vista previa, respaldo y recuperación.
- **No publiques aquí claves, información de clientes, código propietario, logs ni contexto privado de proyectos.**

## Componentes heredados (fuera del catálogo activo desde 0.5.0)

- **Especialistas `hub-*`** (`--specialists`): ya no se recomiendan; se conservan Doctor, `remove.py` y la instalación explícita para revisar y retirar instalaciones existentes. Ver [specialists/README.md](specialists/README.md).
- **Skill Scout, registro de aprobaciones y `--approved-skills`**: experimentales y congelados; el manifiesto sigue vacío. Ver [SKILL_SCOUT.md](docs/SKILL_SCOUT.md), [SKILL_REGISTRY.md](docs/SKILL_REGISTRY.md) y [APPROVED_INSTALL.md](docs/APPROVED_INSTALL.md).
- **Evaluaciones manuales** (`evals/`): evidencia histórica de v0.1–v0.3 ([cierre v0.3](docs/SYNCODE_V03_EXIT.md)).

## Decisiones y registro

- [ADR-0011 — Harness Foundation](docs/ADR-0011.md) (actual); ADR-0001 a ADR-0010 documentan las etapas anteriores.
- [Auditoría SYNCODE-00](docs/HARNESS_AUDIT.md) · [Registro de ejecución](docs/HARNESS_PROGRESS.md).

**Licencia:** pendiente de decisión. La visibilidad pública no implica permisos generales de reutilización.
