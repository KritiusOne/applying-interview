# Plan: reservas, confirmación simulada y consulta de compras

## Propósito y estado

Registrar el alcance acordado para implementar las operaciones mínimas de
reservas y ventas. Este documento es un plan: los flujos HTTP, casos de uso,
repositorios y pruebas de comportamiento descritos aquí todavía no están
implementados. No afirma que haya despliegues ni pruebas de concurrencia
ejecutadas.

El diseño complementa el
[modelo de reservas existente](../0001-initial-step/reservation-model-plan.md)
y la [arquitectura general](../../docs/architecture.md). Si una propuesta previa
no coincide con las decisiones anotadas aquí, prevalecen las decisiones de este
documento para este alcance.

En este documento, **acordado** identifica decisiones confirmadas en la
conversación; **propuesto** identifica detalles de contrato o implementación
que todavía pueden revisarse al cerrar OpenAPI.

## Alcance acordado

Se propone implementar únicamente estas tres operaciones de negocio:

1. Reservar uno o varios asientos para un evento, todos o ninguno.
2. Confirmar una reserva como compra simulada, sin procesar ni afirmar un pago.
3. Consultar las compras del usuario autenticado.

No se añaden CRUD de usuarios, estadios, tribunas, asientos, eventos o reservas.
El catálogo de eventos y asientos se precarga fuera de estos endpoints. El
mecanismo concreto para esa precarga no está definido todavía.

## Contrato HTTP propuesto

Todas las rutas son versionadas y requieren
`Authorization: Bearer <JWT>`. El usuario se obtiene del JWT validado; el
cliente no puede elegir el `user_id` propietario de la solicitud.

| Método y ruta | Propósito | Idempotencia | Respuesta principal |
|---|---|---|---|
| `POST /v1/reservations` | Crear una reserva temporal de varios asientos | `Idempotency-Key` obligatorio | `201 Created`, reserva y vencimiento |
| `POST /v1/purchases` | Confirmar una reserva y crear una compra simulada | `Idempotency-Key` obligatorio | `201 Created`, compra confirmada |
| `GET /v1/purchases` | Listar las compras del usuario autenticado | No aplica: lectura | `200 OK`, lista de compras |

No se necesita un endpoint `/confirm` separado: la confirmación es la operación
de creación de compra. No se incluye `GET /v1/purchases/{id}` en el primer
alcance; la lista puede contener toda la información acordada de cada compra.
Tampoco se incluyen endpoints de disponibilidad, estado de reserva, liberación
manual o administración del catálogo.

### `POST /v1/reservations`

Cabeceras:

- `Authorization: Bearer <JWT>`
- `Idempotency-Key: <valor opaco del cliente>`

Cuerpo propuesto:

```json
{
  "event_id": "uuid",
  "seat_ids": ["uuid", "uuid"]
}
```

El `user_id` se deriva del usuario autenticado. `seat_ids` debe contener
identificadores únicos y no vacíos. Los asientos deben corresponder al estadio
del evento.

Respuesta `201 Created`: identificador de reserva, evento, asientos, estado
`held` y `expires_at`. La reserva pública agrupa todos los asientos de la misma
solicitud; en el esquema actual ese identificador corresponde a
`reservation_request_id`, mientras que cada fila `reservations` representa un
asiento.

Si cualquier asiento no puede reservarse, la operación completa falla con
`409 Conflict`; no se dejan asientos parcialmente asignados.

### `POST /v1/purchases`

Cabeceras:

- `Authorization: Bearer <JWT>`
- `Idempotency-Key: <valor opaco del cliente>`

Cuerpo propuesto:

```json
{
  "reservation_id": "uuid"
}
```

La compra solo puede confirmar una reserva del usuario autenticado. En una
transacción, la aplicación comprueba que todos sus asientos sigan en estado
`held` y que la reserva no haya vencido; entonces los cambia a `sold`. Esta es
una confirmación simulada de venta, no una operación de pago.

Una reserva vencida o liberada da `409 Conflict`. Una reserva de otro usuario o
que no exista no debe revelar información ajena; se responderá con `404 Not
Found`. Repetir la solicitud con la misma clave reproduce la respuesta exitosa
guardada. Confirmar otra vez una reserva ya vendida no crea una segunda compra;
devuelve la compra ya existente.

### `GET /v1/purchases`

Devuelve exclusivamente las compras confirmadas del usuario autenticado. Cada
elemento incluirá:

- identificador estable de compra;
- evento (identificador, nombre y fecha si está definida);
- asientos (tribuna, fila y número);
- fecha de confirmación;
- estado confirmado.

No se devuelve importe ni moneda: el modelo actual no define precios y no hay
pasarela de pago en el alcance. Para mantener pequeño el MVP, se propone derivar
la compra de las filas de reserva confirmadas, sin CRUD ni tabla independiente
de compras.

## Idempotencia: acuerdos y propuesta técnica

- **Acordado:** los dos `POST` son idempotentes; guardar y reproducir los éxitos,
  sin consumir la clave cuando la reserva falla por disponibilidad. El `GET` no
  necesita clave.
- **Propuesto:** limitar la unicidad a usuario, operación y clave:
  `(user_id, operation, idempotency_key)`. Una clave puede reutilizarse en otra
  operación, pero no para cambiar la solicitud de la misma operación.
- Se calcula una huella estable del contenido normalizado. Para reservas, la
  huella incluye evento y asientos (IDs normalizados y ordenados); para compras,
  incluye el identificador de reserva.
- **Propuesto:** misma clave y misma huella reproduce el código y cuerpo exitosos
  originalmente almacenados.
- **Propuesto:** misma clave con una huella diferente da `409 Conflict`.
- Un conflicto de disponibilidad no consume la clave. Un reintento vuelve a
  comprobar el estado actual y puede tener éxito más tarde.
- La reclamación de la clave, el cambio de estado y el cuerpo de respuesta se
  guardan en la misma transacción PostgreSQL. No debe persistirse una solicitud
  incompleta si la operación falla.
- Las restricciones únicas de PostgreSQL arbitran solicitudes concurrentes
  con la misma clave; el perdedor recupera la respuesta ya confirmada.
- No se ha acordado una ventana de retención para claves; definirla antes de
  purgar registros exitosos.

El esquema actual tiene una clave globalmente única. Si se aprueba el ámbito
propuesto, reemplazarla por la restricción compuesta mediante una migración
aditiva, actualizando el modelo ORM, Alembic y sus pruebas.

## Consistencia, estados y expiración

- PostgreSQL es la fuente de verdad. No usar locks en memoria de la API o de
  Lambda para garantizar exclusión.
- Para varios asientos, bloquear las filas en orden determinista, revalidar el
  estado dentro de la transacción y confirmar todos o ninguno.
- Mantener la restricción única parcial existente para impedir dos reservas
  `held` o `sold` del mismo asiento para un evento.
- **Acordado:** la duración inicial de la reserva es de **10 minutos** y es
  configurable; el cliente no puede ampliar el plazo.
- **Propuesto:** configurar el valor en el servidor mediante
  `RESERVATION_TTL_SECONDS=600`.
- La confirmación solo cambia filas que continúan `held` y cuyo `expires_at`
  sea posterior al instante actual. La operación de expiración futura solo
  cambiará holds todavía vigentes y vencidos a `released`; nunca filas `sold`.
- La liberación automática periódica queda **aplazada como pendiente grande**.
  No forma parte de estos tres endpoints ni de esta primera implementación.
- Hasta que exista el proceso periódico, se propone que
  `POST /v1/reservations` marque como `released`, dentro de su propia
  transacción, los holds vencidos de los asientos solicitados antes de verificar
  disponibilidad. Así un hold vencido no bloquea la reutilización del asiento.
  `POST /v1/purchases` debe rechazar reservas vencidas, aunque el proceso
  periódico aún no haya actualizado su estado.

## Capas y responsabilidades

- **Presentation:** routers de reservas y compras, esquemas Pydantic,
  autenticación, validación y traducción de errores HTTP.
- **Application:** casos de uso para crear reserva, crear/confirmar compra y
  listar compras. Coordina la transacción y aplica autorización por propietario.
- **Domain:** estados e invariantes de reserva/compra, sin depender de FastAPI,
  SQLAlchemy, PostgreSQL o AWS.
- **Infrastructure:** configuración del TTL, adaptadores PostgreSQL,
  repositorios y composición de dependencias.
- **Alembic:** migración aditiva para el índice de idempotencia compuesto y
  cualquier ajuste de esquema estrictamente necesario. No ejecutar migraciones
  automáticamente al iniciar la API.

El catálogo se carga por una vía externa a la API de este alcance. No se debe
añadir CRUD de catálogo para hacer posible la reserva.

## Estado del código relacionado

- Existe la entidad de dominio
  [`Reservation`](../../app/domain/entities/reservation.py) con estados
  `held`, `sold` y `released`.
- El puerto
  [`reservation.py`](../../app/application/ports/reservation.py) declara
  operaciones y resultado idempotentes, pero no implementa casos de uso.
- Los modelos de estadio, tribuna, asiento, evento, solicitud idempotente y
  reserva, junto con la migración inicial del esquema, ya existen en
  [`models.py`](../../app/infrastructure/persistence/models.py) y
  [`0002_add_reservation_model.py`](../../app/infrastructure/persistence/migrations/versions/0002_add_reservation_model.py).
- No están implementados los routers/casos de uso/repositorios de estos tres
  flujos ni las pruebas de comportamiento y concurrencia.
- Las pruebas existentes verifican metadatos y restricciones de PostgreSQL,
  no la ejecución concurrente de las operaciones:
  [`test_reservation_model.py`](../../tests/test_reservation_model.py) y
  [`test_postgres_reservation_constraints.py`](../../tests/test_postgres_reservation_constraints.py).

## Fases de implementación

1. **Cerrar el contrato en OpenAPI.** Confirmar esquemas, formato de
   `Idempotency-Key`, estructura de respuestas, errores y máximo permitido de
   asientos por reserva. Ese máximo aún no está decidido.
2. **Ajustar modelo y configuración.** Añadir el TTL configurable con valor
   inicial de 600 segundos y, si se aprueba, migrar la unicidad de la clave a
   `(user_id, operation, idempotency_key)`.
3. **Implementar dominio y aplicación.** Añadir casos de uso y puertos
   transaccionales tipados para reservar, confirmar y consultar compras.
4. **Implementar persistencia PostgreSQL.** Reclamar idempotencia y modificar
   filas en una transacción; bloquear asientos en orden consistente; filtrar
   compras por el usuario propietario; liberar holds vencidos afectados por la
   solicitud de reserva.
5. **Exponer los tres endpoints.** Añadir validación Pydantic, dependencia JWT,
   respuestas y errores normalizados; actualizar OpenAPI y ejemplos `.http` o
   colección existente.
6. **Validar.** Ejecutar pruebas unitarias/API y pruebas de integración
   PostgreSQL en una base aislada cuyo nombre termine en `_test`. Registrar
   solo comandos y resultados realmente ejecutados.
7. **Pendiente separado: expiración periódica.** Diseñar e implementar un
   proceso que localice holds vencidos por lotes y los libere con transiciones
   condicionadas. Decidir posteriormente el planificador y despliegue; no
   añadirlo ahora como un cuarto endpoint.

## Criterios de aceptación

- Una reserva válida de varios asientos crea todos los holds o ninguno.
- Dos solicitudes concurrentes por el mismo asiento no pueden obtener ambas
  una reserva activa.
- Una solicitud fallida por disponibilidad no deja asignaciones parciales ni
  consume su clave idempotente.
- Reintentar una operación exitosa con la misma clave y el mismo contenido
  devuelve la misma respuesta; cambiar el contenido produce `409`.
- La misma clave se puede usar de forma independiente para otra operación o
  usuario, conforme al ámbito compuesto definido.
- Solo el propietario puede confirmar su reserva o leer sus compras.
- Una compra requiere que todos los asientos sigan reservados y vigentes; las
  confirmaciones repetidas no producen una venta adicional.
- Un hold vencido no bloquea que `POST /v1/reservations` reserve ese asiento.
- La consulta de compras no expone importe ni datos de otros usuarios.
- No se afirma que haya procesamiento de pagos, expiración periódica,
  despliegue o pruebas de carga/concurrencia hasta implementarlos y verificarlos.

## Pruebas previstas

- Reservar un asiento disponible, varios asientos y entradas inválidas.
- Dos reservas concurrentes por el mismo asiento; carreras con conjuntos
  solapados; garantizar rollback completo si un asiento falla.
- Repetición idempotente concurrente con la misma clave y contenido.
- Reutilización de clave con cuerpo diferente; mismo texto de clave en usuarios
  distintos y operaciones distintas.
- Conflicto de disponibilidad seguido de reintento con la misma clave.
- Confirmar una reserva vigente, vencida, liberada, inexistente y de otro
  usuario.
- Carrera entre confirmación y liberación vencida; la transición condicionada
  permite solo un resultado correcto.
- Reintento de confirmación y doble envío con claves diferentes, sin duplicar
  compra ni vender asientos más de una vez.
- `GET /v1/purchases` incluye solo compras confirmadas del usuario autenticado.
- Ejecutar pruebas de restricciones y carreras contra PostgreSQL aislado; los
  dobles de repositorio no sustituyen las pruebas de concurrencia reales.

## Pendientes fuera del alcance inmediato

- Implementar el proceso periódico de expiración automática y seleccionar su
  mecanismo de ejecución.
- Definir el método de precarga/importación de eventos y asientos.
- Acordar el máximo de asientos por reserva y otros límites antiabuso.
- Definir una política de retención/limpieza de registros idempotentes.
- Definir precios, moneda y pasarela de pago si se incorporan en el futuro.
- Ejecutar pruebas de carga representativas antes de declarar capacidad para el
  escenario de 200 000 compradores y 40 000 asientos.
