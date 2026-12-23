# Plan: proceso periódico de expiración de reservas

## Propósito

Definir e implementar un proceso separado de la API que pase reservas vencidas
de `held` a `released`.

El proceso será un **job en segundo plano**, no un trigger ni un procedimiento
almacenado de PostgreSQL.

## Decisiones iniciales

- Controlar por variables de entorno si el job está habilitado, cada cuánto
  ejecuta y cuántos lotes procesa por ejecución.
- Proponer inicialmente un intervalo de 60 segundos, lotes de 1 000 reservas y
  un máximo de 10 lotes por ejecución.
- Terminar cuando no quede trabajo o se alcance el máximo configurado.
- Usar PostgreSQL como árbitro de la transición.
- Mantener la liberación reactiva actual al crear una reserva como optimización.
- No exponer un endpoint HTTP para la liberación manual.

Los valores iniciales son propuestas y deben validarse con pruebas. Cambiar las
variables no requiere editar el código, pero el proceso debe reiniciarse o
recibir una nueva configuración de despliegue para leer los valores nuevos.

## Flujo objetivo

1. El planificador inicia una ejecución del job.
2. La ejecución toma una hora efectiva normalizada a UTC.
3. El job solicita un lote de reservas vencidas.
4. PostgreSQL selecciona reservas `held` cuyo `expires_at` haya llegado.
5. PostgreSQL cambia esas reservas a `released` y actualiza `updated_at`.
6. El job confirma la transacción y registra el resultado.
7. La ejecución repite la operación hasta agotar el backlog o alcanzar el límite.

El job no debe liberar filas basándose en objetos cargados previamente sin
revalidar su estado en la base de datos.

## Archivos a modificar o añadir

### Puerto transaccional

Modificar `app/application/ports/reservation_ports.py`.

Agregar una operación de la unidad de trabajo similar a:

```python
def release_expired_reservations(
    self,
    *,
    now: datetime,
    limit: int,
) -> int: ...
```

El puerto debe representar una operación transaccional y no exponer SQLAlchemy,
PostgreSQL ni otros detalles de persistencia.

### Caso de uso

Crear:

```text
app/application/use_cases/release_expired_reservations_use_case.py
```

La clase `ReleaseExpiredReservations` debe:

- Obtener la hora efectiva normalizada a UTC.
- Validar que el tamaño del lote sea válido.
- Abrir una unidad de trabajo.
- Solicitar el lote vencido.
- Confirmar la transacción.
- Devolver el número de reservas liberadas.

No debe contener SQL ni lógica específica de PostgreSQL.

### Persistencia PostgreSQL

Modificar `app/infrastructure/persistence/reservation_unit_of_work.py`.

La implementación debe seleccionar y actualizar solo filas que cumplan todas
estas condiciones:

- `state = held`.
- `expires_at IS NOT NULL`.
- `expires_at <= now`.

La selección debe estar limitada y ordenada por `expires_at` e identificador.
Se recomienda usar `FOR UPDATE SKIP LOCKED` para permitir que ejecuciones
concurrentes procesen lotes diferentes.

Esquema SQL conceptual:

```sql
UPDATE reservations
SET state = 'released',
    updated_at = :now
WHERE id IN (
    SELECT id
    FROM reservations
    WHERE state = 'held'
      AND expires_at IS NOT NULL
      AND expires_at <= :now
    ORDER BY expires_at, id
    LIMIT :limit
    FOR UPDATE SKIP LOCKED
)
```

La actualización también debe volver a comprobar el estado y el vencimiento.
Una reserva `sold` nunca debe pasar a `released`.

### Punto de entrada del job

Crear:

```text
app/infrastructure/jobs/release_expired_reservations.py
```

El punto de entrada debe:

- Crear el motor y la fábrica de sesiones.
- Construir el caso de uso y su unidad de trabajo.
- No realizar trabajo si `RESERVATION_EXPIRATION_ENABLED` está deshabilitado.
- Esperar el intervalo configurado entre ejecuciones si opera como worker
  persistente.
- Ejecutar el número máximo configurado de lotes por ejecución.
- Detenerse cuando no haya filas liberadas o se alcance el límite configurado.
- Devolver o registrar la cantidad liberada.

No debe usar locks en memoria de una instancia de Lambda como garantía de
exclusión. PostgreSQL es el árbitro de las modificaciones.

## Configuración

Extender `app/infrastructure/config/reservation.py` con configuración propia del
job:

- `RESERVATION_EXPIRATION_ENABLED`, booleano, propuesta inicial `false` para
  evitar activar el proceso accidentalmente.
- `RESERVATION_EXPIRATION_INTERVAL_SECONDS`, entero positivo, propuesta inicial
  `60`.
- `RESERVATION_EXPIRATION_BATCH_SIZE`, entero positivo, propuesta inicial
  `1000`.
- `RESERVATION_EXPIRATION_MAX_BATCHES`, entero positivo, propuesta inicial
  `10`.
- `RESERVATION_EXPIRATION_MAX_RUN_SECONDS`, opcional.

Validaciones mínimas:

- Parsear el booleano con valores aceptados explícitos (`true`/`false`).
- El intervalo, el tamaño del lote y el máximo de lotes deben ser mayores que
  cero.
- Los máximos deben estar dentro de límites razonables.
- La duración no debe ser configurable por el cliente HTTP.
- Los valores inválidos deben impedir el arranque de manera explícita.

Mantener el job independiente de la configuración del TTL de creación de
reservas. Leer estas variables al construir la configuración del job; no
codificar sus valores en el caso de uso.

## Concurrencia

Cada ejecución puede obtener el mismo instante de vencimiento.

Diseño seguro:

- Cada lote usa `FOR UPDATE SKIP LOCKED`.
- La actualización vuelve a comprobar `held` y vencimiento.
- Una confirmación vencida no puede cambiarse a `sold`.
- Dos ejecuciones no pueden liberar dos veces la misma fila.
- Una ejecución solo puede marcar filas que siguen siendo `held`.
- Las confirmaciones y liberaciones compiten mediante el estado y el
  vencimiento reales almacenados en PostgreSQL.

No hace falta una tabla de bloqueo global. Si se ejecutan múltiples workers,
deben compartir el diseño anterior y confiar en PostgreSQL.

## Ejecución periódica

Recomendación inicial para AWS:

- Lambda que ejecuta una invocación acotada del job.
- EventBridge como disparador periódico.
- `RESERVATION_EXPIRATION_ENABLED` y `RESERVATION_EXPIRATION_MAX_BATCHES`
  controlan desde la configuración de entorno si la invocación trabaja y cuánto
  trabajo realiza.
- Para que `RESERVATION_EXPIRATION_INTERVAL_SECONDS` sea efectivo en Lambda,
  EventBridge debe invocar con una cadencia base fija y la Lambda debe omitir
  invocaciones hasta que se cumpla el intervalo configurado. Con una cadencia
  base de un minuto, el intervalo efectivo mínimo será de un minuto y los
  intervalos mayores deben expresarse en múltiplos de esa cadencia.
- Si se requiere un intervalo arbitrario o menor a un minuto, configurar la
  programación de EventBridge mediante IaC; cambiar una variable de entorno por
  sí solo no cambia el cron del servicio externo.
- Timeout de Lambda mayor que el límite de duración del job.
- Infraestructura futura bajo `infra/terraform/`.
- El job fuera de las rutas HTTP de la API.

No mezclar archivos Terraform dentro del paquete Python.

El entorno local puede ejecutar el mismo worker persistente mediante una línea
de comandos. En ese modo, el intervalo de entorno determina directamente el
tiempo de espera entre ejecuciones; no hace falta exponerlo como una ruta HTTP.

## Liberación reactiva existente

Conservar la liberación actual al crear una reserva:

- Bloquear las filas activas del evento y los asientos solicitados.
- Liberar únicamente holds vencidos de esos asientos.
- Revalidar disponibilidad dentro de la transacción.
- Mantener orden consistente de asientos y bloqueos.

La liberación reactiva es una optimización acotada. El job periódico sigue
siendo responsable de liberar vencimientos que no sean solicitados nuevamente.

Ambas vías deben compartir la misma regla:

```text
solo held + expires_at <= now -> released
```

## Logs y observabilidad

Registrar, sin datos sensibles:

- Inicio y fin de ejecución.
- Hora efectiva usada para detectar vencimientos.
- Cantidad de lotes procesados.
- Cantidad de reservas liberadas.
- Tiempo total de ejecución.
- Código o descripción normalizada de errores.

El job debe permitir distinguir:

- Ejecución sin vencimientos.
- Ejecución que agotó el backlog.
- Ejecución detenida por límite de duración o lotes.
- Ejecución fallida.

No registrar contraseñas, tokens, claves idempotentes ni detalles internos de
consultas en los logs.

## Pruebas unitarias

Agregar pruebas para:

- Job sin reservas vencidas: cero liberadas.
- Solo holds vencidos pasan a `released`.
- Una reserva `sold` vencida permanece `sold`.
- Un hold futuro no se modifica.
- Dos ejecuciones no duplican cambios.
- El límite de lote evita modificar más filas de las configuradas.
- Un lote vacío termina correctamente.
- Un fallo deja la transacción sin cambios parciales.
- Valores inválidos de configuración fallan de manera explícita.
- Job deshabilitado: no accede a PostgreSQL ni modifica filas.
- El intervalo y máximo de lotes configurados se respetan.

Los dobles de repositorio pueden probar el caso de uso, pero no sustituyen las
pruebas reales de concurrencia en PostgreSQL.

## Pruebas de integración

Crear una base aislada cuyo nombre termine en `_test`.

Probar:

- Liberar 1 500 filas con lotes de 1 000.
- Confirmación mientras el job expira la reserva.
- Confirmación antes del vencimiento.
- Confirmación después del vencimiento.
- Dos ejecuciones concurrentes sobre el mismo backlog.
- Liberación e inserción concurrentes del mismo asiento.
- Reintentos del job.
- Una reserva `sold` nunca pasa a `released`.
- Los límites de lotes se respetan.
- La configuración deshabilitada o habilitada desde entorno se respeta.
- El intervalo configurado determina la cadencia efectiva de ejecución según el
  mecanismo de despliegue.

Para las carreras usar bloqueos transaccionales y llamadas concurrentes reales
contra PostgreSQL; no usar solo operaciones secuenciales o mocks.

## Criterios de aceptación

- Las reservas vencidas pasan una sola vez a `released`.
- Las reservas `sold` nunca cambian.
- Los holds futuros no cambian.
- El job deshabilitado no modifica filas.
- Habilitación, intervalo y cantidad máxima de lotes pueden cambiarse mediante
  variables de entorno sin cambios en el código.
- Dos ejecuciones no producen cambios duplicados ni estados incorrectos.
- Confirmación y liberación producen solo un resultado válido.
- El job termina sin consumir memoria ilimitada.
- Los lotes son recuperables ante un fallo.
- Los logs permiten auditar una ejecución.
- Las pruebas de PostgreSQL pasan en una base aislada `_test`.
- No se afirma despliegue, capacidad o compatibilidad sin haberlas ejecutado y
  verificadas.

## Documentación

Actualizar después de implementar:

- `docs/architecture.md`, con el flujo del job y sus límites.
- `ai/reservations/implementation-notes.md`, con decisiones y evidencia real.
- `README.md`, con variables y ejecución local.
- Evidencia de comandos y resultados ejecutados en `ai/`.

No declarar implementado hasta ejecutar el job y las pruebas de integración.
