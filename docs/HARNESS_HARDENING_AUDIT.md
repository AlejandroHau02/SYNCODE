# SYNCODE-01-HARDENING · Auditoría técnica independiente

## Veredictos

| Decisión | Veredicto | Fundamento |
| --- | --- | --- |
| Viabilidad arquitectónica de Harness Foundation | **GO condicionado** | El registro, el runtime y la reutilización de transacciones justifican continuar. El inventario y el vínculo de evidencia necesitan un contrato común que se pueda verificar. |
| Preparación técnica para fusionar el PR #22 | **NO-GO** | HD-01 y HD-02 comprometen el alcance de `accepted`. La captura de salida y la terminación de procesos requieren corrección o un contrato más estricto. La CI exitosa cubre el flujo nominal. |

No se identificó un P0 sustentado. Los dos P1 tienen evidencia de código en el SHA auditado. Las pruebas dinámicas de la auditoría cubren flujos funcionales, archivos benignos y la suite del repositorio. Las brechas de seguridad se documentan mediante el código y los contratos aplicables.

## Línea base y alcance

- PR #22 abierto en borrador y sin fusionar. Base `main` en `6459a0159e1e115ca483d1d4929a2955948af1fb`. Rama `feat/syncode-harness-foundation` en `e53cacfa89cc636f09ed5cb67af5bd392d98aa6c`. GitHub y HEAD local coinciden. La base también es el merge-base local. [PR #22](https://github.com/AlejandroHau02/SYNCODE/pull/22)
- Al empezar, Git no mostraba cambios en archivos rastreados. `ai-engineering-hub/` era un checkout anidado sin seguimiento y quedó fuera de la auditoría. El remoto local se llama `origin` y usa la URL histórica `AlejandroHau02/ai-engineering-hub.git`. La comprobación remota se hizo mediante el conector de GitHub sobre `AlejandroHau02/SYNCODE`.
- Diff de tres puntos con detección de renombres. 71 archivos, +5 321/−193 líneas. Se revisaron cambios funcionales, pruebas, contratos, workflows y sus consumidores preexistentes. `git diff --check` pasó para el diff del PR.

| Grupo | Inventario del diff |
| --- | --- |
| Integración y configuración (5) | `.github/workflows/ci.yml`, `.syncode/.gitignore`, `.syncode/harness.json`, `AGENTS.md`, `CLAUDE.md` |
| Documentación (16) | `README.md`, `desktop/README.md`, ADR-0001/0003/0004/0005/0011, HARNESS_AGENTS/AUDIT/GUIDE/PROGRESS, APPROVED_INSTALL, INSTALL, SKILL_REGISTRY, SKILL_SCOUT y SYNCODE_CLI_CONTRACT bajo `docs/` |
| Paquetes y migraciones (24) | Nueve manifiestos y nueve fragmentos, lock del registro, dos fragmentos por agente, protocolo de verificación y dos adaptadores retirados. El fragmento central conserva el renombre desde `core/ENGINEERING_CORE.md`. |
| CLI y núcleo (11) | Seis módulos `harness_*.py`, `syncode.py`, `sync.py`, `transaction.py`, `catalog.py`, `cli_contract.py` |
| Desktop (4) | `stage_runtime.py`, `catalog.rs`, `app.js`, `index.html` |
| Superficies heredadas (2) | `registry/README.md`, `specialists/README.md` |
| Pruebas (9) | `harness_support.py`, cinco suites `test_harness_*.py`, `test_bound_plan.py`, `test_catalog.py`, `test_desktop_runtime.py` |

El inventario exacto se obtiene con `git diff --name-status 6459a0159e1e115ca483d1d4929a2955948af1fb...e53cacfa89cc636f09ed5cb67af5bd392d98aa6c`.

| Validación | Evidencia |
| --- | --- |
| CI del PR | Ubuntu y Windows completaron suite, lock, `verify` con 7 obligatorios aprobados y `gate accepted`. Los logs registraron 389 casos en cada plataforma, con 6 omisiones en Ubuntu y 1 en Windows. El job Desktop completó pruebas Rust, compilación Tauri, instalador NSIS y ZIP portable. [Ejecución del PR](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49486431632) |
| CI de push | Los tres jobs completaron con éxito para el mismo SHA. [Ejecución de push](https://github.com/AlejandroHau02/SYNCODE/actions/runs/49486420440) |
| L1 local | Windows, Python 3.12.14, Git 2.55.0.windows.5. Código exportado con `git archive` del SHA y registrado en un Git sintético. Lock `ac1662fc0ee3`. Cinco obligatorios integrados pasaron, entre ellos la compilación de 55 Python. El TOML orientativo quedó `skipped` por ausencia de archivo. Los dos comandos de proyecto quedaron `blocked`. Resultado global `incomplete` esperado. |
| L3 local | `python -m unittest discover -s tests -v`, 389 casos, 96,196 s, 378 correctos, 10 omitidos y un error de limpieza en `test_timeout_stops_the_process_tree`, con `WinError 32/5` en el directorio temporal. Nueve omisiones por enlaces, una por falta de Python embebido preparado para Desktop. |
| Ciclo de vida local | La comprobación focalizada posterior `python -m unittest discover -s tests -p test_harness_project.py -q` terminó con 19 casos, 18 correctos y una omisión por symlink. L1 se volvió a ejecutar en la copia con la documentación de auditoría, con los mismos estados. |
| Límites de plataforma | Linux independiente no disponible. WSL devolvió acceso denegado al enumerar distribuciones. Build, empaquetado y smoke de Desktop se acreditan por CI. Esta auditoría no abrió una app Desktop local. El self-hosting `accepted` se verificó en CI, con L1 local sin aprobación ni escritura de evidencias en el checkout. |

## H1 · Arquitectura

- **Registry.** El catálogo cerrado, el lock y la validación de esquemas aportan una frontera entre definiciones distribuidas y configuración del proyecto. El lock detecta diferencias en los archivos del registro frente al lock distribuido. Su alcance no cubre el código Python, el binario del agente ni a quien controla ambos archivos del registro. Desktop agrega otro control de integridad de su bundle. El ADR exagera al atribuir al lock la detección de cambios en el código de SYNCODE.
- **Runtime.** La cadena inventario → hechos → cierre de dependencias → composición → checks → evidencia tiene consumidores distintos y justifica la separación. Comprueba ciclos, conflictos y restricciones de versiones. La selección es topológica, con orden estable por capa e id para candidatos listos. Los parámetros finales tienen procedencia. Dos resoluciones por fixture fueron idénticas byte a byte. Esta propiedad no se extiende a timestamps, duración, resultados de programas externos ni consistencia frente a escrituras concurrentes.
- **Composición.** Los seis harnesses globales son valores iniciales. El dominio se activa por marcadores y el proyecto puede modificar habilitación, severidades abiertas y parámetros conocidos. Los checks bloqueados conservan severidad obligatoria y sus parámetros están protegidos. El orden topológico prevalece sobre la capa cuando existe una dependencia. La resolución general y el render global duplican parte del ordenamiento; los manifiestos actuales son coherentes, pero una nueva dependencia global de dominio podría funcionar en Runtime y fallar al renderizar las instrucciones globales.
- **Adaptadores, CLI y Desktop.** Los adaptadores convierten el registro en instrucciones y hooks de proveedores concretos. La CLI orquesta y mantiene la envoltura JSON, y reenvía el instalador y el diagnóstico anteriores. Desktop consume catálogo y mecanismos de instalación existentes, sin un segundo runtime de verificación. Reutilizar `Scope` conserva el journal y la recuperación que ya tenían pruebas. Las diferencias importantes están en los pasos que quedaron fuera de la transacción.
- **Utilidad de la capa global.** Engineering Core aporta instrucciones y protocolo. Architecture y Documentation comprueban presencia, no el contenido ni la corrección del diseño. Testing verifica declaración y los validadores de Node verifican estructura y un script nominal. Ninguno demuestra por sí solo que corrieron pruebas. Frontend inspecciona un atributo en un subconjunto de HTML. Security aplica patrones y nombres de archivo, con cobertura acotada. Se justifica conservarlos si el catálogo y los mensajes describen esas capacidades.
- **Metadatos y legado.** La compatibilidad de SYNCODE sí se evalúa. La lista de agentes se valida en el manifiesto, pero no constituye comprobación de versiones nativas ni filtro general de los fragmentos comunes. Las referencias de herramientas son descriptivas, incluso cuando dicen `required`. El catálogo de skills del registro y la lista de instalación tienen fuentes distintas, con una prueba de igualdad. Los flags explícitos de especialistas y skills aprobadas conservan operaciones preexistentes. Su condición de heredados describe su lugar en el producto. [Runtime](../scripts/harness_runtime.py#L278) · [Registro](../scripts/harness_registry.py#L271) · [Adaptadores](../scripts/harness_adapters.py#L88) · [Staging](../desktop/scripts/stage_runtime.py#L141)

## H2 · Fronteras de confianza

| Superficie | Control observado | Alcance residual |
| --- | --- | --- |
| Ejecutable inicial | Búsqueda manual por entradas absolutas de PATH externas a la raíz y comprobación del candidato resuelto. Windows consulta PATHEXT y rechaza `.bat` y `.cmd` implícitos. POSIX verifica permiso de ejecución para nombres simples. Las rutas explícitas se aceptan según el argv declarado. `Popen` usa `shell=False`, cwd de proyecto y stdin cerrado. | PATH efectivo, binario, scripts, dependencias, entorno y comportamiento de intérpretes quedan fuera de la identidad aprobada. Los hijos resuelven sus propias dependencias. Los intérpretes pueden ejecutar código con las facultades del proceso. |
| Aprobación | SHA-256 canónico de id, tipo, argv, timeout y severidad, asociado a ruta canónica en el estado local. | Aprobación persistente hasta revocación o cambio de conjunto. La ruta identifica una ubicación reutilizable. Un cambio de orden no modifica la huella. Revocación y escrituras concurrentes carecen de serialización con el lector/ejecutor. |
| Recursos | Hasta 20 comandos, timeout individual de 1 a 3600 s y lectura final acotada. POSIX intenta terminar el grupo y Windows llama a `taskkill` en timeout. | La captura temporal crece durante la ejecución, sin límite propio. El éxito del padre termina la supervisión. La terminación de descendientes es de mejor esfuerzo. Los límites de CPU, memoria y red son los del entorno anfitrión. |
| Archivos | Git lista índice y no rastreados. Se fija el worktree, se depura el entorno `GIT_*` y se deshabilitan fsmonitor, hooks y locks opcionales. El fallback recorre carpetas y poda dependencias, entornos, artefactos y repos anidados. | `.git/info/exclude` y `core.excludesFile` no participan cuando no se pide `--exclude-standard`. Los `.gitignore` leídos sí pertenecen al árbol de trabajo. El fallback tiene semántica diferente. Los enlaces y directorios quedan fuera de la lista de archivos, y las exclusiones internas se aplican aun a rutas rastreadas. |
| Límites de lectura | 20 000 archivos y 512 MiB de huella. Las lecturas de texto tienen límite, normalmente 1 MiB. `state_digest` marca errores de lectura durante su recorrido. | Git captura toda la lista antes de aplicar el límite. El recorrido puede perder errores de enumeración y las comprobaciones `is_file` pueden omitir entradas inaccesibles. La validación textual puede omitir binarios, tamaño excedido y errores con el mismo tratamiento. |
| Evidencia | HMAC con clave local, escritura de evidencia mediante reemplazo y comprobación de identidad del proyecto. Gate comprueba configuración, versión, registro, harnesses y huella actual. | El HMAC da integridad frente a quien carece de la clave. Un proceso con los mismos privilegios del usuario queda fuera de esa frontera. Los dos hashes de contenido acotan cambios persistentes, sin snapshot estable. El registro puede reutilizarse por identidad de contenido. |
| Hooks | Solo se escriben al solicitar `project apply --hooks`. El guard Claude reconoce herramientas y patrones concretos. `Stop` distingue evidencia actual de ausente, obsoleta o inválida y limita el ciclo. | La efectividad depende del cliente, la configuración seleccionada, el evento y el arranque del comando. Para evidencia vigente `rejected` o `incomplete`, el diseño permite terminar y pide informar. No hay una promesa válida de que el agente necesariamente informe. |

[Sondeo e inventario](../scripts/harness_checks.py#L68) · [Ejecución](../scripts/harness_checks.py#L512) · [Aprobación y evidencia](../scripts/harness_evidence.py#L75) · [Hooks](../scripts/syncode.py#L249)

## H3 · Global Harness

La matriz se ejecutó con el código del SHA exportado y siete carpetas temporales. La instalación inicial con `sync.py --target both --apply --home <home temporal>` conservó un texto personal preexistente en ambos archivos globales y añadió la referencia a `syncode.py`. Se inspeccionó el árbol resultante. Contenía las ubicaciones de instrucciones y skills, y el lock heredado. La CLI y el registro permanecían en la instalación de origen.

| Fixture | Inventario | Dominio seleccionado | Resultado distintivo |
| --- | --- | --- | --- |
| Git + `main.py` | Git | Python | `python.syntax passed` |
| Git + `package.json` con `scripts.test` | Git | Node | `node.package-json` y `node.test-script passed` |
| Git + HTML con `lang` | Git | Frontend | `frontend.html-lang passed` |
| Git + README | Git | Solo globales | README reconocido |
| Python sin Git | Recorrido | Python | Sintaxis pasa, `git.repository failed` orientativo |
| Git con AGENTS y CLAUDE propios | Git | Solo globales | `docs.agent-instructions passed` |
| Python y Node con configuración propia | Git | Python | La exclusión explícita de Node se respeta y README se eleva a obligatorio |

En los siete casos `discover`, `resolve` y `verify --no-commands --no-record` funcionaron sin aplicar instrucciones al proyecto. Los dos `resolve` consecutivos produjeron el mismo JSON y la huella del árbol completo no cambió. Los siete devolvieron `rejected` por `testing.declared`: ninguno declaraba comandos en la configuración de SYNCODE, incluso cuando `package.json` declaraba un script de pruebas. Una ejecución ordinaria de `verify` sobre el fixture sin stack escribió `.syncode/evidence/.gitignore` y `latest.json`, y el gate devolvió `rejected`.

Para repetir la matriz, extrae el SHA en una carpeta temporal con `git archive` y crea cada fixture en una carpeta separada. En los casos Git basta inicializar Git antes de escribir los archivos del cuadro. Usa un archivo Python con una asignación, un `package.json` con `scripts.test` igual a `node --test` y un documento HTML con `lang="es"`. En el caso mixto usa una configuración schema 1 que deshabilite `node` y marque `docs.readme` como obligatorio. Invoca cada comando contra la ruta del fixture, con `--home` temporal y `--format json`. Compara `evidence.binding.content.source`, `evidence.harnesses`, `evidence.checks` y `evidence.acceptance`. Para inspeccionar efectos, toma las rutas y hashes del fixture antes y después.

1. **Instalación global de instrucciones.** Funciona en el perfil temporal y conserva instrucciones existentes. La carga efectiva corresponde al proveedor.
2. **Disponibilidad global del runtime.** La CLI se puede invocar manualmente desde cualquier proyecto, contra una ruta y un intérprete instalados. En un checkout el bloque global usa `python` del PATH. El instalador de instrucciones no registra un launcher global ni copia el runtime al perfil. Un bundle Desktop tiene su propio intérprete.
3. **Ejecución automática de validaciones.** El instalador global no instala hooks. El usuario o el agente deben invocar el runtime, y el hook local exige evidencia según su contrato. El hook actual consulta `gate`; no ejecuta `verify` automáticamente.
4. **Aplicación efectiva de políticas.** Los checks bloqueados se aplican dentro de una invocación del runtime con inventario válido. Sin invocación y sin un hook activo, las instrucciones orientan al modelo. Las aprobaciones de SYNCODE solo gobiernan comandos que ejecuta SYNCODE.

El descubrimiento parte del directorio exacto, por defecto cwd. No asciende por sí solo a un repositorio padre. Eso importa para un hook global o una sesión iniciada en un subdirectorio. La propuesta mínima empieza con un launcher local estable, resolución inequívoca de raíz y un modo de inspección global de solo lectura, sin comandos ni persistencia. Se puede conectar después a un `SessionStart` de usuario opcional, con confirmación nativa y procedimientos de retiro. Se requiere consentimiento separado para un `Stop` con efectos de continuidad. Las comprobaciones de CI que protegen la rama tienen su propia autorización.

## H4 · Agentes nativos

| Capacidad | Claude Code | Codex |
| --- | --- | --- |
| Instrucciones | `CLAUDE.md` de usuario y de proyecto. El fallback a AGENTS depende de qué archivos existan. El `CLAUDE.md` del propio SYNCODE importa AGENTS. | `AGENTS.md` de usuario y del árbol del proyecto, sujetos a precedencia de `AGENTS.override.md` y al presupuesto de lectura. |
| Hook de usuario | Documentado en `~/.claude/settings.json`. La sesión interactiva requiere confianza del workspace. En `-p` los hooks configurados en el repo pueden ejecutarse sin ese diálogo. | Documentado en `CODEX_HOME/hooks.json`. Los hooks de usuario pueden cargarse en proyectos sin confianza. Los no gestionados requieren revisión por hash, según el cliente actual documentado. |
| Hook de proyecto | SYNCODE registra Stop y PreToolUse en `.claude/settings.local.json`. Los errores de comando o timeout dependen de las reglas del cliente, y el adaptador no especifica `onFailure`. | SYNCODE registra Stop en `.codex/hooks.json`. Requiere proyecto de confianza y aprobación del hook. La documentación actual también define PreToolUse. El adaptador de SYNCODE solo implementa Stop. |
| Resultado al agente | El hook devuelve código 2 y mensaje con el comando de verificación al detectar evidencia ausente, obsoleta o inválida. `stop_hook_active` limita la continuación. | La documentación actual concede una continuación con código 2. El comportamiento del adaptador instalado queda pendiente de una ejecución nativa. El cwd de una sesión puede ser un subdirectorio. |

Fuentes oficiales consultadas el 2026-12-15. [Claude Memory](https://code.claude.com/docs/en/memory) · [Claude Settings](https://code.claude.com/docs/en/settings) · [Claude Hooks](https://code.claude.com/docs/en/hooks) · [Codex AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md) · [Codex Hooks](https://learn.chatgpt.com/docs/hooks)

**Alcance de la comprobación independiente.** Se ejecutaron `--version` y los comandos locales de estado de autenticación en perfiles aislados. Claude Code 2.1.347 devolvió `loggedIn: false`. Codex CLI 0.177.4 devolvió `Not logged in`. Codex además avisó que no crea sus binarios auxiliares cuando `CODEX_HOME` está en el directorio temporal del sistema. No hubo sesión de modelo ni aprobación nativa de un hook. Las pruebas directas del handler en la suite son pruebas del proceso de SYNCODE. Los resultados históricos de Claude Code y la lectura de AGENTS por Codex en [HARNESS_AGENTS.md](HARNESS_AGENTS.md) son evidencia del autor anterior.

**Verificación pendiente.** Usar un perfil nuevo autenticado por su propietario, con un `CODEX_HOME` desechable fuera del TEMP del sistema, sin copiar credenciales o configuración real. Crear un proyecto Git benigno con marcadores distintos en instrucciones globales y locales. Registrar las versiones, la carga de ambos marcadores, los eventos y los códigos de salida. Confiar en el proyecto y revisar el hook de Codex mediante `/hooks` de forma explícita. Comprobar evidencia ausente, luego vigente, después obsoleta tras una edición ordinaria y finalmente `rejected` o `incomplete` vigentes. Registrar qué motivo llega al agente, la continuación y la política ante un fallo benigno del launcher. Repetir en Windows y Linux para los proveedores que se anuncien como compatibles. La confirmación de usuario y los permisos nativos forman parte de la prueba.

## H5 · Ciclo de vida

| Operación | Conclusión |
| --- | --- |
| Diagnose / Status | Invocación de CLI exitosa en fixture. Consulta Doctor, registro, archivos gestionados, confianza y gate. El estado de hook indica presencia de un handler reconocido, sin probar que el proveedor lo cargó o que está al día. |
| Init | Usa creación exclusiva para la configuración y conserva una existente. El directorio y su ignore se preparan fuera de la transacción. Una interrupción durante la escritura directa puede dejar configuración parcial. |
| Plan / Apply | En el fixture el plan no escribió y la primera aplicación cambió instrucciones y hooks. La segunda no tuvo cambios. Apply reconstruye y compara operaciones bajo lock y revalida destinos, pero no consume la huella de una vista previa anterior como sí hace el sync global. |
| Update | Reutiliza Apply y vuelve a renderizar. Sin `--hooks`, deja el contenido de hooks instalado. La planificación todavía intenta leer y analizar esos archivos. La migración global conserva los marcadores históricos y permite continuar con skills heredadas. Falta evidencia de migración de proyecto entre versiones publicadas. |
| Uninstall | Vista previa y aplicación funcionaron. Retiró los bloques y estructuras que reconoce, cambió CRLF a LF en un archivo ajeno y dejó seis respaldos junto a los originales. El borrado final de archivos vacíos ocurre después de liberar el lock. |
| Recover | En la ejecución directa sin journal devolvió `no-pending-transaction`. Las pruebas del repo cubren simulación de fallo, interrupción, reversión y rechazo de un journal con destino fuera de la lista. El journal aporta preimágenes y hashes. Las comprobaciones de rutas rechazan enlaces/junctions detectables, con la ventana normal entre comprobación y uso. |

El experimento de ciclo de vida utilizó `diagnose`, `project plan --hooks`, `project apply --hooks` dos veces, `project status`, `project recover`, `project uninstall --hooks` y `project uninstall --hooks --apply`. No se instalaron hooks en perfiles reales ni se ejecutaron al probar el ciclo de vida.

## H6 · Calidad de pruebas

La suite verifica el contrato JSON, resolución, ciclos, versiones, conflictos, checks bloqueados, firmas, copia entre proyectos, estados del gate, riesgo de ejecutables en cwd, ignorados locales, marcadores, links y recuperación. Los tres archivos de pruebas preexistentes retocados en el PR reflejan la migración de rutas o agregan aserciones de catálogo y staging. Las garantías de los P1 quedan fuera de los controles actuales.

- `test_large_output_keeps_only_a_bounded_tail` verifica la cola de 4 000 caracteres después de escribir 5 MB. No verifica el máximo temporal durante el proceso.
- `test_timeout_stops_the_process_tree` verifica resumen y tiempo total. No verifica PIDs terminados ni controla el resultado de `taskkill`. El error local ocurrió en `tearDown`. Por sí solo no identifica qué proceso retuvo el directorio ni su duración.
- La prueba de ignorados utiliza casos de Git comunes y los casos adversariales existentes cubren exclusiones locales. La garantía de reglas versionadas necesita pruebas diferenciadas de procedencia, además de cobertura para inventario fallido, errores de enumeración y límites.
- Las pruebas del gate cubren un cambio normal y el regreso al estado anterior. Faltan pruebas que vinculen el programa de checks a una vista coherente del proyecto, validen la identidad de Git según el contrato acordado o demuestren publicación segura en concurrencia.
- La simulación de un payload de Codex confirma la forma esperada por el handler. Para comprobar carga y continuación se necesita el cliente real. Los tests de retención de texto ajeno deben comparar bytes y formato cuando esa sea la garantía.
- CI ejecuta código Python del PR y su self-hosting dentro de jobs de validación. No debe confundirse su home temporal con una frontera de permisos del sistema. La aprobación automática en CI describe cómo ejecuta ese job sus propios checks. No acredita el flujo de consentimiento humano en un equipo local.

## Hallazgos

Las referencias de línea corresponden a `e53cacfa`. «Confirmado por inspección» indica una diferencia demostrable en el código o contrato. Los riesgos que requieren evidencia adicional se marcan como tales.

| ID | Severidad y estado | Garantía |
| --- | --- | --- |
| HD-01 | P1 · Confirmado por inspección y semántica oficial de Git | Inventario confiable y cobertura de controles bloqueados |
| HD-02 | P1 · Confirmado por inspección | Evidencia ligada al estado realmente validado |
| HD-03 | P2 · Confirmado por inspección | Consumo de disco durante la captura y redacción |
| HD-04 | P2 · Limitación confirmada por inspección, síntoma local observado | Timeout y terminación de procesos |
| HD-05 | P2 · Alcance confirmado por inspección | Aprobación, vigencia y entorno de ejecución |
| HD-06 | P2 · Confirmado por inspección y documentación nativa, E2E pendiente | Compatibilidad, ámbito y error de hooks |
| HD-07 | P2 · Confirmado en fixture Windows | Respaldo fuera del código y preservación de instrucciones |
| HD-08 | P2 · Confirmado por inspección, concurrencia sin reproducir | Plan revisable, propiedad y atomicidad del ciclo de vida |
| HD-09 | P2 · Confirmado en siete fixtures y por inspección | Capacidad global efectiva sin preparación del proyecto |
| HD-10 | P2 · Confirmado por inspección | Alcance honesto de checks e inventarios incompletos |
| HD-11 | P3 · Limitación y complejidad confirmadas por inspección | Semántica del catálogo, guías y metadatos |

### HD-01 · Procedencia de las exclusiones

- **Ubicación y precondición.** Un proyecto Git con archivos no rastreados y reglas de ignore en su árbol de trabajo. [Inventario](../scripts/harness_checks.py#L162) · [ADR](ADR-0011.md#decisión)
- **Evidencia e impacto.** `ls-files --cached --others --exclude-per-directory=.gitignore` activa las reglas del archivo encontrado en cada directorio. SYNCODE no fija el origen ni verifica si esas reglas coinciden con una versión registrada. Git distingue esta opción de `--exclude-standard`, por lo que la observación sobre `.git/info/exclude` y `core.excludesFile` sí tiene respaldo. La divergencia afecta al conjunto de archivos no rastreados que comparten los checks bloqueados y la huella. Es un incumplimiento real de alcance. [git-ls-files](https://git-scm.com/docs/git-ls-files)
- **Corrección, regresión y aceptación.** Fijar qué referencia aporta reglas confiables y garantizar que las exclusiones de la validación se derivan de esa referencia. Una primera corrección conservadora puede rechazar la certificación si existen reglas de procedencia indeterminada. Cubrir reglas rastreadas, cambios locales, archivos ignore nuevos, reglas anidadas, ajustes locales y rutas rastreadas. Los cambios de procedencia deben verse en el resultado o dejarlo incompleto. Windows y Ubuntu deben acordar el alcance esperado.

### HD-02 · Identidad de la vista validada

- **Ubicación y precondición.** Configuración, inventario, contenido o estado Git pueden cambiar durante o después de `verify`. [Carga y verificación](../scripts/harness_runtime.py#L421) · [Vínculo del gate](../scripts/harness_evidence.py#L219)
- **Evidencia e impacto.** `load` construye inventario y resolución en operaciones distintas. El primer hash se calcula al entrar en `verify`. Cada validador abre archivos del árbol vivo. Se publica el hash del final con los checks basados en la resolución inicial. Solo se degrada `accepted` por diferencia entre hashes o estado final incompleto. Los extremos iguales no prueban una observación coherente entre lecturas. Además, `gitHead` se añade como dato informativo fuera del binding y el gate tampoco compara origen/completitud del inventario anterior. La evidencia puede asociar resultados a una vista distinta de la evaluada. Cambios puramente históricos en HEAD no cambian vigencia si el resto del binding coincide. HMAC no resuelve estos problemas.
- **Corrección, regresión y aceptación.** Usar una identidad común para `load`, verificadores y gate. Comprobar configuración y resolución antes y después, comparar ambos inventarios completos y publicar un estado indeterminado si hubo cambio observable. Para validadores integrados, vincular los bytes leídos con los bytes identificados. Para comandos externos, reservar una garantía de snapshot a una vista realmente aislada o documentar el alcance observable. Definir si HEAD participa en la vigencia y si se permite reutilización por identidad de contenido. Probar barreras de concurrencia deterministas, cambios normales posteriores y vuelta a contenido idéntico. Ningún resultado ambiguo debe servir al hook como verificación vigente.

### HD-03 · Captura temporal y redacción

- **Ubicación y precondición.** Un comando autorizado escribe stdout o stderr. [Captura](../scripts/harness_checks.py#L551) · [Redacción y cola](../scripts/harness_checks.py#L513) · [Pruebas](../tests/test_harness_security.py#L149)
- **Evidencia e impacto.** El hijo escribe directamente en `TemporaryFile`. El límite se aplica en `_tail` después de esperar al hijo. El volumen temporal puede crecer durante todo el tiempo de ejecución hasta el límite externo del almacenamiento. La cola calcula una posición a partir del tamaño y lee desde allí hasta EOF, sin un tamaño máximo de lectura si aún hay un escritor. El recorte de caracteres precede a la sustitución de patrones, así que el límite persistido es una aproximación y las coincidencias parciales pueden quedar sin reconocer. Los patrones alcanzan formas concretas, sin una garantía general sobre credenciales, valores con otros formatos o argumentos impresos en diagnóstico. El archivo temporal recibe texto crudo.
- **Corrección, regresión y aceptación.** Drenar con retención acotada, aplicar redacción antes del límite final, publicar salida solo con la política acordada y marcar truncamiento. Medir el máximo de almacenamiento durante una prueba de volumen moderado, usar datos inertes para la frontera de recorte y probar que errores e interrupciones liberan recursos. El máximo debe cumplirse durante la ejecución y al serializar la evidencia.

### HD-04 · Supervisión de descendientes

- **Ubicación y precondición.** Un comando autorizado inicia procesos auxiliares. [Terminación](../scripts/harness_checks.py#L530) · [Aserciones actuales](../tests/test_harness_security.py#L156)
- **Evidencia e impacto.** El resultado de `taskkill` se descarta. En POSIX se señala el grupo. La supervisión del árbol solo se invoca al agotar el timeout del padre, no al terminar con éxito. El código no confirma que todos los descendientes se hayan detenido antes de declarar resultado. El error de limpieza de Windows descrito en la línea base concuerda con actividad residual del proceso o del entorno, sin demostrar por sí solo su causa. La guía promete detener todo el árbol.
- **Corrección, regresión y aceptación.** Definir el alcance de supervisión por plataforma, observar fallos de limpieza y comunicar un estado explícito. Probar finalización del padre, timeout normal y error de limpieza con procesos benignos, comprobación de procesos y liberación del directorio. Publicar garantía fuerte únicamente donde la plataforma haga posible imponerla y medirla.

### HD-05 · Identidad aprobada, vigencia y concurrencia

- **Ubicación y precondición.** Existe una aprobación persistente para el proyecto y su conjunto de declaraciones. [Digest y almacenamiento](../scripts/harness_evidence.py#L76) · [Selección del ejecutable](../scripts/harness_checks.py#L87) · [CLI](../scripts/syncode.py#L131)
- **Evidencia e impacto.** El digest ordena por id aunque la ejecución conserva orden de configuración. El PATH y el artefacto resuelto se calculan después de validar confianza. `Popen` hereda el entorno y no aísla al intérprete o a sus hijos. `approve` y `revoke` son lecturas con reemplazo posterior sin lock compartido. La actualización atómica evita JSON parcial, pero puede perder operaciones concurrentes. La creación exclusiva de clave también tiene una ventana entre crear el nombre y escribir la clave. El gate no comprueba una revocación posterior, y habrá que decidir si es una decisión sobre futuras ejecuciones o también invalida evidencia previa.
- **Corrección, regresión y aceptación.** Definir la identidad revisada, incluyendo orden y ruta resuelta, y declarar qué código y entorno conserva bajo su responsabilidad el propietario del proyecto. Serializar las mutaciones de estado y definir fallos cerrados. Probar concurrencia de dos perfiles sintéticos independientes, cambio legítimo de PATH y orden, revocación y caída durante creación inicial. El usuario debe poder saber qué ejecutará la próxima invocación y qué evidencia mantiene vigencia.

### HD-06 · Ámbito real y fallos de hooks

- **Ubicación y precondición.** Hooks de proyecto aplicados y cargados por el cliente, en sesión raíz o subdirectorio. [Generación](../scripts/harness_adapters.py#L129) · [Handler](../scripts/syncode.py#L260) · [Raíz](../scripts/harness_runtime.py#L72)
- **Evidencia e impacto.** La plantilla no fija una identidad de proyecto en los argumentos del Stop. El handler obtiene raíz del entorno de Claude o del cwd del payload y devuelve 0 sin una raíz utilizable. La sesión de Codex puede indicar un subdirectorio, con alcance distinto de la raíz que activó el hook. Los errores previstos dentro de la consulta devuelven 2, pero errores de arranque, cierre del cliente o timeout se rigen por el proveedor. Claude documenta una opción de bloqueo por fallo, que el adaptador no usa. El guard solo cubre herramientas y patrones enumerados. El soporte efectivo de cada proveedor queda pendiente de H4.
- **Corrección, regresión y aceptación.** Fijar el ámbito desde la instalación local o resolverlo localmente con un contrato inequívoco. Emitir estados explícitos para fallo de configuración y enseñar el comportamiento máximo que soporta cada versión. Conservar el límite de continuaciones y medir raíz/subdirectorio, ausencia, obsolescencia, rechazo, error del hook y coexistencia de políticas en sesiones reales aisladas. [Claude Hooks](https://code.claude.com/docs/en/hooks) · [Codex Hooks](https://learn.chatgpt.com/docs/hooks)

### HD-07 · Copias en el árbol y preservación de bytes

- **Ubicación y precondición.** Apply o Uninstall actualiza archivos existentes. [Respaldos](../scripts/transaction.py#L322) · [Texto base](../scripts/sync.py#L50) · [Desinstalación](../scripts/harness_project.py#L70)
- **Evidencia e impacto.** El flujo natural de H5 dejó seis `.bak.*` visibles en `git status --porcelain --untracked-files=all` y restauró el mismo texto de AGENTS con LF donde el respaldo original tenía CRLF. Los respaldos incluyen el contenido completo anterior, incluso ajustes ajenos. Si contienen información sensible, una inclusión accidental en Git puede exponerla. El inventario puede agregar esas copias, de modo que los checks y la vigencia varían al crearlas o retirarlas. El journal conserva capacidad de recuperación durante la transacción. Uninstall no limpia las copias previamente creadas.
- **Corrección, regresión y aceptación.** Almacenar preimágenes y respaldos en un directorio protegido del perfil, por identidad de proyecto y transacción. Mantener preservación de bytes fuera de bloques gestionados. Validar Apply, actualización, Uninstall, interrupción y recuperación en Windows y POSIX y con destino de backup en otro volumen. Los backups nuevos no deben aparecer en Git ni afectar el inventario. El procedimiento de migración debe preservar respaldos históricos hasta una decisión explícita del propietario.

### HD-08 · Vista previa, propiedad y pasos fuera de transacción

- **Ubicación y precondición.** Plan separado de Apply, archivos de usuario preexistentes o dos operaciones simultáneas. [Plan y borrado](../scripts/harness_project.py#L113) · [Aplicación](../scripts/harness_project.py#L187) · [Reconocimiento de hooks](../scripts/harness_adapters.py#L152) · [Plan global existente](../scripts/sync.py#L329)
- **Evidencia e impacto.** El plan de proyecto muestra tipo y ruta y carece de token de aceptación. La comparación interna bajo lock se refiere a la propia invocación de Apply. La preparación de estado es previa y la eliminación de archivos vacíos es posterior al lock. La propiedad se infiere del texto del comando o presencia de marcadores. Un archivo preexistente vacío puede ser indistinguible de un archivo creado por SYNCODE. Hooks ajenos con una referencia similar al comando pueden clasificarse como propios. No se comprobó una carrera destructiva. El problema de contrato existe aunque la transacción principal se recupere correctamente.
- **Corrección, regresión y aceptación.** Reutilizar la huella de vista previa al pedir aplicación vinculada. Abarcar las mutaciones gestionadas con el mismo lock y journal, y registrar propiedad suficiente para preservar archivos ajenos. Probar cambio legítimo entre vista previa y Apply, conflictos al desinstalar, JSON vacío preexistente, edición concurrente y recuperación antes/después del commit. Un plan obsoleto no altera archivos gestionados.

### HD-09 · Validación global sin inicialización

- **Ubicación y precondición.** Instalación de usuario y trabajo en un proyecto sin configuración de SYNCODE. [Render global](../scripts/harness_adapters.py#L70) · [Declaración de pruebas](../scripts/harness_checks.py#L380) · [Testing](../harnesses/testing/harness.json)
- **Evidencia e impacto.** H3 comprobó instalación de instrucciones, descubrimiento y checks manuales. La ausencia de un comando declarado rechaza todos los perfiles ordinarios observados, pese a la detección útil de dominios. Ejecutar automáticamente un Stop estricto global sobre esos mismos proyectos exigiría por defecto una verificación que no puede alcanzar aceptación completa. El objetivo estratégico de adopción sin inicialización es parcial.
- **Corrección, regresión y aceptación.** Añadir un perfil de inspección de solo lectura con resumen y cobertura explícitos. Mantener la aceptación completa para un proyecto que define su contrato. Documentar el launcher estable y la resolución de raíz. Los siete fixtures deben producir diagnósticos útiles, sin comandos ni escrituras por defecto, y la ausencia de pruebas ejecutadas debe ser visible.

### HD-10 · Archivos y checks con cobertura parcial

- **Ubicación y precondición.** Fallo de Git en un repo reconocido, archivos excluidos, binarios, ilegibles, textos de tamaño superior al límite o volúmenes grandes. [Inventario](../scripts/harness_checks.py#L152) · [Lecturas](../scripts/harness_checks.py#L209) · [Checks](../scripts/harness_checks.py#L278)
- **Evidencia e impacto.** El fallback puede quedar completo bajo reglas de exclusión distintas y conserva la marca Git. La clasificación de repositorio confía en presencia del marcador. `security.secrets` retorna `passed` con omisiones y permite supresión declarada en el propio texto. `frontend.html-lang` toma solo 500 páginas y trata lectura ausente como texto vacío. El límite global se aplica después de capturar la salida de `git ls-files`. En Windows el nombre lógico de rutas y el resultado al inspeccionar reparse points merecen casos propios. La seguridad del escaneo es heurística, con cobertura dependiente de cómo se contó el universo de archivos.
- **Corrección, regresión y aceptación.** Separar archivos omitidos por política de los no inspeccionados por error. Evitar `accepted` cuando el inventario o un check obligatorio pierda cobertura esperada. Documentar y probar exclusiones, supresiones, límites, enlaces internos/externos, junctions, permisos y estados de Git no disponible o inválido. Mantener explícita la naturaleza orientativa de HTML y de las heurísticas de secretos.

### HD-11 · Contratos descriptivos y mensajes

- **Ubicación y precondición.** Uso de catálogo/guía y ampliación de manifiestos. [Esquema](../scripts/harness_registry.py#L281) · [Render](../scripts/harness_adapters.py#L88) · [Comandos de la guía](HARNESS_GUIDE.md#3-uso-en-un-proyecto)
- **Evidencia e impacto.** Herramientas y agentes son metadatos parciales. El render global tiene ordenamiento propio y carga el registro con menos validación que Runtime/Catalog. La guía usa en PowerShell una cadena con intérprete y script completos como destino de `&`, que requiere pasar el ejecutable y sus argumentos por separado. La guía L1 anuncia todos los integrados en `passed`, pero el check TOML orientativo quedó correctamente en `skipped` al faltar el archivo.
- **Corrección, regresión y aceptación.** Unificar los invariantes realmente compartidos y describir el resto como datos informativos. Corregir ejemplos y nombres de estado. Una ampliación inválida debe dar error coherente y los ejemplos deben ejecutarse en shells soportadas. Este ajuste no requiere ampliar el esquema de herramientas ni modernizar el código legado.
