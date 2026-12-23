# Evidencia de implementación: despliegue AWS con Terraform

## Alcance implementado (2026-12-23)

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
  configura `1/0/10/300` por defecto en las Lambdas; el ámbito local mantiene
  `5/10/30/300` para no romper la concurrencia de desarrollo/pruebas.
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
- No se instalaron Terraform, AWS CLI, Docker ni credenciales AWS en el sistema;
  el binario de Terraform se descargó temporalmente en
  `C:\Users\HP\AppData\Local\Temp\opencode\terraform\terraform.exe` para
  validar, fuera del repositorio.

## Validaciones ejecutadas

Entorno: Windows, Python `3.15.3` en `.venv`, PostgreSQL `18.7` local con base
de pruebas aislada terminada en `_test`, sin credenciales AWS.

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
`.tfstate`, `.pyd`). El artefacto está en `build/` (ignorado por git). No se
ejecutó en una Lambda AWS real. La resolución del lockfile se comprobó para
`manylinux_2_28`/`manylinux2014` en `x86_64` y `arm64`; solo se construyó el zip
`x86_64` por defecto (el script acepta `--architecture arm64`).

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

No se ejecutó `terraform plan` ni `terraform apply`: no hay credenciales AWS en
el entorno y faltan decisiones de cuenta/perfil/región, proveedor PostgreSQL
administrado con endpoint TLS, backend remoto y valores reales de secretos. No
se crearon recursos AWS, no se publicó URL, no se midieron costos y no se
declara capacidad.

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

## Pendientes antes de aplicar

- Elegir y autenticar cuenta/perfil AWS, región y backend remoto cifrado con
  bloqueo; crear el bucket de estado por separado si se usa S3.
- Elegir el servicio PostgreSQL administrado (objetivo PostgreSQL 18) con
  endpoint TLS accesible desde las Lambdas y desde el entorno/CI que ejecuta
  Alembic; no se crea en este Terraform.
- Definir arquitectura (`x86_64` por defecto o `arm64`), valores de pooling
  según `max_connections`/pruebas de carga y evaluar RDS Proxy u otro pooler.
- Pasar `TF_VAR_database_url` y `TF_VAR_jwt_signing_key` desde entorno/gestor de
  secretos (nunca en `.tfvars` versionados), ejecutar `terraform plan`, revisar
  el plan y costos, y recién entonces `terraform apply`.
- Aplicar migraciones Alembic explícitamente con `alembic upgrade head` y
  verificar `alembic current`; precargar catálogo por vía externa.
- Probar `/health`, signup/login, reserva, compra, consulta y el job en AWS;
  ejecutar pruebas de carga representativas antes de afirmar capacidad.
- Pendientes de siguiente iteración: propagar errores del job para reintentos
  automáticos de Lambda, métricas/alarmas de fallos/`disabled`/ausencia de
  invocaciones, DLQ si se aprueba un flujo asíncrono, Secrets Manager y
  endurecimiento de red futuro.
