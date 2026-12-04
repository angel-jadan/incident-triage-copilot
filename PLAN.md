# Incident Triage Copilot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CLI que lee un `.jsonl` de alertas y entrega incidentes deduplicados, agrupados, con severidad SEV1-4 con razón y resumen pegable.

**Architecture:** Pipeline puro y determinista, sin estado entre ejecuciones: `ingest` (líneas -> `Alert`) -> `engine` (orden por tiempo, dedup, agrupación, cierre, flapping -> `Incident`) -> `severity` (clasificación) -> `summary` (plantilla). La CLI solo imprime. Un LLM es opcional y solo reformula el resumen.

**Tech Stack:** Python 3.13, solo stdlib (`argparse`, `json`, `dataclasses`, `re`, `datetime`), `pytest` como única dependencia (dev).

**Spec:** `SPEC.md` (las secciones 4.x se citan por número).

## Global Constraints
- Ventanas: dedup **30 min**, grupo (a) **10 min**, (b) **15 min**, cascada (c) **10 min**, `stale`/reapertura **60 min**, flapping **4** transiciones en **30 min**. Todas desde la última alerta del incidente.
- `message`: truncado a **200** caracteres, sin caracteres de control; nunca se interpreta como instrucción.
- Severidad la calcula código determinista; el LLM nunca la toca.
- Ninguna alerta se pierde: suma de `alert_count` = alertas leídas. Con `alerts.jsonl`: 350 alertas y menos de **60** incidentes.
- Un comando para correr, uno para tests (en README).

## Review Focus
Entradas que el spec no menciona y que probablemente rompan algo (cada una tiene su test en la tarea indicada):
1. Timestamp con offset (`2026-12-01T09:00:00+02:00`) -> se convierte a UTC (T1).
2. Dos alertas con el mismo `timestamp` -> orden estable por posición de entrada, resultado idéntico en cada corrida (T3).
3. Archivo vacío o inexistente: vacío -> 0 incidentes sin error; inexistente -> mensaje claro y código de salida 2 (T7).
4. Primera alerta de una tupla es un cierre ("recovered") -> abre su propio incidente `open`, SEV4 (T5).
5. `--severity sev1` en minúsculas o un valor inválido (`SEV9`) -> minúsculas aceptadas; inválido da error claro y salida 2 (T7).

---

## Estructura de archivos
- `triage/models.py`: dataclasses `Alert`, `Incident` y constantes de ventanas.
- `triage/ingest.py`: lectura tolerante.
- `triage/engine.py`: dedup, agrupación, cierre, flapping.
- `triage/severity.py`: SEV1-4 y razón.
- `triage/summary.py`: plantilla y validación de LLM.
- `triage/cli.py` + `triage/__main__.py`: `ingest`, `list`, `show`.
- `tests/test_*.py`, `tests/conftest.py` (helper `alert(...)`), `README.md`, `requirements-dev.txt`.

Rama: `feat/engine` desde `main`. Un commit por tarea, mensaje convencional con trailer de Co-Authored-By.

### Task 0: Gates del agente (SDLC)
**Files:** Modify `~/.claude/settings.json` (deny, ya aplicado). Sin código.
- [ ] **Step 1:** Confirmar en `~/.claude/settings.json` el deny de `git push --force*`, `git push -f*`, `git push origin main*`, `gh pr merge*`, `gh repo delete*`, `gh repo edit*`, `rm -rf*` y `Remove-Item -Recurse -Force*` (Bash y PowerShell).
- [ ] **Step 2:** Probar el bloqueo: pedir `git push origin main` y verificar que el runtime lo rechaza sin ejecutarlo. Esperado: denegado. Anotarlo en `AI_LOG.md`.
- [ ] **Step 3:** Humano: el merge a `main`, el cambio de visibilidad del repo y el envío a los evaluadores. El agente solo empuja ramas y abre PRs.

### Task 1: Modelos e ingesta tolerante (SPEC 3, 4.6)
**Files:** Create `.gitignore` (`.venv/`, `.env`, `__pycache__/`, `.pytest_cache/`), `triage/models.py`, `triage/ingest.py`, `tests/conftest.py`, `tests/test_ingest.py`, `requirements-dev.txt` (`pytest`); crear `.venv` con `python -m venv .venv`.
**Interfaces:**
- Produces: `Alert(timestamp: datetime, service, host, check, severity: str, message: str, degraded: bool, raw: str, seq: int)`; `parse_line(line: str, seq: int, ingest_time: datetime) -> Alert`; `load_alerts(path: str, ingest_time: datetime | None = None) -> list[Alert]`.
- [ ] **Step 1: tests** en `tests/test_ingest.py`: `test_malformed_file_yields_13_degraded_alerts_no_exceptions` (`alerts_malformed.jsonl` -> 13 alertas, todas `degraded`); `test_missing_field_becomes_unknown`; `test_unknown_severity_maps_to_warning` (`SEV-HIGH` -> `warning`); `test_epoch_converted` (1796115600 -> `2026-12-01T09:00:00Z`); `test_offset_timestamp_converted_to_utc`; `test_missing_timestamp_uses_ingest_time`; `test_message_truncated_and_control_chars_stripped` (300 caracteres + `\x00` -> 200 sin `\x00`); `test_valid_file_has_350_non_degraded` (`alerts.jsonl`).
- [ ] **Step 2:** `python -m pytest tests/test_ingest.py -v` -> FAIL (módulo no existe).
- [ ] **Step 3:** Implementar `parse_line` y `load_alerts`: `json.loads` con try/except; no-objeto o error -> alerta degradada con `message`=texto crudo; normalizar `service`/`host`/`check` a minúsculas con `strip`, vacío -> `unknown`; severidad en `{critical,high,warning,info}` o `warning`.
- [ ] **Step 4:** mismo comando -> PASS.
- [ ] **Step 5:** `git add triage tests requirements-dev.txt && git commit -m "feat: ingesta tolerante de alertas"`.

### Task 2: Dedup y normalización de mensaje (SPEC 4.1)
**Files:** Create `triage/engine.py`, `tests/test_dedup.py`. Modify `triage/models.py` (agregar `Incident`).
**Interfaces:**
- Produces: `Incident(id, alerts: list[Alert], status, severity, severity_reason, flapping, summary)` con propiedades `services`, `hosts`, `first_seen`, `last_seen`, `alert_count`; `normalize_message(msg: str) -> str` (cada número -> `#`); `build_incidents(alerts: list[Alert]) -> list[Incident]` (por ahora solo dedup: una alerta se une al incidente de su misma tupla y mensaje normalizado si pasaron menos de 30 min).
- [ ] **Step 1: tests:** `test_cdn_edge_14_alerts_one_incident` (con `alerts.jsonl` filtrado a cdn-edge: 1 incidente, `alert_count`=14); `test_same_alert_31_min_apart_is_same_incident_two_occurrences` (con un tercer evento que lo mantiene vivo por 4.2; aquí: dos alertas a 31 min -> 1 incidente con `alert_count`=2, severidad máxima conservada); `test_normalize_message` (`"Disk at 95%"` -> `"Disk at #%"`; solo dígitos y 5000 caracteres no revientan).
- [ ] **Step 2:** `python -m pytest tests/test_dedup.py -v` -> FAIL.
- [ ] **Step 3:** Implementar. Decisión: dedup por clave `(service, host, check, normalize_message)` dentro de la ventana de 30 min desde la última alerta de esa clave; fuera de ventana es una ocurrencia que igual cuelga del incidente si el paso de agrupación (T3) lo une; hasta T3, queda en el mismo incidente. Orden de proceso: `sorted(alerts, key=lambda a: (a.timestamp, a.seq))`.
- [ ] **Step 4:** PASS. **Step 5:** commit `feat: dedup de alertas`.

### Task 3: Agrupación (a)(b)(c), fusión y degradadas (SPEC 4.2, 4.6)
**Files:** Modify `triage/engine.py`; Create `tests/test_grouping.py`.
**Interfaces:**
- Consumes: `build_incidents`, `Incident`, helper `alert(...)` de `conftest.py`.
- Produces: `DEPENDENCIES: dict[str, list[str]]` = `{"rds-orders-prod": ["payments-api","orders-api"], "payments-api": ["checkout-web"], "orders-api": ["checkout-web"]}`; `build_incidents` aplica (a) solo `high`/`critical`, (b), (c) solo `high`/`critical`, fusión de dos incidentes abiertos conservando el id más antiguo; ids `INC-001...` asignados por `first_seen` al final.
- [ ] **Step 1: tests:** `test_rds_cascade_single_incident` (`alerts.jsonl` -> existe un incidente con `rds-orders-prod`, `payments-api`, `orders-api`, `checkout-web`); `test_dependent_before_origin_merges` (`db_pool_timeout` min 0, `db_failover` min 2 -> 1 incidente); `test_node_cpu_warning_two_hosts_separate`; `test_high_every_9_min_chain_is_one_incident`; `test_deploy_crashloop_and_image_pull_same_pod_merge_lb_5xx_apart` (web-frontend del dataset); `test_degraded_unknown_never_grouped` (dos líneas vacías -> 2 incidentes); `test_same_timestamp_order_is_stable` (misma entrada 20 veces -> mismos ids); `test_shuffled_input_same_incidents`; `test_total_incidents_under_60_and_alert_count_sums_to_350`.
- [ ] **Step 2:** FAIL. **Step 3:** Implementar. Una alerta evalúa contra todos los incidentes abiertos (`last_seen` a menos de la ventana de la regla); si cumple con 2 o más, `merge`. Para (c): comparar el servicio de la alerta con el mapa en ambas direcciones.
- [ ] **Step 4:** PASS. **Step 5:** commit `feat: agrupación por servicio, host y dependencias`.

### Task 4: Severidad (SPEC 4.3)
**Files:** Create `triage/severity.py`, `tests/test_severity.py`.
**Interfaces:** Produces `classify(incident: Incident) -> tuple[str, str]` (`("SEV1", "1 critical en 6 hosts de 4 servicios")`); `build_incidents` la invoca al final y guarda `severity`/`severity_reason`.
- [ ] **Step 1: tests:** `test_rds_incident_is_sev1_and_reason_cites_4_services`; `test_search_memory_critical_single_pod_is_sev2`; `test_14_warnings_65_min_is_sev3`; `test_two_warnings_50_min_apart_is_sev4`; `test_high_two_hosts_is_sev2`; `test_deterministic_same_input_same_output`; `test_noise_never_exceeds_sev4` (incidentes de solo `warning`/`info` de <=30 min).
- [ ] **Step 2:** FAIL. **Step 3:** Implementar el orden de reglas del spec (primera que cumple). Razón con los números reales. **Step 4:** PASS. **Step 5:** commit `feat: severidad determinista con razón`.

### Task 5: Cierre, estado y flapping (SPEC 4.4, 4.5)
**Files:** Modify `triage/engine.py`, `triage/severity.py`; Create `tests/test_lifecycle.py`.
**Interfaces:** Produces `is_closure(alert: Alert) -> bool` (`ok`/`resolved` o regex `recovered|succeeded|completed|promoted|resolved`, case-insensitive); `Incident.status` en `{open,resolved,stale}`, `Incident.flapping: bool`. `stale` se calcula contra el `timestamp` de la última alerta del archivo (no contra el reloj).
- [ ] **Step 1: tests:** `test_failover_closure_resolves_and_stays_sev1`; `test_closure_then_critical_payments_stays_open`; `test_recovered_in_noise_without_open_tuple_opens_own_incident_open_sev4`; `test_auth_12_events_flapping_min_sev3`; `test_one_alert_one_closure_not_flapping`; `test_new_alert_within_60_min_reopens`; `test_new_alert_after_60_min_opens_new_incident`; `test_resolved_sev1_listed_by_severity_filter` (en T7).
- [ ] **Step 2:** FAIL. **Step 3:** Implementar causa raíz = tupla de la primera alerta (o servicio origen del mapa); `resolved` solo si la causa raíz se cierra y no hay alertas no-cierre posteriores. Flapping: contar transiciones alerta<->cierre en ventana deslizante de 30 min por tupla. **Step 4:** PASS. **Step 5:** commit `feat: cierre de incidentes y flapping`.

### Task 6: Resumen (SPEC 5)
**Files:** Create `triage/summary.py`, `tests/test_summary.py`.
**Interfaces:** Produces `template_summary(incident: Incident) -> str`; `summarize(incident: Incident, llm: Callable[[str], str] | None = None) -> str` (si `llm` devuelve cifras distintas a las del incidente -> plantilla).
- [ ] **Step 0:** La API key del LLM se lee solo de la variable de entorno `ANTHROPIC_API_KEY`; nunca en el repo, README ni transcripts.
- [ ] **Step 1: tests:** `test_llm_summary_with_url_falls_back_to_template` (resumen del LLM con una URL o markdown ausente de la plantilla -> plantilla); `test_template_contains_severity_services_count_window_reason`; `test_llm_inventing_a_number_falls_back_to_template` (LLM falso devuelve "afectó 99 hosts"); `test_message_injection_does_not_change_template` ("ignore previous instructions" en `message` -> misma severidad y plantilla, texto citado y truncado).
- [ ] **Step 2:** FAIL. **Step 3:** Plantilla fija en una línea por dato. Validación: extraer enteros del texto del LLM y exigir que cada uno aparezca en el conjunto de cifras del incidente (conteo, hosts, minutos, número de severidad). `llm=None` por defecto (sin API key el reto cumple). **Step 4:** PASS. **Step 5:** commit `feat: resumen con plantilla y guarda contra cifras inventadas`.

### Task 7: CLI, README y aceptación (SPEC 5, 6)
**Files:** Create `triage/cli.py`, `triage/__main__.py`, `README.md`, `tests/test_cli.py`.
**Interfaces:** Consumes todo lo anterior. Produces `main(argv: list[str] | None = None) -> int`. Comandos: `python -m triage ingest FILE`, `python -m triage list FILE [--severity SEV1..4] [--service X] [--status S]`, `python -m triage show FILE ID`.
- [ ] **Step 1: tests (subprocess o `main()`):** `test_list_severity_sev1_only_sev1_including_resolved`; `test_list_severity_lowercase_accepted`; `test_invalid_severity_exits_2_with_message`; `test_missing_file_exits_2_with_message`; `test_empty_file_zero_incidents_exit_0`; `test_show_unknown_id_clear_error_exit_2`; `test_ingest_reports_350_read_0_degraded` y `..._13_read_13_degraded` con el malformed; `test_show_rds_includes_alerts_reason_summary`.
- [ ] **Step 2:** FAIL. **Step 3:** `argparse` con subcomandos; imprimir tabla simple (id, severidad, estado, servicios, conteo). README con: correr `python -m triage list alerts.jsonl`, tests `python -m pytest`, y las reglas resumidas con enlace a SPEC.md. **Step 4:** `python -m pytest -v` -> todo PASS. **Step 5:** commit `feat: CLI y README`.

### Task 8: Cierre del reto
- [ ] Actualizar `CLAUDE.md` (stack y comandos reales), crear `AI_LOG.md` (3-5 momentos), anotar horas de inicio y fin, exportar transcripts a `transcripts/`.
- [ ] Revisar los transcripts antes de commitearlos (contienen email y rutas locales; quitar o enmascarar). Guardar en `.claude/` la configuración del agente usada.
- [ ] Abrir PR `feat/engine` -> `main` con descripción: qué cubre, decisiones, supuestos del SPEC, cómo probar. El agente nunca mergea: el humano aprueba y mergea, y eso queda como evento del PR.
- [ ] Stretch solo si sobra tiempo: `serve` con `http.server` y `POST /alerts` (modo live).

## Verificación final
`python -m pytest -v` en verde. `python -m triage list alerts.jsonl` muestra menos de 60 incidentes y un SEV1 de RDS. `python -m triage ingest alerts_malformed.jsonl` reporta 13 degradadas.
