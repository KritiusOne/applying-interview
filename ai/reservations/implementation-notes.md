# Evidencia de implementación: reservas, compras y consulta

## Estado

Implementación completada en código para los tres endpoints del plan:

- `POST /v1/reservations`
- `POST /v1/purchases`
- `GET /v1/purchases` (actualizado para listar todos los estados)

No se ha desplegado en AWS/Lambda ni se han ejecutado pruebas de carga. No hay
pasarela de pago ni proceso periódico de expiración.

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

## Pendientes no implementados

- Proceso periódico de expiración automática y elección de su planificador.
- Pre carga/importación de catálogo de estadios, tribunas, asientos y eventos.
- Política de retención/limpieza de claves idempotentes.
- Precios, moneda y pasarela de pago.
- Terraform/AWS, despliegue en Lambda/API Gateway y URL compartible.
- Pruebas de carga/concurrencia representativas para 200 000 compradores y
  40 000 asientos.
- Compatibilidad verificada con PostgreSQL 15 (solo se probó PostgreSQL 18
  local).
