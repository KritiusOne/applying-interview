# ADR-0001: Modelo relacional del inventario de asientos por evento

- Estado: Propuesto
- Fecha: 2026-12-22

## Contexto

El sistema debe reservar uno o varios asientos para un partido, consultar su
disponibilidad y liberar reservas vencidas sin sobreventa. El supuesto funcional
actual es un partido del Mundial en un estadio cuya capacidad completa se ofrece
para ese evento. No se requiere modelar ahora una selección parcial de asientos
vendibles.

Un asiento físico se puede reutilizar en distintos eventos, por lo que su
disponibilidad no debe guardarse como un estado global en `seats`. También se
debe conservar el historial: cuando una reserva se libera, una nueva solicitud
por ese asiento debe crear una asignación nueva, no reescribir la anterior.
Una solicitud puede incluir varios asientos, debe reservarlos todos o ninguno y
los reintentos HTTP no deben duplicar sus efectos.

## Decisión

Se propone separar el mapa físico, el registro idempotente de la solicitud y el
historial de asignaciones:

- `stadiums` contiene los estadios.
- `tribunes` pertenece a un estadio.
- `seats` pertenece a una tribuna, representa un lugar físico y guarda también
  `stadium_id` para consultar directamente el estadio del asiento. Las claves
  foráneas se mantienen individuales.
- `events` referencia el estadio donde ocurre el partido.
- `reservation_requests` contiene una fila por operación idempotente. Registra
  el usuario, operación, `Idempotency-Key`, la huella del contenido normalizado
  y el resultado de operaciones exitosas. `Idempotency-Key` es única
  globalmente entre las filas persistidas. Para crear una reserva, también
  agrupa los asientos de esa solicitud; para confirmar una reserva, apunta a la
  solicitud original.
- `reservations` contiene una fila por asiento asignado, con `id`,
  `reservation_request_id`, `event_id`, `seat_id` y estado. Puede guardar además
  las fechas necesarias para gestionar el vencimiento. Sus filas conservan el
  historial de asignaciones; no se crea una tabla `reservation_seats`.

Los estados de cada asignación son `held`, `sold` y `released`. Un estado
`expired` podría añadirse después si hace falta distinguir la causa de
liberación. Debe existir como máximo una asignación activa o vendida por asiento
y evento, mediante una restricción única parcial sobre `(event_id, seat_id)`
para los estados `held` y `sold`. La restricción no debe incluir `user_id`: dos
usuarios distintos tampoco pueden tener el mismo asiento.

Una solicitud de varios asientos se procesa en una única transacción y en orden
consistente. Si no se puede asignar uno, se revierten todas las asignaciones.
El registro idempotente conserva el resultado de las operaciones exitosas. Si
un asiento no está disponible, se revierten la solicitud y todas sus
asignaciones; el conflicto no consume la clave idempotente y un reintento vuelve
a evaluar la disponibilidad. Un reintento de una operación exitosa con la misma
clave y contenido devuelve el resultado guardado; reutilizar esa clave con
contenido distinto produce un conflicto. Una nueva intención de reserva después
de liberar una anterior requiere una clave nueva.

La expiración solo libera filas que sigan en `held` y estén vencidas. La
confirmación solo cambia una asignación vigente de `held` a `sold`. La operación
de confirmación crea su propio registro en `reservation_requests`, con una clave
idempotente separada y una referencia a la solicitud original.

No se propone una tabla `event_seats` para este supuesto. La unicidad parcial de
las asignaciones por evento y asiento arbitra las solicitudes concurrentes. Si
posteriormente se necesitan atributos específicos por partido, como precios
distintos o asientos fuera de venta, se reconsiderará esa tabla.

## Alternativas consideradas

1. **Guardar disponibilidad directamente en `seats`.** No permite representar
   correctamente la disponibilidad independiente del mismo asiento en eventos
   distintos.
2. **Añadir `event_seats` para cada evento.** Es útil si el inventario o sus
   atributos varían por evento. No se considera necesario ahora solo para
   representar capacidad, dado el supuesto de que se ofrece el estadio completo.
3. **Añadir `reservation_seats` como tabla de detalle.** No se elige: cada fila
   de `reservations` representa directamente una asignación histórica de un
   asiento. La agrupación de una solicitud de varios asientos y su idempotencia
   pertenecen a `reservation_requests`, no a una tabla intermedia de asientos.
4. **No tener un registro de solicitud.** No permite imponer de forma directa
   una clave idempotente única por solicitud cuando esta genera varias filas de
   asignación ni conservar el resultado de una operación exitosa para reproducir
   su respuesta en un reintento.

## Consecuencias

- `reservations` conserva una fila por asiento y por intento de asignación
  aceptado. Una fila `released` permite una asignación posterior; `held` y
  `sold` mantienen ocupado el asiento para ese evento.
- PostgreSQL puede arbitrar intentos simultáneos de asignar el mismo asiento al
  mismo evento mediante la restricción única; los bloqueos en memoria de Lambda
  no son una garantía de exclusión.
- Una asignación vencida debe cambiar a `released` antes de que otra solicitud
  pueda reclamar ese asiento. La expiración y el nuevo intento deben manejar
  esa transición de forma segura.
- `reservation_requests` conserva la idempotencia de operaciones exitosas; los
  conflictos por disponibilidad no generan una fila y pueden reevaluarse en un
  reintento.
- El modelo no implica integrar pagos, SQS ni desplegar varios estadios.

## Pendientes

- Confirmar la propuesta antes de implementar migraciones y repositorios.
- Definir las restricciones que garanticen que el evento de cada asignación
  coincide con el evento de su solicitud.
- Definir cuánto tiempo se conserva la clave y el resultado de una operación
  exitosa.
- Precisar la duración configurable de la reserva y el flujo de confirmación de
  compra sin asumir una pasarela de pago.
