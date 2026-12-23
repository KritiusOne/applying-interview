# Plan de ejecución para la prueba técnica

Fecha: 2026-12-23
Estado: pendiente de ejecución

## Objetivo

Dejar la API desplegada en AWS, conectada al RDS existente, con migraciones y
catálogo mínimo aplicados, una URL pública funcional y evidencia de las pruebas
realizadas.

El alcance es una prueba técnica, no un despliegue de producción. Se prioriza
llegar a una entrega funcional con la menor complejidad operativa posible.

## Estado actual verificado

Comprobaciones realizadas en modo lectura antes de escribir este plan:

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
- Pendiente de confirmación del usuario: aceptar la exposición temporal de RDS
  descrita antes de ejecutar ese paso.
