# Evidencia de implementación: reservas, compras y consulta

## Actualización: job periódico de expiración (2026-12-23)

Implementado el plan [`expiration-job-plan.md`](./expiration-job-plan.md) como
un job en segundo plano fuera de las rutas HTTP.

### Componentes y decisiones

- **Puerto transaccional:** `ReservationUnitOfWork.release_expired_reservations`
  en `app/application/ports/reservation_ports.py`, sin detalles de SQLAlchemy.
- **Caso de uso:** `ReleaseExpiredReservations` en
  `app/application/use_cases/release_expired_reservations_use_case.py`. Valida
  el tamaño de lote, abre una unidad de trabajo, ejecuta la operación
  transaccional, confirma y devuelve la cantidad liberada. La hora se normaliza
  a UTC; el job fija una hora UTC única por ejecución y la pasa a todos los
  lotes.
- **Persistencia PostgreSQL:** `release_expired_reservations` selecciona filas
  `state = held`, `expires_at IS NOT NULL` y `expires_at <= now`, ordenadas por
  `expires_at` e `id`, con `LIMIT` y `FOR UPDATE SKIP LOCKED`; el `UPDATE`
  vuelve a comprobar estado y vencimiento. La liberación reactiva de
  `release_reservations` comparte ahora el mismo predicado
  (`_expired_held_conditions`). Una fila `sold` nunca cambia.
- **Índice:** migración `0004_expiration_index` y modelo ORM añaden el índice
  parcial `ix_reservations_expiration_held` sobre `(expires_at, id)` con
  predicado `state = 'held' AND expires_at IS NOT NULL`.
- **Configuración:** `ReservationExpirationSettings` en
  `app/infrastructure/config/reservation.py` y campos en `Settings`:
  `RESERVATION_EXPIRATION_ENABLED` (por defecto `false`, solo `true`/`false`),
  `RESERVATION_EXPIRATION_INTERVAL_SECONDS` (60, rango 1..86400),
  `RESERVATION_EXPIRATION_BATCH_SIZE` (1000, rango 1..10000),
  `RESERVATION_EXPIRATION_MAX_BATCHES` (10, rango 1..1000) y
  `RESERVATION_EXPIRATION_MAX_RUN_SECONDS` (opcional, 1..86400, `None` sin
  límite). Valores inválidos fallan de forma explícita.
- **Job y modos de ejecución:**
  `app/infrastructure/jobs/release_expired_reservations.py` expone
  `ReleaseExpiredReservationsJob.run_once`, `run_forever` (worker local),
  `handle_scheduled_event`/`handler` (Lambda) y CLI con `--once` o worker
  persistente. Deshabilitado no crea motor ni accede a PostgreSQL.
  `MAX_RUN_SECONDS` se comprueba antes de iniciar cada lote, no aborta un lote
  en curso.
- **Intervalo en AWS:** sin estado compartido entre invocaciones, el handler
  decide de forma determinista según el `time` del evento programado y una
  cadencia base de 60 s si la invocación cruza un múltiplo del intervalo; el
  intervalo efectivo mínimo es 60 s. El worker local duerme directamente el
  intervalo configurado. Terraform define EventBridge Scheduler y la Lambda del
  job, pero no se han desplegado.
- **Concurrencia y recuperación:** cada lote es una transacción separada;
  `SKIP LOCKED` permite que dos ejecuciones procesen filas distintas sin
  bloquearse, y la condición de estado/vencimiento evita liberar dos veces la
  misma fila. Un fallo revierte el lote en curso y detiene la ejecución; los
  lotes ya confirmados son recuperables al reintentar.
- **Logs y resultado:** mensajes clave/valor con inicio/fin, hora efectiva,
  lotes, reservas liberadas, duración y código de error normalizado
  (`persistence_error`, `timeout` o `unexpected_error`), sin SQL, excepciones
  internas, claves ni secretos. Resultados distinguen `disabled`,
  `skipped_interval`, `no_expired`, `backlog_exhausted`,
  `max_batches_reached`, `max_run_seconds_reached` y `failed`.
- **Liberación reactiva:** se conserva la liberación de holds vencidos al crear
  una reserva y el rechazo de vencidas al confirmar.

### Pruebas y evidencia ejecutada

Entorno: Windows, Python `3.15.3` en `.venv`, PostgreSQL 18 local, base de
pruebas `applying-interview_test` configurada por `POSTGRES_TEST_DATABASE_URL`.
No se ejecutó `alembic upgrade` contra la base de desarrollo del `.env`.

Comandos ejecutados y resultados reales:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_postgres_expiration_job_integration -v
```

Resultado (última ejecución tras el cambio de CTE): `Ran 10 tests in 20.459s`
— `OK`. Cubre liberación solo de holds
vencidos (límite `expires_at <= now`), `sold` intacta, holds futuros y sin
`expires_at` intactos, 1 500 filas con lotes de 1 000 y límite de lotes,
reintentos idempotentes, deshabilitado/habilitado, configuración desde entorno
con intervalo efectivo en el handler programado, rollback ante fallo con
reintento posterior, dos jobs concurrentes sobre el mismo backlog, confirmación
antes del vencimiento, confirmación después del vencimiento, carrera
confirmación/job y liberación/inserción concurrente del mismo asiento.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Resultado de la última suite completa: `Ran 82 tests in 24.668s` — `OK`
(incluye las 10 de integración del job, las nuevas pruebas de pooling y
`DOCS_ENABLED`, y las suites previas). Detalle de la validación de despliegue en
[`../infraestructure/implementation-notes.md`](../infraestructure/implementation-notes.md).

```powershell
.\.venv\Scripts\python.exe -m app.infrastructure.jobs.release_expired_reservations --once
```

Resultado con el `.env` local (`RESERVATION_EXPIRATION_ENABLED` ausente,
deshabilitado por defecto): salida
`INFO __main__ reservation_expiration_worker_disabled` y código de salida `0`,
sin acceso a PostgreSQL.

También se ejecutó `main(["--once"])` con `RESERVATION_EXPIRATION_ENABLED=true`
y `DATABASE_URL` apuntando a la base aislada `_test` vacía: registró
`reservation_expiration_run_started` con hora UTC, luego
`reservation_expiration_run_finished ... outcome=no_expired batches=1 released=0`
y terminó con código `0`.

Corrección registrada durante la validación: la primera versión de la migración
usó un `revision` de 39 caracteres
(`0004_add_reservation_expiration_index`), que excedía
`alembic_version.version_num varchar(32)` y produjo
`StringDataRightTruncation` al ejecutar `upgrade head` en la base `_test`. Se
acortó a `0004_expiration_index` y renombró el archivo a
`0004_expiration_index.py`; la suite volvió a pasar y aplicó la migración en la
base aislada.

## Estado

Implementación completada en código para los tres endpoints del plan y para el
job periódico de expiración:

- `POST /v1/reservations`
- `POST /v1/purchases`
- `GET /v1/purchases` (actualizado para listar todos los estados)
- job de expiración fuera de HTTP (`app.infrastructure.jobs.release_expired_reservations`)

No se ha desplegado en AWS/Lambda/EventBridge ni se han ejecutado pruebas de
carga. La infraestructura Terraform está definida y validada localmente
(`terraform fmt -check`/`terraform validate`), pero no se ha ejecutado
`terraform plan`/`apply`; ver
[`../infraestructure/implementation-notes.md`](../infraestructure/implementation-notes.md).

## Actualización: `GET /v1/purchases` sin filtro de estado

- Se retiró el filtro `ReservationModel.state == ReservationState.SOLD` del
  listado; ahora devuelve todas las reservas del usuario autenticado,
  incluyendo `held`, `sold` y `released`.
- La respuesta diferencia el estado con `status` (`held`, `sold`, `released`).
  Los holds exponen `expires_at`; las compras vendidas exponen `confirmed_at`
  y `POST /v1/purchases` devuelve `status: "sold"` en lugar de `"confirmed"`.
- El orden del listado usa `created_at` descendente y el id como desempate.
- Pruebas actualizadas: serialización unitaria de los tres estados, contrato
  OpenAPI y pruebas de integración que listan una reserva `held`, una `sold` y
  una `released` sin exponer datos de otros usuarios.
- Validación ejecutada tras el cambio:
  `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` →
  `Ran 39 tests` — `OK` (incluye PostgreSQL local y base `_test`).

## Decisiones aplicadas

- **Máximo de asientos:** configurable por `MAX_SEATS_PER_RESERVATION`
  (opcional), valor por defecto `6`, máximo permitido `6`. `seat_ids` vacío,
  duplicado o inválido devuelve `422`.
- **TTL:** configurable por `RESERVATION_TTL_SECONDS` (opcional), valor por
  defecto `600` segundos; rango validado `1..86400`.
- **Referencia de asientos:** UUID en `seat_ids`.
- **Idempotencia:** ámbito `(user_id, operation, idempotency_key)`; la consulta
  siempre filtra por el usuario autenticado y la operación. Clave obligatoria,
  no vacía, máximo 255 caracteres. Se guarda el código y cuerpo de éxito en la
  misma transacción; un conflicto de disponibilidad revierte y no consume la
  clave.
- **Compra:** derivada de filas `reservations` en estado `sold`, sin tabla
  independiente. Identificador estable: `reservation_request_id` de la reserva
  original. `confirmed_at` se deriva de `reservations.updated_at` de las filas
  vendidas. Confirmar una reserva ya vendida devuelve la compra existente con
  `200`; la primera confirmación y el reintento con la misma clave conservan
  `201`.
- **Errores y validación:** excepciones tipadas en Domain/Application y
  traducción a HTTP en Presentation. Evento/asiento inexistente `404`, asiento
  de otro estadio `422`, asiento no disponible `409`, reserva ajena/inexistente
  `404`, reserva vencida/liberada `409`, conflicto de idempotencia `409`.
- **Formato de respuesta de reservas/compras:**
  `{"status": "success" | "error", "data": ...}` manteniendo códigos HTTP
  RESTful. Las respuestas exitosas de autenticación no se modificaron.
- **Expiración diferida:** `POST /v1/reservations` libera holds vencidos de los
  asientos solicitados dentro de su transacción; `POST /v1/purchases` rechaza
  reservas vencidas o liberadas. La confirmación actualiza solo filas `held`
  vigentes de forma condicionada.

## Migración

Se creó, sin ejecutarla manualmente contra la base de desarrollo:

`app/infrastructure/persistence/migrations/versions/0003_scope_idempotency_key.py`

- `down_revision = "0002_add_reservation_model"`.
- Elimina la restricción única global
  `uq_reservation_requests_idempotency_key` y crea
  `uq_reservation_requests_user_operation_key` sobre
  `(user_id, operation, idempotency_key)`.
- Actualiza el modelo ORM, `docs/data-model.dbml` y las pruebas de metadatos.

La ejecución de las pruebas de integración aplicó automáticamente `upgrade head`
en la base aislada configurada cuyo nombre termina en `_test`
(`applying-interview_test`); no se ejecutó `alembic upgrade` contra la base de
desarrollo del `.env`.

## Componentes añadidos/modificados

- Domain: `Purchase`, métodos de vencimiento/confirmación en `Reservation`,
  excepciones de reserva y autenticación.
- Application: puertos transaccionales, huellas SHA-256 normalizadas, casos de
  uso `CreateReservation`, `ConfirmReservation`, `ListPurchases` y serialización
  de respuestas.
- Infrastructure: `SqlAlchemyReservationUnitOfWork` con bloqueos
  `SELECT ... FOR UPDATE` ordenados por `seat_id`, transiciones condicionadas,
  liberación de holds vencidos, consulta de compras y configuración
  `ReservationSettings`.
- Presentation: routers `/v1/reservations` y `/v1/purchases`, esquemas Pydantic,
  autenticación Bearer, validación de `Idempotency-Key`, sobre de respuesta y
  traducción de errores.
- OpenAPI: generado automáticamente por FastAPI con los contratos nuevos;
  esquemas de sobre de éxito/error incluidos en `/openapi.json`.
- Bruno: colecciones `bruno/reservations` y `bruno/purchases`.
- Documentación: `README.md`, `docs/architecture.md` y `docs/data-model.dbml`.

## Validaciones ejecutadas

Entorno: Windows, Python `3.15.3` en `.venv`, PostgreSQL local 18, base de
pruebas `applying-interview_test` configurada por
`POSTGRES_TEST_DATABASE_URL`.

Comando final ejecutado:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Resultado real de la última ejecución: `Ran 38 tests in 21.088s` — `OK`.

Cobertura de las pruebas añadidas/modificadas:

- Dominio y configuración: TTL/máximo por variables opcionales, límites,
  fingerprints estables, estados de reserva, OpenAPI y fallo cerrado `503`.
- Integración PostgreSQL: reserva de varios asientos, validaciones y errores de
  catálogo, rollback completo ante conflicto, clave no consumida, replay
  idempotente, conflicto por cuerpo distinto, mismo key en usuarios/operaciones
  distintos, carreras concurrentes por el mismo asiento, conjuntos solapados,
  mismo key/contenido concurrente, liberación diferida de holds vencidos,
  rechazo de confirmación vencida/liberada sin consumir clave, confirmación
  simulada idempotente, compra existente con otra clave, propiedad de la reserva,
  listado de compras sin importe/moneda ni datos ajenos, carrera entre
  confirmación y liberación vencida, y TTL/máximo configurables.

Correcciones registradas durante la validación:

1. En la primera ejecución de integración, un evento inexistente producía una
   violación de FK al reclamar la idempotencia antes de validar el catálogo. Se
   reordenó `CreateReservation` para validar evento/asientos antes de reclamar la
   clave; la prueba de evento inexistente pasó a devolver `404` normalizado.
2. En la prueba de carrera entre confirmación y expiración, cuando la liberación
   ganaba la carrera, la confirmación devolvía `409 reservation_not_active` en
   lugar de `reservation_expired`; ambos son resultados válidos de la
   transición condicionada y la prueba se ajustó para admitir ambos códigos,
   verificando que la fila termina `released` y nunca `sold`.

## Actualización: límite de lotes y despliegue (2026-12-23)

- Al validar el despliegue con PostgreSQL 18.7, la prueba de 1 500 reservas con
  lote de 1 000 liberó 1 500 filas en lugar de 1 000. Se comprobó con SQL directo
  que la forma `UPDATE ... WHERE id IN (SELECT ... LIMIT 1000 FOR UPDATE SKIP
  LOCKED)` actualizaba todas las filas vencidas en ese plan de PostgreSQL 18.7,
  mientras la variante CTE respetaba el límite. `release_expired_reservations`
  pasó a usar una CTE `expired_reservations` con `LIMIT` y
  `FOR UPDATE SKIP LOCKED` antes del `UPDATE`; la prueba y la suite completa de
  82 pruebas pasaron (`Ran 82 tests in 24.668s — OK`).
- Se añadió configuración explícita de pooling SQLAlchemy
  (`DATABASE_POOL_SIZE`, `DATABASE_POOL_MAX_OVERFLOW`,
  `DATABASE_POOL_TIMEOUT_SECONDS`, `DATABASE_POOL_RECYCLE_SECONDS`), con
  `5/10/30/300` local y `1/0/10/300` en Terraform por Lambda, y `DOCS_ENABLED`.
- La evidencia del despliegue Terraform, empaquetado y pruebas está en
  [`../infraestructure/implementation-notes.md`](../infraestructure/implementation-notes.md).

## Ajustes de consistencia (2026-12-23)

- Se alineó la validación de `RESERVATION_EXPIRATION_INTERVAL_SECONDS` en
  `Settings` y `ReservationExpirationSettings` con la regla documentada y
  aplicada en Terraform: los valores de `1..60` son válidos y los superiores a
  60 deben ser múltiplos de 60. Un valor como `90` falla explícitamente en vez
  de producir una cadencia irregular en el handler programado.
- Se eliminaron dos `print` de depuración del worker/CLI
  (`intervalo completado` y la línea de arranque con la ruta del archivo); la
  observabilidad queda en los logs clave/valor y los resultados serializados.
- `run_forever` comprueba `stop_event` también antes de la primera ejecución.
- Validación ejecutada:
  `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` →
  `Ran 82 tests in 30.448s` — `OK`.
  `.\.venv\Scripts\python.exe -m app.infrastructure.jobs.release_expired_reservations --once`
  → `outcome=no_expired batches=1 released=0`, código de salida `0`.

## Pendientes no implementados

- Aplicar Terraform/AWS, desplegar en Lambda/API Gateway y EventBridge
  Scheduler, y publicar una URL compartible; la definición ya existe y está
  validada localmente, pero no aplicada.
- Validar en AWS el handler del job, el timeout de Lambda frente a
  `RESERVATION_EXPIRATION_MAX_RUN_SECONDS` y los permisos/secretos configurados
  por Terraform.
- Pre carga/importación de catálogo de estadios, tribunas, asientos y eventos.
- Política de retención/limpieza de claves idempotentes.
- Precios, moneda y pasarela de pago.
- Pruebas de carga/concurrencia representativas para 200 000 compradores y
  40 000 asientos.
- Compatibilidad verificada con PostgreSQL 15 (solo se probó PostgreSQL 18
  local).
