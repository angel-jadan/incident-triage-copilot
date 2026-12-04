# Incident Triage Copilot

Convierte un stream de alertas (`alerts.jsonl`) en incidentes deduplicados, agrupados y con severidad SEV1-SEV4 y razón. Python 3.13, solo biblioteca estándar (pytest para tests). Las reglas completas están en [SPEC.md](SPEC.md) y el plan en [PLAN.md](PLAN.md).

## Instalar
```
python -m venv .venv
# activar el entorno (ver abajo), luego:
python -m pip install -r requirements-dev.txt
```
Activa el entorno (`.venv\Scripts\activate` en Windows, `source .venv/bin/activate` en Linux/macOS) y usa `python` en los comandos de abajo.

## Correr
```
python -m triage list alerts.jsonl
```
Otros comandos: `ingest FILE` (conteos), `list FILE --severity SEV1 --service payments-api --status open`, `show FILE INC-030` (alertas, razón y resumen).

## Tests
```
python -m pytest
```

## Datos
`alerts.jsonl` (350 alertas sintéticas) y `alerts_malformed.jsonl` (13 líneas fuera de esquema, que se ingresan como `degraded`). Se regeneran con `python scripts/gen_alerts.py`.

## Reglas en una línea
Dedup por (service, host, check) con mensaje normalizado; agrupación por servicio+check (high/critical, 10 min), host (15 min) y cascada de dependencias (10 min); severidad por reglas fijas, nunca por un LLM; cierre por severidad `ok`/`resolved` o texto de recuperación; flapping con 4 transiciones en 30 min. `message` es input no confiable.

## Alcance actual
El resumen es una plantilla determinista. `summarize(incident, llm=...)` acepta un LLM, pero la CLI todavía no lo conecta (no lee `ANTHROPIC_API_KEY`). No hay API HTTP.
