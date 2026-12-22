# Architecture Decision Records (ADR)

Los ADR registran decisiones de arquitectura y el razonamiento detrás de ellas.
Se guardan aquí como documentos breves, versionados junto al código.

## Convención

- Nombrar cada archivo `NNNN-titulo-corto.md`, con numeración secuencial.
- Escribir en español y mantener el alcance de cada ADR acotado a una decisión.
- Incluir como mínimo: estado, contexto, decisión, alternativas consideradas y
  consecuencias.
- Usar `Propuesto` mientras la decisión esté pendiente de revisión; cambiar a
  `Aceptado` solo cuando se acuerde. No presentar propuestas como decisiones
  implementadas.
- No borrar ni reescribir una decisión aceptada para ocultar su historia. Si
  cambia, crear un ADR nuevo que la reemplace y enlazar ambos.
- Enlazar los ADR pertinentes desde `docs/architecture.md` o desde la
  documentación del componente.

## Crear un ADR

1. Añadir el siguiente número disponible.
2. Describir el problema y las restricciones relevantes, no solo la solución.
3. Comparar alternativas razonables y explicar por qué se elige una.
4. Anotar consecuencias, riesgos y asuntos pendientes.
5. Si se acepta, actualizar el estado y mantener la documentación de arquitectura
   y la implementación consistentes con la decisión.

## Estructura sugerida

```markdown
# ADR-NNNN: Título de la decisión

- Estado: Propuesto
- Fecha: AAAA-MM-DD

## Contexto

## Decisión

## Alternativas consideradas

## Consecuencias

## Pendientes
```
