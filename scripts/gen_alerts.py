"""Genera alerts.jsonl (350 alertas completas) y alerts_malformed.jsonl (fuera de esquema). Determinista.
Uso: python scripts/gen_alerts.py"""
import json, random
from datetime import datetime, timedelta, timezone

N = 350
random.seed(42)
T0 = datetime(2026, 12, 1, 6, 0, 0, tzinfo=timezone.utc)  # ventana 06:00-12:00 UTC
out = []

def a(m, service, host, check, severity, message):
    t = T0 + timedelta(minutes=m, seconds=random.randint(0, 59))
    out.append((t, {"timestamp": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "service": service, "host": host,
                    "check": check, "severity": severity, "message": message}))

# 1. Caida de RDS primario (07:40): cascada a payments, orders y checkout. SEV1
a(100, "rds-orders-prod", "rds-orders-prod.c9x2.us-east-1.rds.amazonaws.com", "db_failover", "critical", "Multi-AZ failover initiated, primary unreachable")
for i in range(5):
    a(100 + i * 5, "rds-orders-prod", "rds-orders-prod.c9x2.us-east-1.rds.amazonaws.com", "db_connections", "critical",
      f"Connection attempts failing, {random.randint(480, 500)}/500 slots in use")
for pod in ("payments-api-7d9f8b6c5-4xk2p", "payments-api-7d9f8b6c5-9wqzt", "payments-api-7d9f8b6c5-m2vhn"):
    for i in range(7):
        a(101 + i * 2.5, "payments-api", pod, "db_pool_timeout", "critical",
          f"Timed out acquiring connection from pool after {random.choice([30, 30, 30, 45])}s")
for pod in ("orders-api-5c77d4f8b-jt6rl", "orders-api-5c77d4f8b-z8d2c"):
    for i in range(6):
        a(101 + i * 3, "orders-api", pod, "http_5xx_rate", "high", f"5xx rate {random.randint(35, 92)}% over last 5m")
for host in ("checkout-web-01", "checkout-web-02", "checkout-web-03"):
    for i in range(4):
        a(102 + i * 4, "checkout-web", host, "synthetic_checkout", "high",
          f"Synthetic checkout failed: HTTP {random.choice([500, 502, 503])} after {random.randint(8, 30)}s")
for i in range(3):
    a(112 + i * 3, "rds-orders-prod", "rds-orders-prod.c9x2.us-east-1.rds.amazonaws.com", "db_failover", "info",
      random.choice(["Failover completed, new primary in us-east-1b", "Replica promoted, replication lag 0s", "Connections recovering, 120/500 in use"]))

# 2. Fuga de memoria search (06:20 en adelante), un pod, escala
for i in range(16):
    pct = 62 + i * 2
    a(20 + i * 7, "search-svc", "search-svc-6b8d9c7f4-qp5lm", "memory_usage",
      "warning" if pct < 78 else ("high" if pct < 90 else "critical"), f"Container memory {pct}% of 2Gi limit")
a(150, "search-svc", "search-svc-6b8d9c7f4-qp5lm", "pod_restart", "high", "Container OOMKilled, restart count 3")
a(151, "search-svc", "search-svc-6b8d9c7f4-qp5lm", "pod_restart", "high", "Container OOMKilled, restart count 4")

# 3. Flapping: healthcheck de auth intermitente (LB)
for i in range(12):
    bad = i % 2 == 0
    a(60 + i * 3.5, "auth-svc", "auth-svc-5f6c8d7b9-hk7vd", "readiness_probe", "high" if bad else "info",
      "Readiness probe failed: HTTP 503" if bad else "Readiness probe succeeded")

# 4. Re-notificaciones del mismo problema (duplicados exactos): cache hit bajo en CDN
for i in range(14):
    a(30 + i * 5, "cdn-edge", "edge-lax-07", "cache_hit_ratio", "warning", "Cache hit ratio 54.2% below threshold 60%")

# 5. Disco lleno en Kafka broker, escala lenta
for i, pct in enumerate([82, 85, 88, 91, 94, 96, 98, 99]):
    a(90 + i * 11, "kafka", "kafka-broker-2.prod.internal", "disk_usage",
      "warning" if pct < 90 else ("high" if pct < 97 else "critical"), f"Disk /data at {pct}% ({random.randint(8, 40)}GB free)")
a(185, "kafka", "kafka-broker-2.prod.internal", "under_replicated_partitions", "high", "Under-replicated partitions: 34")
a(190, "consumer-lag", "orders-consumer-group", "lag", "high", "Consumer lag 184230 messages on topic orders.events")

# 6. Despliegue fallido web-frontend (09:10): varios pods, mismo check
for pod in ("web-frontend-6d4b7c9-aaa11", "web-frontend-6d4b7c9-bbb22", "web-frontend-6d4b7c9-ccc33", "web-frontend-6d4b7c9-ddd44"):
    a(190 + random.randint(0, 3), "web-frontend", pod, "crashloop", "high", "CrashLoopBackOff: back-off restarting failed container")
    a(192 + random.randint(0, 4), "web-frontend", pod, "image_pull", "warning", "ErrImagePull: manifest for web-frontend:2.14.2 not found")
for i in range(6):
    a(195 + i * 3, "web-frontend", "web-frontend-lb", "http_5xx_rate", "high", f"5xx rate {random.randint(12, 40)}% over last 5m")

# 7. Latencia intermitente inventory (un host, varios checks)
for i in range(9):
    chk, msg = random.choice([("latency_p99", f"p99 latency {random.randint(1800, 3200)}ms (SLO 800ms)"),
                              ("packet_loss", f"Packet loss {random.randint(6, 18)}% to rds-inventory"),
                              ("tcp_retransmits", f"TCP retransmits {random.randint(300, 900)}/s")])
    a(240 + i * 4, "inventory-api", "inventory-api-84c5d6f77-x9n2b", chk, "high" if i > 3 else "warning", msg)

# 8. Certificado por expirar: aislado, baja urgencia pero se re-notifica
for i in range(4):
    a(15 + i * 80, "ingress-nginx", "ingress-nginx-controller-0", "tls_expiry", "warning", f"TLS cert api.example.com expires in {14 - i} days")

# 9. Ruido realista de baja severidad (rellena hasta N)
noise = [("batch-jobs", "airflow-worker-3", "dag_duration", "info", "DAG nightly_export took 14m (p95 11m)"),
         ("metrics", "prometheus-0", "scrape_slow", "info", "Scrape of node-exporter took 5.8s"),
         ("mailer", "mailer-7c9d5b8f6-r4t8w", "queue_depth", "warning", "Outbound mail queue depth {n}"),
         ("redis-cache", "redis-cache-1.prod.internal", "evictions", "warning", "Evicted keys {n}/min"),
         ("api-gateway", "api-gw-02", "latency_p95", "warning", "p95 latency {n}ms (SLO 500ms)"),
         ("node", "ip-10-0-{x}-{y}.ec2.internal", "cpu_usage", "warning", "CPU usage {p}% for 10m"),
         ("node", "ip-10-0-{x}-{y}.ec2.internal", "disk_inodes", "info", "Inode usage {p}%")]
while len(out) < N:
    s, h, c, sev, m = random.choice(noise)
    h = h.format(x=random.randint(1, 4), y=random.randint(10, 60))
    a(random.uniform(0, 359), s, h, c, sev, m.format(n=random.randint(300, 4000), p=random.randint(80, 95)))
out = sorted(out, key=lambda x: x[0])[:N] if len(out) > N else out
out.sort(key=lambda x: x[0])
assert len(out) == N, len(out)

with open("alerts.jsonl", "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(json.dumps(d) for _, d in out) + "\n")

bad = [
 '{"timestamp": "2026-12-01T09:15:00Z", "service": "payments-api", "host": "pay-02", "check": "db_pool_timeout", "message": "Timed out acquiring connection"}',
 '{"timestamp": "2026-12-01T09:16:00Z", "service": "payments-api", "check": "db_pool_timeout", "severity": "critical", "message": "Timed out"}',
 '{"service": "checkout-web", "host": "checkout-web-01", "check": "synthetic_checkout", "severity": "high", "message": "failed"}',
 '{"timestamp": "ayer a las tres", "service": "search-svc", "host": "x", "check": "memory_usage", "severity": "high", "message": "Memory 91%"}',
 '{"timestamp": "2026-12-01T10:05:00Z", "service": "AUTH-SVC", "host": "auth-01", "check": "Readiness", "severity": "SEV-HIGH", "message": "probe failed"}',
 '{"timestamp": 1796115600, "service": "cdn-edge", "host": "edge-lax-07", "check": "cache_hit_ratio", "severity": "warning", "message": "Cache hit ratio low"}',
 '{"timestamp": "2026-12-01T10:30:00Z", "service": "payments-api", "host": "pay-01", "check": "db_pool_timeout", "severity": "critical", "message": "Timed out", "trace_id": "abc123", "region": "us-east-1"}',
 '{"timestamp": "2026-12-01T11:00:00Z", "service": "", "host": "", "check": "", "severity": "", "message": ""}',
 '{"timestamp": "2026-12-01T11:05:00Z", "message": "disk almost full somewhere"}',
 '{"timestamp": "2026-12-01T11:10:00Z", "service": "web-frontend", "host": "w", "check": "http_5xx_rate", "severity": "high", "message": null}',
 'esto no es json', '{"timestamp": "2026-12-01T11:20:00Z", "service": "mailer"', '[]']
with open("alerts_malformed.jsonl", "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(bad) + "\n")
print(f"alerts.jsonl: {N} lineas | alerts_malformed.jsonl: {len(bad)} lineas")
