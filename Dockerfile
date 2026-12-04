FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY triage/ triage/
COPY alerts.jsonl alerts_malformed.jsonl ./

# Non-root user; /data is created here so a new named volume inherits its ownership.
RUN useradd --uid 10001 --no-create-home app && mkdir /data && chown app:app /data
USER app

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "triage.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
