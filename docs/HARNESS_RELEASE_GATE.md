# SYNCODE · Release gate de integridad de evidencias

| Decisión | Veredicto | Fundamento |
| --- | --- | --- |
| Integridad del núcleo | **GO** | El esquema 3 liga el commit y el resto de las entradas declaradas. Los cinco P1 previos pasan sus regresiones. Los esquemas 1 y 2 quedan obsoletos aun con firma válida. |
| Preparación para fusión | **GO condicionado** | RV-02 conserva dos rutas de fallo de propiedad fuera de la garantía publicada. Se reprodujeron con operaciones benignas. El cierre necesario se limita al manejo de la intención al fallar una transacción. La E2E nativa de hooks corresponde al propietario y se evalúa por separado. |

No encontré un P0 o P1 abierto en el delta. No se requiere otra iteración de remediación del **binding de evidencias** dentro del alcance auditado. Sí queda una corrección puntual de ciclo de vida antes de recomendar la fusión.

## Línea base

- PR #22 abierto, fuera de borrador. Head local y remoto `0a429b515ee98bd496df9bde19cf0cb5139dcb49`. Base `main` en `6459a0159e1e115ca483d1d4929a2955948af1fb`. [PR #22](https://github.com/AlejandroHau02/SYNCODE/pull/22)
- Delta respecto a `2e707b1e5c17619827d171e713f513fb14f33f69`: 16 archivos, +1110/−129 líneas. Se revisaron `0dbc413`, `e567a8b` y sus contratos y pruebas directos. `git diff --check` pasó. Se preservó el checkout anidado `ai-engineering-hub/`, ya existente y sin seguimiento.
- Revisión de [revalidación anterior](HARNESS_HARDENING_REVALIDATION.md), [resultado de remediación](HARNESS_HARDENING_RESULT.md), [progreso](HARNESS_PROGRESS.md) y [ADR-0011](ADR-0011.md). Los ensayos locales usaron `git archive` del SHA final, un repositorio sintético y homes aislados en Windows con Python 3.12.14 y Git 2.55. Los checks nativos de agentes y la licencia quedan fuera de esta revalidación.

## Integridad de evidencia

1. **Inventario y procedencia.** El inventario captura el commit antes de listar los archivos. La comparación de reglas y las supresiones del escáner consultan ese commit explícito. La invocación deshabilita los objetos de reemplazo y la descarga bajo demanda en versiones de Git que admiten la opción. Las reglas sin procedencia suficiente degradan la cobertura. El descriptor incluye política, backend, commit, cobertura, problemas y huella de las reglas aceptadas. [Inventario](../scripts/harness_checks.py#L441) · [Objetos Git](../scripts/harness_checks.py#L278) · [Supresiones](../scripts/harness_checks.py#L729)
2. **Bytes y checks.** El snapshot registra rutas, hashes, enlaces y bit ejecutable en POSIX. Los lectores de validadores comprueban correspondencia con el snapshot. El cierre recalcula la vista, configuración, catálogo, inventario y ejecución prevista. Una diferencia observada produce `incomplete` con vista inconsistente. La evidencia conserva el vínculo de la vista inicial. [Snapshot](../scripts/harness_checks.py#L547) · [Verificación](../scripts/harness_runtime.py#L479)
3. **Firma, identidad y gate.** La firma cubre el documento completo. El gate compara proyecto, versión, configuración, registro, harnesses, descriptor, Python mayor.menor, digest de comandos resueltos y huella/completitud/consistencia del contenido. Un cambio de commit invalida la evidencia aun con los mismos bytes. El cambio de algoritmo se publica con esquema 3. Los esquemas 1 y 2, incluso válidos y con resultado guardado `accepted`, devuelven `stale`. [Binding](../scripts/harness_runtime.py#L432) · [Lector y gate](../scripts/harness_evidence.py#L244) · [Regresión de esquemas antiguos](../tests/test_harness_binding.py#L161)
4. **Comprobación CLI adicional.** Registré con `verify --no-commands` evidencia de esquema 3 en un Git sintético con un README y sin comandos declarados. El gate devolvió `rejected` vigente. Hice un commit vacío, verifiqué que el SHA-256 de los bytes de README no cambió y el gate devolvió `stale` con motivo de HEAD. La regresión de RV-01 usa Git real y cubre también el caso de una supresión y el paso de `accepted` a `stale`. Pasaron el cambio de HEAD durante `verify`, la consulta al commit fijado, la prueba de objetos reemplazados y la revalidación posterior admitida. [Regresiones de procedencia](../tests/test_harness_binding.py#L57)

### Cinco P1 previos

| Caso | Resultado local sobre `0a429b5` |
| --- | --- |
| HD-01 · Exclusiones de Git sin commit | Pasó la prueba de regla autoignorada y su resultado de cobertura incompleta. También pasaron reglas modificadas, anidadas y controles positivos de reglas comprometidas. [Pruebas](../tests/test_harness_integrity.py#L50) |
| HD-02 · Vista que cambia durante la validación | Pasaron la lectura distinta del snapshot, la restauración detectada, el cambio de configuración y el gate obsoleto para una vista incoherente. [Pruebas](../tests/test_harness_integrity.py#L263) |
| P1 posterior · JSON profundamente anidado | Pasó para evidencia y configuración. Se comprobó el código de salida del handler. [Prueba](../tests/test_harness_evidence.py#L210) |
| P1 posterior · Regla ausente con `skip-worktree` | Pasó la comparación del objeto del índice con el commit fijado. [Prueba](../tests/test_harness_integrity.py#L65) |
| RV-01 · Procedencia de supresiones | Pasaron las cinco pruebas de procedencia. El gate invalida al cambiar la fuente de autorización representada por el commit. [Pruebas](../tests/test_harness_binding.py#L57) |

## Revalidación de RV-02 a RV-05 y `e567a8b`

| Punto | Evidencia y estado |
| --- | --- |
| RV-02 · Propiedad, respaldo y preservación | Las regresiones pasan para respaldo externo, CRLF y archivo de blancos, recuperación tras interrupción y fallo en la publicación después del commit. En condiciones de éxito, `after_commit` ejecuta borrados y publica propiedad bajo el lock. Las rutas de error adicionales de RG-01 conservan una brecha. [Pruebas](../tests/test_harness_lifecycle.py#L188) |
| RV-03 · Drenaje y plazo | Drenaje sobre el descriptor con sondeo y cancelación, conservando una cola acotada. Pasaron cancelación con pipe abierto, retención, redacción, timeout y limpieza Windows. El job Ubuntu del SHA final ejecutó el caso de escritor fuera del grupo y pasó. [Drenaje](../scripts/harness_checks.py#L1071) · [Pruebas](../tests/test_harness_process.py#L121) |
| RV-04 · Ejecutable aprobado | El CLI resuelve una vez antes de comprobar confianza. El runtime usa esa resolución para el digest y para el lanzamiento. Pasaron los casos de cambio de resolución, runner sin segunda búsqueda y ejecutable aprobado que desaparece. [CLI](../scripts/syncode.py#L127) · [Pruebas](../tests/test_harness_binding.py#L201) |
| RV-05 · Solo objetos locales | La regresión con un clon parcial local confirmó que un blob faltante no se descargó ni autorizó la supresión. Se inspeccionó el comportamiento de compatibilidad anterior a Git 2.44. Véase el alcance residual de esa comprobación. [Guardia](../scripts/harness_checks.py#L429) · [Prueba](../tests/test_harness_binding.py#L251) |
| `e567a8b` · Fidelidad de Python | `python.syntax` compila los bytes ligados al snapshot. Pasaron UTF-8 inválido, BOM y cookie de codificación. [Código](../scripts/harness_checks.py#L909) · [Pruebas](../tests/test_harness_binding.py#L173) |
| `e567a8b` · Bit ejecutable | El token incluye ejecución en POSIX y forma parte de la huella de esquema 3. Windows lo omite por diseño. El caso pasó en el job Ubuntu del SHA final. [Código](../scripts/harness_checks.py#L573) · [Prueba](../tests/test_harness_binding.py#L192) |
| `e567a8b` · Propiedad concurrente y plan puro | Pasaron la relectura al entrar al lock y la vista previa que rechaza una intención pendiente sin reconciliarla. La ruta de limpieza tras un fallo usa otro recorrido, RG-01. La docstring del gate concuerda con el vínculo de HEAD. [Código](../scripts/harness_project.py#L403) · [Pruebas](../tests/test_harness_lifecycle.py#L267) |

## RG-01 · P2 confirmado · Intención de propiedad descartada después de liberar el lock

Se observan dos efectos del mismo manejo de error. La transacción devuelve o propaga el error una vez liberado su lock. Si el informe dice `not-started` o `rolled-back`, el `except` publica la copia anterior de la propiedad sin lock ni comparación con la intención que existe en ese momento. En un lote que solo elimina un archivo ya vacío, el callback puede haberlo borrado mientras el informe sigue siendo `not-started`, porque no hubo un lote de escrituras que estableciera `committed`. [Limpieza tras el error](../scripts/harness_project.py#L476) · [Transacción y callback de lote vacío](../scripts/transaction.py#L632)

**Reproducción 1, ejecución intercalada.** En un proyecto y home temporales, la operación A aplica solo Codex. Un doble de `write_with_backup` devuelve un `OSError` inocuo antes de escribir AGENTS. Se deja que la transacción real de A complete su rollback y libere el lock. En el punto entre ese retorno con error y el manejador exterior de A, se ejecuta una aplicación normal B de Claude. B devuelve `applied` y registra `["CLAUDE.md"]`. Se devuelve entonces el error original a A. El registro queda en `[]`, aunque CLAUDE existe. Un Uninstall posterior quitó el bloque y conservó un archivo vacío que SYNCODE había creado. El orden se controló con un doble sobre la llamada a `apply_planned_transaction` que ejecutó el motor real. [Registro antes de aplicar](../scripts/harness_project.py#L442) · [Manejador que sobrescribe](../scripts/harness_project.py#L476)

**Reproducción 2, lote de solo borrados.** En otro fixture, una aplicación crea AGENTS. El propietario lo deja vacío y ejecuta Uninstall. El plan tiene cero cambios de contenido y un borrado. Inyecté un `OSError` solo al publicar el estado final de propiedad, después del borrado. El archivo desapareció, la intención quedó eliminada y el registro conservó `["AGENTS.md"]`. `recover` devolvió `None`. Creé luego un AGENTS propio de cuatro bytes de espacios, tabulador y CRLF. El siguiente Uninstall lo volvió a eliminar al considerar propia la ruta. Todo se ejecutó en un fixture aislado. [Borrado verificado](../scripts/harness_project.py#L130) · [Callback y recuperación](../scripts/harness_project.py#L466)

**Criterio de cierre.** Mantener la intención durable hasta concluir bajo el lock, o limpiar exclusivamente la intención propia mediante una comparación bajo ese mismo lock. Considerar el progreso del callback también en los lotes de solo borrado. Una operación fallida no debe alterar la propiedad publicada por otra ni perder su capacidad de recuperación después de eliminar un archivo. Añadir las dos regresiones dirigidas. Es P2 por sus precondiciones de fallo más concurrencia o lote especial. Condiciona la fusión porque contradice la garantía de desinstalar únicamente archivos propios. El efecto observado no altera el binding ni el gate de evidencias.

## Riesgos residuales y alcance

- El runtime liga el commit, los bytes cubiertos, la configuración y las rutas resueltas. Sigue siendo responsabilidad del propietario la identidad binaria y el entorno real de herramientas, scripts y dependencias. HMAC protege frente a quien carece de la clave local. Los procesos con los privilegios del titular y la restauración invisible entre observaciones quedan fuera del modelo declarado. [ADR](ADR-0011.md#contrato-de-identidad-de-la-evidencia)
- La supervisión POSIX abarca el grupo. Una sesión separada conserva el alcance residual descrito. El lector cancelable y su error explícito cuando se retiene el pipe se comprobaron en Ubuntu. [ADR](ADR-0011.md#contratos-de-ejecución)
- Para RV-05, la garantía dinámica se verificó con Git 2.55 y objetos de un promisor local. La rama de Git anterior a 2.44 se revisó por código: el corte evita las consultas posteriores de procedencia, pero `git_head` se ejecuta antes de verificar la versión y el listado sigue dependiendo de Git. Queda sin comprobar la operación completamente local con un binario antiguo y un clon parcial atípico con objetos faltantes usados por esas primeras operaciones. No se afirma que se haya producido una descarga en ese caso. [Git](https://git-scm.com/docs/git) · [Clones parciales](https://git-scm.com/docs/partial-clone)
- Un commit nuevo, un Python mayor.menor diferente o un PATH que selecciona otra ruta obligan a volver a verificar. Es el comportamiento deliberado del vínculo, también cuando la sesión y el hook usan entornos distintos. Las sesiones nativas autenticadas siguen a cargo del propietario. [Procedimiento nativo](HARNESS_AGENTS.md#pendiente-y-procedimiento-manual)

## Pruebas ejecutadas y CI

| Comprobación | Resultado |
| --- | --- |
| L1 local | Lock `65e9b4ebebd8`. Cinco checks integrados obligatorios en `passed`, 60 Python compilados. TOML orientativo omitido por ausencia de archivo y dos comandos de proyecto bloqueados a propósito. Resultado `incomplete` esperado. |
| Pruebas dirigidas | 147 casos en 7 módulos: binding (16), inventario/vista (34), evidencia (24), ciclo de vida (24), procesos (9), seguridad (18) y motor de transacciones (22). Pasaron 144, sin errores ni fallos. Se omitieron dos casos POSIX y un symlink por privilegios en Windows. |
| Comprobaciones independientes | CLI de evidencia y HEAD, intercalado de dos aplicaciones tras un fallo y recuperación de un lote de solo borrados. Resultados descritos arriba. |
| CI pull_request Windows | 487 casos, 3 omitidos, self-hosting `accepted` con siete obligatorios y gate `accepted`. Checkout `d0d853d`, ref de merge de este head sobre `6459a01`. [Job Windows](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49609295784/job/152773875328) |
| CI pull_request Ubuntu | 487 casos, 9 omitidos, self-hosting y gate `accepted`. Mismo ref de merge. El bit ejecutable y el drenaje con escritor fuera del grupo se ejecutaron. [Job Ubuntu](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49609295784/job/152773875331) |
| CI pull_request Desktop | Smoke, pruebas Rust, compilación Tauri/NSIS y ZIP portable exitosos. [Job Desktop](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49609295784/job/152773874626) |
| CI push | Los tres jobs pasaron sobre el SHA exacto `0a429b515ee98bd496df9bde19cf0cb5139dcb49`. [Run de push](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49609279514) |

La suite completa se acreditó por los logs de CI. En local se mantuvo el alcance dirigido. No se aprobó de forma persistente ningún comando del checkout. Los casos de autorización incluidos en las pruebas usan sus fixtures y almacenes aislados.

El cierre de fusión requiere resolver RG-01 con las dos regresiones y verificar la CI del head resultante. Esta condición queda acotada al ciclo de vida y no reabre el cierre de integridad del esquema 3.
