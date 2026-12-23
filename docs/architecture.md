# Arquitectura de la API

## Alcance y estado

Diseño lógico de la API de reservas. El alcance actual es el backend; no se
planifica implementar un frontend. La infraestructura AWS está desplegada en
`us-east-2` con Terraform en `infra/terraform/`: API Gateway HTTP API, Lambda de
la API, Lambda del job, EventBridge Scheduler y la instancia RDS existente
`database-1` (PostgreSQL 18.3) dentro de la VPC, subredes y SG `default`. La URL
pública de la prueba técnica es
`https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`. El estado de
Terraform es local y no versionado; no se han ejecutado pruebas de carga.

En código están implementados autenticación (signup/login/consulta), reserva
temporal de uno o varios asientos, confirmación simulada de compra, consulta de
compras del usuario autenticado y un job de expiración periódica por lotes fuera
de las rutas HTTP. Terraform aplicó API Gateway HTTP API, las dos Lambdas,
EventBridge Scheduler, permisos, logs y alarmas básicas sobre la VPC/subredes/SG
`default` y la RDS existente. En la prueba técnica del 2026-12-23 se aplicaron
migraciones (`0004_expiration_index`) y un catálogo mínimo y se ejecutaron
pruebas de humo reales; la evidencia está en
[`ai/infraestructure/implementation-notes.md`](../ai/infraestructure/implementation-notes.md).
Las pruebas de carga representativas siguen pendientes.

## Stack y alcance funcional

- Python 3.12+, FastAPI, Pydantic v2 y Mangum. El runtime objetivo de Lambda es
  Python 3.15 (`python3.15`, confirmado en la documentación de AWS) y el entorno
  local verificado es Python 3.15.3.
- PostgreSQL administrado como fuente de verdad; mínimo documentado 15+,
  instancia RDS existente `database-1` PostgreSQL `18.3` en `us-east-2` (base
  `ticketing`, rol `ticketing_app`, TLS con `sslmode=require`) y entorno local de
  pruebas PostgreSQL 18.7.
- Terraform `1.17.3` con provider `hashicorp/aws` `6.75.0` como IaC en
  `infra/terraform/`, con estado local no versionado; usa data sources de la
  VPC/subredes/SG `default` existentes para las Lambdas y no crea VPC/NAT,
  Secrets Manager, SQS, DLQ ni RDS.
- Despliegue actual: API Gateway HTTP API `8qhebu1bl9` + Lambda API
  `ticketing-dev-api` y EventBridge Scheduler + Lambda del job
  `ticketing-dev-expiration-job`, aplicados en AWS `us-east-2` con pruebas de
  humo reales.
- El alcance funcional previsto incluye registro/login propio con JWT,
  disponibilidad, reservas temporales, consulta de estado y expiración. No hay
  integración de pago ni SQS en el alcance actual.

## Vista lógica

```mermaid
flowchart LR
    caller[Consumidor externo de la API<br/>cliente no especificado]
    gateway[API Gateway HTTP API<br/>stage $default, ruta proxy]
    api[Lambda API<br/>FastAPI + Mangum<br/>app.main.handler]
    db[(PostgreSQL 18.3<br/>RDS database-1<br/>VPC/SG default, TLS)]
    scheduler[EventBridge Scheduler<br/>rate(1 minute), sin input]
    worker[Lambda del job de expiración<br/>handler de release_expired_reservations]
    tf[Terraform<br/>infra/terraform — aplicado en us-east-2]

    subgraph app[Aplicación FastAPI — monolito modular]
        presentation[Presentation<br/>routers, esquemas, validación HTTP]
        application[Application<br/>casos de uso]
        domain[Domain<br/>entidades e invariantes]
        ports[Puertos de persistencia]
        infrastructure[Infrastructure de aplicación<br/>adaptadores PostgreSQL,<br/>hash/JWT, configuración y composición]

        presentation --> application
        application --> domain
        application --> ports
        infrastructure -. implementa .-> ports
    end

    caller -->|HTTPS — transporte| gateway
    gateway --> api
    api --> presentation
    infrastructure --> db

    scheduler -->|evento estándar con time UTC| worker
    worker --> application
    worker --> infrastructure

    tf -. aprovisiona y configura .-> gateway
    tf -. aprovisiona y configura .-> api
    tf -. aprovisiona y configura .-> scheduler
    tf -. aprovisiona y configura .-> worker
```

Ambas Lambdas se ejecutan dentro de la VPC `default` existente
(`vpc-04010ecbf29862991`) con sus tres subredes `default` y el SG `default`
(`sg-0486d0f2f48f79e53`), mediante data sources en `network.tf` y la política
IAM de red necesaria para `vpc_config`. No se aprovisionan VPC, subredes, NAT, SG
ni RDS nuevos.

Terraform no aprovisiona el PostgreSQL: usa la instancia RDS existente
`database-1` (PostgreSQL 18.3, privada) en la misma VPC/SG, y ambas Lambdas
reciben `DATABASE_URL` con TLS obligatorio. Los secretos se configuran como
variables de entorno de Lambda desde Terraform (`sensitive = true`) y persisten
en el estado local y en los planes, que deben protegerse; no se usa Secrets
Manager. El estado de Terraform es local y no se versiona.

HTTPS protege el transporte; no es el mecanismo de autenticación de usuario.
Signup/login devuelve el JWT acordado, y las solicitudes autenticadas envían
`Authorization: Bearer <JWT>`. El cliente que consumirá la API no está definido
y no forma parte del alcance de implementación actual.

La infraestructura de aplicación invoca PostgreSQL a través de adaptadores; las
capas interiores dependen de puertos y reglas de dominio, no del ORM ni de AWS.
El proceso de expiración es un caso de uso de la misma aplicación invocado por
un job en Infrastructure. El código sirve como worker local persistente, CLI
`--once` o handler de Lambda; EventBridge Scheduler y la Lambda están
desplegados y el Scheduler invoca la Lambda cada minuto.

La reserva tiene respuesta síncrona (éxito/conflicto en la solicitud original),
pero varias solicitudes se procesan concurrentemente. PostgreSQL debe resolver
la carrera mediante bloqueos/actualizaciones condicionales en una transacción y
es la autoridad para aceptar o rechazar todos los asientos solicitados. El
diagrama no incluye pub/sub, SQS ni pasarela de pago, que no forman parte del
alcance acordado actualmente.

## Responsabilidades por capa

La decisión de usar un monolito modular con arquitectura limpia por capas está
registrada en [ADR-0002](./adr/0002-arquitectura-limpia-por-capas.md).

- **Presentation:** routers, esquemas Pydantic, validación de entrada, códigos
  HTTP y traducción de errores. No implementa reglas de negocio.
- **Application:** casos de uso (registro, login, consulta, reserva, estado y
  expiración) y coordinación de transacciones. Define los puertos que requiere.
- **Domain:** entidades, valores e invariantes; no depende de FastAPI, ORM,
  PostgreSQL ni AWS.
- **Infrastructure de la aplicación:** adaptadores PostgreSQL, hash/JWT,
  configuración centralizada en un objeto `Settings` y composición de
  dependencias. Implementa los puertos internos.
- **Estado de autenticación, reservas, compras y expiración:** endpoints, job y
  lógica por capas están implementados. La composición SQLAlchemy crea sesiones
  por solicitud a partir de `DATABASE_URL`; Alembic aplica migraciones usando la
  misma variable. La clave JWT se configura mediante `JWT_SIGNING_KEY`; el TTL
  de reserva y el máximo de asientos se configuran con
  `RESERVATION_TTL_SECONDS` y `MAX_SEATS_PER_RESERVATION` (máximo 6). El job se
  configura con `RESERVATION_EXPIRATION_ENABLED` (por defecto `false`),
  `RESERVATION_EXPIRATION_INTERVAL_SECONDS`,
  `RESERVATION_EXPIRATION_BATCH_SIZE`,
  `RESERVATION_EXPIRATION_MAX_BATCHES` y, opcionalmente,
  `RESERVATION_EXPIRATION_MAX_RUN_SECONDS`. `DOCS_ENABLED=false` oculta
  `/docs`, `/redoc` y `/openapi.json`. Si falta configuración de persistencia, la
  API responde `503` en vez de simular persistencia.
- **Pooling:** `DATABASE_POOL_SIZE`, `DATABASE_POOL_MAX_OVERFLOW`,
  `DATABASE_POOL_TIMEOUT_SECONDS` y `DATABASE_POOL_RECYCLE_SECONDS` configuran
  explícitamente `DatabasePoolSettings`/`create_database_engine`. En local los
  valores por defecto son `5/10/30/300`; Terraform fija `2/0/10/300` por entorno
  de ejecución Lambda. Las rutas autenticadas de reserva y compra mantienen
  abierta la sesión de la dependencia de autenticación mientras el caso de uso
  abre una segunda sesión: con `1/0/10` se produjo un timeout de pool
  (`QueuePool limit of size 1 overflow 0 reached`) y se corrigió a `2`. El
  dimensionamiento frente a `max_connections` y pruebas de carga sigue pendiente.
- **Formato HTTP de reservas y compras:** las rutas nuevas usan sobre
  `{"status": "success" | "error", "data": ...}` manteniendo códigos HTTP
  RESTful. Los errores de dominio y validación se traducen en Presentation sin
  exponer detalles internos.
- **Terraform:** vive fuera del paquete Python en `infra/terraform/`; describe
  API Gateway HTTP API, Lambdas con `vpc_config`, data sources de la
  VPC/subredes/SG `default` existentes (`network.tf`), Scheduler, IAM de mínimo
  privilegio de logs/red/invocación, grupos de logs con retención, alarmas
  básicas y outputs no sensibles. Se aplicó en AWS `us-east-2` con estado local
  no versionado. No es la capa Infrastructure de la aplicación, no crea
  PostgreSQL, RDS ni VPC/NAT, y no aprovisiona recursos de red.

Las solicitudes protegidas usan `Authorization: Bearer <JWT>`. HTTPS protege el
transporte, pero no sustituye la autenticación.

## Flujo y consistencia de reservas

1. Signup/login valida las credenciales; el signup devuelve un JWT. Persistir
   solo un hash de contraseña, nunca el valor original.
2. El catálogo de estadios, tribunas, asientos y eventos se precarga por una vía
   externa a estos endpoints; no se añade CRUD de catálogo. La disponibilidad
   consultada fuera de la API es informativa y no reserva asientos.
3. `POST /v1/reservations` valida el evento y que los asientos pertenezcan a su
   estadio, reclama la clave idempotente `(user_id, operation, idempotency_key)`
   y, dentro de una transacción PostgreSQL, bloquea las asignaciones activas
   en orden determinista por `seat_id`, libera los holds vencidos de esos
   asientos e inserta todas las filas nuevas o revierte todo. El índice único
   parcial `uq_reservations_active_event_seat` arbitra carreras de inserción
   concurrentes; un fallo de disponibilidad no persiste la clave.
4. `POST /v1/purchases` reclama su propia clave idempotente, comprueba que la
   reserva pertenezca al usuario autenticado, bloquea sus filas y cambia
   condicionalmente solo asignaciones `held` con `expires_at > now()` a `sold`.
   Repetir con la misma clave y contenido devuelve el resultado guardado;
   confirmar otra vez una reserva ya vendida devuelve la compra existente sin
   duplicarla. No procesa pagos.
5. `GET /v1/purchases` deriva el listado de las filas `reservations` del usuario
   propietario de la solicitud original sin filtrar por estado. Cada elemento
   expone `status` `held`, `sold` o `released`; los holds incluyen `expires_at`
   y las compras vendidas incluyen `confirmed_at`. No hay tabla independiente de
   compras ni importe/moneda.
6. La duración de la reserva es configurable mediante
   `RESERVATION_TTL_SECONDS` (valor inicial 600 segundos) y el máximo de asientos
   mediante `MAX_SEATS_PER_RESERVATION` (valor inicial y máximo 6). El cliente
   no puede ampliar el plazo.
7. `POST /v1/reservations` conserva la liberación reactiva de holds vencidos de
   los asientos solicitados dentro de su transacción. Además, el job periódico
   libera holds vencidos que no se solicitan de nuevo y `POST /v1/purchases`
   rechaza reservas vencidas aunque su estado aún no se haya actualizado. Ambas
   vías comparten la regla `state = held`, `expires_at IS NOT NULL` y
   `expires_at <= now`; una reserva `sold` nunca pasa a `released`.

La respuesta síncrona no serializa llamadas ni elimina carreras. La exclusión se
garantiza en PostgreSQL, no con locks en memoria de Lambda. Una cola no sustituye
esta transacción; solo se valoraría después para trabajo asíncrono con una
necesidad concreta.

## Job periódico de expiración

El job vive en `app/infrastructure/jobs/release_expired_reservations.py` y
reutiliza el puerto transaccional de reservas y el caso de uso
`ReleaseExpiredReservations`. No expone un endpoint HTTP.

1. Una ejecución toma una hora efectiva UTC única para todos sus lotes.
2. Por cada lote, el caso de uso abre una unidad de trabajo y llama a la
   operación transaccional `release_expired_reservations(now, limit)`.
3. PostgreSQL selecciona como máximo `limit` filas `held` con `expires_at` no
   nulo y vencido, ordenadas por `expires_at` e `id`, mediante una CTE con
   `LIMIT` y `FOR UPDATE SKIP LOCKED`; el `UPDATE` vuelve a comprobar estado y
   vencimiento antes de pasar a `released` y actualizar `updated_at`. La CTE
   garantiza que el límite del lote se respete antes de actualizar (en
   PostgreSQL 18.7 la forma con subconsulta `IN` actualizó todas las filas
   vencidas en la prueba de 1 500 filas). El índice parcial
   `ix_reservations_expiration_held` soporta este barrido.
4. La transacción se confirma por lote. La ejecución repite hasta recibir un
   lote vacío o alcanzar `RESERVATION_EXPIRATION_MAX_BATCHES`; si
   `RESERVATION_EXPIRATION_MAX_RUN_SECONDS` está configurado, se comprueba antes
   de iniciar cada lote (no aborta un lote ya en curso).
5. Dos ejecuciones concurrentes pueden compartir backlog: `SKIP LOCKED` evita
   que se bloqueen entre sí y la condición de estado/vencimiento impide
   transiciones duplicadas. Un lote fallido revierte completo y detiene la
   ejecución; los lotes ya confirmados quedan liberados y un reintento continúa
   con el resto.
6. El job registra inicio/fin, hora efectiva, lotes, reservas liberadas,
   duración y un código de error normalizado, sin SQL, tokens, claves
   idempotentes ni contraseñas. Distingue ejecución deshabilitada, sin
   vencimientos, backlog agotado, límite de lotes, límite de duración,
   invocación omitida por intervalo y fallo.

En local el worker espera `RESERVATION_EXPIRATION_INTERVAL_SECONDS` entre
ejecuciones. Para AWS, Terraform define una Lambda con el handler y un
EventBridge Scheduler `rate(1 minute)` sin `input` personalizado; el evento
estándar incluye `time` en UTC y el handler omite de forma determinista las
invocaciones que no cruzan un múltiplo del intervalo configurado. El intervalo
efectivo mínimo es un minuto y los valores superiores a 60 segundos deben ser
múltiplos de 60. Cambiar el intervalo no modifica la cadencia de EventBridge.
Terraform fija el timeout de la Lambda por encima de
`RESERVATION_EXPIRATION_MAX_RUN_SECONDS` y por debajo de 60 segundos, con
`maximum_retry_attempts = 0`; el handler captura fallos y devuelve
`outcome: "failed"`, por lo que los reintentos automáticos y alarmas del job
quedan para la siguiente iteración. Deshabilitado, el job no crea motor ni
accede a PostgreSQL. El job está desplegado en AWS (`ticketing-dev-expiration-job`)
y el Scheduler `ticketing-dev-expiration-schedule` lo invoca cada minuto; en la
prueba técnica se verificó que una reserva `held` vencida pasa a `released` sin
afectar una compra `sold`.

El modelo relacional del inventario por evento está registrado como propuesta
pendiente de aprobación en [ADR-0001](./adr/0001-modelo-relacional-de-reservas.md).
El diagrama entidad-relación propuesto está en [data-model.dbml](./data-model.dbml).

## Carga de diseño

El escenario registrado es 200 000 compradores y 40 000 asientos en diez
minutos. Repartir uniformemente las solicitudes daría un promedio aproximado de
333 compradores por segundo; no conocemos el pico ni la concurrencia máxima. La
capacidad real de Lambda y PostgreSQL debe validarse con pruebas representativas,
especialmente con solicitudes que compiten por los mismos asientos.

## Comparación con los requisitos registrados

| Requisito | Elemento de arquitectura | Estado / pendiente |
|---|---|---|
| Público general, signup con correo y contraseña que devuelve JWT | Routers de autenticación + caso de uso + adaptador de hash/JWT | Implementado y desplegado en AWS; probado con signup/login y `GET /v1/users/me` en la prueba de humo. Guardar solo hashes de contraseñas. |
| El comprador consulta una zona y elige asientos concretos | Endpoints de zonas/disponibilidad para un consumidor externo de la API | El flujo está definido; contrato y modelo todavía pendientes. No se incluye frontend. |
| Comprobar y reservar sin sobreventa | Caso de uso de reserva + transacción y bloqueos en PostgreSQL | Implementado para `POST /v1/reservations`; validado con pruebas de integración PostgreSQL, incluidas carreras por el mismo asiento y conjuntos solapados. |
| Consultar reservas y compras del usuario | `GET /v1/purchases` + caso de uso + PostgreSQL | Implementado para todas las reservas del usuario autenticado sin filtro de estado; diferencia `held`/`sold`/`released`. No incluye endpoint de una compra individual. |
| Liberar reservas vencidas sin cancelar una confirmada | Transición condicionada, liberación reactiva y job periódico por lotes en PostgreSQL | Implementado: liberación reactiva en `POST /v1/reservations`, job periódico fuera de HTTP con CTE, lotes y `SKIP LOCKED`, y rechazo de vencidas en `POST /v1/purchases`. Validado con pruebas de integración PostgreSQL y, con Terraform aplicado, el job desplegado liberó una reserva vencida sin afectar una compra `sold` en la prueba de humo. |
| Tiempo de reserva configurable | Configuración de aplicación/despliegue | Implementado con `RESERVATION_TTL_SECONDS=600` por defecto; máximo de asientos `MAX_SEATS_PER_RESERVATION=6` por defecto y límite 6. |
| Pool de conexiones y configuración por entorno | `DATABASE_POOL_*`, `Settings` y variables Terraform | Implementado con valores explícitos (`5/10/30/300` local, `2/0/10/300` en Lambda) y probado localmente y en AWS; el valor `1` en Lambda agotaba el pool en rutas autenticadas y se corrigió a `2`. Dimensionamiento frente a `max_connections` y RDS Proxy u otro pooler pendientes de carga. |
| API FastAPI en Lambda con URL compartible | API Gateway HTTP API + Lambda + Mangum | Desplegado en AWS `us-east-2`: API Gateway `8qhebu1bl9` (`$default`, ruta proxy, handler `app.main.handler`), URL `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`, Lambdas `ticketing-dev-api` y `ticketing-dev-expiration-job`; paquete Linux desplegado y probado con pruebas de humo reales. |
| Infraestructura como código | Terraform fuera del paquete Python | Implementado y aplicado en `infra/terraform/` con Lambdas en VPC/SG `default`, data sources de red, API Gateway, Scheduler, IAM, logs y alarmas básicas; 27 recursos y 5 data sources en estado local; sin crear VPC/NAT ni `database.tf`, sin backend remoto de estado. |
| Arquitectura por capas | Presentation, Application, Domain, Infrastructure | Implementada para usuarios, reservas y compras. |
| Confirmación de compra idempotente | `POST /v1/purchases` con `Idempotency-Key` | Implementada como compra simulada sin pago; devuelve la compra existente si la reserva ya está vendida. |
| SQS/DLQ para confirmación asíncrona | No incluido en esta versión | Se omite por decisión; reconsiderar solo si el flujo cambia a asíncrono. |
| 200 000 compradores en diez minutos y 40 000 asientos | Entrada escalable y PostgreSQL como autoridad de exclusión | El promedio uniforme sería ~333 compradores/s; el pico no está especificado y la capacidad no está validada. |

## Límites de esta vista

- No incluye frontend: el cliente externo de la API no está especificado.
- La prueba técnica usa la RDS existente `database-1` (PostgreSQL 18.3) dentro
  de la VPC/subredes/SG `default`; no se crean RDS, VPC, NAT ni SG. RDS Proxy u
  otro pooler, subredes privadas dedicadas, endpoints de VPC, `verify-full` con
  CA y Secrets Manager quedan pendientes/fuera de alcance de esta entrega.
- Terraform está aplicado en AWS `us-east-2` (27 recursos), la API tiene URL
  pública y el job está desplegado; las pruebas de humo reales están en
  `ai/infraestructure/implementation-notes.md`. El estado de Terraform es local
  (sin backend remoto), la suscripción SNS de correo está pendiente de
  confirmación y no hay alarmas/reintentos automáticos del job ni pruebas de
  carga representativas.
- La exposición pública temporal de RDS con regla SG `/32` se revirtió al
  terminar migraciones y catálogo; la instancia quedó privada
  (`PubliclyAccessible=false`).
- El diagrama no sustituye al modelo de datos, el diagrama de despliegue final,
  OpenAPI ni pruebas de carga/concurrencia.
