# Plan inicial: desarrollo local con PostgreSQL

## Propósito y alcance

Preparar la feature de autenticación existente para ejecutarse y probarse contra
la instancia local PostgreSQL 18 del desarrollador. Este documento es un plan
para revisión; no afirma que la conexión, las migraciones o las pruebas de
integración ya se hayan ejecutado.

El cambio conecta la aplicación con PostgreSQL y permite crear el esquema
mediante Alembic. No aprovisiona recursos AWS ni configura Terraform: la
instancia local ya existe y debe ser independiente de cualquier infraestructura
desplegada.

## Estado observado

- El requisito del proyecto es PostgreSQL 15 o superior. La instancia local es
  PostgreSQL 18, por lo que cumple el mínimo documentado.
- Hay modelos SQLAlchemy, un repositorio de usuarios y la migración inicial
  `0001_create_users`.
- `create_app` permite inyectar un repositorio en pruebas o una conexión
  PostgreSQL para crear el repositorio SQLAlchemy por solicitud.
- Las variables se cargan en el objeto tipado `settings` de
  `app/infrastructure/config/config.py` con Pydantic Settings; la aplicación,
  Alembic y la prueba optativa consumen ese objeto en vez de leer el entorno
  directamente.
- La aplicación y Alembic usan `DATABASE_URL`; la aplicación valida el driver
  `postgresql+psycopg`, el nombre de la base y cierra las sesiones de solicitud.
- `requirements.txt` incluye Psycopg 3 con el extra binario.
- Las pruebas unitarias usan repositorios falsos. Una prueba PostgreSQL optativa
  requiere `POSTGRES_TEST_DATABASE_URL` para una base cuyo nombre termine en
  `_test`.
- No hay configuración Terraform en `infra/terraform/` todavía; el proveedor
  PostgreSQL administrado y su versión concreta siguen pendientes.

## Decisiones propuestas para revisión

1. **Usar la instancia local existente para desarrollo.** Crear una base de
   datos y un rol locales dedicados a la aplicación; no conectarse como
   superusuario desde la API.
2. **Configurar la conexión por entorno.** Usar una variable `DATABASE_URL` con
   un URL SQLAlchemy `postgresql+psycopg://...`. Leerla tanto al componer la
   aplicación como al ejecutar Alembic. No incluir usuario, contraseña ni URL
   real en el repositorio, archivos de ejemplo o logs.
3. **Añadir Psycopg 3 como driver explícito.** Declarar la dependencia en
   `requirements.txt` y usarla para las conexiones SQLAlchemy.
4. **Mantener Alembic como autoridad del esquema.** Aplicar las migraciones
   versionadas a la base local; no crear manualmente tablas de la aplicación ni
   usar `create_all()` para sustituir las migraciones.
5. **No cambiar Terraform para habilitar desarrollo local.** Cuando se diseñe el
   entorno AWS, Terraform declarará recursos desplegados y su versión compatible;
   no administrará el PostgreSQL instalado en el equipo.
6. **Tratar PostgreSQL 15 como mínimo de compatibilidad.** Probar localmente con
   18 es válido, pero no demuestra compatibilidad con 15. Ejecutar las
   comprobaciones de migración e integración también contra PostgreSQL 15 en CI
   o en una instancia de prueba antes de afirmar soporte para toda la gama.

## Fases de trabajo

1. **Añadir configuración de persistencia — implementado.** Crear ajustes de base de datos que
   validen `DATABASE_URL` y produzcan un error explícito si falta. Evitar
   valores por defecto que aparenten conectar o permitan persistencia en
   memoria.
2. **Crear la composición SQLAlchemy — implementado.** Definir el engine y `sessionmaker`;
   proporcionar una sesión por solicitud con cierre garantizado. Inyectar el
   repositorio SQLAlchemy y los ajustes JWT a través de la fábrica de
   aplicación, conservando la posibilidad de inyectar falsos en pruebas.
3. **Configurar Alembic desde el entorno — implementado.** Hacer que `env.py` use la misma
   `DATABASE_URL` que la aplicación, manteniendo el URL fuera de `alembic.ini`
   y mostrando un error claro cuando no esté configurado.
4. **Declarar el driver y documentar el arranque local — implementado.** Actualizar
   `requirements.txt` y añadir instrucciones para crear la base/rol, establecer
   variables de entorno en PowerShell, aplicar migraciones e iniciar la API.
   Documentar también cómo comprobar el estado de la migración.
5. **Preparar la prueba de integración — implementado; ejecución real pendiente.** Añadir pruebas que se conecten solo cuando
   esté configurada una base de pruebas explícita. Aplicar las migraciones y
   verificar signup, login y lectura del usuario; aislar y limpiar los datos de
   prueba. Mantener las pruebas unitarias con repositorios falsos rápidas e
   independientes.
6. **Verificar compatibilidad mínima — pendiente.** Ejecutar migraciones y pruebas de
   integración con PostgreSQL 15 y 18. Investigar y corregir cualquier uso de
   sintaxis o comportamiento que solo esté disponible en una de las versiones.
7. **Actualizar evidencia — actualizado.** Registrar en `ai/` los comandos y resultados que
   realmente se ejecutaron. No afirmar despliegue, rendimiento ni soporte de
   versiones no probado.

## Criterios de aceptación

- La aplicación puede iniciar con la URL local configurada y falla claramente
  si falta configuración necesaria; no responde con éxito fingiendo
  persistencia.
- Alembic puede aplicar la migración de usuarios a una base vacía y reportar el
  estado actual sin credenciales versionadas.
- Signup y login persisten y consultan los usuarios en PostgreSQL local; la
  unicidad case-insensitive del correo sigue protegida por la restricción de la
  base.
- Las sesiones SQLAlchemy se cierran aunque ocurra un error en la solicitud.
- Las pruebas existentes con dobles continúan funcionando y las pruebas que
  requieren PostgreSQL no se ejecutan accidentalmente contra una base de
  desarrollo o producción.
- No se añade ni modifica Terraform como requisito para probar localmente.
- El soporte de PostgreSQL 15+ solo se declara después de validar la versión
  mínima, no por el hecho de que funcione en PostgreSQL 18.

## Riesgos y límites

- La configuración de un pool de conexiones local no demuestra que la
  arquitectura de conexiones vaya a ser adecuada para Lambda. Estrategia de
  pooling/proxy y dimensionamiento quedan para el diseño del despliegue.
- PostgreSQL 18 local no valida por sí solo PostgreSQL 15 ni el servicio
  administrado que se elija. Las pruebas de concurrencia y carga de reservas
  quedan fuera de este plan porque el flujo de reservas aún no está implementado.
- No almacenar credenciales en Terraform ni en su estado en texto claro cuando
  se implemente la infraestructura. El mecanismo de secretos de AWS y la
  elección del servicio administrado son decisiones posteriores.
- No se fija aquí una versión de PostgreSQL para AWS. Debe acordarse al diseñar
  `infra/terraform/`, respetando la versión mínima probada y evitando asumir que
  la versión local determina la desplegada.

## Pendientes para aprobación

- Confirmar que `DATABASE_URL` será la interfaz de configuración común a la
  aplicación y Alembic.
- Confirmar que se usará Psycopg 3 como driver.
- Decidir si PostgreSQL 15 se valida en CI con un servicio de base de datos o
  mediante otro entorno de prueba.
- Acordar posteriormente la versión y el servicio PostgreSQL administrado para
  AWS; no es necesario resolverlo para conectar la base local.

## Evidencia de implementación

Validación ejecutada el 2026-12-21:

- `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: 13 pruebas
  pasan y la prueba PostgreSQL se omite al no estar configurado
  `POSTGRES_TEST_DATABASE_URL`.
- PostgreSQL 18 local responde a `pg_isready` en `localhost:5432`.
- `alembic current` sin `DATABASE_URL` termina con `RuntimeError:
  DATABASE_URL must be configured.`, sin intentar una conexión.
- `psql` no pudo autenticarse sin contraseña (`fe_sendauth: no password
  supplied`); por tanto, no se afirma que la migración o la integración real
  hayan sido ejecutadas.
- Pylance confirmó que los cuatro call sites de `create_app` son compatibles
  con la firma actual.

Para completar la verificación real, configurar `POSTGRES_TEST_DATABASE_URL`
con credenciales locales y una base separada que termine en `_test`, según las
instrucciones del README.
