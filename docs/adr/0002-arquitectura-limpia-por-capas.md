# ADR-0002: Monolito modular con arquitectura limpia por capas

- Estado: Aceptado
- Fecha: 2026-12-22

## Contexto

La aplicación es una API backend para registro, consulta de disponibilidad,
reservas temporales y expiración de reservas. Debe mantener las reglas de
negocio independientes de FastAPI, SQLAlchemy/PostgreSQL y AWS, y permitir
resolver la competencia por asientos con PostgreSQL como fuente de verdad.

El proyecto ya tiene paquetes para las capas y el flujo de autenticación sigue
esta separación. La lógica de reservas todavía no está implementada.

## Decisión

Organizar la aplicación como un **monolito modular con arquitectura limpia** y
cuatro capas:

- **Presentation:** routers, contratos y validaciones HTTP, códigos de estado y
  traducción de errores. Depende de Application; no contiene reglas de negocio.
- **Application:** casos de uso y coordinación del trabajo. Define los puertos
  que necesita y depende de Domain, no de sus adaptadores técnicos.
- **Domain:** entidades, valores e invariantes de negocio. No importa FastAPI,
  Pydantic para HTTP, SQLAlchemy, PostgreSQL ni AWS.
- **Infrastructure:** adaptadores para persistencia, seguridad y configuración,
  además de la composición de dependencias. Implementa los puertos internos.

La dirección de dependencias apunta hacia el núcleo: Presentation llama a
Application; Application usa Domain y sus propios puertos; Infrastructure
implementa esos puertos y se conecta a los detalles externos. La composición
concreta se realiza en el borde de la aplicación.

Terraform se mantiene fuera del paquete Python, bajo `infra/terraform/`. No se
introducen microservicios, un bus de eventos ni SQS para el flujo síncrono de
reserva.

## Alternativas consideradas

1. **Capas tradicionales con dependencias hacia la base de datos o el framework.**
   Es sencilla al inicio, pero acopla reglas de negocio a herramientas y
   dificulta probarlas o cambiar adaptadores.
2. **Microservicios.** Añaden despliegue y comunicación distribuida sin una
   necesidad funcional actual; además, no eliminan la necesidad de coordinar
   atómicamente la reserva en PostgreSQL.
3. **Monolito modular con arquitectura limpia.** Se elige porque separa las
   reglas de negocio de los detalles externos sin añadir infraestructura
   distribuida.

## Consecuencias

- Las reglas e invariantes pueden probarse sin levantar FastAPI ni PostgreSQL.
- Los adaptadores pueden cambiar sin dirigir dependencias desde el dominio hacia
  el ORM o AWS.
- La separación añade puertos, casos de uso y composición explícita; se deben
  evitar abstracciones que no correspondan a una necesidad real.
- Los paquetes de las capas y la autenticación están presentes en el código;
  las reservas, sus adaptadores y las pruebas de concurrencia siguen pendientes.

## Pendientes

- Al implementar reservas, definir los puertos mínimos de repositorio y unidad
  de trabajo para que la transacción abarque todos los asientos solicitados.
- Mantener cualquier decisión nueva de persistencia o despliegue en ADR
  independientes cuando cambie las dependencias o los límites de las capas.
