# Arquitectura de la API

## Alcance y estado

Diseño lógico inicial de la API de reservas. El alcance actual es el backend;
no se planifica implementar un frontend. Esta propuesta no representa recursos
desplegados ni una topología AWS cerrada. El servicio concreto de PostgreSQL y el
disparador de expiraciones siguen pendientes.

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
- **Estado de autenticación:** endpoints y lógica por capas están
  implementados. La composición SQLAlchemy crea sesiones por solicitud a partir
  de `DATABASE_URL`; Alembic aplica migraciones usando la misma variable. La
  clave JWT se configura mediante `JWT_SIGNING_KEY`. Si falta configuración, la
  API responde `503` en las rutas de autenticación en vez de simular
  persistencia. El flujo de reservas y el despliegue siguen pendientes.
- **Terraform:** vive fuera del paquete Python en `infra/terraform/`; describe
  recursos y despliegue, no es la capa Infrastructure de la aplicación.

Las solicitudes protegidas usan `Authorization: Bearer <JWT>`. HTTPS protege el
transporte, pero no sustituye la autenticación.

## Flujo y consistencia de reservas

1. Signup/login valida las credenciales; el signup devuelve un JWT. Persistir
   solo un hash de contraseña, nunca el valor original.
2. El cliente consulta zonas y disponibilidad. Esa lectura es informativa y no
   garantiza que los asientos sigan libres cuando se solicite la reserva.
3. La solicitud de reserva revalida los asientos y los cambia a reservados en una
   sola transacción. Para varios asientos, se bloquean en orden determinista y
   se confirma todo o nada; la segunda solicitud concurrente por el mismo asiento
   obtiene un conflicto tras comprobar el estado actualizado.
4. El cliente consulta el estado de su propia reserva autenticándose con JWT.
5. Un proceso periódico puede liberar reservas pendientes vencidas. La transición
   de expiración debe competir de forma segura con la confirmación y no liberar
   una reserva ya confirmada. El mecanismo de planificación todavía no está
   elegido.
6. La duración de la reserva será configurable; unidad, valor inicial, límites y
   fuente de configuración siguen pendientes.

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
| Comprobar y reservar sin sobreventa | Caso de uso de reserva + transacción y bloqueos en PostgreSQL | Diseño propuesto; esquema, SQL y pruebas de concurrencia pendientes. |
| Consultar estado de la reserva/compra | Endpoint autenticado + caso de uso de consulta + PostgreSQL | Requisito reflejado; endpoint no implementado. |
| Liberar reservas vencidas sin cancelar una confirmada | Caso de uso de expiración + proceso periódico candidato | Regla requerida; planificador e infraestructura aún por decidir. |
| Tiempo de reserva configurable | Configuración de aplicación/despliegue | Acordado que no sea fijo; parámetro, unidad y rango pendientes. |
| API FastAPI en Lambda con URL compartible | API Gateway + Lambda + Mangum | Objetivo de entrega; no desplegado. |
| Infraestructura como código | Terraform fuera del paquete Python | Herramienta elegida; módulos y recursos no implementados. |
| Arquitectura por capas | Presentation, Application, Domain, Infrastructure | Dirección acordada; existe el esqueleto de paquetes, pero no los módulos de negocio. |
| Confirmación de compra idempotente | Caso de uso/endpoint de confirmación | Requisito base, pero falta definir qué actor confirma dado que no habrá pasarela ni pago simulado. |
| SQS/DLQ para confirmación asíncrona | No incluido en esta versión | Se omite por decisión; reconsiderar solo si el flujo cambia a asíncrono. |
| 200 000 compradores en diez minutos y 40 000 asientos | Entrada escalable y PostgreSQL como autoridad de exclusión | El promedio uniforme sería ~333 compradores/s; el pico no está especificado y la capacidad no está validada. |

## Límites de esta vista

- No incluye frontend: el cliente externo de la API no está especificado.
- RDS, proxy de conexiones, EventBridge y Lambda de expiración son opciones de
  despliegue por evaluar, no compromisos ni recursos existentes.
- El diagrama no sustituye al modelo de datos, el diagrama de despliegue final,
  OpenAPI ni pruebas de carga/concurrencia.
