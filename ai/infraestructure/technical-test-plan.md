# Plan de ejecución para la prueba técnica

Fecha: 2026-12-23
Estado: ejecutado el 2026-12-23; evidencia detallada en
[implementation-notes.md](./implementation-notes.md). La suscripción SNS de
correo sigue pendiente de confirmación por el usuario.

## Objetivo

Dejar la API desplegada en AWS, conectada al RDS existente, con migraciones y
catálogo mínimo aplicados, una URL pública funcional y evidencia de las pruebas
realizadas.

El alcance es una prueba técnica, no un despliegue de producción. Se prioriza
llegar a una entrega funcional con la menor complejidad operativa posible.

## Estado inicial verificado (antes de la ejecución)

Comprobaciones realizadas en modo lectura antes de escribir este plan; se
conservan como registro histórico del punto de partida:

- Terraform en `infra/terraform/` está completo y pasó `fmt`/`validate`, pero no
  se ejecutó `plan` ni `apply`.
- No existe estado de Terraform ni `dev.tfvars`/`backend.tf` locales.
- `build/lambda.zip` existe para `x86_64`/Python `3.15`.
- No hay recursos de aplicación creados en AWS: ni Lambdas, ni API Gateway, ni
  Scheduler.
- RDS existente:
  - Identificador: `database-1`
  - Motor: PostgreSQL `18.3`
  - Clase: `db.t4g.micro`, 20 GB, cifrado, una AZ
  - Región: `us-east-2`
  - Estado: `available`
  - Endpoint: `database-1.c3a42e8ya280.us-east-2.rds.amazonaws.com:5432`
  - `PubliclyAccessible = false`
  - VPC `default` `vpc-04010ecbf29862991`, con subredes por defecto en
    `us-east-2a`, `us-east-2b` y `us-east-2c`
  - Security group `default` `sg-0486d0f2f48f79e53`, con autoingreso permitido
  - Sin base inicial (`DBName = null`); usuario maestro `postgres`
- AWS CLI y Terraform `1.17.3` están disponibles localmente aunque no estén en
  el `PATH` por defecto. Las credenciales AWS actuales funcionan para
  `us-east-2`.
- `AWS_RDS_PASSWORD` está actualmente dentro de `.env`. Eso hace fallar
  `Settings` al arrancar porque pydantic-settings rechaza variables extra en el
  archivo `.env`. La contraseña es administrativa y no debe ser una variable de
  la aplicación.

## Decisiones acordadas para esta prueba

- Usar estado de Terraform local; no crear bucket S3 para el backend.
- No añadir Secrets Manager, RDS Proxy, NAT, VPC nueva ni security group
  exclusivo para RDS.
- Usar la VPC, subredes y security group `default` existentes. Al quedar las
  Lambdas y RDS en el mismo SG, la regla actual de autoingreso permite la
  conexión privada al puerto 5432.
- No modificar el código de la aplicación para soportar `.env.production` ni un
  selector `APP_ENV`. Para migrar contra RDS se pasa `DATABASE_URL` como
  variable de entorno del proceso; si se guarda una referencia local de las
  credenciales de RDS, usará un archivo ignorado por git y no se leerá
  automáticamente desde la aplicación.
- Sacar `AWS_RDS_PASSWORD` de `.env` y guardarla en un archivo local ignorado
  por git que solo se use durante la administración de RDS.
- Configurar `alarm_email = "julio10489@gmail.com"` en `dev.tfvars`. La
  suscripción SNS quedará pendiente hasta confirmar el correo.
- Para las migraciones y pruebas iniciales, exponer temporalmente RDS como
  público con el SG restringido a la IP pública actual (`/32`) y TLS obligatorio;
  revertirlo al finalizar.
- Insertar un catálogo mínimo de prueba (estadio, tribuna, evento y asientos)
  para poder validar reservas, compras y expiración.

## Resultado de la ejecución (2026-12-23)

- **Despliegue:** Terraform aplicado en AWS `us-east-2` con estado local no
  versionado (`terraform.tfstate` y `dev.tfvars` ignorados por git; sin backend
  S3). Estado final: 27 recursos y 5 data sources. API pública:
  `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`; salud:
  `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/health`.
- **Red y RDS:** `network.tf` usa data sources de la VPC, subredes y SG
  `default` existentes; ambas Lambdas tienen `vpc_config` y política inline de
  red. La RDS existente `database-1` (PostgreSQL `18.3`) quedó en la misma
  VPC/SG, con `PubliclyAccessible=false` y sin la regla temporal TCP 5432
  `/32` (`sgr-052307b04f8690df9` revocada). No se crearon RDS, VPC, NAT, SG,
  Secrets Manager ni SQS.
- **Base y catálogo:** base `ticketing`, rol `ticketing_app`, Alembic en
  `0004_expiration_index (head)` y catálogo mínimo de prueba insertado fuera de
  las migraciones (evento `Partido de Prueba`, estadio `Estadio de Prueba`,
  tribuna `Tribuna Norte`, 6 asientos fila `A` números 1..6).
- **Correcciones durante la ejecución:**
  1. El primer `apply` creó 26 recursos y falló al crear el schedule:
     `ValidationException: The execution role you provide must allow AWS
     EventBridge Scheduler to assume the role`. `aws:SourceArn` apuntaba al
     schedule individual; se corrigió al ARN del schedule group `default`
     (`...:schedule-group/default`). El segundo `apply` terminó con
     `Resources: 1 added, 1 changed, 0 destroyed.`.
  2. `POST /v1/reservations` falló inicialmente con
     `sqlalchemy.exc.TimeoutError: QueuePool limit of size 1 overflow 0 reached`
     porque la dependencia de autenticación mantiene una sesión abierta mientras
     el caso de uso abre otra. Se cambió `database_pool_size` de `1` a `2`
     (Terraform, ejemplo y `dev.tfvars` local), se aplicó a ambas Lambdas
     (`0 added, 2 changed`) y se repitieron las pruebas.
  3. La exposición pública temporal de RDS y la regla SG `/32` se revirtieron
     después de aplicar migraciones y catálogo y antes de finalizar las pruebas
     de humo, para operar por la ruta privada de la VPC; no fue necesario
     reabrir RDS. Desviación registrada respecto al orden previsto en el paso
     3.7, con el estado final privado verificado.
- **Pruebas de humo reales:** 16 comprobaciones correctas contra la URL
  pública. Fase 1: `GET /health` (`200 {"status":"ok"}`), signup (`201`),
  login (`200`), `GET /v1/users/me` (`200`), reserva de 2 asientos con
  `Idempotency-Key` (`201 held`) y reintento idempotente con cuerpo idéntico,
  compra (`201 sold` con `confirmed_at`), reintento idempotente (`201` mismo
  cuerpo), nueva confirmación con otra clave (`200` mismo `purchase_id`),
  conflicto por asiento vendido (`409 seat_unavailable`), listado (`sold`),
  reserva de 2 asientos para expiración (`201 held`) y listado con `held` y
  `sold`. Fase 2: la reserva venció y el job la pasó a `released` sin afectar
  la compra `sold`; `GET /v1/purchases` devolvió 2 elementos (`released` y
  `sold`). CloudWatch del job a las `20:57:50.458Z`:
  `outcome=backlog_exhausted batches=2 released=2 duration_seconds=0.064`
  (2 filas de asiento de la reserva vencida).
- **Logs y alarmas:** las cinco alarmas (`api-errors`, `api-throttles`,
  `api-duration-p95`, `http-api-5xx`, `http-api-429`) estaban en `OK` al
  verificar. La suscripción SNS de correo quedó en `PendingConfirmation`.
- **Validaciones locales y Terraform:** suite local `Ran 82 tests in 17.820s`
  con resultado `OK`; `terraform fmt -check -recursive`, `validate` y
  `plan -detailed-exitcode` final (`No changes`, código 0). Se eliminó
  `dev.tfplan` y los archivos temporales de secretos/planes/scripts de humo
  fuera del repositorio.
- **Limitaciones:** no se ejecutaron pruebas de carga representativas ni se
  midió capacidad o costo; no hay backend remoto de estado, Secrets Manager,
  VPC/subredes privadas dedicadas, NAT/endpoints de VPC, dominio propio, WAF,
  alarmas/reintentos automáticos del job ni `verify-full` con CA. El pool
  `2/0/10/300` es un valor inicial validado en humo. El detalle completo está
  en [implementation-notes.md](./implementation-notes.md).

## Fuera de alcance

- Backend S3 para estado de Terraform.
- Secrets Manager, rotación de secretos o `verify-full` con CA.
- VPC dedicada, subredes privadas, NAT, VPC endpoints o RDS Proxy.
- SG exclusivo de RDS, endurecimiento de red, WAF, dominio propio o CI/CD.
- Pruebas de carga representativas del escenario de 200 000 compradores.
- Cambios de autenticación, pagos reales o flujos asíncronos.

## Pasos de ejecución

### 1. Preparar el entorno local

1. Sacar `AWS_RDS_PASSWORD` de `.env` y guardarla en un archivo local ignorado
   por git, por ejemplo bajo un directorio temporal fuera del repositorio.
2. Mantener `.env` con la configuración local y sin variables extra que
   `Settings` rechace.
3. Verificar que la aplicación y los tests locales vuelven a cargar `Settings`
   correctamente.
4. Confirmar que `dev.tfvars`, archivos de secretos y estado local siguen
   ignorados por git.

### 2. Cambios mínimos en Terraform

- Crear `infra/terraform/network.tf` con data sources para localizar la VPC
  `default`, sus subredes y el SG `default`:
  - `aws_vpc` con `default = true`
  - `aws_subnets` filtrado por la VPC
  - `aws_security_group` `default` de esa VPC
- Actualizar `infra/terraform/lambda.tf`:
  - Añadir `vpc_config` a `aws_lambda_function.api` y
    `aws_lambda_function.job` con las subredes y el SG `default`.
  - Añadir una política inline de red a cada rol de Lambda con:
    - `ec2:CreateNetworkInterface`
    - `ec2:DescribeNetworkInterfaces`
    - `ec2:DeleteNetworkInterface`
    - `ec2:AssignPrivateIpAddresses`
    - `ec2:UnassignPrivateIpAddresses`
  - Ajustar `depends_on` para que esas políticas existan antes de crear las
    funciones.
- No añadir recursos RDS ni cambiar el SG de RDS desde Terraform.
- Crear localmente `infra/terraform/dev.tfvars` a partir de
  `environments/dev.tfvars.example` con:
  - `aws_region = "us-east-2"`
  - `alarm_email = "julio10489@gmail.com"`
  - el resto de valores por defecto mientras no haya una necesidad concreta.
- Actualizar `AGENTS.md`, README y la documentación de arquitectura al cerrar
  la ejecución para reflejar el uso de VPC/SG `default` y el estado real.

### 3. Provisionar base y ejecutar migraciones

1. Guardar la IP pública actual de la máquina que ejecuta la administración.
2. Modificar temporalmente `database-1`:
   - `PubliclyAccessible = true` con `--apply-immediately`.
   - Añadir regla de ingreso TCP `5432` en
     `sg-0486d0f2f48f79e53` limitada a la IP actual `/32`.
3. Conectar como `postgres` usando la contraseña local y crear:
   - Base `ticketing`.
   - Rol `ticketing_app` con contraseña aleatoria y privilegios sobre la base.
4. Construir la URL de aplicación con el driver `postgresql+psycopg`,
   contraseña codificada para URL y `sslmode=require`, apuntando al endpoint de
   RDS.
5. Ejecutar las migraciones con la variable de entorno del proceso:
   ```powershell
   $env:DATABASE_URL = "<url de ticketing_app hacia RDS>"
   .\.venv\Scripts\alembic.exe upgrade head
   .\.venv\Scripts\alembic.exe current
   ```
6. Insertar un catálogo mínimo de prueba mediante un script/SQL externo a las
   migraciones.
7. Mantener el acceso público temporal restringido solo hasta terminar las
   pruebas de humo; luego revertir `PubliclyAccessible` y retirar la regla del
   SG.

### 4. Desplegar con Terraform

1. Verificar que `build/lambda.zip` corresponde al código actual; reconstruirlo
   si se modificó código Python.
2. Exportar en la sesión que ejecutará Terraform:
   - `TF_VAR_database_url` con la URL de `ticketing_app` hacia RDS.
   - `TF_VAR_jwt_signing_key` con una clave aleatoria de al menos 32 bytes.
   Sin escribir esos valores en `dev.tfvars` ni en el repositorio.
3. Ejecutar desde `infra/terraform/`:
   - `terraform init` si hace falta.
   - `terraform fmt -check -recursive`
   - `terraform validate`
   - `terraform plan -var-file="dev.tfvars" -out="dev.tfplan"`
4. Revisar que el plan cree los recursos esperados y actualice únicamente las
   Lambdas con su configuración VPC.
5. Ejecutar `terraform apply "dev.tfplan"` cuando se apruebe el plan.
6. Obtener `api_url` y `health_url`, y borrar `dev.tfplan`.

### 5. Pruebas de humo

Contra la URL pública desplegada:

1. `GET /health` responde correctamente.
2. Alta de usuario y login.
3. Consulta del usuario autenticado.
4. Reserva de uno o varios asientos del catálogo de prueba con
   `Idempotency-Key`.
5. Confirmación de compra y reintento idempotente.
6. Listado de compras del usuario.
7. Expiración: dejar vencer una reserva `held` y comprobar que el job la pasa a
   `released` sin afectar reservas `sold`.
8. Revisar logs de Lambda y alarmas básicas.

### 6. Limpieza y evidencia

- Revertir `PubliclyAccessible = false` en RDS y eliminar la regla temporal del
  SG.
- Borrar planes guardados y archivos temporales que ya no se necesiten.
- Actualizar `README.md`, `docs/architecture.md`,
  `ai/infraestructure/implementation-notes.md` y este documento con:
  - cambios aplicados,
  - URL desplegada,
  - pruebas ejecutadas y resultados reales,
  - limitaciones de la prueba técnica.
- No declarar despliegue, URL, pruebas ni capacidad hasta haberlos ejecutado y
  verificado.

## Riesgos y cuidados durante la ejecución

- La exposición pública temporal de RDS debe limitarse a la IP actual `/32`,
  mantenerse el menor tiempo posible y revertirse al terminar.
- El estado local de Terraform y `dev.tfplan` contienen `DATABASE_URL` y
  `JWT_SIGNING_KEY`; no deben versionarse ni compartirse.
- Confirmar en el `apply` que el runtime `python3.15` está disponible en
  `us-east-2` para el artefacto construido.
- La suscripción de correo SNS solo recibe notificaciones después de pulsar el
  enlace de confirmación.
- Confirmación recibida antes de ejecutar: el usuario aprobó el plan completo
  (exposición temporal de RDS, migraciones, Terraform plan/apply, pruebas de
  humo y reversión).
