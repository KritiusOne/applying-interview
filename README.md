# API de reservas de entradas

Backend FastAPI para reservas de entradas. El alcance actual de autenticación
incluye signup, login y consulta del usuario autenticado:

- `POST /v1/users` — crea una cuenta y devuelve un JWT (`201`).
- `POST /v1/sessions` — inicia sesión y devuelve un JWT (`200`).
- `GET /v1/users/me` — devuelve el usuario autenticado mediante Bearer JWT.

La documentación OpenAPI se publica automáticamente en `/docs`. Ejemplos HTTP:
[`docs/auth.http`](./docs/auth.http).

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

Instalar las dependencias de `requirements.txt` y ejecutar `uvicorn app.main:app`.
`GET /health` está disponible sin configuración.

La preparación de sesión/conexión a PostgreSQL y la provisión de credenciales no
están implementadas. La aplicación por defecto falla de forma cerrada con `503`
en rutas de autenticación hasta que la composición de despliegue inyecte un
repositorio de usuarios y `AuthSettings`; no hay fallback exitoso en memoria.
Las pruebas usan repositorios falsos y no abren conexiones de base de datos. La
migración está versionada pero no se ha aplicado a ninguna base. No se incluye
infraestructura Terraform/AWS ni despliegue.

La arquitectura y sus decisiones globales están en
[`docs/architecture.md`](./docs/architecture.md); el plan y sus defaults MVP en
[`ai/0001-initial-step/login-signup-plan.md`](./ai/0001-initial-step/login-signup-plan.md).
