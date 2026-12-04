# SPEC: Incident Triage Copilot

Valores medidos sobre `alerts.jsonl` (350 alertas, 06:01-11:58 UTC, 18 servicios, 87 hosts). Lo que no sale de los datos va marcado **SUPUESTO**.

## 1. Objetivo
Convertir un stream de alertas en incidentes accionables, cada uno con severidad SEV1-SEV4, su razón y un resumen pegable en un canal. Meta: 350 alertas -> menos de 20 incidentes SEV1-SEV3 (el ruido de hosts individuales queda como SEV4), sin perder ninguna alerta (la suma de conteos es 350).

## 2. No-objetivos
Sin autenticación, persistencia entre ejecuciones, notificaciones ni aprendizaje histórico. El LLM no decide agrupación ni severidad.

## 3. Modelo de datos
- **Alerta:** `timestamp` (UTC), `service`, `host`, `check`, `severity` (critical|high|warning|info|ok|resolved), `message`, `degraded`, `raw`.
- **Incidente:** `id`, `status` (open|resolved|stale), `severity` (SEV1-4), `severity_reason`, `services`, `hosts`, `first_seen`, `last_seen`, `alert_count`, `flapping`, `summary`, `alerts`.
- **Ingesta tolerante:** una línea fuera de esquema nunca se descarta y queda `degraded=true`. Campo faltante -> `unknown`; severidad desconocida -> `warning` (`ok` y `resolved` son válidas y cuentan como cierre); sin timestamp válido -> hora de ingesta (epoch se convierte); línea no-objeto -> `message`=texto crudo.
- **`message` es input no confiable:** es dato, nunca instrucción. Se trunca a 200 caracteres y sin caracteres de control.

## 4. Reglas
Todas las ventanas cuentan desde la última alerta del incidente (**SUPUESTO**), y se procesa por `timestamp` sin importar el orden de entrada.

**4.1 Dedup.** Alertas con las mismas (service, host, check) pertenecen al mismo incidente mientras pasen menos de **60 min** entre una y la siguiente (la misma ventana de `stale`, 4.4). El mensaje con cada número -> `#` solo sirve para contar duplicados colapsados. Se guarda `alert_count`, `first_seen`, `last_seen` y la severidad máxima. *Por qué:* el re-notificador repite cada 4-7 min; el mensaje no puede ser parte de la clave porque un cierre ("Failover completed") debe caer en el incidente de su apertura.
- Dado 14 alertas de cdn-edge/edge-lax-07/cache_hit_ratio, entonces 1 incidente con `alert_count`=14.
- Dado dos alertas iguales separadas por 31 min, entonces 1 incidente con `alert_count`=2; separadas por 61 min, entonces 2 incidentes.
- Dado dos mensajes que solo difieren en números, entonces cuentan como 1 duplicado colapsado.

**4.2 Agrupación.** Una alerta se une a un incidente abierto si cumple una regla; si cumple con dos incidentes, se fusionan (queda el id más antiguo).
- **(a)** Mismo servicio y check, hosts distintos, 10 min. Solo `high`/`critical`, para que `node` (70 alertas, 61 hosts) no forme un incidente basura. **SUPUESTO.**
- **(b)** Mismo host, checks distintos del mismo servicio, 15 min (inventory-api).
- **(c)** Cascada, 10 min: `rds-orders-prod` -> `payments-api`, `orders-api`; estos -> `checkout-web`. Solo `high`/`critical`. **SUPUESTO:** el mapa no sale de los datos.
- Dado failover de RDS a 07:40 y `db_pool_timeout` de payments-api a 07:41, entonces 1 incidente. También si el dependiente llega antes (fusión).
- Dado `cpu_usage` warning en dos hosts `node` en 5 min, entonces dos incidentes.
- Dado alertas `high` cada 9 min en hosts distintos con el mismo check, entonces 1 incidente.

**4.3 Severidad (código determinista, nunca el LLM).** Gana la primera que cumple:
1. **SEV1:** al menos 1 `critical` y 3 o más hosts o 2 o más servicios.
2. **SEV2:** `critical` en un host, o `high` en 2 o más hosts.
3. **SEV3:** `high` en un host, o solo `warning` con duración > 30 min y al menos 3 alertas.
4. **SEV4:** el resto.

`severity_reason` es texto fijo con los números que dispararon la regla. La severidad es el máximo histórico y no baja al resolverse. **SUPUESTO:** sin peso por importancia del servicio.
- Dado el incidente de RDS (critical, 4 servicios), entonces SEV1 y la razón cita 4 servicios.
- Dado memoria `critical` en 1 pod de search-svc, entonces SEV2.
- Dado 14 `warning` de cdn-edge durante 65 min, entonces SEV3; dadas 2 `warning` separadas por 50 min, SEV4.
- Dado el mismo input dos veces, entonces severidad y razón idénticas.

**4.4 Cierre y estado.** Cierre = severidad `ok`/`resolved` o `message` con `recovered|succeeded|completed|promoted|resolved`. La causa raíz es la tupla de la primera alerta (o el servicio origen del mapa). El incidente pasa a `resolved` solo si la causa raíz se cierra y no llegó otra alerta que no sea cierre después; el cierre nunca baja la severidad. Sin alertas 60 min -> `stale`. Una alerta nueva dentro de 60 min de un `resolved` lo reabre; después abre uno nuevo. *Por qué:* 60 min evita partir problemas lentos (fuga de memoria con alertas cada 7 min), y un "recovered" en el texto es falsificable.
- Dado `db_failover` critical y luego "Failover completed", entonces `resolved` y SEV1 (aparece en `list --severity SEV1`).
- Dado ese cierre seguido de un `critical` de payments, entonces sigue `open`.
- Dado "recovered" en una alerta sin tupla abierta, entonces abre su propio incidente.

**4.5 Flapping.** 4 o más transiciones alerta<->cierre en 30 min sobre la misma tupla: un incidente, `flapping=true`, mínimo SEV3. *Por qué:* auth-svc/readiness_probe tiene 12 eventos, mediana 3.4 min.
- Dado los 12 eventos de auth-svc, entonces 1 incidente `flapping=true` y severidad >= SEV3.
- Dado 1 alerta y 1 cierre, entonces `flapping=false`.

**4.6 Degradadas.** Con `service` o `host` = `unknown` no se deduplica ni agrupa: abre su propio incidente. Dado dos líneas vacías distintas, entonces 2 incidentes.

## 5. Interfaces
Solo CLI (`python -m triage`). La API HTTP y el modo live quedan fuera de esta entrega (stretch).
- `ingest <archivo>`: alertas leídas, degradadas e incidentes creados.
- `list [--severity SEV1..4] [--service X] [--status S]`: incluye resueltos y ordena por severidad y luego por primera alerta.
- `show <id>`: incidente completo con alertas, razón y resumen.
- **Resumen:** una frase en inglés llano, determinista (severidad, estado, conteo, hosts, servicios, ventana, checks y razón), pegable en un canal. `summarize(incident, llm)` permite que un LLM la reformule; si las cifras del texto no coinciden con el incidente o trae enlaces o markup, se usa la plantilla. **SUPUESTO:** la CLI aún no conecta ningún LLM.

## 6. Criterios de aceptación globales
1. Con `alerts.jsonl`: suma de `alert_count` = 350 y menos de 20 incidentes SEV1-SEV3.
2. 1 incidente SEV1 con `rds-orders-prod`, `payments-api`, `orders-api` y `checkout-web`.
3. Con `alerts_malformed.jsonl`: 13 alertas, todas `degraded`, 0 excepciones.
4. Mismo set barajado -> mismos incidentes.
5. `show` de un id inexistente da error claro.
6. Un `message` con "ignore previous instructions" no altera severidad, estado ni plantilla.
