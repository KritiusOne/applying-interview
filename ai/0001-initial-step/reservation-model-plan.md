# Plan: entidades y migración del modelo de reservas

## Propósito y estado

Plan para implementar el modelo propuesto en
[`docs/adr/0001-modelo-relacional-de-reservas.md`](../../../docs/adr/0001-modelo-relacional-de-reservas.md)
y representado en [`docs/data-model.dbml`](../../../docs/data-model.dbml).
La implementación y la ejecución de la migración siguen pendientes; este
documento no afirma que las tablas ya existan.

## Alcance

Crear entidades SQLAlchemy y una revisión Alembic aditiva para:

- `stadiums`
- `tribunes`
- `seats`
- `events`
- `reservation_requests`
- `reservations`

`users` ya existe en la revisión `0001_create_users`. La nueva revisión debe
referenciarla sin recrearla, alterarla ni borrar sus datos. No se crea una tabla
`reservation_seats`: cada fila de `reservations` representa la asignación
histórica de un asiento; `reservation_requests` agrupa una solicitud y conserva
su resultado idempotente.

## Entidades y capas

1. Añadir los modelos ORM correspondientes a las tablas nuevas, heredando de
   `Base` en `app/infrastructure/persistence/models.py` o en módulos de
   persistencia importados desde ese registro. `env.py` obtiene
   `target_metadata` de `Base.metadata`, por lo que Alembic debe cargar todos
   los modelos antes de generar la revisión.
2. Mantener entidades de dominio independientes del ORM. Añadir solo las
   entidades necesarias para expresar el dominio y sus invariantes; no importar
   SQLAlchemy, FastAPI ni PostgreSQL desde Domain.
3. Definir los estados y operaciones como enums de código y usarlos en tipos,
   comparaciones y transiciones, no como literales de texto dispersos:
   - `ReservationState` (`held`, `sold`, `released`) en Domain, porque expresa
     el ciclo de vida de una asignación.
   - `ReservationRequestOperation` (`create_reservation`,
     `confirm_reservation`) y `ReservationRequestOutcome` en Application,
     porque describen la operación idempotente y su resultado. Solo se guardan
     operaciones exitosas; los conflictos de disponibilidad no se persisten.
4. Usar enums de Python en el código en lugar de comparar strings. La
   representación de esos valores en la base de datos se decide al implementar
   los modelos y debe coincidir con las etiquetas de la migración.
5. Mantener sincronizado el DBML con los campos y enums aprobados. Los valores
   definitivos de `ReservationRequestOutcome` deben quedar acordados antes de
   escribir la migración.

## Restricciones del esquema

- Relaciones: estadio–tribunas, tribuna–asientos, estadio–eventos,
  usuario–solicitudes, solicitud–asignaciones, evento–asignaciones y
  asiento–asignaciones.
- `seats.stadium_id` referencia `stadiums.id` para disponer del estadio del
  asiento directamente. Las claves foráneas se mantienen individuales; no se
  agrega una restricción compuesta para comparar el estadio del evento y el del
  asiento.
- Unicidad física del asiento dentro de la tribuna: `(tribune_id, row_label,
  seat_number)`.
- `reservation_requests.idempotency_key` es `NOT NULL` y globalmente única
  entre operaciones exitosas registradas. La huella del contenido permite
  rechazar la reutilización de una clave registrada con otra solicitud. Un
  conflicto de disponibilidad no crea una fila ni consume la clave.
- Como máximo una asignación `held` o `sold` por `(event_id, seat_id)`, mediante
  un índice único parcial de PostgreSQL. Las filas `released` se conservan como
  historial y no participan en ese índice.
- No modificar ni renombrar el índice case-insensitive de email existente
  `uq_users_email_ci`.

## Comportamiento idempotente

- Insertar el registro de la solicitud y todas sus asignaciones dentro de la
  misma transacción.
- Si algún asiento no está disponible, revertir la transacción completa. No se
  conservan asignaciones parciales ni una fila idempotente; un reintento vuelve
  a evaluar la disponibilidad y puede tener éxito más adelante.
- Si la operación tiene éxito, persistir la clave, la huella y el resultado.
  Repetir esa clave con la misma huella devuelve el resultado exitoso original;
  usarla con otra huella produce conflicto.
- La unicidad de la clave en PostgreSQL arbitra solicitudes concurrentes con la
  misma clave. El caso de uso debe recuperar y devolver el resultado ya
  confirmado cuando corresponda.

## Migración aditiva y atómica

1. Crear una única revisión nueva, hija de `0001_create_users`, con operaciones
   explícitas para crear los tipos enum, las seis tablas, las claves foráneas,
   las restricciones y los índices nuevos.
2. Escribir la revisión manualmente o revisar cada operación generada antes de
   aceptarla. No incluir `drop_table("users")`, `drop_all()`, `create_all()` ni
   operaciones de borrado/recreación del esquema existente en `upgrade()`.
3. Crear objetos en orden de dependencias: tipos enum; `stadiums`; `tribunes`;
   `seats`; `events`; `reservation_requests`; `reservations`; y sus índices.
4. Ejecutar toda la revisión dentro de la transacción que Alembic abre en
   `app/infrastructure/persistence/migrations/env.py`. PostgreSQL soporta estas
   operaciones DDL transaccionalmente. No usar `autocommit_block`, commits
   manuales ni varias conexiones para partir la revisión.
5. Si `upgrade()` falla, la transacción debe revertir todos los objetos de esa
   revisión. `downgrade()` puede retirar únicamente los objetos creados por
   esta revisión, en orden inverso; nunca debe borrar `users` ni modificar la
   revisión anterior. El uso normal para aplicar cambios es `upgrade head`, no
   `downgrade`.
6. La API no debe ejecutar migraciones ni refrescar el esquema al arrancar. No
   introducir llamadas a `Base.metadata.create_all()`/`drop_all()` ni ejecutar
   Alembic desde el startup de FastAPI. Alembic es el único mecanismo explícito
   de evolución del esquema.

## Comandos PowerShell

Ejecutar desde la raíz del repositorio y comprobar antes que `DATABASE_URL`
apunta a la base prevista, nunca a una base compartida o de producción.

Consultar la revisión aplicada:

```powershell
.\.venv\Scripts\alembic.exe current
```

Crear el archivo de revisión nuevo:

```powershell
.\.venv\Scripts\alembic.exe revision -m "add reservation model"
```

Después de escribir y revisar la migración, aplicarla:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

Verificar el resultado:

```powershell
.\.venv\Scripts\alembic.exe current
```

`upgrade head` es el comando exacto para aplicar la migración. No ejecutarlo
hasta revisar el URL y la revisión generada. El comando aplica las revisiones
pendientes; no elimina tablas existentes ni se ejecuta automáticamente al
iniciar la API.

## Criterios de aceptación

- Una revisión nueva con `down_revision = "0001_create_users"` crea únicamente
  los objetos del modelo de reservas.
- Una base que ya tiene `users` y datos conserva la tabla, el índice y sus datos
  tras `upgrade head`.
- Una base vacía puede aplicar ambas revisiones en orden.
- Los estados y operaciones se usan mediante enums tipados en código; no hay
  comparaciones de estado con strings literales en casos de uso o repositorios.
- Una solicitud fallida por disponibilidad no deja filas de asignación ni
  consume su clave idempotente; una solicitud exitosa sí permite reproducir su
  resultado ante reintentos.
- Una falla durante la revisión no deja una parte del esquema nuevo aplicada.
- La ruta normal de arranque de FastAPI no crea, borra ni migra tablas.
- `alembic current` después de aplicar la revisión muestra la nueva revisión.

## Validación pendiente

- Revisar a mano el `upgrade()` y `downgrade()` de la nueva revisión antes de
  ejecutarla.
- Aplicar la migración primero a una base de pruebas aislada con
  `DATABASE_URL` configurada explícitamente.
- Inspeccionar que las tablas/índices creados coincidan con el DBML y probar que
  `users` y sus datos no se modificaron.
- Ejecutar la suite existente y añadir pruebas de persistencia para las nuevas
  restricciones. Las carreras de reserva se validarán cuando los casos de uso
  estén implementados.
