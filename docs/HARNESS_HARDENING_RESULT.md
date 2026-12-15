# SYNCODE-01-HARDENING · Resultado de la remediación

> **Estado actual:** ver la sección [Cierre de RG-01](#cierre-de-rg-01-intención-de-propiedad-tras-un-fallo), que corrige el único hallazgo del [release gate independiente](HARNESS_RELEASE_GATE.md) sobre `0a429b5`. Antes de ella, la sección [Cierre de integridad de evidencias](#cierre-de-integridad-de-evidencias-revalidación-rv-01rv-05) corrige la [revalidación](HARNESS_HARDENING_REVALIDATION.md) sobre `2e707b1`.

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

- ~~`HEAD` es informativo~~ — **sustituida** en el cierre de integridad: `HEAD` queda ligado (ver abajo, RV-01).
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
| Suite Python completa (L3) | 462 OK, 9 omitidas (symlinks sin privilegio en Windows); 389 OK en `61c7c8a`, la última medición registrada antes de la auditoría | Local, Windows 11, Python 3.12, sobre `4b1879b` |
| Lock del registro | `65e9b4ebebd8` vigente; diff de manifiestos revisado (solo versiones, descripciones y el parámetro retirado `maxFileBytes`) | Local |
| L1 self-hosting sin comandos | Todos los integrados `passed` salvo `python.pyproject` `skipped` (orientativo, sin `pyproject.toml`); comandos `blocked` a propósito; inventario completo (168 archivos, git) | Local |
| Self-hosting con comandos aprobados (L4) | En CI (home efímero, aprobación del job como propietario). En local no se aprobaron comandos: AGENTS.md lo reserva al usuario | CI del PR #22 |
| Rust/Desktop | En CI (`cargo test` local falla por el entorno de la sesión, sin eludirlo) | CI del PR #22 |
| Pruebas adversariales | P1 reproducidos antes/después; 8 hallazgos de la revisión reproducidos y cubiertos | Arriba |
| Compatibilidad | Windows probado localmente (Job Object, junctions, CRLF); POSIX (grupos de procesos, `/proc`) cubierto por CI Ubuntu | CI |
| Matriz global | 7/7 fixtures sin escrituras ni comandos | Arriba |
| Coste | `verify --no-commands` sobre SYNCODE: 3,0 s (antes 1,6–1,9 s; la segunda lectura de la vista completa es el precio de HD-02); `inspect` 3,7 s | Local, 3 ejecuciones |

El resultado de CI sobre el SHA final se consulta en el PR #22; esta remediación no declara cumplido nada que CI no haya confirmado.

## Cierre de integridad de evidencias (revalidación RV-01..RV-05)

La [revalidación de Codex](HARNESS_HARDENING_REVALIDATION.md) sobre `2e707b1` emitió **NO-GO** por RV-01. Su documento se preservó en un commit propio (`0257750`). Correcciones: `0dbc413`.

### Causa raíz

El contrato anterior ligaba el contenido, pero no todas las **entradas de decisión** de los validadores. La supresión de secretos y la procedencia de las reglas se decidían contra `HEAD`, que era informativo. Además, la versión del intérprete y el ejecutable resuelto de los comandos influían en los resultados sin estar ligados. El gate comparaba una lista fija de claves, de modo que una entrada nueva podía quedar sin comparar.

### Invariante establecida

Una evidencia solo permanece vigente mientras siguen valiendo todas las condiciones relevantes bajo las que se obtuvo. Si una cambia durante la validación, no hay `accepted`. Si cambia después, el gate devuelve `stale`. La clasificación completa de las entradas (ligadas, comprobadas y fuera del modelo) está en [ADR-0011, Contrato de identidad de la evidencia](ADR-0011.md#contrato-de-identidad-de-la-evidencia).

### Decisiones técnicas

- **Ligar `HEAD` directamente**, en lugar de vincular de forma selectiva los objetos de procedencia. Se evaluaron las dos opciones. Ligar `HEAD` cierra toda la clase con un solo campo y es fácil de verificar; el precio es volver a verificar tras cada commit. Se prioriza la integridad del gate.
- **Commit fijado:** `HEAD` se resuelve una vez por inventario. Toda consulta de objetos usa ese oid, nunca la referencia simbólica, y la comparación final detecta un `HEAD` que se movió durante la ejecución.
- **Objetos tal como están almacenados:** `GIT_NO_REPLACE_OBJECTS`, sin `lazy fetch` (`GIT_NO_LAZY_FETCH`). Con Git < 2.44, un clon parcial no consulta objetos y el inventario queda incompleto.
- **Comparación completa:** el gate y el final de `verify` comparan todos los campos del binding. Evidencia de esquema 3; las de esquemas 1 y 2 son `stale`.
- **Una sola resolución de comandos:** se aprueba, se liga y se ejecuta la misma resolución.
- Sin subsistemas nuevos: los cambios están en las funciones existentes de inventario, binding, gate, runner y ciclo de vida.

### Estado por hallazgo

| Id | Severidad | Reproducción sobre `2e707b1` | Corrección | Regresión |
| --- | --- | --- | --- | --- |
| RV-01 | P1 | Script independiente. Con una supresión commiteada, `verify` dio `accepted` y el gate `accepted`. Tras `git reset --soft` sin tocar el árbol, el gate siguió **`accepted`** mientras un `verify` nuevo daba `rejected`. Con el código corregido, el gate da `stale` | `HEAD` fijado y ligado; comparación completa; esquema 3 | `SuppressionProvenanceTests` (5): cambio de `HEAD` sin cambiar el árbol, `HEAD` que se mueve durante la validación, consultas al commit fijado, *replace refs* y revalidación legítima. `test_head_is_bound_and_a_new_commit_needs_reverification` |
| RV-01, entradas relacionadas | P1 (misma clase) | Por inspección | Intérprete y ejecutables resueltos ligados; cualquier campo comparado | `BoundInputsTests` (4): intérprete, ejecutable resuelto, campo nuevo y esquemas 1 y 2 |
| RV-02 | P2 | Fallo inyectado en el registro de propiedad tras el commit: `AGENTS.md` creado, sin journal, `recover` → `None` y registro ausente. Además, un `AGENTS.md` de 6 bytes en blanco con CRLF quedaba en **0 bytes**. Con el código corregido: `recover` → `ownership-completed`, registro `['AGENTS.md']` y los blancos se conservan byte a byte | Intención durable antes del lote; eliminaciones y registro final bajo el mismo bloqueo tras el commit (`after_commit`); reconciliación por bytes en `recover`; `strip_block` conserva los blancos | `OwnershipRecoveryTests` (4), `BlankPreservationTests` |
| RV-03 | P2 | Por inspección (la revalidación tampoco lo midió en POSIX) | Drenaje sobre el descriptor sin bloquear (`select` / `PeekNamedPipe`) y cancelable en un intervalo de sondeo. No se cierra el flujo con un lector bloqueado. Alcance POSIX por grupo documentado | `DrainCancellationTests` (2; la de sesión escapada solo corre en POSIX, es decir, en CI Ubuntu) |
| RV-04 | P2 | Por inspección | `cmd_verify` resuelve una vez. `trust_status`, `binding` y `run_command(executable=…)` usan esa resolución; un ejecutable aprobado que ya no existe da `error`, sin recurrir a otro | `ApprovedResolutionTests` (3) |
| RV-05 | P2 | Control positivo: sin `GIT_NO_LAZY_FETCH`, la prueba con un clon parcial local (`file://`, `--filter=blob:none`) descarga el blob ausente | Sin `lazy fetch` ni objetos de reemplazo; Git < 2.44 en un clon parcial: no consulta objetos e inventario incompleto | `PartialCloneTests` y control de mutación. El control de *replace refs* también falla sin la protección |

Las pruebas son adversariales y tienen controles: al quitar `GIT_NO_REPLACE_OBJECTS` o `GIT_NO_LAZY_FETCH` del código, las pruebas correspondientes fallan.

### Revisión transversal independiente del cierre

Un revisor de solo lectura buscó otras entradas de la misma clase en todos los validadores, el gate y el ciclo de vida. No encontró ninguna entrada sin ligar o sin comparar que permitiera un `accepted` falso. Encontró lo siguiente:

| Hallazgo | Severidad | Reproducción | Corrección | Regresión |
| --- | --- | --- | --- | --- |
| `python.syntax` decodificaba con reemplazo: un `.py` con UTF-8 inválido, que CPython rechaza, daba `passed` (check obligatorio). Además, un `.py` con BOM, que CPython acepta, daba `failed` | P2 | Script: `bad.py` (`\xff`) aceptado y `bom.py` rechazado; tras la corrección, al revés | Se compilan los bytes exactos ligados a la instantánea (`Context.data`) | `ValidatorFidelityTests` (3) |
| Ejecuciones concurrentes de `project` podían sobrescribir la propiedad registrada por otra | P3 | Prueba: con la condición desactivada, falla | El registro se vuelve a leer bajo el bloqueo; si cambió, `stale-plan` sin escribir nada | `ConcurrentOwnershipTests` (2) |
| `project plan` completaba una operación pendiente, es decir, una vista previa modificaba archivos | P3 | Por traza | Una vista previa con operación pendiente responde `transaction-pending`; solo `apply` o `recover` reconcilian | `test_plan_never_finishes_a_pending_operation` |
| El bit de ejecución no formaba parte de la huella | P3 | Por traza | En POSIX forma parte del token (algoritmo `sha256-path-content-mode-v3`) | `test_executable_bit_is_bound` (solo POSIX) |
| Docstring del gate que aún decía «HEAD is informative» | P3 | — | Corregido | — |
| Un hook `Stop` ejecutado con otro intérprete o PATH que la sesión del agente vería `stale` de forma persistente | P2 (posible; falla cerrado) | Por traza | Sin cambio de código. Es la consecuencia correcta de ligar el intérprete y los ejecutables. El mensaje del hook ya nombra la entrada que difiere y el comando exacto (con el intérprete del hook) que la resuelve | Documentado como riesgo residual |

### Los cinco P1 siguen corregidos

| P1 | Comprobación tras el cierre |
| --- | --- |
| HD-01 (reglas sin commit) | Script original: `incomplete`, gate `stale`; `RuleProvenanceTests` |
| HD-02 (vista validada) | Script original (HD-02 y HD-02b): `incomplete`, gate `stale`; `ViewIdentityTests` |
| JSON muy anidado | `test_deeply_nested_json_blocks_instead_of_crashing_open` |
| `.gitignore` *skip-worktree* | `test_skip_worktree_rule_staged_but_missing_on_disk_is_untrusted` |
| RV-01 | Script de reproducción: gate `stale`; `SuppressionProvenanceTests` |

### Validación

| Comprobación | Resultado |
| --- | --- |
| Reproducciones antes/después (RV-01, RV-02 ×2, `python.syntax`) | Fallan sobre `2e707b1` y quedan corregidas |
| Controles de mutación (`GIT_NO_REPLACE_OBJECTS`, `GIT_NO_LAZY_FETCH`, relectura de propiedad bajo el bloqueo) | Al quitar cada protección, su prueba falla |
| Scripts originales de HD-01/HD-02 sobre el código final | `incomplete`, gate `stale` |
| L1 local (`harness lock --check`, `verify --no-commands --no-record`) | Lock vigente; validadores integrados correctos; `incomplete` solo por comandos `blocked` (esperado) |
| Suite local (Windows 11, Python 3.12) | 487 pruebas OK, 11 omitidas (enlaces simbólicos y pruebas POSIX) |
| CI sobre `87a14d32032345180a365d2c4b1f1f794616880b` (push y pull_request) | Ubuntu: 487 OK, 9 omitidas (incluye las pruebas POSIX nuevas), self-hosting `accepted`. Windows: 487 OK, 3 omitidas, self-hosting `accepted`. Desktop (Tauri + Python embebido): correcto |
| Commit posterior (solo este documento) | Su propia CI se indica en el PR |

No se debilitó ninguna prueba. Dos pruebas se adaptaron al nuevo diseño:

- `test_head_is_informative_not_part_of_validity` afirmaba el diseño inseguro. Se sustituyó por `test_head_is_bound_and_a_new_commit_needs_reverification`.
- La prueba de retención de salida mide ahora en `os.read`, que es el nuevo punto de lectura. Sus aserciones no cambian.

### Veredicto

No queda ningún P0 ni P1 confirmado. **GO condicionado** para la fusión, con estas condiciones:

1. Una revalidación independiente de este cierre (recomendada: el veredicto NO-GO anterior lo emitió un revisor externo).
2. La E2E nativa de los hooks con perfiles autenticados por su propietario, que sigue pendiente.

La decisión de fusión corresponde al propietario.

### Riesgos residuales

| Riesgo | Clase |
| --- | --- |
| Hooks endurecidos sin ejecución nativa autenticada (ambos agentes) | Verificación pendiente del propietario ([procedimiento](HARNESS_AGENTS.md#pendiente-y-procedimiento-manual)) |
| Bytes de ejecutables, dependencias y entorno de los comandos | Fuera del modelo, declarado |
| Proceso del mismo usuario que lea la clave HMAC o restaure bytes y fechas | Fuera del modelo, declarado |
| POSIX: un descendiente con sesión propia (`setsid`) no se detiene; si mantiene el pipe, el resultado es `error` | Declarado |
| Cada commit deja la evidencia `stale` | Consecuencia deliberada |
| Un hook con otro intérprete o PATH que la sesión ve `stale` hasta verificar con el comando que indica | Consecuencia deliberada; falla cerrado |
| Un archivo sin salto de línea final conserva el que se añadió | Declarado |

## Cierre de RG-01 (intención de propiedad tras un fallo)

El [release gate de Codex](HARNESS_RELEASE_GATE.md) sobre `0a429b5` dio **GO** a la integridad del núcleo y **GO condicionado** a la fusión, con un único hallazgo abierto: RG-01, P2. El documento se preservó en un commit propio (`a101f3c`). Corrección: `88fa69f`. El alcance se limita al ciclo de vida de proyecto; no cambia el sistema de evidencias ni el motor transaccional.

### Causa raíz

Dos defectos del mismo manejador de error en `harness_project.run`:

1. **Escritura fuera del bloqueo y sin comparar.** Tras un lote fallido, el manejador publicaba la propiedad leída al inicio de la operación. Lo hacía después de que la transacción liberara su bloqueo y sin comprobar que el registro siguiera conteniendo su propia intención. Otra operación que registrara propiedad entretanto quedaba sobrescrita.
2. **Progreso del lote de solo borrados.** En un lote sin escrituras, el informe de la transacción sigue en `not-started` aunque el paso posterior al commit ya haya borrado archivos. El manejador lo trataba como «nada cambió» y descartaba la intención, mientras el registro seguía reclamando la ruta. `recover` no encontraba nada y la siguiente desinstalación borraba un archivo recreado por el usuario.

### Corrección

Usa el mecanismo transaccional existente: el bloqueo del proyecto y la intención durable del registro.

| Invariante | Cómo se cumple |
| --- | --- |
| Una operación no sobrescribe la intención pendiente de otra | Una operación fallida retira su intención solo bajo el bloqueo del proyecto y solo si el registro contiene exactamente esa intención; si no, la deja para `project recover` |
| Una nueva operación no continúa sobre una intención pendiente | `plan`, `apply` y `uninstall` responden `transaction-pending` mientras haya una intención; solo `project recover` la resuelve |
| La planificación no tiene efectos secundarios | Con una intención pendiente, `plan` se rechaza sin tocar archivos ni registro |
| La propiedad es coherente tras una interrupción | Desde que empieza el paso posterior al commit, la intención se conserva (`recovery-required`) aunque el lote no tuviera escrituras |
| La recuperación es idempotente | Una segunda llamada a `recover` devuelve `no-pending-transaction` |
| La desinstalación no elimina un archivo recreado por el usuario | La recuperación nunca borra |
| Con propiedad ambigua, se conserva el archivo y se informa del conflicto | Un archivo cuya eliminación estaba prevista y sigue presente se conserva, deja de reclamarse y se informa en `kept` (`KEEP` en texto), **aunque sus bytes coincidan** con los que SYNCODE iba a eliminar |

Cambio de contrato: `project recover` añade `kept[]` y `lifecycle.recover` devuelve `(outcome, kept)`. Además, `apply` y `uninstall` ya no completan automáticamente una intención pendiente: piden `project recover`.

### Reproducciones antes/después

Script independiente con homes y proyectos temporales:

| Caso | `0a429b5` | Corregido |
| --- | --- | --- |
| 1. A falla y hace rollback; B aplica entre el retorno de la transacción de A y su manejador | B `applied`; registro `[]` con `CLAUDE.md` presente (**propiedad perdida**) | B `transaction-pending`; A retira solo su intención; el reintento de B da `applied` con registro `["CLAUDE.md"]` |
| 2. Desinstalación de solo borrados; falla la publicación final tras el borrado | Intención descartada, registro `["AGENTS.md"]`, `recover` → `None`; el `AGENTS.md` del usuario (4 bytes de blancos) **se borró** en la siguiente desinstalación | `recovery-required` con la intención conservada; `recover` → `ownership-completed`; el archivo del usuario se conserva |

### Regresiones

`FailedIntentTests` (8) en `tests/test_harness_lifecycle.py`:

- operación en la ventana tras el fallo de otra: se rechaza y luego aplica correctamente (caso 1)
- `recover` y una aplicación en la ventana: la propiedad publicada se conserva y la desinstalación posterior sigue eliminando el archivo propio
- otra operación deja su propia intención en la ventana: el manejador fallido no la descarta
- no se puede tomar el bloqueo para retirar la intención: queda pendiente y `recover` hace rollback (idempotente)
- lote de solo borrados (caso 2): conserva la intención, `status` → `pending-recovery`, `recover` completa y es idempotente, y el archivo del usuario se conserva
- archivo recreado con **los mismos bytes** antes de `recover`: se conserva y se informa en `kept`
- desinstalación interrumpida antes de borrar: la recuperación no borra
- `plan`, `apply` y `uninstall` sobre una intención pendiente: `transaction-pending`, sin cambios

**Controles de mutación.** Cada una de estas mutaciones hace fallar al menos una prueba:

- quitar la comparación de la intención
- retirarla sin bloqueo
- ignorar el progreso del lote de solo borrados
- hacer que la recuperación borre

### Validación

| Comprobación | Resultado |
| --- | --- |
| Reproducciones antes/después | Ver la tabla anterior |
| Ciclo de vida, proyecto y transacciones | 72 pruebas OK (2 omitidas) más las nuevas |
| L1 local | Lock vigente; validadores integrados correctos; `incomplete` solo por comandos `blocked` (esperado) |
| Suite local (Windows 11, Python 3.12) | 495 pruebas OK, 11 omitidas |
| CI sobre `5368aced51379888471e458f2f95e3d6874fa1f9` (push y pull_request) | Ubuntu: 495 OK, 9 omitidas. Windows: 495 OK, 3 omitidas. Las 8 `FailedIntentTests` pasan en ambos. Self-hosting `ACCEPTED` (7 checks obligatorios) y gate `ACCEPTED` en ambos. Desktop correcto |
| Commit posterior (solo este documento) | Su propia CI se indica en el PR |

No se modificaron pruebas existentes ni se debilitó ningún control.

### Veredicto

RG-01 está cerrado y no queda ningún P0, P1 ni P2 abierto. El release gate ya había dado GO a la integridad del núcleo.

**GO** para la fusión en cuanto a código. Queda pendiente, a cargo del propietario, la E2E nativa de los hooks con perfiles autenticados, que se evalúa por separado. La decisión de fusión corresponde al propietario.
