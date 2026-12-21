# Plan inicial: login y signup

## Propósito y alcance

Definir una primera entrega de autenticación propia para la API de venta de
entradas. Este documento es un plan, no evidencia de implementación ni de
pruebas ejecutadas.

El MVP contempla registro e inicio de sesión con correo y contraseña, emisión
de un JWT y una ruta protegida para consultar la identidad autenticada. No
incluye frontend, proveedor de identidad externo, pasarela de pago ni SQS.

El desarrollo de esta feature se limita al código. La preparación y conexión a
la base de datos compartida son trabajo transversal, separado y secuencial; no
se configurarán ni ejecutarán en paralelo con la implementación de login/signup.
Los modelos ORM sí forman parte del código de la feature y serán la fuente
code-first del esquema.

## Decisiones ya acordadas

- Los usuarios son público general y la primera versión usará autenticación
  propia con correo y contraseña.
- El signup debe crear la cuenta y devolver un JWT para solicitudes posteriores.
- Las solicitudes protegidas enviarán
  `Authorization: Bearer <JWT>`.
- Guardar únicamente un hash de contraseña resistente; nunca guardar ni
  registrar la contraseña original. Argon2id era la opción recomendada; la
  biblioteca y los parámetros elegidos para el MVP están anotados como defaults
  técnicos en la sección correspondiente, no como acuerdo previo.
- Mantener el monolito modular existente: Presentation, Application, Domain e
  Infrastructure. Las dependencias deben apuntar hacia Domain/Application.
- Usar SQLAlchemy 2.x con modelos declarativos tipados como fuente code-first
  del esquema y Alembic para versionar migraciones. La entidad de dominio
  permanecerá independiente del ORM; el adaptador de persistencia realizará el
  mapeo entre ambas.
- PostgreSQL es la fuente persistente de datos. La preparación de la base
  compartida y su conexión no pertenecen al alcance de esta feature.
- El stack acordado es Python 3.12+, FastAPI, Pydantic v2 y PostgreSQL 15+.

## Contrato HTTP propuesto

Rutas tentativas, sujetas a revisión del contrato OpenAPI:

| Método y ruta | Propósito | Respuesta esperada |
|---|---|---|
| `POST /v1/users` | Crear una cuenta | `201 Created` y token |
| `POST /v1/sessions` | Verificar credenciales e iniciar sesión | `200 OK` y token |
| `GET /v1/users/me` | Consultar la identidad autenticada | `200 OK` con datos públicos del usuario |

El cuerpo de respuesta de signup y login debería ser consistente e incluir
`access_token`, `token_type` y `expires_in`. La ruta de identidad es una
propuesta acotada para validar el flujo de autenticación; debe devolver solo
datos públicos, nunca el hash de contraseña.

## Diseño por capas

- **Presentation:** routers versionados, esquemas Pydantic, validación de
  entradas y conversión de errores a respuestas HTTP. No contiene reglas de
  negocio.
- **Application:** casos de uso de registro y login. Define los puertos
  necesarios para persistencia de usuarios, hashing y emisión/verificación de
  tokens.
- **Domain:** entidad y reglas de usuario que no dependan de FastAPI, PostgreSQL,
  ORM ni AWS.
- **Infrastructure:** modelos ORM code-first y su mapeo, adaptador de
  persistencia, implementación de hashing Argon2id, JWT y composición/inyección
  de dependencias. La configuración de conexión a la base compartida queda
  fuera de esta feature.

## Fases de implementación

1. **Cerrar el contrato y las políticas pendientes.** Confirmar campos de
   entrada/salida, validación del correo, política de contraseña, expiración del
   token y si se requieren refresh tokens, verificación o recuperación de correo.
2. **Implementar el modelo de usuario como código.** Definir la entidad de
   dominio y el modelo declarativo SQLAlchemy correspondiente; el esquema se
   deriva del modelo code-first. Crear con Alembic la migración necesaria y la
   restricción de unicidad del correo según la política de normalización
   seleccionada, sin aplicarla a la base compartida en esta fase.
3. **Implementar dominio y aplicación.** Añadir los casos de uso y puertos
   necesarios sin acoplar las capas internas a framework o base de datos.
4. **Implementar adaptadores de código.** Añadir el repositorio basado en ORM,
   hashing y emisión/verificación JWT. No configurar credenciales ni conexión a
   la base compartida como parte de esta feature.
5. **Exponer la API.** Añadir signup, login y la ruta protegida propuesta;
   documentar contratos, errores y ejemplos en OpenAPI y en el formato de
   solicitudes HTTP del proyecto.
6. **Validar el código de la feature.** Ejecutar pruebas unitarias y de API con
   dependencias de persistencia simuladas, además de pruebas del modelo ORM y
   sus metadatos. Las pruebas que requieren la base compartida y la aplicación
   de migraciones se harán en una etapa separada, después de preparar esa base.
   Registrar en `ai/` solo resultados realmente ejecutados.

## Criterios de aceptación

- Un registro válido crea una cuenta y devuelve un JWT utilizable.
- Un correo duplicado no crea otra cuenta; la garantía se mantiene ante dos
  registros concurrentes y queda expresada en el modelo/migración code-first
  mediante una restricción de unicidad.
- El hash almacenado es resistente y la contraseña original no se persiste ni
  aparece en logs o respuestas.
- Un login válido devuelve el formato de token acordado; credenciales inválidas
  se rechazan con un error genérico que no revela si el correo existe.
- Los tokens expirados, malformados o inválidos no autorizan la ruta protegida.
- La ruta protegida obtiene el usuario del `sub` validado del token, no de un
  identificador de usuario confiado al cliente.
- Los errores HTTP y la documentación OpenAPI reflejan el contrato final.
- No se declara despliegue ni cobertura de pruebas que no se hayan ejecutado.

## Pruebas previstas

- Registro correcto, entradas inválidas y correo duplicado.
- Pruebas de unidad/API con un repositorio simulado, incluyendo errores de
  persistencia relevantes para el contrato.
- Verificación del modelo ORM y de los metadatos/DDL generados, incluyendo la
  restricción de unicidad del correo.
- Competencia entre dos registros del mismo correo contra PostgreSQL, como
  prueba de integración posterior a la preparación de la base compartida.
- Login correcto, contraseña incorrecta y correo inexistente con respuesta
  indistinguible para el cliente.
- Token válido, expirado, malformado y con firma/configuración inválida.
- Acceso a `/v1/users/me` con y sin autenticación, y verificación de que solo
  devuelve datos públicos.
- Comprobación de que no se persisten ni registran contraseñas en texto plano.

## Defaults MVP adoptados durante la implementación

Estos son defaults técnicos de esta primera entrega, no requisitos funcionales
adicionales ni acuerdos previos:

- Normalizar email con `strip().lower()` y aceptar email sin distinguir
  mayúsculas; el índice único `lower(email)` protege la unicidad en la base.
- Exigir contraseña de 12 a 128 caracteres, sin reglas adicionales de
  composición.
- Emitir tokens de acceso JWT `HS256` con 900 segundos por defecto y un máximo
  configurable de 86 400 segundos. El algoritmo no es configurable; el secreto
  debe ser inyectado por composición externa, tener al menos 32 bytes y no está
  versionado. No hay refresh token.
- No crear conexión/sesión de PostgreSQL en esta etapa. La API devuelve `503`
  para auth sin repositorio/configuración de firma; Alembic requiere una URL
  provista explícitamente por el entorno de migración antes de ejecutarse.
- Los errores 422 excluyen los valores de entrada; login responde el mismo
  `401` genérico para email desconocido y contraseña incorrecta.

## Decisiones pendientes

- Política antiabuso/rate limiting y límites de intentos de login.
- Campos adicionales del perfil de usuario.
- `issuer`/`audience`, rotación/gestión de claves y ubicación de configuración
  para despliegue.
- Necesidad de refresh tokens, revocación, verificación de correo y recuperación
  de contraseña.
- Necesidad de cambios de Terraform para el despliegue de esta feature.
- Preparación, credenciales, conectividad y aplicación de migraciones en la base
  compartida; tratarlo como trabajo transversal separado y no ejecutarlo en
  paralelo con el desarrollo de esta feature.

No añadir requisitos de pago, frontend ni mensajería asíncrona como parte de
este plan salvo que se acuerden explícitamente.
