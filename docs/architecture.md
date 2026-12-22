# Arquitectura de la API

## Alcance y estado

Diseño lógico de la API de reservas. El alcance actual es el backend; no se
planifica implementar un frontend. Esta propuesta no representa recursos
desplegados ni una topología AWS cerrada. El servicio concreto de PostgreSQL y el
disparador de expiraciones siguen pendientes.

En código están implementados autenticación (signup/login/consulta), reserva
temporal de uno o varios asientos, confirmación simulada de compra y consulta de
compras del usuario autenticado. La expiración periódica automática, la precarga
de catálogo, el despliegue y las pruebas de carga siguen pendientes.

## Stack y alcance funcional

- Python 3.12+, FastAPI, Pydantic v2 y Mangum.
- PostgreSQL 15+ como fuente de verdad y Terraform como IaC elegido.
- Objetivo de despliegue: API Gateway + Lambda; no está desplegado todavía.
- El alcance funcional previsto incluye registro/login propio con JWT,
  disponibilidad, reservas temporales, consulta de estado y expiración. No hay
  integración de pago ni SQS en el alcance actual.

## Vista lógica

```mermaid
flowchart LR
    caller[Consumidor externo de la API<br/>cliente no especificado]
    gateway[API Gateway<br/>objetivo de despliegue]
    api[Lambda API<br/>FastAPI + Mangum]
    db[(PostgreSQL<br/>servicio administrado por decidir)]
    timer[Planificador de expiraciones<br/>opción por decidir]
    worker[Proceso de expiración<br/>mismo código de aplicación]
    tf[Terraform<br/>infra/terraform]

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

    timer -. invoca periódicamente .-> worker
    worker --> application

    tf -. aprovisiona cuando se implemente .-> gateway
    tf -. aprovisiona cuando se implemente .-> api
    tf -. aprovisiona cuando se implemente .-> db
    tf -. aprovisiona si se confirma esta opción .-> timer
```

HTTPS protege el transporte; no es el mecanismo de autenticación de usuario.
Signup/login devuelve el JWT acordado, y las solicitudes autenticadas envían
`Authorization: Bearer <JWT>`. El cliente que consumirá la API no está definido
y no forma parte del alcance de implementación actual.

La infraestructura de aplicación invoca PostgreSQL a través de adaptadores; las
capas interiores dependen de puertos y reglas de dominio, no del ORM ni de AWS.
El proceso de expiración es un caso de uso de la misma aplicación. Puede
ejecutarse en una Lambda programada u otra modalidad, decisión aún pendiente.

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
- **Estado de autenticación, reservas y compras:** endpoints y lógica por capas
  están implementados. La composición SQLAlchemy crea sesiones por solicitud a
  partir de `DATABASE_URL`; Alembic aplica migraciones usando la misma variable.
  La clave JWT se configura mediante `JWT_SIGNING_KEY`; el TTL de reserva y el
  máximo de asientos se configuran con `RESERVATION_TTL_SECONDS` y
  `MAX_SEATS_PER_RESERVATION` (máximo 6). Si falta configuración, la API
  responde `503` en vez de simular persistencia. El proceso periódico de
  expiraciones y el despliegue siguen pendientes.
- **Formato HTTP de reservas y compras:** las rutas nuevas usan sobre
  `{"status": "success" | "error", "data": ...}` manteniendo códigos HTTP
  RESTful. Los errores de dominio y validación se traducen en Presentation sin
  exponer detalles internos.
- **Terraform:** vive fuera del paquete Python en `infra/terraform/`; describe
  recursos y despliegue, no es la capa Infrastructure de la aplicación.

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
7. La liberación periódica de holds vencidos queda aplazada. Mientras tanto,
   `POST /v1/reservations` libera los holds vencidos de los asientos solicitados
   dentro de su transacción y `POST /v1/purchases` rechaza reservas vencidas
   aunque su estado aún no se haya actualizado. La transición condicionada
   garantiza que una expiración futura nunca libere filas `sold`.

La respuesta síncrona no serializa llamadas ni elimina carreras. La exclusión se
garantiza en PostgreSQL, no con locks en memoria de Lambda. Una cola no sustituye
esta transacción; solo se valoraría después para trabajo asíncrono con una
necesidad concreta.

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
| Público general, signup con correo y contraseña que devuelve JWT | Routers de autenticación + caso de uso + adaptador de hash/JWT | Implementado en código; runtime requiere repositorio y clave inyectados. Guardar solo hashes de contraseñas. |
| El comprador consulta una zona y elige asientos concretos | Endpoints de zonas/disponibilidad para un consumidor externo de la API | El flujo está definido; contrato y modelo todavía pendientes. No se incluye frontend. |
| Comprobar y reservar sin sobreventa | Caso de uso de reserva + transacción y bloqueos en PostgreSQL | Implementado para `POST /v1/reservations`; validado con pruebas de integración PostgreSQL, incluidas carreras por el mismo asiento y conjuntos solapados. |
| Consultar reservas y compras del usuario | `GET /v1/purchases` + caso de uso + PostgreSQL | Implementado para todas las reservas del usuario autenticado sin filtro de estado; diferencia `held`/`sold`/`released`. No incluye endpoint de una compra individual. |
| Liberar reservas vencidas sin cancelar una confirmada | Transición condicionada y liberación diferida en reserva; proceso periódico candidato | Liberación de holds vencidos implementada dentro de `POST /v1/reservations` y rechazo de vencidas en `POST /v1/purchases`; proceso periódico pendiente. |
| Tiempo de reserva configurable | Configuración de aplicación/despliegue | Implementado con `RESERVATION_TTL_SECONDS=600` por defecto; máximo de asientos `MAX_SEATS_PER_RESERVATION=6` por defecto y límite 6. |
| API FastAPI en Lambda con URL compartible | API Gateway + Lambda + Mangum | Objetivo de entrega; no desplegado. |
| Infraestructura como código | Terraform fuera del paquete Python | Herramienta elegida; módulos y recursos no implementados. |
| Arquitectura por capas | Presentation, Application, Domain, Infrastructure | Implementada para usuarios, reservas y compras. |
| Confirmación de compra idempotente | `POST /v1/purchases` con `Idempotency-Key` | Implementada como compra simulada sin pago; devuelve la compra existente si la reserva ya está vendida. |
| SQS/DLQ para confirmación asíncrona | No incluido en esta versión | Se omite por decisión; reconsiderar solo si el flujo cambia a asíncrono. |
| 200 000 compradores en diez minutos y 40 000 asientos | Entrada escalable y PostgreSQL como autoridad de exclusión | El promedio uniforme sería ~333 compradores/s; el pico no está especificado y la capacidad no está validada. |

## Límites de esta vista

- No incluye frontend: el cliente externo de la API no está especificado.
- RDS, proxy de conexiones, EventBridge y Lambda de expiración son opciones de
  despliegue por evaluar, no compromisos ni recursos existentes.
- El diagrama no sustituye al modelo de datos, el diagrama de despliegue final,
  OpenAPI ni pruebas de carga/concurrencia.
