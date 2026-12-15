# SYNCODE-01-HARDENING · Resultado de la remediación

Remediación de los hallazgos de la [auditoría independiente](HARNESS_HARDENING_AUDIT.md) según el [plan](HARNESS_HARDENING_PLAN.md). Rama `feat/syncode-harness-foundation`, PR #22 (borrador, sin fusionar).

| | SHA |
| --- | --- |
| Auditado | `e53cacfa89cc636f09ed5cb67af5bd392d98aa6c` |
| Final de la remediación | ver «Release gate» (último commit de la rama, CI incluida) |

## Veredicto

**GO condicionado** para la revalidación final de Codex y la decisión del propietario sobre la fusión.

- Los dos P1 (HD-01, HD-02) están corregidos y reproducidos antes/después con pruebas adversariales. No queda ningún P0/P1 abierto conocido.
- Todos los P2/P3 tienen corrección y pruebas de regresión. HD-06 conserva una parte que solo puede verificarse con agentes reales autenticados (pendiente, con procedimiento manual).
- Condiciones: (1) ejecución nativa de los hooks endurecidos en Claude Code y Codex con un perfil autenticado por el propietario ([procedimiento](HARNESS_AGENTS.md#pendiente-y-procedimiento-manual)); (2) revalidación de Codex; (3) la licencia sigue fuera de alcance hasta la decisión del propietario. La fusión no la decide esta remediación.

## Commits

| Commit | Bloque | Hallazgos |
| --- | --- | --- |
| `58f4893` | Entregables de la auditoría (documentación, revisada sin datos sensibles) | — |
| `ec5afb5` | A · Inventario e identidad de la vista | HD-01, HD-02, HD-10, HD-06 (fallo cerrado del Stop) |
| `65d4468` | B · Procesos, salida y aprobaciones | HD-03, HD-04, HD-05 |
| `012580e` | C · Respaldos privados, bytes, planes vinculados | HD-07, HD-08, HD-06 (`--project`, `onFailure`) |
| `4fce50d` | D · Inspección global, contexto de sesión, orden común | HD-09, HD-10, HD-11 |
| `2b9a32d` | Documentación de contratos | HD-11 y coherencia documental |
| `4b1879b` | Hallazgos de la revisión independiente posterior | ver abajo |
| (este documento) | Resultado y registro de progreso | — |

## Estado por hallazgo

| Id | Severidad | Estado | Corrección | Regresión |
| --- | --- | --- | --- | --- |
| HD-01 | P1 | **Corregido** | Un `.gitignore` solo cuenta si es idéntico (salvo CRLF) al de `HEAD`; si no, inventario incompleto y sin `accepted`. Se enumeran también los archivos de reglas ignorados (incluido uno que se ignora a sí mismo). `info/exclude` y `core.excludesFile` nunca cuentan. Descriptor de inventario (política, huella de reglas, cobertura) en la evidencia | `RuleProvenanceTests` (11), `RepositoryStateTests` (2) |
| HD-02 | P1 | **Corregido** | Instantánea única: lecturas de los validadores ligadas a sus hashes, recarga completa al final, detección de reescrituras (fecha/tamaño). Cualquier diferencia → `incomplete`, `view: inconsistent`, `content.consistent: false` → gate `stale`. Evidencia esquema 2; la de esquema 1 es `stale` | `ViewIdentityTests` (8) |
| HD-03 | P2 | **Corregido** | Cola acotada en memoria (64 KiB por flujo), sin archivos temporales; enmascarado antes del recorte | `OutputBoundTests` (3) |
| HD-04 | P2 | **Corregido** | Job Object con proceso creado suspendido (Windows) y grupo de procesos (POSIX); timeout y procesos residuales detenidos; `error` si no se puede contener o confirmar | `SupervisionTests` (4) |
| HD-05 | P2 | **Corregido** | Aprobación (algoritmo 2) ligada al orden y al ejecutable resuelto; almacén y clave bajo bloqueo, publicación atómica; almacén ilegible → `error`, comandos bloqueados; revocar gobierna lo futuro | `ApprovalIdentityTests` (5) |
| HD-06 | P2 | **Corregido; E2E nativa pendiente** | Hooks con `--project <raíz>`; un Stop sin raíz utilizable bloquea con diagnóstico; `onFailure: "block"` en Claude Code; matriz de capacidades honesta | `test_malformed_hook_input_is_an_explicit_failure_not_a_crash`, `test_installed_project_scope_wins_over_the_session_directory`, `test_installed_handlers_are_scoped_and_fail_closed_where_supported` |
| HD-07 | P2 | **Corregido** | Respaldos en `~/.syncode/projects/<clave>/backups/`, publicados sin cruzar volúmenes y verificados por hash; bytes fuera del bloque preservados (CRLF); respaldos históricos listados, nunca movidos | `PrivateBackupTests` (4), `BytePreservationTests` (4) |
| HD-08 | P2 | **Corregido** | Huella `syncode-project-plan-v1` y `--expect-plan`; replanificación bajo bloqueo; `.syncode/.gitignore` e `init` publicados atómicamente; registro de propiedad; borrado de vacíos bajo el mismo bloqueo; reconocimiento estricto de hooks propios; sin `--hooks` no se leen archivos de hooks | `OwnershipTests` (4), `BoundPlanTests` (3) |
| HD-09 | P2 | **Corregido** | `syncode inspect` (solo lectura, asciende a la raíz, sin comandos ni escrituras, informa que no se ejecutaron pruebas y que no decide la aceptación); `hook session` opcional; `testing.declared` señala los puntos de entrada de pruebas; lanzador documentado | `InspectTests` (2), `SessionHookTests` (2), matriz de 7 fixtures (abajo) |
| HD-10 | P2 | **Corregido** | Secretos en streaming sin límite de tamaño; binarios omitidos por política y contados; ilegible → `error`; supresión solo en contenido versionado; HTML en todas las páginas; listado de Git acotado en streaming; fallo de Git → recorrido incompleto sin marca Git; junctions registrados y no seguidos | `CoverageTests` (6), `test_listing_bound_stops_git_before_reading_everything`, `test_git_failure_in_a_marked_repository_is_visible` |
| HD-11 | P3 | **Corregido** | Un único orden topológico para runtime e instrucciones globales; registro cargado con los validadores integrados; un harness global no puede requerir uno de dominio; guía (lanzador PowerShell, L1), ADR (HEAD informativo, alcance del lock) y contrato CLI corregidos; manifiestos con descripciones honestas (versiones subidas, lock regenerado y revisado) | `test_global_harness_cannot_require_a_domain_harness`, `test_global_instructions_follow_the_runtime_order`, `test_global_instructions_load_the_registry_like_the_runtime` |

## Revisión independiente posterior

Una revisión de código independiente y de solo lectura sobre `e53cacf..2b9a32d` encontró ocho defectos más. Todos se reprodujeron antes de corregirlos, con script o con una prueba nueva que fallaba. Las correcciones están en el commit de cierre.

| Hallazgo | Severidad | Reproducción | Corrección | Regresión |
| --- | --- | --- | --- | --- |
| Un JSON muy anidado (`RecursionError`) en la evidencia o la configuración hacía que el hook Stop terminara con 1 y el agente siguiera (fallo abierto) | P1 | Prueba nueva | `RecursionError` cuenta como JSON corrupto en evidencia, configuración, confianza, registro, propiedad y carga del hook. El Stop bloquea ante cualquier excepción | `test_deeply_nested_json_blocks_instead_of_crashing_open` |
| Un `.gitignore` *skip-worktree* ausente del disco, con una versión en el índice distinta de `HEAD`, ocultaba `key.pem` con el inventario completo | P1 | Script: `complete=True`, `key.pem` ausente | Los archivos de reglas del índice se comparan con `HEAD` | `test_skip_worktree_rule_staged_but_missing_on_disk_is_untrusted` |
| Un `d/.GITIGNORE` sin commit ocultaba `d/secret.txt` en Windows | P2 | Script: `complete=True` | Cualquier grafía es candidata (`:(icase)`) | `test_case_variant_rule_file_is_untrusted` |
| El `.syncode/.gitignore` generado, no anclado, ocultaba `.syncode/x/evidence/…` | P2 | Script | Patrones anclados. La copia heredada sin commit se marca y `project init` la sustituye. La copia de este repositorio está actualizada | `test_syncode_state_rules_only_cover_runtime_paths`, `test_legacy_untracked_state_rules_are_flagged_and_migrated_by_init` |
| `.syncode/project.lock.pem` se descartaba por prefijo; el estado de runtime versionado se ocultaba | P2 | Script | `project.lock` se compara por igualdad. El estado versionado es un problema visible | ídem, `test_committed_runtime_state_is_a_visible_problem` |
| Submódulos descartados sin contarlos | P3 | Script | Se cuentan (`submodule`) como los repositorios anidados | `test_submodule_is_counted_not_dropped_silently` |
| Finales de línea mixtos no se restauraban al desinstalar | P3 | Prueba nueva | Se elimina exactamente un salto, en cualquier estilo | `test_mixed_newlines_round_trip` |
| La carpeta privada de respaldos no se comprobaba contra enlaces; un enlace dejaba la transacción en recuperación | P3 | Prueba nueva: escritura hecha y rollback bloqueado | Las rutas se comprueban desde el home, antes de cualquier escritura. El rollback nunca toca un respaldo a través de un enlace | `test_linked_backup_folder_is_refused` |

Riesgos que la revisión aceptó como residuales y que siguen declarados:

- **Intercambio del binario:** un proceso del mismo usuario podría cambiar el binario del PATH entre la aprobación y la ejecución.
- **Reutilización del identificador de grupo (POSIX):** en teoría, durante la limpieza.
- **Salto final de línea:** un archivo sin salto final conserva el que se añadió.

## Reproducciones de los P1

Script independiente sobre el código auditado (extraído con `git archive e53cacfa`) y sobre el código corregido, en carpetas temporales:

| Caso | `e53cacfa` | Corregido |
| --- | --- | --- |
| HD-01: `src/.gitignore` sin commit con `*` oculta `src/creds.txt` con una clave | `verify` **accepted**, `creds.txt` fuera del inventario, gate `accepted` | `verify` `incomplete` («exclusion rules not committed in HEAD»), gate `stale` |
| HD-02: el validador ve una clave inyectada y el archivo se restaura antes de firmar | `rejected` firmado para un estado sin la clave | `incomplete`, `security.secrets` en `error` (lectura distinta de la instantánea), gate `stale` |
| HD-02b: el estado real tiene una clave y el validador lee una copia limpia | `verify` **accepted**, `secrets passed`, el archivo contiene la clave, gate `accepted` | `incomplete`, gate `stale` |

Causas raíz: HD-01, el inventario confiaba en cualquier regla que Git consultara, sin procedencia. HD-02, el binding se calculaba en un momento distinto de las lecturas de los validadores, sin identidad entre ambos.

## Matriz global (HD-09), código corregido

Siete fixtures del audit, `syncode inspect --format json` con home temporal:

| Fixture | Inventario | Dominio | Hallazgos obligatorios | Pruebas ejecutadas | Árbol y home sin cambios |
| --- | --- | --- | --- | --- | --- |
| Git + `main.py` | git | python | `testing.declared` | no | sí |
| Git + `package.json` con `scripts.test` | git | node | `testing.declared` (señala `package.json`) | no | sí |
| Git + HTML con `lang` | git | frontend | `testing.declared` | no | sí |
| Git + README | git | — | `testing.declared` | no | sí |
| Python sin Git | walk | python | `testing.declared` | no | sí |
| Git con AGENTS/CLAUDE propios | git | — | `testing.declared` | no | sí |
| Python + Node con configuración | git | python (node deshabilitado) | `docs.readme`, `testing.declared` | no | sí |

En todos: salida 0, `acceptance: not-evaluated`, gate `no-evidence`. La aceptación completa sigue exigiendo comandos de prueba declarados y aprobados.

## Global Harness: qué se aplica y qué requiere consentimiento

| Capa | Automático | Requiere |
| --- | --- | --- |
| Instrucciones globales | Sí, tras `sync.py --apply` | Instalación global |
| Runtime disponible | `inspect`/`resolve`/`verify`/`gate` en cualquier carpeta, sin `init` | Lanzador |
| Validación automática | No por defecto. Contexto de sesión opcional, de solo lectura y no bloqueante | El usuario lo añade a su perfil |
| Gate bloqueante | Solo por proyecto | `project apply --hooks` |
| Comandos del proyecto | Nunca sin aprobación | `trust --approve` del usuario |

No se instaló ningún hook en perfiles reales ni se modificó configuración global. Un `Stop` global no se ofrece: bloquearía repositorios que no declaran pruebas.

## Decisiones de arquitectura

- `HEAD` es informativo; la evidencia está ligada al contenido y a las reglas versionadas, y se permite reutilizarla si el contenido no cambia.
- Contrato de comandos: observan el árbol vivo; SYNCODE compara la vista antes y después. Un adversario del mismo usuario que restaure bytes **y** fechas entre lecturas queda fuera del modelo de amenaza (SYNCODE no es un sandbox).
- Journal y preimágenes siguen transitoriamente en `.syncode/transaction`: la recuperación debe poder hacerse desde el proyecto aunque el home cambie. Los respaldos finales y la propiedad viven en el home.
- La aprobación no cubre el contenido de ejecutables, scripts, dependencias ni el entorno heredado.
- Las supresiones `syncode: allow-secret` solo cuentan en archivos idénticos a `HEAD`; nunca sin Git.
- No se añadieron dependencias, ni Fusion/Memory/Evolution, ni orquestación multiagente; no se cambió el stack.

## Limitaciones y riesgos restantes

| Riesgo | Clase | Tratamiento |
| --- | --- | --- |
| Hooks endurecidos sin ejecución nativa autenticada (ambos agentes, Windows y Linux) | Verificación pendiente | Procedimiento manual en [HARNESS_AGENTS.md](HARNESS_AGENTS.md) |
| Comportamiento de Codex ante fallo o timeout del handler no documentado | Dependencia del proveedor | Declarado en la matriz |
| Claude Code < 2.1.295 ignora `onFailure` | Dependencia del proveedor | Declarado en la guía |
| Proceso del mismo usuario que lea la clave HMAC o restaure bytes y fechas | Fuera del modelo de amenaza | Declarado en ADR-0011 |
| El lock del registro no detecta ediciones del código Python de SYNCODE | Limitación de diseño | ADR-0011 corregido |
| Con Git, enlaces/junctions que Git no lista no forman parte del inventario | Contrato | Documentado; prueba en Windows |
| Respaldos `.bak.*` históricos en el árbol | Migración | Listados por `project status`; decide el propietario |
| `cargo test` local falla por el entorno de la sesión | Entorno | Rust/Desktop validado en CI |
| Licencia | Fuera de alcance | Decisión del propietario |

## Procedimientos de verificación manual

1. **P1:** crea un repositorio, commitea un archivo, añade `src/.gitignore` sin commit con `*` y `src/creds.txt` con una clave de prueba. `syncode verify --project <repo> --no-commands --home <tmp>` debe dar `incomplete` y nombrar la regla sin commit; tras commitear la regla, el inventario vuelve a estar completo y la clave sigue oculta por una regla ya versionada y revisable.
2. **Vista:** declara un comando que añada y borre una clave en un archivo (`python -c …`), apruébalo en un home temporal y verifica: `incomplete` con `view: inconsistent`; `gate` → `stale`.
3. **Procesos (Windows):** declara un comando que lance un hijo de larga duración y salga; tras `verify`, ningún proceso del árbol sigue vivo y el resultado menciona los procesos detenidos.
4. **Ciclo de vida:** con un `AGENTS.md` en CRLF, `project plan` → `apply --expect-plan <huella>` → `uninstall --apply --expect-plan <huella>`: el archivo vuelve byte a byte; `git status` no muestra `.bak.*`.
5. **Global:** `syncode inspect --project <subcarpeta de un repo>` informa la raíz del repo, sin escrituras (compara hashes antes y después).
6. **Agentes:** procedimiento de [HARNESS_AGENTS.md](HARNESS_AGENTS.md).

## Release gate

| Control | Resultado | Dónde |
| --- | --- | --- |
| Suite Python completa (L3) | 462 OK, 9 omitidas (symlinks sin privilegio en Windows); línea base auditada 428 → +34 pruebas nuevas en la revisión, +76 desde `e53cacfa` aprox. | Local, Windows 11, Python 3.12, sobre `4b1879b` |
| Lock del registro | `65e9b4ebebd8` vigente; diff de manifiestos revisado (solo versiones, descripciones y el parámetro retirado `maxFileBytes`) | Local |
| L1 self-hosting sin comandos | Todos los integrados `passed` salvo `python.pyproject` `skipped` (orientativo, sin `pyproject.toml`); comandos `blocked` a propósito; inventario completo (168 archivos, git) | Local |
| Self-hosting con comandos aprobados (L4) | En CI (home efímero, aprobación del job como propietario). En local no se aprobaron comandos: AGENTS.md lo reserva al usuario | CI del PR #22 |
| Rust/Desktop | En CI (`cargo test` local falla por el entorno de la sesión, sin eludirlo) | CI del PR #22 |
| Pruebas adversariales | P1 reproducidos antes/después; 8 hallazgos de la revisión reproducidos y cubiertos | Arriba |
| Compatibilidad | Windows probado localmente (Job Object, junctions, CRLF); POSIX (grupos de procesos, `/proc`) cubierto por CI Ubuntu | CI |
| Matriz global | 7/7 fixtures sin escrituras ni comandos | Arriba |
| Coste | `verify --no-commands` sobre SYNCODE: 3,0 s (antes 1,6–1,9 s; la segunda lectura de la vista completa es el precio de HD-02); `inspect` 3,7 s | Local, 3 ejecuciones |

El resultado de CI sobre el SHA final se consulta en el PR #22; esta remediación no declara cumplido nada que CI no haya confirmado.
