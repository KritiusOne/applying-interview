# Etapa 0001: decisiones iniciales de arquitectura

## Propósito de esta nota

Registrar el contexto y las decisiones acordadas para retomar el trabajo en una
sesión posterior. Esta nota describe el estado y las propuestas; no afirma que
las funciones o la infraestructura ya estén implementadas.

Esta carpeta está en la raíz del repositorio para corresponder con el requisito
de mantener las notas del proyecto bajo `/ai`.

## Contexto y estado actual

- Backend para vender entradas de un partido.
- Objetivo de carga de diseño indicado en `AGENTS.md`: 200 000 compradores y
  40 000 asientos en diez minutos.
- El código actual es una API FastAPI mínima con `GET /health` y adaptador
  Mangum. No hay persistencia, autenticación, endpoints de reservas ni IaC.
- Stack de trabajo acordado: Python 3.12+, FastAPI, Pydantic v2 y PostgreSQL 15+.
- Objetivo de despliegue: AWS Lambda detrás de API Gateway; Terraform es la
  herramienta IaC preferida.

## Decisiones tomadas

1. **Usuarios:** público general.
2. **Autenticación inicial:** sistema propio con signup, correo y contraseña; el
   signup debe devolver un JWT. No se ha elegido ni requerido un proveedor externo
   de identidad.
    Las solicitudes protegidas autentican con `Authorization: Bearer <JWT>`;
    HTTPS protege el transporte, no autentica por sí mismo al usuario.
3. **Credenciales:** guardar únicamente un hash de contraseña resistente, nunca
   la contraseña original. Argon2id es la opción recomendada, pendiente de
   seleccionar biblioteca y parámetros.
4. **Selección de asientos:** el comprador elige una zona y luego asientos
   concretos. La lectura de disponibilidad no garantiza el asiento; la reserva
   debe revalidar y asignar todos los asientos solicitados de forma atómica.
5. **Vencimiento:** el tiempo de reserva será configurable por parámetros y no
   fijo en el código. Aún no se acordaron unidad, valor inicial, rangos ni dónde
   se configura.
6. **Pago y mensajería:** no integrar una pasarela de pago ni añadir SQS en esta
   etapa. No simular pagos. El criterio exacto y el actor que marcará una compra
   como confirmada siguen pendientes.
7. **Alcance de cliente:** esta etapa se limita a la API; no se planifica
   implementar un frontend.

## Arquitectura candidata

Mantener un monolito modular por capas. Esta es la dirección acordada para el
inicio. Se creó el esqueleto de paquetes Python, pero aún no hay módulos de
negocio implementados.
El diagrama lógico asociado está en
[`docs/architecture.md`](../../../docs/architecture.md).

- **Estructura creada:** `app/presentation/{routers,schemas}`,
  `app/application/{use_cases,ports}`,
  `app/domain/{entities,value_objects,exceptions}` y
  `app/infrastructure/{persistence,security,config}`. `app/main.py` sigue siendo
  el punto de entrada actual.
- **Presentation:** routers versionados bajo `/v1`, contratos/validaciones
  Pydantic, códigos HTTP y documentación OpenAPI. No contiene reglas de negocio.
- **Application:** casos de uso como signup, login, consultar disponibilidad,
  reservar asientos, consultar una reserva y expirar reservas. Orquesta Domain y
  define los puertos de persistencia/servicios que requiere.
- **Domain:** entidades y valores como User, Zone, Seat y Reservation, junto con
  invariantes de negocio. No importa FastAPI, ORM, PostgreSQL ni AWS.
- **Infrastructure (aplicación):** adaptadores PostgreSQL/repositorios y unidad
  de trabajo, hashing/JWT, configuración y composición/inyección de dependencias.
  Implementa puertos definidos hacia el interior.
- **IaC:** Terraform vive fuera del paquete de aplicación, en `infra/terraform/`.
  Define recursos/despliegue; no forma parte de la capa Infrastructure de Python.
- **Dirección de dependencias:** Presentation llama a Application; Application
  depende de contratos internos y Domain; Infrastructure implementa los puertos.
  Mantener los detalles técnicos fuera de las capas internas.
- **Autenticación:** signup almacena email normalizado y hash de contraseña;
  login verifica el hash y emite JWT. Los endpoints privados obtienen el
  identificador del usuario desde el `sub` del token, no desde un ID confiado al
  cliente.
- **Persistencia:** PostgreSQL es la fuente de verdad para cuentas, zonas,
  asientos, reservas y estados. La concurrencia debe resolverse en la base de
  datos con transacciones y restricciones, no con una comprobación previa en
  memoria.
- **Concurrencia propuesta:** para reservar varios asientos, bloquear sus filas
  en un orden determinista, comprobar que todos siguen disponibles y cambiar
  todos a reservados dentro de una transacción; si uno falla, revertir el lote.
  Confirmación y expiración deben usar transiciones condicionadas al estado y al
  vencimiento para que solo una gane. El SQL, esquema y mecanismo final se
  validarán al implementar y probar. “Síncrona” describe que la API responde a
  la solicitud original con éxito/conflicto; no significa que las solicitudes
  se procesen secuencialmente. PostgreSQL resuelve la competencia entre
  transacciones concurrentes.
- **Despliegue candidato:** Terraform crea API Gateway, Lambda y acceso privado
  a PostgreSQL. Un PostgreSQL administrado en AWS (por ejemplo RDS) y un proxy
  de conexiones son opciones a evaluar, no decisiones cerradas.
- **Expiraciones candidatas:** proceso programado que libera solo reservas
  pendientes cuyo vencimiento haya llegado. Debe competir de forma segura con la
  confirmación; EventBridge + Lambda es una opción si se confirma AWS para esos
  recursos. SQS no es necesario para un proceso periódico básico.
- **Eventos:** no añadir pub/sub ni un bus de eventos al flujo inicial de reserva.
  La reserva necesita una decisión transaccional inmediata y PostgreSQL será la
  autoridad. Si más adelante hay efectos secundarios asíncronos (notificaciones,
  analítica), evaluarlos por separado; usar outbox si se necesita publicar esos
  eventos de forma fiable junto con el commit.

## Interpretación de carga

La guía expresa 200 000 compradores en diez minutos, no afirma que las 200 000
solicitudes lleguen en el mismo instante. Repartido uniformemente, equivale a un
promedio aproximado de 333 compradores por segundo; la tasa pico y la mezcla de
lecturas/escrituras no están definidas. La carga relevante para el diseño incluye
ráfagas, muchos compradores compitiendo por los mismos asientos y conexiones a
PostgreSQL. API Gateway/Lambda pueden escalar la entrada, pero eso no elimina la
contención ni la capacidad finita de la base de datos. No declarar que se soporta
el objetivo hasta ejecutar pruebas de carga representativas.

Pub/sub no resuelve la exclusión mutua sobre los asientos. Encolar la propia
reserva cambiaría la UX a procesamiento pendiente y requeriría decidir cómo
comunicar su resultado; no se adopta para la primera versión.

La respuesta síncrona tampoco elimina la carrera: dos transacciones pueden
intentar reservar el mismo asiento al mismo tiempo. La garantía viene del
bloqueo o actualización condicional de la fila en PostgreSQL. Una operación
obtiene el asiento; la otra espera y luego observa que ya no está disponible
(o recibe un conflicto de serialización que debe gestionarse). Para una reserva
de varios asientos, toda la asignación se confirma o se revierte como una unidad.

## Flujo funcional propuesto

1. El usuario se registra o inicia sesión y obtiene un JWT.
2. Consulta zonas y disponibilidad de asientos.
3. Solicita una reserva con los identificadores de los asientos elegidos.
   PostgreSQL vuelve a verificar disponibilidad y reserva todos o ninguno dentro
   de una transacción. La respuesta incluye el estado y el vencimiento.
4. El usuario autenticado consulta el estado de su reserva/compra.
5. Al vencer el plazo, un proceso libera solo asientos que sigan asociados a una
   reserva pendiente y vencida; nunca debe liberar asientos ya confirmados.
6. La confirmación de compra requiere una decisión funcional posterior porque
   no se ha acordado proveedor ni mecanismo de pago. Si se conserva el endpoint de
   confirmación del requisito base, habrá que definir quién puede invocarlo y
   qué evidencia cambia el estado a confirmado.

## Decisiones pendientes para sesiones futuras

- Definir las entidades y los campos de perfil, además de reglas de normalización
  y unicidad de correo.
- Elegir biblioteca de hashing, parámetros, expiración del JWT, algoritmo,
  almacenamiento de claves y necesidad de refresh tokens, revocación y
  recuperación/verificación de correo.
- Definir los contratos concretos de signup/login y los endpoints de zonas,
  disponibilidad, reservas y estado.
- Acordar TTL inicial, unidad, límites y fuente de configuración para reservas.
- Definir el flujo de confirmación de compra sin asumir integración de pago.
- Elegir motor/servicio PostgreSQL, estrategia de conexiones, red y secretos de
  AWS; decidir si Lambda seguirá siendo el despliegue final de la API.
- Diseñar el modelo relacional y las restricciones para evitar doble asignación,
  además del mecanismo exacto de bloqueo/transacción y expiración.
- Medir la concurrencia pico y el patrón de lecturas/escrituras con pruebas de
  carga; dimensionar Lambda y PostgreSQL según resultados, no solo el promedio.
- Decidir límites de reserva por usuario, controles antiabuso, rate limiting y
  políticas de acceso una vez definidos los requisitos.
- Preparar pruebas de carreras por asiento, reintentos idempotentes y competencia
  entre expiración y confirmación; no hay resultados de pruebas todavía.

## Guía para continuar

Avanzar por etapas pequeñas. Antes de implementar una pieza, actualizar esta
nota y `AGENTS.md` si se toma una decisión duradera. No presentar propuestas,
pruebas, controles de seguridad ni despliegues como hechos hasta implementarlos
y verificarlos.
