# Incident Triage Copilot

Servicio que convierte un stream crudo de alertas (`alerts.jsonl`: timestamp, service, host, check, severity, message) en incidentes accionables para on-call. Reto: ver `Reto Incident Triage Challenge.md`.

## Reglas del reto
- Timebox ~4h (máx 5h). Entrega en 72h. Registrar hora de inicio y fin.
- Flujo: SPEC.md -> PLAN.md -> build en commits pequeños -> verificar -> PR de feature branch a `main`.
- Sin squash: se entrega el historial git completo.
- Entregables: SPEC.md, PLAN.md, CLAUDE.md, `.claude/`, `transcripts/` (`/export` por sesión), AI_LOG.md (3-5 momentos donde Claude falló o cambió el rumbo), horas de inicio/fin.
- Mínimo verificable: tests de la lógica de agrupación y severidad. Leer lo que escribe Claude antes de commitear.
- README con un comando para correr y uno para tests.

## Stack / comandos
Por definir (decidir en SPEC.md).

## Convenciones
- Commits tipo Conventional Commits. Rama de trabajo propia, nunca commitear directo a `main`.
- Decisiones de agrupación y severidad documentadas en SPEC.md.
- Actualizar este archivo conforme se aprenda algo del proyecto.
