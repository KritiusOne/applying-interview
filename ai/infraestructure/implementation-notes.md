# Evidencia de implementación: despliegue AWS con Terraform

## Estado actual: ejecución del plan de prueba técnica (2026-12-23)

El [plan de ejecución](./technical-test-plan.md) se ejecutó el 2026-12-23 en
Windows con Python `3.15.3` (`.venv`), Terraform `1.17.3`, provider AWS
`6.75.0` y AWS CLI, sobre la región `us-east-2` y la RDS existente
`database-1`.

### Recursos desplegados y estado final

- Artefacto `build/lambda.zip` reconstruido con el código actual:
  `architecture=x86_64`, `python_version=3.15`,
  `requirements=requirements.lambda.lock`, `entries=1839`,
  `size_bytes=13320375`,
  `sha256=c424913c65d6279877429335413f170687f1d777eb6142258b8c653a7c8fb386`.
- Terraform aplicado con estado local (`terraform.tfstate` y `dev.tfvars`
  ignorados por git; sin backend S3). El estado final contiene 27 recursos y 5
  data sources; `dev.tfplan` no está en disco.
- API Gateway HTTP API `8qhebu1bl9` (`$default`, `ANY /{proxy+}`) → Lambda
  `ticketing-dev-api` (`app.main.handler`, `python3.15`, 512 MB):
  `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/` y
  `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/health`.
- Lambda `ticketing-dev-expiration-job`
  (`app.infrastructure.jobs.release_expired_reservations.handler`,
  `python3.15`) con EventBridge Scheduler `ticketing-dev-expiration-schedule`
  (`default`, `ENABLED`, `rate(1 minute)`, target Lambda sin `input` y
  `maximum_retry_attempts = 0`).
- Ambas Lambdas se ejecutan en la VPC `vpc-04010ecbf29862991` con las tres
  subredes `default` (`subnet-0383aae87a0bd8cde`,
  `subnet-0e3fb6519d8c3a4cc`, `subnet-0eb07b3d145ed0a4d`) y el SG
  `sg-0486d0f2f48f79e53`; los roles incluyen la política inline de red requerida
  por `vpc_config`. `network.tf` solo contiene data sources; no se crearon VPC,
  subredes, NAT, SG ni RDS.
- RDS existente `database-1` (PostgreSQL `18.3`,
  `database-1.c3a42e8ya280.us-east-2.rds.amazonaws.com:5432`): base `ticketing`
  y rol `ticketing_app`; `alembic current` → `0004_expiration_index (head)`;
  catálogo mínimo insertado fuera de las migraciones (evento
  `Partido de Prueba` con `starts_at=2027-06-01T18:00:00Z`, estadio
  `Estadio de Prueba`, tribuna `Tribuna Norte`, 6 asientos fila `A` números
  1..6).
- Exposición temporal de RDS: se aplicó `PubliclyAccessible=true` y una regla
  SG TCP 5432 limitada a la IP pública actual `/32` para crear base/rol, migrar
  y cargar catálogo; luego se revirtió y se eliminó la regla. Estado final
  verificado: `available`, `PubliclyAccessible=false`, ingress del SG solo con
  autoingreso (sin regla 5432).
- Alarmas `ticketing-dev-api-errors`, `...-throttles`, `...-duration-p95`,
  `ticketing-dev-http-api-5xx` y `...-429`: las cinco en estado `OK` al
  verificar (algunas sin datapoints y `5xx` con `0.0`). La suscripción SNS de
  correo quedó en `PendingConfirmation`.
- Secretos: `TF_VAR_database_url` y `TF_VAR_jwt_signing_key` se pasaron por
  variables de entorno del proceso y no se escribieron en el repositorio. El
  estado local contiene valores sensibles y no se versiona.

### Aplicación y correcciones

1. **Trust policy del Scheduler:** el primer `apply` creó 26 recursos y falló
   al crear el schedule con `ValidationException: The execution role you
   provide must allow AWS EventBridge Scheduler to assume the role`.
   `aws:SourceArn` apuntaba al schedule individual
   (`...:schedule/default/ticketing-dev-expiration-schedule`); EventBridge
   Scheduler exige el ARN del schedule group (`...:schedule-group/default`). Se
   corrigió `scheduler.tf`; el plan siguiente fue
   `1 to add, 1 to change, 0 to destroy` y el `apply` terminó con
   `Resources: 1 added, 1 changed, 0 destroyed.`.
2. **Pool SQLAlchemy:** tras las pruebas de autenticación,
   `POST /v1/reservations` falló; los logs de la Lambda mostraron
   `sqlalchemy.exc.TimeoutError: QueuePool limit of size 1 overflow 0 reached,
   connection timed out, timeout 10.00`. La dependencia de autenticación
   mantiene una sesión abierta durante la petición y el caso de uso de
   reserva/compra abre una segunda sesión. Se cambió `database_pool_size` de
   `1` a `2` en `variables.tf`, `environments/dev.tfvars.example` y el
   `dev.tfvars` local; el plan fue `0 to add, 2 to change, 0 to destroy` y el
   `apply` actualizó ambas Lambdas con `DATABASE_POOL_SIZE=2`. No se modificó
   código Python para `.env.production` ni `APP_ENV`.
3. **Exposición de RDS:** las migraciones y el catálogo se completaron con la
   exposición temporal; antes de cerrar las pruebas de humo se restauró
   `PubliclyAccessible=false` y se revocó la regla SG temporal
   `sgr-052307b04f8690df9`; las Lambdas y el job operan por la ruta privada de
   la VPC. No fue necesario reabrir RDS. La exposición pública y la regla `/32`
   se eliminaron, por tanto, antes de finalizar las pruebas de humo respecto al
   orden previsto inicialmente.
4. **Verificación final de Terraform:** `terraform fmt -check -recursive`,
   `terraform validate` y
   `terraform plan -detailed-exitcode -var-file=dev.tfvars` →
   `No changes. Your infrastructure matches the configuration.` con código 0.
5. **Limpieza:** se borró `dev.tfplan`; el archivo temporal de `terraform
   output -json` y los archivos temporales de secretos/plan/apply usados fuera
   del repositorio se eliminaron al cerrar la evidencia.

### Pruebas de humo reales (URL pública)

Contra `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`, con un
usuario de prueba desechable (contraseña no registrada en esta evidencia):

- **Fase 1** (usuario creado en `2026-12-23T20:47:39Z`):
  - `GET /health` → `200 {"status":"ok"}`.
  - `POST /v1/users` → `201` con JWT (`expires_in=900`);
    `POST /v1/sessions` → `200`; `GET /v1/users/me` → `200` con el email de
    prueba.
  - `POST /v1/reservations` con `Idempotency-Key` y 2 asientos → `201`,
    `status=held`, `expires_at=2026-12-23T20:57:47.314108Z`, ambos asientos
    solicitados; reintento con la misma clave y cuerpo → `201` y cuerpo
    idéntico.
  - `POST /v1/purchases` con `Idempotency-Key` → `201`, `status=sold`,
    `confirmed_at=2026-12-23T20:47:48.244714Z`; reintento con la misma clave →
    `201` y cuerpo idéntico; nueva clave sobre la misma reserva → `200` con el
    mismo `purchase_id` sin duplicar; `GET /v1/purchases` → 1 elemento `sold`.
  - Reserva de un asiento ya vendido → `409` con
    `code=seat_unavailable`.
  - Segunda reserva de 2 asientos para expiración → `201`, `status=held`,
    `id=be1c0e56-bd62-4f28-8661-134e378b7bf9`,
    `expires_at=2026-12-23T20:57:50.331817Z`; `GET /v1/purchases` → 2
    elementos con estados `held` y `sold`.
- **Fase 2** (`2026-12-23T20:58:02Z`): el verificador consultó la API hasta
  observar la reserva `be1c0e56-bd62-4f28-8661-134e378b7bf9` en
  `status=released`; la compra `98bc3013-b13d-446c-a2f6-5bb4da6c8f14`
  permaneció `status=sold` con su `confirmed_at` y el listado mantuvo 2
  elementos. En CloudWatch, el job registró a las `20:57:50.458Z`:
  `outcome=backlog_exhausted batches=2 released=2 duration_seconds=0.064`
  (las 2 filas de asiento de la reserva vencida; la invocación siguiente a las
  `20:58:50Z` registró `outcome=no_expired released=0`).
- Resultado: 16 comprobaciones de humo ejecutadas entre ambas fases, todas
  correctas.

### Pruebas locales posteriores y estado de Terraform

- `.\.venv\Scripts\python.exe -m unittest discover -s tests` →
  `Ran 82 tests in 17.820s` y `OK`.
- `Settings` carga correctamente con el `.env` actual sin variables extra
  rechazadas.
- Terraform: `fmt -check -recursive` y `validate` correctos; `plan` de la
  corrección de pooling `0 to add, 2 to change`; `plan -detailed-exitcode`
  final `No changes` (código 0).

### Limitaciones de la ejecución

- No se ejecutaron pruebas de carga representativas ni se midió capacidad o
  costo; el escenario de 200 000 compradores / 40 000 asientos sigue sin
  validar. El pool `2/0/10/300` es solo el valor inicial validado en humo.
- Estado de Terraform local y sin backend remoto cifrado con bloqueo.
- Suscripción SNS pendiente de confirmación; sin alarmas ni reintentos
  automáticos del job.
- Sin Secrets Manager, VPC/subredes privadas dedicadas, NAT/endpoints de VPC,
  dominio propio, WAF, separación de roles DDL/DML ni `verify-full` con CA.
- `GET /health` no prueba conectividad a PostgreSQL; la conectividad real se
  verificó con los flujos de humo y los logs del job.

## Alcance implementado inicialmente (iteración local previa al despliegue)

Implementación local de la primera iteración del
[plan de infraestructura](./plan.md):

- Terraform en `infra/terraform/` con archivos separados por responsabilidad:
  `versions.tf`, `providers.tf`, `variables.tf`, `main.tf`, `outputs.tf`,
  `lambda.tf`, `api_gateway.tf`, `scheduler.tf`, `alarms.tf`,
  `backend.tf.example` y `environments/dev.tfvars.example`.
- Lambda API con handler `app.main.handler`, integrada por API Gateway HTTP API
  (`$default`, `ANY /{proxy+}`) mediante Mangum.
- Lambda del job con handler
  `app.infrastructure.jobs.release_expired_reservations.handler`, invocada por
  EventBridge Scheduler `rate(1 minute)` en el grupo `default`, sin `input`
  personalizado y con `maximum_retry_attempts = 0`.
- Roles IAM de mínimo privilegio: permisos de logs únicamente sobre los grupos
  de cada Lambda y permiso del Scheduler para invocar solo la Lambda del job.
- Grupos de logs con retención configurable y nivel `INFO` explícito en ambas
  Lambdas; access logs de API Gateway en JSON acotado sin `Authorization` ni
  cuerpos; alarmas básicas de Lambda API (errores, throttling, duración p95) y
  API Gateway (`5xx` y `429` derivadas de access logs) con tema SNS y correo
  opcional.
- Pool SQLAlchemy explícito en `Settings` y `create_database_engine` mediante
  `DATABASE_POOL_SIZE`, `DATABASE_POOL_MAX_OVERFLOW`,
  `DATABASE_POOL_TIMEOUT_SECONDS` y `DATABASE_POOL_RECYCLE_SECONDS`. Terraform
  configura `2/0/10/300` por defecto en las Lambdas (corregido desde
  `1/0/10/300` durante la prueba técnica; ver la sección de ejecución); el
  ámbito local mantiene `5/10/30/300` para no romper la concurrencia de
  desarrollo/pruebas.
- `DOCS_ENABLED` permite ocultar `/docs`, `/redoc` y `/openapi.json`; Terraform
  expone `docs_enabled` (verdadero por defecto en `dev.tfvars.example`).
- Empaquetado Linux reproducible con `scripts/build_lambda_package.py` y
  dependencias de runtime fijadas en `requirements.lambda.lock`.
- PostgreSQL administrado no se crea en esta iteración: no hay `database.tf` ni
  VPC/NAT; `DATABASE_URL` debe incluir `sslmode=require|verify-ca|verify-full` y
  se valida como variable Terraform sensible. `JWT_SIGNING_KEY` también es
  sensible y solo se pasa a la Lambda API; la Lambda del job solo recibe
  `DATABASE_URL`.

## Decisiones de versiones y configuración

- Python local verificado: `3.15.3`. Runtime objetivo de Lambda: `python3.15`
  (documentación oficial de AWS Lambda consultada; runtime gestionado disponible).
  Terraform restringe `lambda_runtime` a `python3.15` porque el lockfile y el
  artefacto están construidos para `cp315`.
- PostgreSQL local verificado: `18.7`. El mínimo documentado sigue siendo 15+.
- Terraform `1.17.3` y provider `hashicorp/aws` `6.75.0` fijados en
  `versions.tf`; `.terraform.lock.hcl` generado con `terraform init` y versionado.
- El backend remoto (`backend.tf.example`) es solo documentación: no se creó
  bucket S3 ni se aplicó backend. Los valores sensibles persisten en estado y
  planes, por lo que deben cifrarse y restringirse.
- En la validación local inicial no se usó AWS: el binario de Terraform se
  descargó temporalmente en
  `C:\Users\HP\AppData\Local\Temp\opencode\terraform\terraform.exe` para
  validar, fuera del repositorio. La ejecución real posterior con AWS CLI y
  Terraform se documenta en la sección de estado actual.

## Validaciones locales iniciales (antes del despliegue)

Entorno de esa etapa: Windows, Python `3.15.3` en `.venv`, PostgreSQL `18.7`
local con base de pruebas aislada terminada en `_test`, sin uso de AWS.

### Pruebas locales

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Resultado final real:

```text
Ran 82 tests in 24.668s

OK
```

Incluye las pruebas unitarias de pooling/`DOCS_ENABLED`, las pruebas de
integración con PostgreSQL 18.7 (autenticación, restricciones, reservas,
compras, concurrencia) y las 10 pruebas de integración del job de expiración.

### Empaquetado Lambda

```powershell
.\.venv\Scripts\python.exe scripts\build_lambda_package.py
```

Resultado final real:

```text
artifact=C:\Users\HP\Desktop\workspace\applying-interview\build\lambda.zip
architecture=x86_64
python_version=3.15
requirements=requirements.lambda.lock
entries=1839
size_bytes=13320311
sha256=5aacc5dc46adcb8222ea7cea6827815f7e8e446ae8d271798073de1312fef19a
```

Verificación posterior del zip: `zipfile.testzip()` sin errores; contiene
`app/main.py`, el handler del job, configuración y persistencia; 13 librerías
nativas `.so` con ABI `cp315` y plataforma `x86_64-linux-gnu`; `0` entradas
prohibidas (`.pyc`, `.env`, `tests/`, `ai/`, `.git/`, `.venv/`, `infra/`,
`.tfstate`, `.pyd`). El artefacto está en `build/` (ignorado por git). En esa
validación local inicial no se ejecutó en una Lambda AWS real; el despliegue y
las pruebas de humo reales se registran en la sección de estado actual. La
resolución del lockfile se comprobó para `manylinux_2_28`/`manylinux2014` en
`x86_64` y `arm64`; solo se construyó el zip `x86_64` por defecto (el script
acepta `--architecture arm64`).

### Terraform

Comandos ejecutados desde `infra/terraform/`:

```powershell
terraform init -input=false -no-color
# provider hashicorp/aws v6.75.0 instalado y firmado; .terraform.lock.hcl creado
terraform fmt -check -recursive
terraform validate -no-color
```

Resultados reales:

```text
fmt_exit=0
Success! The configuration is valid.
validate_exit=0
```

En esa validación local inicial no se ejecutó `terraform plan` ni
`terraform apply`: faltaban credenciales AWS en el entorno y decisiones de
cuenta/perfil/región, PostgreSQL administrado con endpoint TLS, backend remoto y
valores reales de secretos. La ejecución real posterior se documenta en la
sección de estado actual; no se midieron costos y no se declara capacidad.

## Correcciones registradas durante la validación

1. **Bloque del Scheduler:** la primera versión usó `schedule_target` (no es el
   esquema del provider AWS 6.75.0); `terraform validate` falló con
   `Unsupported block type`. Se corrigió a `target` y la validación pasó.
2. **Defaults de pooling locales:** la primera versión fijó por defecto
   `pool_size=1, max_overflow=0, timeout=10`. La suite de integración falló con
   14 errores `QueuePool limit of size 1 overflow 0 reached` por pruebas
   concurrentes. Se restauró capacidad local con `5/10/30/300` y se mantuvo el
   valor acotado `1/0/10/300` explícito en Terraform para cada Lambda.
3. **Límite de lotes del job en PostgreSQL 18.7:** la prueba de 1 500 reservas
   con lote de 1 000 liberó 1 500 (esperaba 1 000). Se reprodujo con SQL directo
   contra PostgreSQL 18.7: `UPDATE ... WHERE id IN (SELECT ... LIMIT 1000 FOR
   UPDATE SKIP LOCKED)` actualizó 1 500 filas en esa forma de plan, mientras la
   variante CTE actualizó 1 000. `release_expired_reservations` se cambió a una
   CTE `expired_reservations` con `LIMIT` y `FOR UPDATE SKIP LOCKED` antes del
   `UPDATE`; la prueba y la suite completa de 82 pruebas pasaron.
4. **Validación de runtime:** se restringió `lambda_runtime` a `python3.15` para
   evitar combinar un artefacto `cp315` con otro runtime; cualquier cambio de
   versión exige actualizar lockfile, script de empaquetado y validación.
   (El valor de pooling `1/0/10/300` de esta etapa se corrigió después a
   `2/0/10/300` durante la ejecución real; ver la sección de estado actual.)

## Pendientes actuales (posteriores a la prueba técnica)

- Confirmar la suscripción de correo SNS (`PendingConfirmation`) para recibir
  alertas; revisar las alarmas del job (fallos, `disabled`, ausencia de
  invocaciones, throttling y timeouts) y la propagación de errores para
  reintentos automáticos.
- Migrar a un backend remoto de Terraform cifrado con bloqueo y acceso
  restringido; el estado actual es local y contiene `DATABASE_URL` y
  `JWT_SIGNING_KEY`. Mantener `dev.tfvars` y el estado fuera de git.
- Endurecimiento de red y base: VPC/subredes privadas dedicadas, endpoints de
  VPC/NAT, SG explícito en lugar de autoingreso del SG `default`, TLS con
  verificación de CA (`verify-full`), separación de roles DDL/DML, Secrets
  Manager/rotación, backups/alta disponibilidad y evaluación de RDS Proxy u otro
  pooler.
- Dimensionar el pool (`2/0/10/300` es solo el valor inicial validado en humo) y
  la concurrencia de Lambda frente a `max_connections`; ejecutar pruebas de
  carga representativas para 200 000 compradores / 40 000 asientos antes de
  afirmar capacidad o medir costos.
- Definir gestión de catálogo (hoy precargado por vía externa), retención de
  claves idempotentes, pagos reales, dominio propio, WAF/rate limiting,
  exposición de `/docs` y CI/CD con roles de corta duración.
- SQS/DLQ y procesamiento asíncrono solo si se aprueba un flujo que lo
  justifique; no forman parte del alcance actual.
