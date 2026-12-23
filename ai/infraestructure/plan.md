# Plan: despliegue de la API y el job en AWS con Terraform

## Propósito y estado

Definir cómo desplegar la API FastAPI y el proceso periódico de expiración en
AWS usando Terraform, sin crear recursos manualmente uno por uno y sin ejecutar
un worker persistente dentro de una Lambda.

Esta primera iteración prioriza la simplicidad operativa: secretos mediante
variables de entorno de Lambda configuradas por Terraform, PostgreSQL
administrado accesible por TLS y sin VPC/NAT propios. El endurecimiento de red,
el reintento automático del job y sus métricas dedicadas quedan para una
iteración posterior.

Este documento partió como plan y registra el diseño. La implementación se
desplegó en AWS `us-east-2` el 2026-12-23 siguiendo el
[plan de ejecución de la prueba técnica](./technical-test-plan.md); la evidencia
real, correcciones y limitaciones están en
[implementation-notes.md](./implementation-notes.md). La
[arquitectura general](../../docs/architecture.md), el [README](../../README.md)
y la guía técnica reflejan el estado desplegado.

## Estado de implementación y despliegue (2026-12-23)

- Terraform en `infra/terraform/` define API Gateway HTTP API (stage `$default`,
  ruta proxy), Lambda API `app.main.handler`, Lambda del job
  `app.infrastructure.jobs.release_expired_reservations.handler`, EventBridge
  Scheduler `rate(1 minute)` sin `input`, permisos IAM de mínimo privilegio
  (logs y política de red para VPC), grupos de logs con retención y nivel INFO, y
  alarmas básicas de Lambda API y API Gateway.
- `network.tf` añade data sources de la VPC, subredes y SG `default` existentes
  para dar conectividad privada a las Lambdas y a la RDS existente (`database-1`)
  sin crear recursos de red ni NAT (ajuste respecto a la idea inicial de no usar
  VPC: se usa la VPC `default` ya existente).
- El pool SQLAlchemy se configura explícitamente con `DATABASE_POOL_SIZE`,
  `DATABASE_POOL_MAX_OVERFLOW`, `DATABASE_POOL_TIMEOUT_SECONDS` y
  `DATABASE_POOL_RECYCLE_SECONDS`; Terraform usa `2/0/10/300` por Lambda (el
  valor inicial `1` agotaba el pool en rutas autenticadas de reserva/compra) y
  `Settings` expone `5/10/30/300` en local. `DOCS_ENABLED` permite ocultar la
  documentación interactiva.
- El paquete Linux reproducible se construye con
  `scripts/build_lambda_package.py` y `requirements.lambda.lock` (CPython 3.15,
  wheels manylinux); excluye `.env`, `.venv`, tests, `.git`, `ai/` y secretos.
- `terraform init`, `terraform fmt -check`, `terraform validate`, `plan` y
  `apply` se ejecutaron con Terraform `1.17.3` y provider AWS `6.75.0`
  (`.terraform.lock.hcl` versionado), con estado local no versionado. La API
  pública quedó en `https://8qhebu1bl9.execute-api.us-east-2.amazonaws.com/`.
  Las migraciones Alembic (`0004_expiration_index`), el catálogo mínimo y las
  pruebas de humo reales se registran en
  [implementation-notes.md](./implementation-notes.md).

## Objetivos y decisiones

- **Acordado:** Terraform es la herramienta de IaC y sus archivos viven en
  `infra/terraform/`, fuera del paquete Python.
- **Acordado:** conservar FastAPI, Mangum, PostgreSQL y el monolito modular
  actual; no migrar a Chalice ni añadir microservicios.
- **Acordado:** desplegar por separado la API síncrona y el job de expiración.
- **Propuesto:** usar API Gateway HTTP API como entrada HTTP. Evaluar REST API
  solo si se confirma una necesidad de funciones exclusivas, como usage plans,
  claves de API o validación/caché integradas.
- **Propuesto:** invocar el job con EventBridge Scheduler, con una cadencia base
  de un minuto. No mantener un proceso `run_forever` en Lambda.
- **Acordado:** mantener PostgreSQL como fuente de verdad y aplicar las
  migraciones Alembic como paso explícito, no al arrancar una Lambda.
- **Acordado:** no agregar SQS ni una DLQ al flujo actual. La reserva y la
  confirmación siguen siendo síncronas; no se ha acordado procesamiento
  asíncrono de pagos.
- **Acordado (simplicidad, primera iteración):** entregar `DATABASE_URL` y
  `JWT_SIGNING_KEY` como variables de entorno de Lambda desde Terraform, sin
  integrar Secrets Manager en tiempo de ejecución. Los valores quedarán en el
  estado y los planes de Terraform; se tratarán como sensibles y se protegerán.
- **Ajustado para la prueba técnica:** las Lambdas se ejecutan dentro de la VPC
  `default` existente con sus subredes y SG `default` para alcanzar por red
  privada la RDS existente (`database-1`); no se crea VPC ni NAT. Las
  migraciones y el catálogo se ejecutan desde el entorno local con `DATABASE_URL`
  y una exposición pública temporal de RDS limitada a `/32`, revertida al
  terminar. La separación de roles de base y el endurecimiento de red quedan
  para una iteración posterior.
- **Acordado:** configurar explícitamente el pool de conexiones de PostgreSQL
  por proceso Lambda; no asumir los valores por defecto de SQLAlchemy.
- **Acordado:** mantener lo máximo posible las versiones locales verificadas:
  Python 3.15+ y PostgreSQL 18. Confirmar el soporte de AWS Lambda y del
  servicio administrado antes de fijarlas; si no hay soporte directo,
  documentar la alternativa (imagen compatible o versión soportada más cercana).
- **Pendiente (siguiente iteración):** propagar los errores del job para
  habilitar reintentos automáticos de Lambda, emitir métricas personalizadas y
  alertar por fallos, `disabled` o ausencia de invocaciones.
- **Pendiente:** elegir región AWS, servicio PostgreSQL administrado,
  dimensionamiento, arquitectura de CPU, estrategia de empaquetado y política de
  despliegue por ambiente. No fijar costos ni capacidad antes de elegir y medir
  esas opciones.

## Arquitectura objetivo

```text
Cliente HTTPS
    |
    v
API Gateway HTTP API
    |
    v
Lambda API: app.main.handler
    |
    +----------------------> PostgreSQL administrado (TLS)

EventBridge Scheduler (cada minuto)
    |
    v
Lambda de expiración:
app.infrastructure.jobs.release_expired_reservations.handler
    |
    +----------------------> PostgreSQL administrado (TLS)

Terraform administra los recursos AWS y los permisos.
```

La API mantiene la respuesta síncrona de reserva y confirmación. El Scheduler
invoca un handler distinto que procesa lotes acotados de reservas vencidas. La
exclusión y las transiciones válidas continúan dependiendo de las transacciones
PostgreSQL y `FOR UPDATE SKIP LOCKED`, nunca de locks en memoria de Lambda.

En la primera iteración no se aprovisiona VPC ni NAT: las Lambdas salen a
Internet con su conectividad por defecto para alcanzar PostgreSQL por TLS.

## Decisiones que se deben cerrar antes de aplicar

1. **Cuenta, perfil y región AWS:** usar un perfil autenticado con AWS IAM
   Identity Center/SSO o credenciales temporales de un rol. No guardar claves de
   acceso AWS en el repositorio ni pasarlas como variables Terraform.
2. **PostgreSQL administrado:** elegir el servicio y dimensionamiento inicial.
   Objetivo PostgreSQL 18; si el proveedor elegido no lo ofrece, evaluar la
   versión soportada más cercana y documentarlo. Debe exponer un endpoint TLS
   accesible desde las Lambdas y desde el entorno local/CI que ejecuta Alembic.
3. **Red simplificada:** para la primera iteración no se crean VPC, subredes,
   NAT ni endpoints de VPC. La base puede ser alcanzable por su endpoint TLS;
   usar credenciales fuertes, TLS obligatorio y restricciones del proveedor si
   están disponibles. La red privada, los endpoints de VPC y los roles separados
   DDL/DML son un endurecimiento pendiente para producción.
4. **Configuración y secretos:** Terraform configura las variables de entorno de
   cada Lambda. Marcar `database_url` y `jwt_signing_key` como variables
   `sensitive = true` y pasarlas al plan/apply mediante variables de entorno del
   proceso (`TF_VAR_...`) o el gestor de secretos del CI, nunca desde `.tfvars`
   versionados, outputs, código ni logs. La Lambda del job solo recibe
   `DATABASE_URL`; no necesita `JWT_SIGNING_KEY`. Asumir que los valores
   persisten en el estado y el plan de Terraform: cifrar y restringir el estado
   remoto y no compartir planes guardados.
5. **Artefacto Lambda:** mantener Python 3.15+ como versión objetivo,
   consistente con el entorno local. Confirmar si el runtime gestionado de
   Lambda la soporta en la región; si no, evaluar una imagen compatible con
   Python 3.15 o usar la versión soportada más cercana documentando la desvío.
   Construir el paquete para Linux y la arquitectura elegida, con dependencias
   nativas compatibles, y no empaquetar el `.venv` de Windows. Fijar versiones
   transitivas con lockfile o freeze.
6. **Entornos:** empezar con `dev`; separar estado, nombres, configuración y
   valores sensibles de producción antes de habilitar `prod`.
7. **Pooling de conexiones:** definir el tamaño del pool de SQLAlchemy por
   Lambda y hacerlo configurable (o usar `NullPool`/un proxy) antes de desplegar.
   Tener en cuenta que el engine de la API se crea por entorno de ejecución y que
   Lambda puede escalar muchas instancias concurrentes frente a
   `max_connections` de PostgreSQL. Evaluar RDS Proxy u otro pooler para
   producción.

## Recursos que declarará Terraform

### Aplicación HTTP

- Lambda con handler `app.main.handler`, dependencias del proyecto, runtime
  Python 3.15+ (o alternativa documentada) y variables de entorno configuradas
  por Terraform:
  - `DATABASE_URL`
  - `JWT_SIGNING_KEY`
  - `ACCESS_TOKEN_TTL_SECONDS`
  - `RESERVATION_TTL_SECONDS`
  - `MAX_SEATS_PER_RESERVATION`
- Timeout de la Lambda de la API menor que el timeout de integración de API
  Gateway (30 segundos por defecto).
- API Gateway HTTP API, preferentemente con stage `$default`, y ruta proxy que
  dirija las rutas de aplicación a esa Lambda, incluyendo `/health` y `/v1/...`.
  Si se usa un stage con nombre, ajustar la URL, `root_path` y la documentación
  OpenAPI al prefijo correspondiente.
- Permiso de invocación restringido al API Gateway creado por el mismo stack.
- Roles IAM de mínimo privilegio (permisos de logs), grupos de logs con
  retención configurada y nivel de logging INFO explícito. En esta iteración no
  se requieren permisos de Secrets Manager ni de VPC.
- Alarmas básicas para la Lambda de la API (errores, throttling, duración) y
  para API Gateway (5XX y 429).
- Access logs configurados sin cabeceras sensibles (`Authorization`) ni cuerpos
  de solicitud; no habilitar logs verbosos de ejecución que puedan exponer
  tokens. Configurar logs de aplicación en formato texto o JSON sin secretos.
- La autenticación JWT existente permanece en la aplicación. El authorizer JWT
  de API Gateway HTTP API se basa en OIDC/JWKS y no es compatible directamente
  con el HS256 de secreto compartido actual; no configurarlo sin cambiar antes
  el esquema de autenticación.
- Decidir si `/docs` y `/openapi.json` quedan públicos en producción o se
  deshabilitan fuera de `dev`.

### Job periódico

- Segunda Lambda con handler
  `app.infrastructure.jobs.release_expired_reservations.handler`, runtime y
  arquitectura equivalentes, y variables de entorno:
  - `DATABASE_URL`
  - `RESERVATION_EXPIRATION_ENABLED=true`
  - `RESERVATION_EXPIRATION_INTERVAL_SECONDS`
  - `RESERVATION_EXPIRATION_BATCH_SIZE`
  - `RESERVATION_EXPIRATION_MAX_BATCHES`
  - `RESERVATION_EXPIRATION_MAX_RUN_SECONDS`
- Timeout de Lambda mayor que `RESERVATION_EXPIRATION_MAX_RUN_SECONDS` más el
  peor caso de un lote en curso, porque el límite de duración solo se comprueba
  antes de iniciar cada lote. Si el timeout supera la cadencia de un minuto puede
  haber ejecuciones solapadas; `SKIP LOCKED` y la actualización condicional lo
  soportan, pero conviene acotar la duración para evitarlo cuando sea posible.
- EventBridge Scheduler con frecuencia `rate(1 minute)` y permiso para invocar
  únicamente esta función. Dejar el evento estándar de Scheduler sin `input`
  personalizado: incluye `time` en UTC, que es el campo que el handler actual
  lee. Documentar que los intervalos mayores a 60 segundos deben ser múltiplos
  de 60.
- Retención de logs configurada. El handler actual captura los errores y
  devuelve `outcome: "failed"` sin propagarlos, por lo que Lambda no marca esos
  fallos ni reintenta automáticamente. En esta primera iteración se acepta esa
  limitación y el job es seguro de reintentar manualmente; propagar el error,
  emitir métricas y alertar por fallos, `disabled` o ausencia de invocaciones
  queda para la siguiente iteración.
- No crear una DLQ mientras siga fuera del alcance acordado. Reevaluarla solo
  mediante una decisión de alcance independiente.

### Persistencia, pooling, permisos y seguridad

- Sin VPC ni NAT en la primera iteración. Conectar las Lambdas al endpoint TLS
  de PostgreSQL administrado con credenciales fuertes; restringir el acceso en
  el proveedor si lo permite. La base queda potencialmente alcanzable desde
  Internet y ese riesgo debe revisarse antes de producción.
- Configurar el pool de conexiones de SQLAlchemy mediante variables de entorno
  (por ejemplo, tamaño de pool y overflow pequeños, o `NullPool`) y ajustar
  `create_database_engine` para aceptar esos valores. La Lambda del job crea y
  libera su engine por invocación; el riesgo principal es el engine de la API,
  que persiste entre invocaciones del mismo contenedor.
- Permisos IAM limitados a logs para las Lambdas en esta iteración; sin permisos
  de Secrets Manager. No conceder permisos amplios de administración de AWS a
  los roles de ejecución.
- Los valores de `DATABASE_URL` y `JWT_SIGNING_KEY` se pasan como variables de
  entorno a la Lambda API y quedan cifrados en reposo por Lambda, pero también
  persisten en el estado/plan de Terraform. No incluirlos en outputs, logs,
  código, `.tfvars` versionados ni planes compartidos.
- No registrar contraseñas, JWT, claves de idempotencia ni URLs de base de datos
  con credenciales. Configurar explícitamente el nivel de logging INFO en las
  Lambdas; el handler del job no llama a `basicConfig`.
- Mantener autenticación de usuario con el JWT de la aplicación; HTTPS es el
  transporte, no sustituye la autorización. `GET /health` solo comprueba que la
  aplicación arrancó y responde aunque falten `DATABASE_URL` o
  `JWT_SIGNING_KEY`; no usarlo como prueba de readiness.

### Estado de Terraform

- Mantener la configuración en `infra/terraform/`.
- Versionar los archivos `.tf`, ejemplos de variables no sensibles,
  `.terraform.lock.hcl` y documentación; ignorar `.terraform/`, archivos locales
  de variables con secretos, planes guardados (`*.tfplan`) y estado local.
- Fijar versiones de Terraform y del provider AWS.
- Para trabajo compartido/producción, usar backend remoto cifrado, con
  versionado, bloqueo de estado y acceso restringido; separar el estado por
  ambiente. Si el backend requiere un bucket inicial, documentar y ejecutar su
  bootstrap por separado; no asumir que `terraform init` puede usar un bucket
  que todavía no existe.
- Aceptar que los valores de las variables de entorno de Lambda persisten en el
  estado de Terraform; proteger el estado y los planes como material sensible y
  no incluirlos en el repositorio ni compartirlos.

## Archivos previstos

```text
infra/terraform/
  versions.tf
  providers.tf
  variables.tf
  main.tf
  outputs.tf
  lambda.tf
  api_gateway.tf
  scheduler.tf
  alarms.tf
  backend.tf.example
  .terraform.lock.hcl
  environments/
    dev.tfvars.example     # solo valores no sensibles
requirements.lambda.lock
scripts/build_lambda_package.py
```

La estructura implementada mantiene juntos los recursos relacionados y no crea
módulos innecesarios. `network.tf` se añadió con data sources de la VPC,
subredes y SG `default` existentes; no crea recursos de red ni `database.tf`.
`alarms.tf` y `backend.tf.example` se añadieron para las alarmas básicas y para
documentar un backend remoto cifrado que debe prepararse aparte.

El artefacto Python se construye como paso previo al despliegue con
`scripts/build_lambda_package.py`: produce un zip reproducible para Linux
(CPython 3.15, wheels manylinux `x86_64` por defecto y soporte `arm64`) usando
`requirements.lambda.lock`, sin `.env`, `.venv`, tests, `.git`, `ai/` ni
secretos. El zip generado (`build/lambda.zip`) está ignorado por git; se
verificó localmente por contenido, tamaño y hash y se desplegó en AWS en la
prueba técnica del 2026-12-23.

## Secuencia de implementación y despliegue

1. Confirmar región, acceso AWS, servicio PostgreSQL administrado (objetivo
   PostgreSQL 18), endpoint TLS, soporte de Python 3.15+ en Lambda, arquitectura
   y valores iniciales de pooling.
2. Añadir la configuración Terraform y validar formato, providers, variables,
   permisos y dependencias entre recursos.
3. Construir el artefacto Python con la versión y arquitectura decididas,
   dependencias fijadas y contenido revisado sin `.env` ni secretos.
4. Ejecutar `terraform init`, `terraform fmt -check`, `terraform validate` y
   `terraform plan` en el ambiente `dev`, pasando los valores sensibles por
   variables de entorno del proceso o del CI.
5. Revisar el plan y sus recursos/costos estimados; pedir aprobación antes de
   `terraform apply`. Tratar el plan guardado como sensible. No asumir que
   `apply` es inocuo: puede crear recursos con costo y cambiar recursos
   existentes.
6. Verificar que las Lambdas quedaron creadas con la conectividad TLS a
   PostgreSQL y el pooling configurado, sin imprimir valores secretos.
7. Aplicar las migraciones Alembic explícitamente desde el entorno local/CI
   autorizado con `DATABASE_URL`; verificar la versión del esquema con
   `alembic current`.
8. Precargar el catálogo de prueba en `dev` por una vía externa a las
   migraciones (estadios, eventos y asientos) y comprobar `GET /health`,
   signup/login, una reserva y la consulta de compras en el ambiente de prueba.
   No confiar solo en `/health`.
9. Invocar el job de expiración de forma controlada y comprobar en PostgreSQL
   que libera solo reservas vencidas en estado `held`, nunca una compra `sold`.
   Revisar logs y el resultado devuelto.
10. Compartir la URL solo después de comprobar los flujos anteriores. Tener en
    cuenta que la URL de API Gateway es públicamente alcanzable en cuanto se
    despliega la ruta, aunque no se haya compartido todavía.
11. Antes de producción, ejecutar pruebas de carga representativas y validar
    límites de concurrencia de Lambda, conexiones de PostgreSQL y
    `max_connections`, además de ejecutar el endurecimiento de red y las tareas
    pendientes. El escenario de 200 000 compradores en diez minutos no es una
    capacidad probada.

Comandos de referencia para aplicar el despliegue. En la prueba técnica del
2026-12-23 se ejecutaron `init`, `fmt`, `validate`, `plan` y `apply` sobre la
cuenta AWS y la RDS existente; el detalle y las correcciones están en
[implementation-notes.md](./implementation-notes.md).

```powershell
Set-Location .\infra\terraform
terraform init
terraform fmt -check
terraform validate
terraform plan -var-file="dev.tfvars" -out="dev.tfplan"
terraform apply "dev.tfplan"
```

La autenticación AWS se configura mediante AWS CLI/SSO antes de ejecutar estos
comandos; Terraform hereda el perfil configurado. No introducir claves AWS en
la línea de comandos, el código, archivos `.tfvars` versionados ni el estado de
Terraform. Las variables sensibles (`DATABASE_URL`, `JWT_SIGNING_KEY`) se pasan
al proceso de Terraform a través de variables de entorno (`TF_VAR_...`) o del
gestor de secretos del CI, nunca en `dev.tfvars` versionado. Eliminar los planes
guardados cuando ya no se necesiten.

## Validación y criterios de aceptación

- `terraform fmt -check` y `terraform validate` terminan correctamente.
- El plan de `dev` contiene solo recursos revisados y se trata como material
  sensible: no se versiona ni se comparte. Las variables sensibles están marcadas
  como tales y el estado remoto está cifrado y restringido.
- La Lambda API responde en la URL de API Gateway y las rutas protegidas
  conservan la autenticación JWT actual. `/health` no se usa como única prueba
  de readiness.
- El artefacto desplegado fue construido para Linux con la arquitectura y
  versión de Python documentadas, no contiene `.env` ni secretos y tiene las
  dependencias fijadas.
- El Scheduler invoca el handler con el evento estándar que incluye `time` en
  UTC; los intervalos mayores a un minuto son múltiplos de 60.
- El job procesa lotes dentro del timeout configurado, es seguro de reintentar
  manualmente y no libera reservas confirmadas. El reintento automático y las
  métricas/alarmas dedicadas quedan documentados como pendientes para la
  siguiente iteración.
- El pool de conexiones está configurado explícitamente y se comprobó su límite
  frente a las pruebas de carga antes de producción.
- Las migraciones se aplican explícitamente y la aplicación usa la misma base y
  configuración esperadas.
- Los logs no contienen contraseñas, JWT, claves de idempotencia ni URLs de base
  de datos con credenciales.
- No se declara despliegue, prueba AWS, costo ni capacidad hasta ejecutarlos y
  registrar evidencia verificable.

## Pendientes fuera del primer despliegue

- Propagar los errores del job para reintentos automáticos de Lambda y añadir
  métricas/alarmas para fallos, `disabled`, ausencia de invocaciones, throttling
  y timeouts.
- Endurecimiento de red: VPC/subredes privadas, endpoints de VPC o NAT,
  restricciones de red del proveedor y separación de roles DDL/DML de
  PostgreSQL. Evaluar TLS con verificación de CA y rotación de credenciales.
- Sustituir variables de entorno por Secrets Manager u otro gestor de secretos
  con rotación, si se justifica.
- Evaluar RDS Proxy u otro pooler y dimensionar el pooling para producción.
- Dimensionamiento/alta disponibilidad, backups y recuperación de PostgreSQL.
- Pruebas de carga y límites de concurrencia acordes al pico real.
- Dominio personalizado y su certificado TLS (el endpoint `execute-api` ya usa
  HTTPS); WAF y política de rate limiting si el consumidor y los requisitos de
  producción lo requieren. Decidir exposición de `/docs` en producción.
- Pipeline CI/CD con roles de corta duración y separación de ambientes.
- Retención/rotación de secretos y estrategia de backup/recuperación.
- SQS/DLQ solo si se aprueba un flujo asíncrono que lo justifique.
