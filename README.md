# API de reservas de entradas

Backend FastAPI para reservas de entradas. El alcance implementado incluye
autenticación con JWT, reserva temporal de asientos, confirmación simulada de
compra (sin pasarela de pago), consulta de compras del usuario autenticado y un
job de segundo plano que libera reservas vencidas.

El despliegue AWS está aplicado en `us-east-2` con Terraform bajo
`infra/terraform/` (API Gateway HTTP API + Lambda de la API y EventBridge
Scheduler + Lambda del job) sobre la instancia RDS existente `database-1`
(PostgreSQL 18.3) en la VPC/subredes/SG `default`. URL pública de la prueba
técnica: `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/` (`GET /health`
en `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/health`). El estado
de Terraform es local y no se versiona; ver la sección de despliegue.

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
`2/0/10/300` por entorno de ejecución Lambda: las rutas autenticadas de reserva
y compra mantienen abierta la sesión de la dependencia de autenticación mientras
el caso de uso abre una segunda sesión; con `1/0/10` se produjo
`QueuePool limit of size 1 overflow 0 reached` y se corrigió a `2` durante la
prueba técnica. El dimensionamiento según `max_connections` de PostgreSQL y
pruebas de carga sigue pendiente y podría requerir RDS Proxy u otro pooler.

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
desplegada en AWS: EventBridge Scheduler `ticketing-dev-expiration-schedule`
invoca la Lambda `ticketing-dev-expiration-job` cada minuto; la evidencia de las
pruebas de humo está en
[`ai/infraestructure/implementation-notes.md`](./ai/infraestructure/implementation-notes.md).

La documentación OpenAPI se publica automáticamente en `/docs`. La colección
Bruno de autenticación está en [`bruno/auth`](./bruno/auth); las de reservas y
compras están en [`bruno/reservations`](./bruno/reservations) y
[`bruno/purchases`](./bruno/purchases). Abre cada colección en Bruno y usa el
entorno `Local` para apuntar a `http://localhost:8000`.

## Despliegue en AWS con Terraform (aplicado el 2026-12-23)

La configuración Terraform está en [`infra/terraform`](./infra/terraform) y se
aplicó en AWS `us-east-2` con estado local no versionado
(`infra/terraform/terraform.tfstate`, ignorado por git; sin backend S3):

- **API:** API Gateway HTTP API `8qhebu1bl9` (stage `$default`, ruta proxy
  `ANY /{proxy+}`) delante de la Lambda `ticketing-dev-api`
  (`app.main.handler`, FastAPI + Mangum). URL pública:
  `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`; salud:
  `GET https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/health`.
- **Job:** Lambda `ticketing-dev-expiration-job`
  (`app.infrastructure.jobs.release_expired_reservations.handler`) invocada por
  EventBridge Scheduler `ticketing-dev-expiration-schedule` (`ENABLED`,
  `rate(1 minute)`, grupo `default`, sin `input` personalizado y
  `maximum_retry_attempts = 0`).
- **Red:** `network.tf` usa data sources de la VPC, subredes y SG `default`
  existentes. Ambas Lambdas se ejecutan en `vpc-04010ecbf29862991` con las tres
  subredes `default` y el SG `sg-0486d0f2f48f79e53`; los roles incluyen la
  política inline de red necesaria para `vpc_config`. No se crean VPC, subredes,
  NAT, SG ni RDS.
- **RDS existente:** `database-1` (PostgreSQL `18.3`,
  `database-1.c3a42e8ya280.us-east-2.rds.amazonaws.com:5432`, VPC y SG
  `default`) quedó con `PubliclyAccessible = false`. Se creó la base `ticketing`
  y el rol `ticketing_app`; Alembic quedó en `0004_expiration_index (head)` y se
  precargó un catálogo mínimo de prueba fuera de Terraform. La exposición pública
  temporal con regla TCP 5432 limitada a la IP actual `/32` se revirtió y la
  regla se eliminó al terminar las migraciones/catálogo.
- **IAM y logs:** roles de ejecución con permisos de logs sobre sus grupos y
  política de red; el rol del Scheduler solo puede invocar la Lambda del job y su
  trust policy usa `aws:SourceAccount` y `aws:SourceArn` del schedule group
  `default` (EventBridge Scheduler rechaza el ARN del schedule individual).
  Retención configurable y `AWS_LAMBDA_LOG_LEVEL=INFO`/`AWS_LAMBDA_LOG_FORMAT=Text`.
  Los access logs de API Gateway usan JSON acotado sin cabeceras `Authorization`
  ni cuerpos.
- **Alarmas básicas:** errores, throttling y duración p95 de la Lambda API;
  `5xx` y `429` de API Gateway (429 derivadas de access logs con metric filter).
  Publican en el tema SNS con suscripción de correo `PendingConfirmation`; el
  correo debe confirmarse para recibir avisos. Alarmas y reintentos automáticos
  del job quedan para la siguiente iteración.
- **Secretos y configuración:** `database_url` y `jwt_signing_key` son variables
  Terraform `sensitive = true` pasadas como variables de entorno de Lambda; la
  Lambda del job solo recibe `DATABASE_URL`, nunca la clave JWT. Se pasaron como
  `TF_VAR_database_url`/`TF_VAR_jwt_signing_key` desde el proceso; `dev.tfvars`
  no contiene secretos, está ignorado por git y `dev.tfplan` se eliminó tras el
  `apply`. Los valores persisten en el estado local (no versionado), que debe
  protegerse. No se usan Secrets Manager, SQS ni DLQ.
- **Pooling:** Terraform configura explícitamente `DATABASE_POOL_SIZE=2`,
  `DATABASE_POOL_MAX_OVERFLOW=0`, `DATABASE_POOL_TIMEOUT_SECONDS=10` y
  `DATABASE_POOL_RECYCLE_SECONDS=300` en ambas Lambdas. El valor inicial `1`
  provocó `QueuePool limit of size 1 overflow 0 reached` en rutas autenticadas
  de reserva/compra porque la dependencia de autenticación mantiene una sesión
  abierta mientras el caso de uso abre otra; se corrigió a `2` y se aplicó.
- **Versiones:** Terraform `1.17.3` y provider `hashicorp/aws` `6.75.0` fijados
  en `versions.tf` y `.terraform.lock.hcl`; Lambda `python3.15`, arquitectura
  `x86_64`. `backend.tf.example` documenta un backend S3 cifrado con bloqueo
  nativo para cuando se cree el bucket por separado.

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
desplegado se reconstruyó con el código actual (`entries=1839`,
`size_bytes=13320375`,
`sha256=c424913c65d6279877429335413f170687f1d777eb6142258b8c653a7c8fb386`)
y se ejecutó en AWS Lambda en la prueba técnica. El empaquetado de `.venv` de
Windows no es compatible con Lambda.

### Aplicar y verificar (ejecutado el 2026-12-23)

Se ejecutó el siguiente flujo con credenciales AWS activas, estado local y los
secretos pasados solo como variables de entorno del proceso:

```powershell
Set-Location .\infra\terraform
terraform fmt -check -recursive
terraform validate
terraform plan -var-file="dev.tfvars" -out="dev.tfplan"
terraform apply "dev.tfplan"
Remove-Item .\dev.tfplan
terraform output -raw api_url
```

Resultados reales (detalle y correcciones en
[`ai/infraestructure/implementation-notes.md`](./ai/infraestructure/implementation-notes.md)):

- El plan inicial contenía `27 to add`; el primer `apply` creó 26 recursos y
  falló al crear el schedule por la trust policy del rol. Tras corregir
  `aws:SourceArn` a `schedule-group/default`, el segundo `apply` terminó con
  `1 added, 1 changed` (schedule creado y rol actualizado). El estado local
  gestiona 27 recursos y 5 data sources.
- La corrección de pooling (`DATABASE_POOL_SIZE` de `1` a `2`) se aplicó después
  con `0 added, 2 changed`. Un `terraform plan -detailed-exitcode` posterior
  respondió `No changes` (código 0).
- Las migraciones Alembic y el catálogo mínimo se aplicaron fuera de Terraform;
  `alembic current` mostró `0004_expiration_index (head)`.
- Se ejecutaron pruebas de humo reales contra la URL desplegada: `GET /health`,
  signup/login, `GET /v1/users/me`, reserva con `Idempotency-Key` y reintento
  idempotente, confirmación de compra y reintentos, conflicto `409
  seat_unavailable` por asiento vendido, listado de compras y expiración de una
  reserva `held` por el job sin afectar una compra `sold`. El detalle de cada
  check está en la evidencia de implementación.
- Las cinco alarmas de la prueba técnica estaban en estado `OK`; la suscripción
  SNS de correo quedó en `PendingConfirmation`.
- Al cerrar se verificó `PubliclyAccessible=false` y `available` en RDS, la
  ausencia de la regla temporal TCP 5432 en el SG, y se borraron `dev.tfplan` y
  los archivos temporales que contenían planes/salidas. La evidencia local y los
  pendientes están en `ai/infraestructure/implementation-notes.md`.
- Límites: no hay backend remoto de estado, dominio propio, WAF, Secrets
  Manager, VPC/NAT dedicados, pruebas de carga representativas ni capacidad
  medida. `GET /health` solo confirma que la aplicación arrancó; no es una
  prueba de readiness ni de conectividad a PostgreSQL.

`api_url` y `health_url` son outputs no sensibles. No compartir planes guardados
(`*.tfplan`) ni el estado porque contienen los valores de entorno de las
Lambdas.

## Ver los recursos desplegados y volver a levantar todo

Los recursos de la prueba técnica están creados en la **cuenta AWS
`007773500731`** y la **región `us-east-2` (US East - Ohio)**. En esta máquina la
CLI usa la sesión de `aws login` con el rol `AccountFullAccessRole`. Si la
consola de AWS muestra otra cuenta o región, cambia arriba a la derecha a
`007773500731` / `Ohio (us-east-2)`.

### 1. Ver con AWS CLI los servicios que están arriba

Primero confirma la cuenta y la región desde PowerShell:

```powershell
aws sts get-caller-identity --output json
aws configure get region
```

`Account` debe ser `007773500731` y la región `us-east-2` (si la sesión expiró,
renuévala con `aws login`).

Todos los recursos etiquetados por Terraform (`Project=ticketing`):

```powershell
aws resourcegroupstaggingapi get-resources --region us-east-2 `
  --tag-filters "Key=Project,Values=ticketing" `
  --query "ResourceTagMappingList[].ResourceARN" --output json
```

API Gateway, Lambdas, Scheduler, alarmas, logs, SNS, RDS e IAM:

```powershell
# API Gateway HTTP API y su URL pública
aws apigatewayv2 get-apis --region us-east-2 `
  --query "Items[].{Name:Name,Id:ApiId,Endpoint:ApiEndpoint}" --output table

# Lambdas desplegadas y su configuración de VPC/SG
aws lambda list-functions --region us-east-2 `
  --query "Functions[?starts_with(FunctionName,'ticketing-dev')].[FunctionName,Runtime,LastModified]" --output table
aws lambda get-function-configuration --function-name ticketing-dev-api --region us-east-2 `
  --query "{Runtime:Runtime,VpcId:VpcConfig.VpcId,Subnets:VpcConfig.SubnetIds,SecurityGroups:VpcConfig.SecurityGroupIds}" --output json

# Schedule del job de expiración
aws scheduler get-schedule --name ticketing-dev-expiration-schedule --group-name default --region us-east-2 `
  --query "{State:State,Schedule:ScheduleExpression,Target:Target.Arn}" --output json

# Alarmas y estado
aws cloudwatch describe-alarms --alarm-name-prefix ticketing-dev --region us-east-2 `
  --query "MetricAlarms[].[AlarmName,StateValue]" --output table

# Grupos de logs de Lambdas y de API Gateway
aws logs describe-log-groups --region us-east-2 --log-group-name-prefix "/aws/lambda/ticketing-dev" `
  --query "logGroups[].logGroupName" --output table
aws logs describe-log-groups --region us-east-2 --log-group-name-prefix "/aws/apigateway/ticketing-dev" `
  --query "logGroups[].logGroupName" --output table

# Tema SNS de alarmas
aws sns list-topics --region us-east-2 `
  --query "Topics[?contains(TopicArn,'ticketing-dev')].TopicArn" --output table

# RDS existente (no lo crea Terraform; debe verse privado)
aws rds describe-db-instances --db-instance-identifier database-1 --region us-east-2 `
  --query "DBInstances[0].{Status:DBInstanceStatus,Public:PubliclyAccessible,Endpoint:Endpoint.Address,Engine:EngineVersion}" --output table

# Roles IAM de las Lambdas e Scheduler
aws iam list-roles --query "Roles[?starts_with(RoleName,'ticketing-dev')].RoleName" --region us-east-2 --output json
```

Comprobar que la API responde y ver la actividad del job:

```powershell
(Invoke-WebRequest -Uri "https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/health" -UseBasicParsing).Content
aws logs tail /aws/lambda/ticketing-dev-expiration-job --since 5m --region us-east-2 --format short
```

Desde Terraform también se puede revisar el estado local y los outputs (no
sensibles):

```powershell
Set-Location .\infra\terraform
terraform state list
terraform output
```

### 2. Ejecutar Terraform y levantar todo

Requisitos: AWS CLI autenticado en la cuenta `007773500731` (región
`us-east-2`), Terraform `1.17.3` en el `PATH` y las dependencias instaladas en
`.venv`. El estado es local (`infra/terraform/terraform.tfstate`, ignorado por
git); no hay backend remoto.

Desde la raíz del repositorio:

```powershell
# 1. Construir el paquete Linux de las Lambdas (genera build/lambda.zip)
.\.venv\Scripts\python.exe scripts\build_lambda_package.py

# 2. Entrar al módulo Terraform
Set-Location .\infra\terraform

# 3. Crear dev.tfvars solo si no existe (archivo local ignorado por git;
#    ajusta aws_region = "us-east-2" y alarm_email)
if (-not (Test-Path .\dev.tfvars)) {
  Copy-Item .\environments\dev.tfvars.example .\dev.tfvars
}

# 4. Pasar los secretos solo como variables de entorno del proceso
#    (no escribirlos en dev.tfvars ni en el repositorio).
$env:TF_VAR_database_url = "postgresql+psycopg://ticketing_app:<password-codificado-para-URL>@database-1.c3a42e8ya280.us-east-2.rds.amazonaws.com:5432/ticketing?sslmode=require"
$env:TF_VAR_jwt_signing_key = "<secreto-de-al-menos-32-caracteres>"

# 5. Inicializar, validar, planificar y aplicar
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -var-file="dev.tfvars" -out="dev.tfplan"
terraform apply "dev.tfplan"
Remove-Item .\dev.tfplan

# 6. Ver la URL y probar salud
terraform output -raw api_url
terraform output -raw health_url
(Invoke-WebRequest -Uri (terraform output -raw health_url) -UseBasicParsing).Content

# 7. Limpiar los secretos de la sesión de PowerShell
Remove-Item Env:TF_VAR_database_url, Env:TF_VAR_jwt_signing_key
```

Notas importantes:

- **Ya está desplegado:** con el estado local actual, `terraform plan` debe
  responder `No changes`. `terraform apply` es idempotente y no duplica
  recursos.
- **Secretos:** `TF_VAR_database_url` y `TF_VAR_jwt_signing_key` deben tener los
  mismos valores con los que se aplicó si quieres evitar cambios en las Lambdas;
  si usas otros, Terraform actualizará las variables de entorno (y los JWT
  emitidos con la clave anterior dejarán de ser válidos). El estado local
  contiene esos valores con los que se desplegó (puedes consultarlos localmente
  con `terraform state show aws_lambda_function.api`, sin pegarlos en archivos
  ni compartirlos): no lo compartas ni lo subas a git.
- **Levantar desde cero:** en una cuenta/estado vacío, el mismo `apply` crea los
  27 recursos (API Gateway, Lambdas, Scheduler, IAM, logs, alarmas y SNS). No
  crea RDS, VPC, subredes, NAT ni SG: usa los data sources `default` existentes.
  Si quieres recrear todo en esta misma cuenta con el estado actual, primero
  `terraform destroy` (no borra la RDS `database-1` ni sus datos) y después
  repite el `apply`.
- **Base de datos fuera de Terraform:** las migraciones Alembic y el catálogo
  se aplican fuera de Terraform. La RDS está privada, así que para ejecutar
  `alembic upgrade head` desde fuera de la VPC se necesita acceso autorizado
  temporal (documentado en `ai/infraestructure/technical-test-plan.md`) o
  ejecutarlo desde un host dentro de la VPC. La evidencia actual ya tiene
  `0004_expiration_index (head)` y catálogo cargado.
- **No versionar:** `dev.tfvars`, `terraform.tfstate`, `terraform.tfstate.backup`,
  `.terraform/`, `*.tfplan` y `build/lambda.zip` están ignorados por git y no
  deben subirse.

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

Estado verificado el 2026-12-23: la última ejecución local de la suite reportó
`Ran 82 tests in 17.820s` con resultado `OK` usando Python `3.15.3`; la
validación local previa con PostgreSQL `18.7` local cubrió las pruebas de
integración (autenticación, carreras, idempotencia, compras y expiración). La
configuración Terraform pasó `terraform fmt -check -recursive`, `terraform
validate`, `plan` y `apply` en AWS `us-east-2` con Terraform `1.17.3`/provider
AWS `6.75.0`: el estado local gestiona 27 recursos y 5 data sources, y un
`terraform plan -detailed-exitcode` posterior respondió `No changes`. El
paquete `build/lambda.zip` se desplegó en las Lambdas `python3.15`.

Las migraciones Alembic quedaron en `0004_expiration_index (head)` y se ejecutaron
pruebas de humo reales contra `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`:
`GET /health` (`200`), signup/login y `GET /v1/users/me`, reserva con
`Idempotency-Key` y reintento idempotente, confirmación de compra y reintentos,
conflicto `409 seat_unavailable` por asiento vendido, listado de compras y
expiración de una reserva `held` por el job sin afectar una compra `sold`. La
evidencia detallada está en
[`ai/infraestructure/implementation-notes.md`](./ai/infraestructure/implementation-notes.md).
La exposición pública temporal de RDS y la regla SG TCP 5432 `/32` se
revirtieron (`PubliclyAccessible=false`, regla eliminada). Las cinco alarmas
estaban en estado `OK`; la suscripción SNS de correo quedó en
`PendingConfirmation` y requiere confirmar el correo.

PostgreSQL 15+ es el mínimo documentado; la instancia RDS usada es PostgreSQL
`18.3`. No se han ejecutado pruebas de carga representativas para el escenario de
200 000 compradores y 40 000 asientos, ni se ha medido capacidad o costo; el
pool `2/0/10/300` es un valor inicial validado en humo. El estado de Terraform
es local y no versionado (sin backend remoto), y quedan pendientes Secrets
Manager, VPC/subredes privadas dedicadas, NAT/endpoints de VPC, dominio
propio/WAF, alarmas y reintentos automáticos del job, y `verify-full` con CA. La
gestión de catálogo, la política de retención de claves idempotentes y los pagos
reales quedan fuera de este alcance.

La arquitectura y sus decisiones globales están en
[`docs/architecture.md`](./docs/architecture.md); el modelo de datos en
[`docs/data-model.dbml`](./docs/data-model.dbml); el plan y sus decisiones en
[`ai/reservations/plan.md`](./ai/reservations/plan.md),
[`ai/reservations/expiration-job-plan.md`](./ai/reservations/expiration-job-plan.md)
y [`ai/reservations/implementation-notes.md`](./ai/reservations/implementation-notes.md);
el plan de despliegue y su evidencia local en
[`ai/infraestructure/plan.md`](./ai/infraestructure/plan.md) y
[`ai/infraestructure/implementation-notes.md`](./ai/infraestructure/implementation-notes.md).
