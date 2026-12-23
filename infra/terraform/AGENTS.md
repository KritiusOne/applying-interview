# AGENTS.md — módulo Terraform de despliegue

Estas instrucciones aplican solo a `infra/terraform/`. Antes de cambiarlo,
consulta también el `AGENTS.md` de la raíz, `README.md`,
`docs/architecture.md` y `ai/infraestructure/implementation-notes.md`.

## Propósito y alcance

Este módulo define el despliegue AWS de la API y del job de expiración:

- API Gateway HTTP API (`stage $default`, ruta proxy `ANY /{proxy+}`) →
  Lambda de la API (`app.main.handler`, FastAPI + Mangum).
- EventBridge Scheduler (`rate(1 minute)`) → Lambda del job
  (`app.infrastructure.jobs.release_expired_reservations.handler`).
- Roles IAM de mínimo privilegio (solo logs en cada Lambda y permiso del
  Scheduler para invocar la Lambda del job), log groups con retención, access
  logs acotados y alarmas básicas con tema SNS.

**Estado actual:** los archivos están escritos y pasaron
`terraform fmt -check` y `terraform validate` en local con Terraform `1.17.3`.
No se ha ejecutado `terraform plan` ni `terraform apply`, no hay recursos AWS
creados ni URL publicada. No afirmar lo contrario.

## Fuera de alcance en esta iteración

No añadir sin decisión explícita:

- Recursos RDS/Aurora, VPC, subredes, NAT, RDS Proxy ni `database.tf`.
  La base PostgreSQL administrada se crea y configura fuera de este Terraform;
  sus datos (migraciones Alembic y catálogo) tampoco los gestiona Terraform.
- Secrets Manager, SSM Parameter Store, SQS, DLQ, EventBridge rules/bus ni
  microservicios. Los secretos van como variables `sensitive` desde
  `TF_VAR_*`/gestor de secretos del CI, no en archivos versionados.
- Reintentos automáticos o alarmas del job: hoy el Scheduler tiene
  `maximum_retry_attempts = 0` y el handler captura fallos devolviendo
  `outcome: "failed"`. Quedan para la siguiente iteración.
- Backend remoto aprovisionado por este módulo: `backend.tf.example` es una
  plantilla; el bucket S3 se prepara aparte.

## Archivos y responsabilidad

- `versions.tf`: Terraform fijado en `= 1.17.3` y provider
  `hashicorp/aws = 6.75.0`.
- `.terraform.lock.hcl`: lock del provider; se versiona. No actualizarlo sin
  motivo y sin revalidar.
- `providers.tf`: provider AWS con región y `default_tags`.
- `variables.tf`: variables y validaciones; no relajar validaciones sin
  actualizar también el código Python, el lockfile y la documentación.
- `main.tf`: `data` de cuenta/partición y locals de nombres/etiquetas.
- `lambda.tf`: log groups, roles IAM de las Lambdas, políticas de logs y ambas
  funciones Lambda con sus variables de entorno.
- `api_gateway.tf`: HTTP API, integración `AWS_PROXY`, ruta proxy, stage
  `$default`, access logs, permiso de invocación y metric filter de `429`.
- `scheduler.tf`: rol de confianza del Scheduler, permiso de invocación y
  schedule de un minuto.
- `alarms.tf`: tema SNS, suscripción de correo opcional y alarmas básicas.
- `outputs.tf`: `api_url`, `health_url`, nombres de funciones/log groups,
  schedule y ARN del tema. No exponer outputs sensibles.
- `environments/dev.tfvars.example`: ejemplo no sensible; `dev.tfvars` está
  ignorado por git y no debe contener `database_url` ni `jwt_signing_key`.
- `backend.tf.example`: plantilla de backend S3 cifrado con
  `use_lockfile = true`.

## Contratos e invariantes que no romper

- **Runtime y artefacto:** el runtime debe ser `python3.15` (coincide con
  `requirements.lambda.lock` y el zip `cp315`). El zip se construye desde la
  raíz del repo con
  `scripts/build_lambda_package.py`; `lambda_architecture` debe coincidir con
  la arquitectura usada al construir (`x86_64` por defecto o
  `--architecture arm64`). El path por defecto del artefacto es
  `../../build/lambda.zip` relativo a este directorio. Si falta el zip,
  `terraform plan` falla.
- **Secretos:** `database_url` debe usar `postgresql+psycopg://` e incluir
  `sslmode=require`, `verify-ca` o `verify-full`; `jwt_signing_key` debe tener
  al menos 32 caracteres. La Lambda de la API recibe ambos; la del job solo
  recibe `DATABASE_URL` (nunca la clave JWT). Recuerda que Terraform guarda
  valores sensibles en el estado y en los planes: protege el bucket/estado y no
  compartas `*.tfplan`.
- **Pool SQLAlchemy:** se pasa explícitamente en ambas Lambdas
  (`DATABASE_POOL_SIZE`, `DATABASE_POOL_MAX_OVERFLOW`,
  `DATABASE_POOL_TIMEOUT_SECONDS`, `DATABASE_POOL_RECYCLE_SECONDS`; defaults
  Terraform `1/0/10/300`). El `.env` local usa `5/10/30/300`; no asumir que son
  iguales. El dimensionamiento frente a `max_connections` de PostgreSQL y
  pruebas de carga sigue pendiente; considerar RDS Proxy u otro pooler antes
  de subir concurrencia.
- **Timeouts:** `api_lambda_timeout_seconds` debe quedar por debajo del
  timeout de integración de API Gateway (`30000 ms`); la validación lo limita a
  1..29. `job_lambda_timeout_seconds` se mantiene por debajo de 60 s para no
  solaparse con la cadencia del Scheduler, y debe ser mayor que
  `reservation_expiration_max_run_seconds` (hay `precondition`).
- **Job y Scheduler:** el bloque del provider 6.x es `target`, no
  `schedule_target`. No añadir `input` personalizado: el handler espera el
  evento estándar de Scheduler con `time` UTC. El handler omite de forma
  determinista las invocaciones que no cruzan un múltiplo de
  `RESERVATION_EXPIRATION_INTERVAL_SECONDS`; el intervalo efectivo mínimo es
  60 s y, por encima de 60, debe ser múltiplo de 60. La cadencia del schedule
  sigue siendo de 1 minuto; cambiar el intervalo no cambia el `schedule_expression`.
  La variable Terraform `reservation_expiration_enabled` vale `true` por
  defecto (el default local del job es `false`; en `dev.tfvars.example` está
  habilitado).
- **IAM:** cada Lambda solo tiene `logs:CreateLogStream` y `logs:PutLogEvents`
  sobre su log group. El rol del Scheduler solo puede invocar la Lambda del job
  y su política de confianza exige `aws:SourceAccount` y `aws:SourceArn`.
  API Gateway solo puede invocar la Lambda de la API con `source_arn` acotado.
  No añadir permisos amplios ni managed policies innecesarias.
- **Logs y privacidad:** los log groups tienen retención configurable y ambas
  Lambdas fijan `AWS_LAMBDA_LOG_LEVEL=INFO` y `AWS_LAMBDA_LOG_FORMAT=Text`. El
  formato JSON de access logs no debe incluir cabecera `Authorization`,
  cookies, cuerpos ni datos sensibles. Las alarmas actuales son las 3 de la
  Lambda de la API (errores, throttling y duración p95 > 80 % del timeout),
  `5xx` de API Gateway y `429` derivadas de access logs; el correo SNS requiere
  confirmar la suscripción.

## Flujo de trabajo y comandos

Desde la raíz del repo, antes de planificar:

```powershell
.\.venv\Scripts\python.exe scripts\build_lambda_package.py
# Si lambda_architecture = "arm64":
# .\.venv\Scripts\python.exe scripts\build_lambda_package.py --architecture arm64
```

Autenticación AWS (SSO o credenciales temporales; no guardar claves estáticas):

```powershell
aws sts get-caller-identity
```

Preparación local (no versionar `dev.tfvars` ni `backend.tf` con valores reales
si no se decide lo contrario):

```powershell
Set-Location .\infra\terraform
Copy-Item .\environments\dev.tfvars.example .\dev.tfvars
# Opcional/recomendado: copiar backend.tf.example a backend.tf y rellenar
# bucket/clave/región de un bucket versionado, cifrado y sin acceso público.
$env:TF_VAR_database_url = "postgresql+psycopg://usuario:clave@host:5432/db?sslmode=require"
$env:TF_VAR_jwt_signing_key = "<secreto-de-al-menos-32-bytes>"
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -var-file="dev.tfvars" -out="dev.tfplan"
```

Revisar el plan y los costos antes de:

```powershell
terraform apply "dev.tfplan"
Remove-Item .\dev.tfplan
terraform output -raw api_url
```

`dev.tfplan` contiene secretos: borrarlo tras aplicarlo y nunca versionarlo.
Si se cambia de backend local a S3 y `init` lo pide, usar
`terraform init -reconfigure` cuando aún no exista estado aplicado.

Después del despliegue, las migraciones Alembic y la carga inicial de catálogo
se ejecutan **fuera** de Terraform con la misma `DATABASE_URL`:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe current
```

`GET /health` solo confirma que la app arrancó; no prueba conectividad a
PostgreSQL. Para diagnosticar usar los outputs de log groups y
`aws logs tail <log-group-name>`.

## Verificación antes de dar un cambio por terminado

- Ejecutar `terraform fmt -check -recursive` y `terraform validate` desde este
  directorio.
- Si se tocó código Python o el lockfile, reconstruir el zip y ejecutar la
  suite local (`python -m unittest discover -s tests -v`) con una base de
  pruebas aislada terminada en `_test`.
- Si se tocó esquema o configuración de la app, actualizar `README.md`,
  `docs/architecture.md` y la evidencia real en
  `ai/infraestructure/implementation-notes.md`.
- Revisar `git status` y `git diff --check`; asegurarse de que no se cuelan
  `.terraform/`, `*.tfstate`, `*.tfplan`, `*.tfvars`, `build/lambda.zip`,
  `.env` ni secretos.
- No ejecutar `apply`, `destroy`, ni operaciones destructivas sin aprobación
  explícita. `terraform destroy` no elimina la RDS ni el bucket S3 externos.
- No inventar resultados de despliegue, URLs, costos ni capacidad.
