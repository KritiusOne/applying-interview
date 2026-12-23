# Guía técnica del proyecto

## Contexto y alcance

Backend para la venta de entradas de un partido, con un escenario de carga de
diseño de 200 000 compradores y 40 000 asientos en diez minutos. El alcance
funcional se centra en reservar asientos temporalmente, confirmar la compra,
consultar el estado y liberar reservas vencidas. La prioridad de consistencia es
evitar la sobreventa cuando coinciden solicitudes, confirmaciones y expiraciones.

## Stack y despliegue

- Python 3.12 o superior, FastAPI y Pydantic v2.
- PostgreSQL 15 o superior como fuente persistente de datos.
- Mangum para adaptar ASGI a AWS Lambda detrás de API Gateway.
- Terraform como herramienta de infraestructura como código, según la preferencia
  acordada para el proyecto.
- La entrevista solicita una API desplegada en Lambda y una URL compartible;
  configurar el despliegue como objetivo de entrega.
- AWS Lambda y API Gateway están desplegados en `us-east-2` (API Gateway HTTP
  API + dos Lambdas). La persistencia usa la instancia RDS existente
  `database-1` (PostgreSQL 18.3) dentro de la VPC, subredes y SG `default`; no
  se crean RDS, VPC, NAT ni SG nuevos desde Terraform.
- Mantener el IaC fuera del paquete Python, bajo `infra/terraform/`. La capa
  Infrastructure de la aplicación contiene adaptadores técnicos y composición
  de dependencias; no contiene los archivos Terraform.
- SQS y una DLQ no forman parte del alcance actual. Considerarlos solo si se
  acuerda procesar confirmaciones de forma asíncrona.

## Arquitectura de aplicación

- El alcance actual es la API backend. No asumir ni implementar un frontend sin
  un requisito explícito.
- Empezar con un monolito modular organizado en Presentation, Application,
  Domain e Infrastructure. No introducir microservicios, pub/sub ni un bus de
  eventos para la reserva de asientos en esta etapa.
- Presentation contiene routers, esquemas/validaciones HTTP y traducción de
  errores a respuestas. Application orquesta casos de uso y define los puertos
  que necesita. Domain contiene entidades, valores e invariantes sin depender
  de FastAPI, ORM ni AWS. Infrastructure implementa persistencia, seguridad,
  configuración y composición/inyección de dependencias.
- Mantener las dependencias dirigidas hacia Domain/Application; las capas
  internas no deben importar detalles de framework, base de datos o AWS.
- Tratar PostgreSQL como fuente de verdad. Una reserva de varios asientos debe
  bloquear/actualizar las filas de asientos dentro de una transacción y confirmar
  todo o nada; ordenar los bloqueos consistentemente y volver a comprobar el
  estado en la base de datos. Confirmación y expiración deben competir mediante
  transiciones condicionadas al estado y vencimiento actuales.
- El objetivo de 200 000 compradores en diez minutos equivale a unos 333/s de
  promedio si el tráfico fuera uniforme; no especifica concurrencia máxima ni
  perfil de ráfagas. No afirmar capacidad hasta medirla con pruebas de carga.
- Mantener síncrona la respuesta de adquisición del asiento: el cliente recibe
  éxito o conflicto en la misma solicitud. Esto no serializa las solicitudes;
  varias pueden ejecutarse concurrentemente.
- Resolver la competencia por asientos en PostgreSQL, bloqueando o reclamando
  condicionalmente las filas dentro de una transacción. Para varios asientos,
  confirmar todos o ninguno y adquirir bloqueos en orden consistente. No usar
  locks en memoria de la Lambda como garantía de exclusión.
- Evaluar eventos asíncronos más adelante para efectos secundarios (por ejemplo
  notificaciones/analítica), no como sustituto de la transacción de reserva.

## Identidad y flujo funcional

- Los usuarios son público general. Para la primera versión se prefiere
  autenticación propia con correo y contraseña, sin proveedor de identidad externo.
- El alta debe devolver un JWT para autenticar las siguientes solicitudes.
  Persistir solo un hash de contraseña resistente (preferiblemente Argon2id);
  nunca guardar ni registrar contraseñas en texto plano.
- Autenticar las solicitudes protegidas con `Authorization: Bearer <JWT>`.
  HTTPS protege el transporte y no sustituye la autenticación del usuario.
- El comprador elige una zona y después los asientos concretos. La disponibilidad
  consultada es informativa: la reserva debe volver a comprobarla y asignarla de
  forma atómica en PostgreSQL.
- La duración de una reserva temporal es configurable con
  `RESERVATION_TTL_SECONDS` (600 segundos por defecto, rango 1..86400 en la
  aplicación) y Terraform la pasa como `reservation_ttl_seconds`; el cliente no
  puede ampliarla arbitrariamente.
- La integración con una pasarela de pago y SQS está fuera de las decisiones
  actuales. La transición de una reserva a compra confirmada debe definirse sin
  fingir un pago.

## Requisitos de diseño

- Organizar el código en routers, servicios y repositorios.
- Usar rutas versionadas bajo `/v1`, recursos en plural, códigos HTTP adecuados
  y un contrato OpenAPI actualizado.
- Ejecutar disponibilidad y asignación del asiento como una operación atómica
  respaldada por transacciones y restricciones de PostgreSQL. Documentar el
  mecanismo de concurrencia elegido.
- Hacer idempotente la confirmación con `Idempotency-Key`. Verificar que la
  reserva siga vigente antes de completar la compra.
- Liberar solo reservas que continúen vigentes al expirar; evitar que el proceso
  de expiración invalide una compra confirmada.
- Validar entradas con Pydantic, parametrizar consultas y mantener secretos fuera
  del repositorio. Normalizar errores y no exponer detalles internos.
- Para flujos asíncronos, usar consumidores idempotentes y DLQ; justificar el
  límite entre respuesta síncrona y procesamiento en cola si se incorporan.

## Validación y entregables

- Probar carreras por el mismo asiento, reintentos de confirmación y competencia
  entre compra y expiración.
- Entregar README con instrucciones, supuestos, decisiones y pendientes; diagrama
  de arquitectura en `docs/architecture.md`, modelo de datos, OpenAPI y
  colección o archivo `.http`.
- Mantener `ai/` con evidencia verificable de herramientas, decisiones,
  correcciones y validaciones. No inventar resultados, costos ni pruebas.
- No declarar despliegues, seguridad o pruebas que no se hayan ejecutado.

## Estado actual

La API incluye `GET /health`, adaptador Mangum, signup/login/consulta del usuario
autenticado (`/v1/users`, `/v1/sessions`, `/v1/users/me`), reservas
(`POST /v1/reservations`), confirmación simulada de compra (`POST /v1/purchases`),
consulta de compras (`GET /v1/purchases`) y job periódico de expiración. La
persistencia usa SQLAlchemy/PostgreSQL configurada por `DATABASE_URL`; Alembic
versiona el esquema hasta `0004_expiration_index`.

La infraestructura Terraform de `infra/terraform/` está desplegada en AWS
`us-east-2` sobre la VPC/subredes/SG `default` existentes y la RDS
`database-1` (PostgreSQL 18.3): API Gateway HTTP API `8qhebu1bl9`, URL pública
`https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`, Lambdas
`ticketing-dev-api` y `ticketing-dev-expiration-job`, y EventBridge Scheduler
`ticketing-dev-expiration-schedule`. El estado de Terraform es local y no se
versiona; `dev.tfvars` y los planes guardados tampoco. La suscripción SNS de
correo está pendiente de confirmación. La integración PostgreSQL local requiere
una base de pruebas explícita y la suite local ejecutó 82 pruebas
correctamente. Las pruebas de humo reales y el detalle de la ejecución están en
`ai/infraestructure/implementation-notes.md`; no se han hecho pruebas de carga
ni se declara capacidad. Mantener los cambios acotados, revisar el código
existente y validar cada cambio relevante.
