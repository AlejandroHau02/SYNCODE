# SYNCODE-01-HARDENING · Revalidación final independiente

**Veredicto para fusionar el PR #22: NO-GO.** El delta corrige las rutas específicas que motivaron los cuatro P1 anteriores. La revalidación encontró un P1 en la procedencia que decide las supresiones del escáner bloqueado. Esa entrada de política no está ligada a la evidencia vigente (RV-01). Basta corregir y verificar esa frontera, resolver los defectos concretos de transacción y de supervisión señalados abajo, y cerrar la verificación nativa según el alcance publicado.

## Alcance y línea base

| Dato | Confirmación |
| --- | --- |
| Repositorio y PR | `AlejandroHau02/SYNCODE`, PR #22 abierto, fuera de borrador al consultar GitHub |
| SHA originalmente auditado | `e53cacfa89cc636f09ed5cb67af5bd392d98aa6c` |
| SHA revalidado y head de GitHub | `2e707b1e5c17619827d171e713f513fb14f33f69` |
| Base y rama | `main` en `6459a0159e1e115ca483d1d4929a2955948af1fb`, rama `feat/syncode-harness-foundation` |
| Delta | 36 archivos, +3290/−479 líneas. Se revisaron los cambios de inventario, vista, ejecución, evidencia, ciclo de vida, adaptadores, contratos y sus pruebas. `git diff --check` pasó. |
| Entorno | Windows, Python 3.12.14 y Git 2.55.0.windows.5. Copia del árbol extraída con `git archive` del SHA final y registrada en un repositorio temporal para ensayar funcionalidades Git. Homes de prueba separados del checkout de trabajo. |
| Estado local | La rama coincidía con el SHA final y solo aparecía `ai-engineering-hub/` como checkout anidado preexistente sin seguimiento. Se preservó. |

Se contrastaron [auditoría](HARNESS_HARDENING_AUDIT.md), [mandato](HARNESS_HARDENING_PLAN.md), [resultado de la remediación](HARNESS_HARDENING_RESULT.md), [registro](HARNESS_PROGRESS.md), [agentes](HARNESS_AGENTS.md) y [ADR-0011](ADR-0011.md) con el código del SHA final. El relato de reproducciones históricas se trató como antecedente. La evidencia independiente de esta ronda procede de ejecutar las regresiones defensivas del commit, probar flujos funcionales con datos inertes y revisar las rutas de seguridad. [PR #22](https://github.com/AlejandroHau02/SYNCODE/pull/22)

## Estado individual de los hallazgos

| ID | Estado revalidado | Evidencia |
| --- | --- | --- |
| HD-01 · Exclusiones Git | Corregidos los casos originales. Queda el riesgo adyacente de RV-01 sobre qué se considera un objeto de `HEAD`. | La suite compara reglas presentes con objetos Git y reglas ausentes con el índice. Pasaron los casos de reglas nuevas, modificadas, autoignoradas, anidadas, CRLF y exclusiones locales. La procedencia indeterminada deja el inventario incompleto. [Inventario](../scripts/harness_checks.py#L311) · [Regresiones](../tests/test_harness_integrity.py#L50) |
| HD-02 · Vista validada | Corregido para contenido y configuración. La garantía completa sigue abierta por RV-01. | Pasaron vista estable, lectura distinta del snapshot, restauración de contenido detectada, cambio de configuración, alta de archivo, evidencia de esquema 1 y salida a `stale` para vistas inconsistentes. [Runtime](../scripts/harness_runtime.py#L466) · [Regresiones](../tests/test_harness_integrity.py#L263) |
| P1 posterior · JSON profundamente anidado | Corregido en el handler. Integración nativa pendiente. | La prueba existente pasó para evidencia y configuración profundas. Los lectores clasifican el error de parseo. Stop devuelve 2 si no puede resolver el gate; la carga nativa tiene las condiciones de HD-06. [Regresión](../tests/test_harness_evidence.py#L210) · [Stop](../scripts/syncode.py#L362) |
| P1 posterior · Regla ausente con `skip-worktree` | Corregido en el caso registrado. | La regresión usa Git real. El inventario compara el objeto del índice de la regla ausente con la referencia de `HEAD` y conserva un problema si difieren. [Regresión](../tests/test_harness_integrity.py#L65) · [Reglas](../scripts/harness_checks.py#L330) |
| HD-03 · Volumen y redacción | Corregido para retención de salida. | Drenaje concurrente con 64 KiB de cola para stdout/stderr combinados, sin spool temporal del runtime. Pasaron medición durante el comando, recorte y redacción del conjunto de patrones reconocidos. La redacción heurística queda acotada al texto retenido. [Drenaje](../scripts/harness_checks.py#L1018) · [Regresión](../tests/test_harness_process.py#L126) |
| HD-04 · Procesos | Corregido para los árboles cubiertos por las pruebas. Abierto para el límite de limpieza de RV-03. | El Job Object se asigna antes de reanudar el proceso Windows. Pasaron timeout, limpieza tras salida exitosa, fallo de asignación y comprobación de directorio liberado. Ubuntu pasó los tests del grupo POSIX. [Supervisor](../scripts/harness_checks.py#L1110) · [Regresiones](../tests/test_harness_process.py#L78) |
| HD-05 · Aprobaciones | Corregidos digest ordenado, almacenamiento y revocación. Queda RV-04 entre la revisión y el lanzamiento. | Pasaron orden, resolución, cambio previo a la verificación, escrituras concurrentes, creación única de clave y revocación prospectiva. Los comandos requeridos quedaron bloqueados en la comprobación local del proyecto revisado. [Confianza](../scripts/harness_evidence.py#L94) · [Regresiones](../tests/test_harness_security.py#L180) |
| HD-06 · Hooks | Mejorado y comprobado a nivel de handler. Pendiente E2E nativo. | Pasaron ámbito fijo por `--project`, diagnóstico al faltar raíz, configuración de `onFailure` para Claude, resultado de gate y límite por `stop_hook_active`. Los tests inyectan JSON o inspeccionan los archivos generados. [CLI](../scripts/syncode.py#L329) · [Adaptadores](../scripts/harness_adapters.py#L134) |
| HD-07 · Respaldos y bytes | Respaldos externos y caso CRLF ordinario corregidos. Abierto para la preservación de blancos en RV-02. | Pasaron respaldo privado, comparación de hashes y recuperación de interrupción. No aparecieron copias nuevas en el fixture. Los bytes originales del caso nuevo quedaron en el respaldo privado. [Pruebas](../tests/test_harness_lifecycle.py#L39) · [Experimento propio](#comprobaciones-funcionales-independientes) |
| HD-08 · Plan y propiedad | Huella del plan verificada. La propiedad y la eliminación todavía quedan fuera del journal, RV-02. | Pasaron rechazos de plan obsoleto, preservación de archivos vacíos preexistentes, detección de lock ocupado e init atómico. Una falla posterior al commit deja un estado que `recover` no corrige. [Pruebas](../tests/test_harness_lifecycle.py#L155) · [Aplicación](../scripts/harness_project.py#L338) |
| HD-09 · Global sin init | Corregido para inspección manual. | Matriz independiente de siete proyectos. `inspect` encontró la raíz desde un subdirectorio Git, resolvió dominios, reportó cobertura y no ejecutó comandos ni escribió. La validación automática sigue siendo opcional y el gate bloqueante se instala por proyecto. [Experimento propio](#comprobaciones-funcionales-independientes) |
| HD-10 · Cobertura | Correcciones principales verificadas. RV-05 delimita el caso de objetos Git ausentes. | Pasaron el listado acotado, fallo de backend, journaling de enlaces/junctions como entradas, binarios contados, error de lectura, secretos en texto de gran tamaño y recorrido HTML. [Regresiones](../tests/test_harness_integrity.py#L198) |
| HD-11 · Contratos y metadatos | Corregido en el alcance revisado. | Orden topológico común, registro y ejemplos de lanzamiento revisados. Sigue siendo informativa la compatibilidad que no comprueba versiones nativas. [Registro](../scripts/harness_registry.py#L393) · [Guía](HARNESS_GUIDE.md) |

La suite dirigida también cubrió los seis hallazgos posteriores de prioridad menor: variante de nombre de reglas en Windows, ignore local anclado y migración, igualdad exacta de `project.lock` y estado versionado, submódulos contados, saltos de línea mixtos y carpeta de respaldos enlazada. Son los casos introducidos en `4b1879b`. [Reglas](../tests/test_harness_integrity.py#L83) · [Respaldos y bytes](../tests/test_harness_lifecycle.py#L91)

## Nuevos hallazgos

### RV-01 · P1 · La procedencia de las supresiones queda fuera del vínculo

**Confirmado por inspección del SHA, con semántica Git documentada.** `security.secrets` solo admite un marcador de supresión si los bytes coinciden con un blob en `HEAD`. Esa decisión afecta un check obligatorio bloqueado. El método `Context.committed()` consulta objetos Git durante la lectura. La huella de inventario vincula reglas `.gitignore`, pero la evidencia no vincula los blobs o decisiones usados para autorizar supresiones. El gate compara bytes de trabajo, configuración, reglas y cobertura. `HEAD` se conserva como dato informativo sin comparación. Un cambio de historial que conserve el árbol de trabajo y las reglas puede cambiar la decisión que tomaría el escáner, mientras el gate sigue tratando como vigente el resultado anterior. De la misma forma, la segunda lectura de la vista no compara la procedencia observada durante la supresión. La prueba de `HEAD` informativo cubre dos commits con contenido equivalente y la de supresiones ejecuta el escáner otra vez. Ninguna comprueba el cambio de ese insumo de política sin cambio de bytes de trabajo. [Escáner y procedencia](../scripts/harness_checks.py#L678) · [Binding](../scripts/harness_runtime.py#L430) · [Gate](../scripts/harness_evidence.py#L271) · [Regresión de HEAD](../tests/test_harness_integrity.py#L332) · [Regresión de supresiones](../tests/test_harness_runtime.py#L202)

El mismo lector de procedencia usa `cat-file HEAD:<ruta>` bajo la configuración Git local. Git consulta por defecto referencias de reemplazo de objetos, y la invocación no desactiva esa resolución. La afirmación de que un blob representa el historial real de `HEAD` necesita distinguir esa vista local. Este punto comparte el requisito de fijar una fuente de procedencia. [Invocación Git](../scripts/harness_checks.py#L129) · [Consulta de objetos](../scripts/harness_checks.py#L268) · [Referencias de reemplazo de Git](https://git-scm.com/docs/git-replace)

**Impacto y cierre.** Una evidencia firmada puede seguir acreditando una supresión cuya precondición dejó de cumplirse. El HMAC protege el registro, mientras que este problema está en las entradas de política que se firmaron. Usa una referencia Git sin reemplazos y vincula los insumos de procedencia efectivos en la vista inicial, el cierre y el gate. Es suficiente ligar los objetos que influyen en la decisión de los checks, de modo que commits que conservan todos esos insumos sigan reutilizando evidencia. La prueba de regresión debe distinguir cambios de historial que preservan la procedencia de los que la cambian, manteniendo los bytes de trabajo iguales. El gate debe devolver `stale` en el segundo caso. La revalidación no ejecutó una demostración nueva de evasión.

### RV-02 · P2 · Propiedad después del commit y pérdida de blancos

**Confirmado con dos fixtures inocuos.** La aplicación transaccional retorna después de cerrar el journal. Luego el ciclo de vida adquiere otra vez el lock, elimina archivos vacíos y escribe la propiedad en el home. Entre ambas secciones hay una ventana y no queda journal para recuperar si falla la segunda. Inyecté un `OSError` solo en `_write_record` al aplicar sobre un fixture nuevo. La CLI interna levantó el error tras crear AGENTS, el journal ya no existía, `recover` devolvió `None` y el registro de propiedad faltaba. Esto demuestra una aplicación parcial aun sin operaciones simultáneas. [Ciclo de vida](../scripts/harness_project.py#L364) · [Transacción](../scripts/transaction.py#L618)

En otro fixture, un AGENTS preexistente de seis bytes con espacios, tabulador y CRLF pasó por `plan`, `apply --expect-plan` y `uninstall --apply --expect-plan`. Conservó la ruta con cero bytes. El respaldo externo sí conservó los seis bytes. El código descarta el resultado de `strip_block` cuando es solo espacio en blanco. [Preservación](../scripts/harness_project.py#L135)

**Cierre.** Journalizar propiedad y borrados o conservar un estado durable y recuperable hasta que alcancen el commit. Preservar todos los bytes ajenos, incluidos los blancos. Cubrir fallo de escritura de propiedad, recuperación posterior, concurrencia entre fases y round-trip de un archivo de blancos. Mantener los respaldos privados y el tratamiento documental actual del salto final en archivos sin terminador.

### RV-03 · P2 · El límite de limpieza puede ampliarse al cerrar el pipe

**Confirmado por inspección; sin medición en POSIX fuera de CI.** Tras `drain.join(CLEANUP_TIMEOUT)`, el caso en que el lector sigue vivo se marca como error. Antes de emitirlo, el hilo principal cierra el mismo `BufferedReader` que `read1()` puede mantener bloqueado esperando datos. Python protege el buffer con un lock; la rama de error puede quedar esperando al lector, y un escritor fuera del grupo supervisado mantiene el pipe abierto. Windows y los grupos POSIX ordinarios pasaron. La guía promete terminación y un resultado explícito ante limpieza incierta, pero no describe la limitación de un grupo POSIX frente a la separación de sesión. [Drenaje](../scripts/harness_checks.py#L1027) · [Cierre y resultado](../scripts/harness_checks.py#L1260) · [Contrato](ADR-0011.md#contratos-de-ejecución) · [Modelo de I/O de Python](https://docs.python.org/3.12/library/io.html#multi-threading)

**Cierre.** Separar el plazo de la devolución de un cierre bloqueante y dar a la lectura una cancelación efectiva. Validar la rama de captura no concluida con un fixture de I/O controlado. Documentar en guía y ADR el alcance de la supervisión POSIX por grupo.

### RV-04 · P2 · La resolución aprobada se repite antes de lanzar

**Confirmado por inspección.** Se consulta el ejecutable al calcular el digest de confianza y otra vez en `run_command`, tras recorrer checks previos. Runtime recibe un booleano y no conserva la ruta incorporada en el digest. Un cambio del resultado de búsqueda entre ambas resoluciones puede lanzar una ruta diferente de la aprobada. La limitación declarada admite cambios en los bytes del mismo ejecutable. La propiedad que falta aquí es la identidad de la ruta elegida. La prueba de cambio de ejecutable anterior a `verify` pasó. [Digest](../scripts/harness_evidence.py#L94) · [Entrada CLI](../scripts/syncode.py#L127) · [Segunda resolución](../scripts/harness_checks.py#L1215)

**Cierre.** Resolver una vez para revisar y transportar ese mismo plan de ejecución al runner. Si deja de ser usable, declarar el comando bloqueado o en error. Cubrir un cambio de resolución con un doble de búsqueda, sin lanzar otro ejecutable.

### RV-05 · P2 · La inspección puede inducir fetch de objetos prometidos

**Riesgo condicionado, sustentado por el contrato Git.** El nuevo inventario usa `git cat-file` para consultar objetos. En un clon parcial con un objeto requerido ausente, Git puede obtenerlo bajo demanda desde un remoto promisor. El entorno se filtra y la invocación desactiva locks opcionales, pero no el fetch durante las consultas. En ese caso, la expectativa de operación local y de solo lectura puede fallar en red y almacenamiento Git. Los siete fixtures corrientes acreditan ausencia de escrituras con objetos locales. No se contactó ningún remoto para probar este riesgo. [Invocación](../scripts/harness_checks.py#L129) · [Consulta](../scripts/harness_checks.py#L268) · [Clones parciales](https://git-scm.com/docs/partial-clone) · [Opción Git de solo objetos locales](https://git-scm.com/docs/git)

**Cierre.** Desactivar la obtención bajo demanda durante las consultas de verificación donde Git lo soporte y dejar cobertura incompleta cuando los objetos necesarios no estén locales. Comprobar esa decisión con un clon de prueba y un backend de transporte controlado, sin contactar redes externas.

## Comprobaciones funcionales independientes

La CLI se ejecutó con `--home` temporal. Para cada caso se compararon rutas y hashes del fixture y del perfil antes y después. `inspect` se invocó desde un subdirectorio en los casos Git. Se usó la raíz explícita para `resolve`, `verify` y `gate`. Las dos llamadas a `resolve` de cada caso devolvieron el mismo documento.

| Proyecto | Backend y dominio | `inspect` | `verify --no-commands --no-record` | `gate` |
| --- | --- | --- | --- | --- |
| Git con `main.py` | Git, Python | `not-evaluated` | `rejected` | `no-evidence` |
| Git con script de pruebas en `package.json` | Git, Node | `not-evaluated` | `rejected` | `no-evidence` |
| Git con HTML y `lang` | Git, Frontend | `not-evaluated` | `rejected` | `no-evidence` |
| Git y README sin stack | Git, globales | `not-evaluated` | `rejected` | `no-evidence` |
| Python sin Git | Recorrido, Python | `not-evaluated` | `rejected` | `no-evidence` |
| Git e instrucciones ajenas | Git, globales | `not-evaluated` | `rejected` | `no-evidence` |
| Python y Node, configuración que desactiva Node | Git, Python | `not-evaluated` | `rejected` | `no-evidence` |

En todos faltaba una declaración de comando de prueba de SYNCODE. La ausencia se reportó como `testing.declared`. En el fixture de README, repetí `verify --no-commands` con escritura de evidencia habilitada. Grabó esquema 2 y el gate devolvió `rejected`. Tras una edición ordinaria del README, devolvió `stale`. Fue una prueba CLI, sin agente. Los dos fixtures adicionales de ciclo de vida se describen en RV-02.

## Pruebas y CI

| Comprobación | Resultado |
| --- | --- |
| L1 local | Lock `65e9b4ebebd8`. Cinco obligatorios integrados en `passed`; 59 archivos Python compilados, 5 binarios omitidos y contados por política. Check TOML orientativo `skipped` por ausencia de archivo. Dos comandos del proyecto `blocked`; `incomplete` esperado. |
| Regresiones dirigidas, copia de Windows | 106/106 sin omisiones: 34 de integridad, 24 de evidencia, 7 de procesos, 17 de ciclo de vida, 6 globales y 18 de seguridad. |
| Suite completa local | `python -m unittest discover -s tests -v` ejecutó 462 casos en 183,999 s. Pasaron 452 y se omitieron 10, nueve por falta de privilegio para symlinks y uno por ausencia de un runtime Desktop preparado. El caso de timeout que falló en la auditoría inicial pasó. |
| CI PR, job Windows | 462 casos, 1 omitido, `verify accepted` con 7 obligatorios y `gate accepted`. El checkout del job fue `4e95fba`, ref de merge de `2e707b1e…` sobre `6459a01…`. [Job Windows](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49595064875/job/152722670244) |
| CI PR, job Ubuntu | 462 casos, 9 omitidos, self-hosting `accepted` con 7 obligatorios y gate `accepted`. Mismo ref de merge. [Job Ubuntu](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49595064875/job/152722670992) |
| CI PR, Desktop | Pruebas Rust, smoke de runtime, build Tauri, instalador NSIS y verificación del ZIP portable exitosos según los steps del job. [Job Desktop](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49595064875/job/152722671269) |
| CI de push | Tres jobs exitosos vinculados al mismo SHA final, incluyendo self-hosting y Desktop. [Run de push](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49595044596) |

La CI confirma el flujo nominal. La auditoría local no concedió aprobación persistente a comandos del checkout. Las pruebas del repositorio ejercitaron sus propios almacenes aislados. No se repitió el build de Desktop en local ni se ejecutó Linux fuera de CI.

## Integración nativa y procedimiento manual

Se ejecutaron los binarios en perfiles nuevos y desechables fuera del TEMP del sistema para evitar la limitación anterior de Codex. Claude Code 2.1.347 devolvió `loggedIn: false` en `claude auth status`. Codex CLI 0.177.4 devolvió `Not logged in` en `codex login status`. No hubo cliente autenticado que pudiera iniciar un turno de modelo. Las pruebas de payload, render y salida del proceso no acreditan la carga nativa. Claude documenta `onFailure: "block"` desde 2.1.295. Codex documenta revisión por hash y código 2 como solicitud de continuación de Stop. El comportamiento en fallo del proceso Codex queda pendiente. [Claude Hooks](https://code.claude.com/docs/en/hooks) · [Codex Hooks](https://learn.chatgpt.com/docs/hooks)

1. El propietario crea un perfil desechable para cada cliente. Configura `CLAUDE_CONFIG_DIR` y `CODEX_HOME`, este último fuera del TEMP del sistema, con directorios separados. Inicia sesión desde esos perfiles con el flujo oficial del cliente. Usa un home de SYNCODE temporal independiente y evita copiar tokens o configuración de un perfil anterior.
2. En un repositorio Git nuevo y benigno, crea `README.md`, `app.py` y un subdirectorio. Ejecuta `syncode project init --project <fixture>` y declara en la configuración un solo comando de prueba inocuo, como `["python", "-c", "print(1)"]`. El propietario revisa los argumentos y la ruta efectiva con `syncode trust --project <fixture> --home <home-SYNCODE>`, y autoriza por el digest mostrado. Esta aprobación es únicamente para el fixture.
3. Instala los hooks con `syncode project apply --project <fixture> --home <home-SYNCODE> --hooks`. Conserva un marcador distinto de prueba en las instrucciones globales y las del proyecto. Abre Claude Code en modo interactivo y concede confianza al fixture. Para Codex, concede confianza al fixture y aprueba el hash específico del hook en `/hooks`. Inicia sesiones nuevas en la raíz y desde el subdirectorio.
4. En cada cliente, pide un cambio trivial y registra si Stop detecta `no-evidence` y qué comando entrega al agente. Comprueba que `verify` y `gate` queden vigentes. Edita después un archivo ordinario para comprobar `stale`. Registra un `rejected` vigente con un conflicto benigno de sintaxis y verifica que pueda terminar y comunicar el resultado. Registra una sola continuación por ciclo y el proyecto que se evaluó.
5. En el perfil de prueba, sustituye temporalmente solo el destino del comando del hook por una ruta inexistente. Registra cómo lo maneja cada cliente. En Codex, cualquier variante del hook requiere revisión y aprobación de su nuevo hash. Restaura el comando. Si se publica `SessionStart` como soportado, activa el ejemplo de la guía únicamente en ese perfil y comprueba que el contexto aparezca en una nueva sesión.
6. Repite con los sistemas operativos anunciados. Guarda cliente, versión, SHA, evento, ámbito, código de salida y texto observado, sin credenciales. Si un proveedor sigue sin una prueba nativa, mantén el alcance publicado como experimental para esa integración. [Procedimiento de agentes](HARNESS_AGENTS.md#pendiente-y-procedimiento-manual)

## Condiciones para reconsiderar la fusión

Cerrar RV-01 con una prueba que distinga cambios de procedencia de cambios de historial irrelevantes. Resolver o delimitar de forma verificable los contratos de propiedad transaccional, timeout y resolución aprobada. El alcance de solo lectura debe quedar defendido también para objetos Git ausentes. Verificar los hooks sobre las versiones que se anuncien como soportadas, o acotar explícitamente esa publicación. Ejecutar L1 y las pruebas focalizadas tras las correcciones y confirmar suite y self-hosting en CI del nuevo head. Los P1 de la auditoría previa se consideran corregidos en sus regresiones identificadas. RV-01 mantiene el **NO-GO** sobre este SHA.
