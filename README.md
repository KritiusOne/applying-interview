# API de reservas de entradas

Backend FastAPI para reservas de entradas. El alcance implementado incluye
autenticación con JWT, reserva temporal de asientos, confirmación simulada de
compra (sin pasarela de pago), consulta de compras del usuario autenticado y un
job de segundo plano que libera reservas vencidas.

El despliegue AWS está definido en Terraform bajo `infra/terraform/` (API Gateway
HTTP API + Lambda de la API y EventBridge Scheduler + Lambda del job), pero
todavía no se ha aplicado en una cuenta AWS ni se ha publicado una URL.

## Endpoints

Todas las rutas de negocio están versionadas bajo `/v1` y las protegidas
requieren `Authorization: Bearer <JWT>`.

- `POST /v1/users` — crea una cuenta y devuelve un JWT (`201`).
- `POST /v1/sessions` — inicia sesión y devuelve un JWT (`200`).
- `GET /v1/users/me` — devuelve el usuario autenticado.
- `POST /v1/reservations` — reserva uno o varios asientos, todos o ninguno.
  Requiere `Idempotency-Key` y devuelve `201` con la reserva en estado `held`.
- `POST /v1/purchases` — confirma una reserva vigente como compra simulada.
  Requiere `Idempotency-Key`; devuelve `201` cuando crea la confirmación y
  `200` cuando la reserva ya estaba confirmada.
- `GET /v1/purchases` — lista todas las reservas del usuario autenticado sin
  filtrar por estado (`200`). Distingue `status: "held"` (incluye `expires_at`),
  `status: "sold"` (incluye `confirmed_at`) y `status: "released"`.

No se incluyen CRUD de catálogo, consulta de disponibilidad, `GET` de una
reserva individual, endpoint de liberación manual ni pagos. La liberación
periódica de reservas vencidas se ejecuta como job fuera de las rutas HTTP.

### Formato de respuestas

Las respuestas de reservas y compras usan un sobre uniforme; los códigos HTTP
siguen siendo los códigos REST habituales (`201`, `200`, `401`, `404`, `409`,
`422`, `503`):

```json
{
  "status": "success",
  "data": {}
}
```

```json
{
  "status": "error",
  "data": {
    "code": "seat_unavailable",
    "message": "One or more requested seats are not available.",
    "details": []
  }
}
```

`details` solo se incluye en errores de validación. Los errores de
autenticación previos conservan su contrato original salvo el `503` de
dependencias no configuradas, que usa el sobre anterior.

Ejemplo de compra confirmada (estado `sold`), sin importe ni moneda:

```json
{
  "status": "success",
  "data": {
    "id": "uuid",
    "event": {
      "id": "uuid",
      "name": "Nombre del evento",
      "starts_at": "2027-01-02T18:00:00Z"
    },
    "seats": [
      {
        "id": "uuid",
        "tribune": "Tribuna Norte",
        "row": "A",
        "number": 1
      }
    ],
    "confirmed_at": "2026-12-22T12:00:00Z",
    "status": "sold"
  }
}
```

En el listado, una reserva aún vigente usa `status: "held"` y presenta
`expires_at` en lugar de `confirmed_at`; una reserva liberada usa
`status: "released"`.

## Reservas, idempotencia y consistencia

- `seat_ids` debe ser una lista no vacía de UUID únicos; el máximo por reserva
  es configurable con `MAX_SEATS_PER_RESERVATION` (valor por defecto `6`,
  máximo permitido `6`).
- El TTL de la reserva es configurable con `RESERVATION_TTL_SECONDS` (valor por
  defecto `600` segundos, rango `1..86400`). El cliente no puede ampliar el
  plazo.
- La creación de reserva valida evento y asientos, reclama la clave
  idempotente, bloquea las asignaciones activas de los asientos en orden
  determinista (`seat_id`), libera los holds vencidos de los asientos
  solicitados y crea todas las asignaciones dentro de una transacción. Si
  cualquier asiento está ocupado, se revierte todo y no se consume la clave.
- El índice único parcial `uq_reservations_active_event_seat` impide dos
  asignaciones `held` o `sold` para el mismo evento y asiento; las carreras de
  inserción concurrentes se resuelven con esa restricción de PostgreSQL.
- La confirmación bloquea las filas de la reserva y solo cambia
  condicionalmente filas `held` con `expires_at` posterior al instante actual a
  `sold`. Una reserva vencida o liberada devuelve `409`; una reserva de otro
  usuario o inexistente devuelve `404`. Si la reserva ya está vendida se
  devuelve la compra existente sin duplicarla.
- La idempotencia se limita a `(user_id, operation, idempotency_key)`. La misma
  clave y contenido reproducen el código y cuerpo exitosos guardados; cambiar
  el contenido da `409`. La clave es obligatoria, no vacía y de hasta 255
  caracteres. La clave se consulta siempre con el usuario autenticado, de modo
  que una clave de otro usuario no se reutiliza ni revela su respuesta.
- Un conflicto de disponibilidad no persiste la clave; un reintento vuelve a
  evaluar el estado actual. Los holds vencidos se liberan de forma reactiva al
  reservar esos asientos, de forma periódica mediante el job de expiración y se
  rechazan al confirmar si ya vencieron.
- El job de expiración procesa lotes ordenados por `expires_at` e `id` con
  `FOR UPDATE SKIP LOCKED` y una actualización condicionada a `state = held`,
  `expires_at IS NOT NULL` y `expires_at <= now`; una reserva `sold` nunca pasa
  a `released`. La liberación reactiva y el job comparten la misma regla.
- El listado se deriva de las filas `reservations` de todas las solicitudes
  `create_reservation` del usuario, sin filtrar por estado; su identificador
  estable es el `reservation_request_id` de la reserva original. No existe una
  tabla independiente de compras.

## Capas y decisiones

- Presentation: routers versionados, esquemas Pydantic, autenticación, validación
  y traducción de errores a respuestas HTTP.
- Application: casos de uso y puertos transaccionales de reservas/compras.
- Domain: entidades `User`, `Reservation` y `Purchase`, estados e invariantes
  sin depender de FastAPI, ORM, PostgreSQL ni AWS.
- Infrastructure: repositorio SQLAlchemy de usuarios, unidad de trabajo
  transaccional de reservas, modelos code-first, migraciones Alembic, Argon2id,
  JWT HS256, configuración y composición.
- El email se normaliza con `strip().lower()` y su unicidad case-insensitive se
  garantiza con `uq_users_email_ci`.
- Passwords requieren 12–128 caracteres; se persiste solo el hash Argon2id.
- JWT de acceso HS256, duración inicial de 900 segundos (máximo 86 400), sin
  refresh token. El secreto es obligatorio y debe tener al menos 32 bytes.
- Las migraciones se aplican explícitamente con Alembic; la API no ejecuta
  migraciones al arrancar.

## Ejecución y configuración

Instalar las dependencias de `requirements.txt`. Para desarrollo local, crear
una base y un rol PostgreSQL dedicados (no usar el superusuario desde la API).

La aplicación carga automáticamente `.env` desde el directorio actual. Copia
[`.env.example`](./.env.example) a `.env` y completa los valores locales. Las
variables de reserva y del job de expiración son opcionales:

```env
DOCS_ENABLED=true
RESERVATION_TTL_SECONDS=600
MAX_SEATS_PER_RESERVATION=6
RESERVATION_EXPIRATION_ENABLED=false
RESERVATION_EXPIRATION_INTERVAL_SECONDS=60
RESERVATION_EXPIRATION_BATCH_SIZE=1000
RESERVATION_EXPIRATION_MAX_BATCHES=10
# RESERVATION_EXPIRATION_MAX_RUN_SECONDS=
DATABASE_POOL_SIZE=5
DATABASE_POOL_MAX_OVERFLOW=10
DATABASE_POOL_TIMEOUT_SECONDS=30
DATABASE_POOL_RECYCLE_SECONDS=300
```

`DOCS_ENABLED=false` desactiva `/docs`, `/redoc` y `/openapi.json` sin afectar
`/health` ni las rutas de negocio. El job está deshabilitado por defecto.
`RESERVATION_EXPIRATION_INTERVAL_SECONDS` debe ser un entero positivo
(1..86400), `RESERVATION_EXPIRATION_BATCH_SIZE` (1..10000),
`RESERVATION_EXPIRATION_MAX_BATCHES` (1..1000) y, si se informa,
`RESERVATION_EXPIRATION_MAX_RUN_SECONDS` (1..86400). El booleano solo acepta
`true`/`false`; un valor inválido impide el arranque. El límite de duración se
comprueba antes de iniciar cada lote, no aborta un lote en curso, y si se omite
no limita la duración.

El pool de SQLAlchemy se configura explícitamente con `DATABASE_POOL_SIZE`
(1..20), `DATABASE_POOL_MAX_OVERFLOW` (0..20),
`DATABASE_POOL_TIMEOUT_SECONDS` (1..300) y `DATABASE_POOL_RECYCLE_SECONDS`
(1..86400); `create_database_engine` aplica esos valores. Los valores locales
por defecto son `5/10/30/300`. En AWS, Terraform fija explícitamente
`1/0/10/300` por entorno de ejecución Lambda para acotar conexiones; el
dimensionamiento según `max_connections` de PostgreSQL y pruebas de carga sigue
pendiente y podría requerir RDS Proxy u otro pooler.

`DATABASE_URL` debe usar el driver `postgresql+psycopg` y `JWT_SIGNING_KEY`
debe contener al menos 32 bytes. En AWS, que no crea la base en esta iteración,
`DATABASE_URL` debe incluir TLS (`sslmode=require`, `verify-ca` o
`verify-full`), tal como valida Terraform. No guardes valores reales en el
repositorio. En producción, configura secretos mediante el mecanismo de
secretos del entorno de despliegue.

Aplicar migraciones (incluidas `0003_scope_idempotency_key` y
`0004_expiration_index`) y arrancar la API:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe current
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

La migración `0003_scope_idempotency_key` reemplaza la unicidad global de
`reservation_requests.idempotency_key` por la restricción compuesta
`uq_reservation_requests_user_operation_key`; la migración
`0004_expiration_index` añade el índice parcial
`ix_reservations_expiration_held` sobre `(expires_at, id) WHERE state = 'held'
AND expires_at IS NOT NULL`. Deben revisarse y ejecutarse explícitamente sobre
la base de desarrollo. La aplicación y Alembic leen la misma `DATABASE_URL`. Sin
configuración de persistencia, las rutas de negocio fallan de forma cerrada con
`503`; no hay persistencia en memoria.

### Job de expiración

El job se ejecuta fuera de la API:

```powershell
# Una ejecución acotada (lotes acotados por configuración)
.\.venv\Scripts\python.exe -m app.infrastructure.jobs.release_expired_reservations --once

# Worker persistente local: espera RESERVATION_EXPIRATION_INTERVAL_SECONDS entre ejecuciones
.\.venv\Scripts\python.exe -m app.infrastructure.jobs.release_expired_reservations
```

Con `RESERVATION_EXPIRATION_ENABLED=false` el proceso termina sin crear el motor
ni acceder a PostgreSQL. Cada ejecución toma una hora UTC, procesa como máximo
`RESERVATION_EXPIRATION_MAX_BATCHES` lotes de `RESERVATION_EXPIRATION_BATCH_SIZE`
reservas y se detiene al agotar el backlog (lote vacío) o alcanzar el límite. Un
fallo revierte el lote en curso, detiene la ejecución y deja registrado un
código normalizado; los lotes ya confirmados son recuperables al reintentar.

Para AWS, el punto de entrada Lambda es
`app.infrastructure.jobs.release_expired_reservations.handler`, invocado por
EventBridge Scheduler con cadencia base de un minuto y sin `input` personalizado.
El evento estándar incluye `time` en UTC; el handler omite de forma determinista
las invocaciones que no cruzan un múltiplo de
`RESERVATION_EXPIRATION_INTERVAL_SECONDS`. El intervalo efectivo mínimo es un
minuto; por encima de 60 segundos debe ser múltiplo de 60. Terraform fija el
timeout de la Lambda del job por encima de
`RESERVATION_EXPIRATION_MAX_RUN_SECONDS` y lo mantiene por debajo de la cadencia
de 60 segundos para evitar solapamientos por defecto. La infraestructura está
definida en Terraform, pero no se ha aplicado ni desplegado todavía.

La documentación OpenAPI se publica automáticamente en `/docs`. La colección
Bruno de autenticación está en [`bruno/auth`](./bruno/auth); las de reservas y
compras están en [`bruno/reservations`](./bruno/reservations) y
[`bruno/purchases`](./bruno/purchases). Abre cada colección en Bruno y usa el
entorno `Local` para apuntar a `http://localhost:8000`.

## Despliegue en AWS con Terraform (definido, no aplicado)

La configuración Terraform está en [`infra/terraform`](./infra/terraform) y
declara, sin módulos ni recursos fuera del alcance acordado:

- **API:** API Gateway HTTP API con stage `$default`, ruta proxy `ANY /{proxy+}`
  (cubre `/health`, `/docs` y `/v1/...`) e integración `AWS_PROXY` hacia la
  Lambda `app.main.handler`.
- **Job:** Lambda con handler
  `app.infrastructure.jobs.release_expired_reservations.handler` y EventBridge
  Scheduler `rate(1 minute)` con grupo `default`, destino Lambda sin `input`
  personalizado y sin reintentos automáticos (`maximum_retry_attempts = 0`).
- **IAM y logs:** roles de ejecución solo con permisos de logs sobre sus grupos
  (`logs:CreateLogStream` y `logs:PutLogEvents`), retención configurable y
  `AWS_LAMBDA_LOG_LEVEL=INFO`/`AWS_LAMBDA_LOG_FORMAT=Text`. El rol del Scheduler
  solo puede invocar la Lambda del job. Los access logs de API Gateway usan un
  formato JSON acotado sin cabeceras `Authorization` ni cuerpos.
- **Alarmas básicas:** errores, throttling y duración p95 de la Lambda API;
  `5xx` y `429` de API Gateway (las 429 se derivan de los access logs con un
  metric filter). Las alarmas publican en un tema SNS con suscripción de correo
  opcional (`alarm_email`). Alarmas y reintentos automáticos del job quedan para
  la siguiente iteración.
- **Secretos y configuración:** `database_url` y `jwt_signing_key` son variables
  Terraform `sensitive = true` que se pasan como variables de entorno de Lambda;
  la Lambda del job solo recibe `DATABASE_URL`, nunca la clave JWT. Se pasan
  como `TF_VAR_database_url`/`TF_VAR_jwt_signing_key` o desde el gestor de
  secretos del CI, nunca versionadas; sus valores persisten en el estado y en
  los planes, que deben protegerse. No se crean Secrets Manager, VPC, NAT, SQS ni
  DLQ en esta iteración, ni `database.tf`: PostgreSQL administrado y su endpoint
  TLS se eligen fuera de este Terraform.
- **Pooling:** Terraform configura explícitamente
  `DATABASE_POOL_SIZE=1`, `DATABASE_POOL_MAX_OVERFLOW=0`,
  `DATABASE_POOL_TIMEOUT_SECONDS=10` y `DATABASE_POOL_RECYCLE_SECONDS=300` (por
  defecto) en ambas Lambdas; son variables ajustables antes de producción.
- **Versiones:** Terraform `1.17.3` y provider `hashicorp/aws` `6.75.0` fijados
  en `versions.tf` y `.terraform.lock.hcl`; runtime Lambda objetivo
  `python3.15` (documentación AWS consultada) y arquitectura `x86_64` por
  defecto. `backend.tf.example` muestra un backend S3 cifrado con bloqueo nativo
  para cuando se cree el bucket por separado.

### Construir el artefacto Lambda

El artefacto Linux se genera con el lockfile
[`requirements.lambda.lock`](./requirements.lambda.lock) sin reutilizar `.venv`
ni incluir `.env`, tests, `.git`, `ai/` o secretos:

```powershell
.\.venv\Scripts\python.exe scripts\build_lambda_package.py
```

El comando anterior produce `build/lambda.zip` (ignorado por git) con las
dependencias binarias `cp315`/`manylinux` para `x86_64`; usa
`--architecture arm64` si se elige esa arquitectura en Terraform. El paquete
generado se validó localmente por contenido, tamaño y hash, pero no se ejecutó
dentro de una Lambda AWS. El empaquetado de `.venv` de Windows no es compatible
con Lambda.

### Aplicar y verificar (pendiente de credenciales y decisiones)

Los comandos siguientes son el flujo previsto; `terraform init`, `fmt` y
`validate` sí se ejecutaron localmente, pero `plan` y `apply` no se ejecutaron
por falta de credenciales/cuenta AWS y de las decisiones pendientes (región,
perfil/cuenta, proveedor PostgreSQL administrado con endpoint TLS, arquitectura
y backend de estado). No hay recursos AWS creados ni URL publicada.

```powershell
Set-Location .\infra\terraform
Copy-Item .\environments\dev.tfvars.example .\dev.tfvars
# En la sesión/CI: autenticar AWS por SSO o rol temporal y definir
# TF_VAR_database_url y TF_VAR_jwt_signing_key sin escribirlos en archivos.
terraform init
terraform fmt -check
terraform validate
terraform plan -var-file="dev.tfvars" -out="dev.tfplan"
terraform apply "dev.tfplan"
```

Antes de dar por lista la API, aplicar las migraciones Alembic explícitamente
desde el entorno local/CI autorizado con la misma `DATABASE_URL`:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe current
```

`GET /health` solo confirma que la aplicación arrancó; no es una prueba de
readiness ni de conectividad a PostgreSQL. `api_url` y `health_url` son outputs
no sensibles. Revisar el plan y los costos antes de aprobar un `apply`; no
compartir planes guardados (`*.tfplan`) ni el estado porque contienen los
valores de entorno de las Lambdas. La evidencia local y los pendientes están en
[`ai/infraestructure/implementation-notes.md`](./ai/infraestructure/implementation-notes.md).

## Pruebas y límites actuales

Las pruebas unitarias usan dobles o no necesitan base. Para ejecutar las
pruebas de integración PostgreSQL, crear una base aislada cuyo nombre termine en
`_test` (por ejemplo `ticketing_test`) y configurar explícitamente:

```powershell
$env:POSTGRES_TEST_DATABASE_URL = "postgresql+psycopg://ticketing_app:<password-codificado-para-URL>@localhost:5432/ticketing_test"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

La suite aplica las migraciones a esa base `_test` y cubre autenticación,
restricciones de esquema, reservas de varios asientos, carreras por el mismo
asiento y conjuntos solapados, idempotencia (reintentos concurrentes, conflicto
de cuerpo y ámbitos por usuario/operación), confirmación, expiración diferida,
carrera entre confirmación y liberación vencida, consulta de compras y job
periódico de expiración (lotes de 1 500 con tamaño 1 000, límites, reintentos,
rollback, deshabilitado/habilitado, configuración desde entorno e intervalo,
dos jobs concurrentes, confirmación antes y después del vencimiento, carrera
confirmación/job y liberación/inserción del mismo asiento). Sin
`POSTGRES_TEST_DATABASE_URL`, las pruebas de integración se omiten. No uses aquí
una URL de desarrollo compartida ni de producción.

Estado verificado en la última ejecución local: `82` pruebas pasan con Python
`3.15.3` y PostgreSQL `18.7` local. La suite incluye las pruebas nuevas de
configuración de pooling, `DOCS_ENABLED` y el límite de lotes de expiración. La
configuración Terraform pasó `terraform fmt -check` y `terraform validate` con
Terraform `1.17.3`/provider AWS `6.75.0`, y `build/lambda.zip` se construyó y
verificó localmente; no se ejecutó `terraform plan`, `terraform apply` ni se
desplegó en AWS. PostgreSQL 15+ es el mínimo documentado; no se ha validado la
compatibilidad con la versión mínima. No se han ejecutado pruebas de carga
representativas para el escenario de 200 000 compradores y 40 000 asientos, ni
se ha desplegado la API en Lambda/API Gateway ni el job en EventBridge/Lambda.
Terraform/AWS queda implementado en código y validado localmente, pero pendiente
de aplicar. La precarga de catálogo, la política de retención de claves
idempotentes y los pagos reales quedan fuera de este alcance.

La arquitectura y sus decisiones globales están en
[`docs/architecture.md`](./docs/architecture.md); el modelo de datos en
[`docs/data-model.dbml`](./docs/data-model.dbml); el plan y sus decisiones en
[`ai/reservations/plan.md`](./ai/reservations/plan.md),
[`ai/reservations/expiration-job-plan.md`](./ai/reservations/expiration-job-plan.md)
y [`ai/reservations/implementation-notes.md`](./ai/reservations/implementation-notes.md);
el plan de despliegue y su evidencia local en
[`ai/infraestructure/plan.md`](./ai/infraestructure/plan.md) y
[`ai/infraestructure/implementation-notes.md`](./ai/infraestructure/implementation-notes.md).
