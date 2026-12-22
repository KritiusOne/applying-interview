# API de reservas de entradas

Backend FastAPI para reservas de entradas. El alcance actual de autenticación
incluye signup, login y consulta del usuario autenticado:

- `POST /v1/users` — crea una cuenta y devuelve un JWT (`201`).
- `POST /v1/sessions` — inicia sesión y devuelve un JWT (`200`).
- `GET /v1/users/me` — devuelve el usuario autenticado mediante Bearer JWT.

La documentación OpenAPI se publica automáticamente en `/docs`. La colección
Bruno de autenticación está en [`bruno/auth`](./bruno/auth); ábrela en Bruno y
usa el entorno `Local` para apuntar a `http://localhost:8000`. Signup y login
guardan el JWT de la respuesta para que `Current user` lo use automáticamente.

## Capas y decisiones de autenticación

- Presentation: routers versionados y esquemas Pydantic.
- Application: casos de uso y puertos de usuarios, hash y tokens.
- Domain: entidad User independiente del ORM.
- Infrastructure: repositorio SQLAlchemy, modelo code-first, migración Alembic,
  Argon2id y JWT HS256.
- El email se normaliza con `strip().lower()` y la unicidad case-insensitive se
  garantiza con el índice único `uq_users_email_ci`.
- Passwords requieren 12–128 caracteres; no se exige una combinación fija de
  clases de caracteres. El hash usa Argon2id (19 MiB, 2 iteraciones, paralelismo 1).
- JWT de acceso HS256, duración inicial de 900 segundos (máximo 86 400), sin
  refresh token. El secreto es obligatorio y debe tener al menos 32 bytes.

## Ejecución y límites actuales

Instalar las dependencias de `requirements.txt`. Para desarrollo local, crear
una base y un rol PostgreSQL dedicados (no usar el superusuario desde la API).
Por ejemplo, desde pgAdmin o una sesión administrativa de `psql`, crear el rol
`ticketing_app` con una contraseña local y la base `ticketing_dev` con ese rol
como propietario.

La aplicación carga automáticamente el archivo `.env` desde el directorio
actual. Copia [`.env.example`](./.env.example) a `.env` en la raíz del proyecto
y completa los valores locales. También puedes definir las variables en la
sesión de PowerShell desde la que ejecutarás la API. `.env` está excluido de Git:
no compartas ni confirmes sus valores reales. En producción, configura los
secretos mediante el mecanismo de secretos del entorno de despliegue; no uses
`.env` como almacén de secretos.

Ejemplo de configuración directa en PowerShell:

```powershell
$env:DATABASE_URL = "postgresql+psycopg://ticketing_app:<password-codificado-para-URL>@localhost:5432/ticketing_dev"
$env:JWT_SIGNING_KEY = (& .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))").Trim()
```

La clave JWT debe contener al menos 32 bytes. La contraseña del URL debe estar
codificada para URL si incluye caracteres reservados. No guardar valores reales
en el repositorio ni compartirlos entre entornos.

Aplicar las migraciones y arrancar la API:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe current
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

La aplicación y Alembic leen el mismo `DATABASE_URL`. El engine y las sesiones
SQLAlchemy se componen al crear la aplicación; cada solicitud obtiene y cierra
su propia sesión. `ACCESS_TOKEN_TTL_SECONDS` es opcional y tiene un valor por
defecto de 900 segundos. Sin `DATABASE_URL` o `JWT_SIGNING_KEY`, las rutas de
autenticación fallan de forma cerrada con `503`; no hay persistencia en memoria.
`GET /health` solo comprueba que la API responde, no la conectividad con la base.
Las variables se cargan en el objeto tipado `settings`, definido en
[`config.py`](./app/infrastructure/config/config.py). Pydantic Settings mapea
automáticamente los nombres de sus campos a variables de entorno sin distinguir
mayúsculas/minúsculas; para agregar una nueva, declara el campo ahí y consúmelo
desde `settings`, sin leer el entorno directamente en otros módulos.

Las pruebas unitarias siguen usando repositorios falsos. Para ejecutar la prueba
de integración PostgreSQL, crear una base de pruebas separada cuyo nombre termine
en `_test` (por ejemplo `ticketing_test`) y configurar explícitamente:

```powershell
$env:POSTGRES_TEST_DATABASE_URL = "postgresql+psycopg://ticketing_app:<password-codificado-para-URL>@localhost:5432/ticketing_test"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

La prueba aplica las migraciones a esa base aislada, verifica signup/login y
consulta del usuario, y elimina el usuario creado. Sin
`POSTGRES_TEST_DATABASE_URL`, esa prueba se omite. No uses aquí una URL de
desarrollo compartida ni de producción.

PostgreSQL 18 local cumple el mínimo documentado de PostgreSQL 15+, pero no
demuestra compatibilidad con la versión mínima. La conexión local no configura
Terraform ni determina la versión del PostgreSQL administrado que se elija para
AWS. La infraestructura Terraform/AWS y el despliegue siguen pendientes.

La arquitectura y sus decisiones globales están en
[`docs/architecture.md`](./docs/architecture.md); el plan y sus defaults MVP en
[`ai/0001-initial-step/login-signup-plan.md`](./ai/0001-initial-step/login-signup-plan.md).
El plan y estado de la conexión local están en
[`ai/0001-initial-step/postgresql-local-development-plan.md`](./ai/0001-initial-step/postgresql-local-development-plan.md).
