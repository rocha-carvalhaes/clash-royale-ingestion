# Imagem do endpoint de cadastro de tag (issue #18). Só o necessário: sem psycopg, sem Neon.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app/src
WORKDIR /app
RUN pip install --no-cache-dir "httpx>=0.27" "google-cloud-storage>=2.18" "gunicorn>=22"
COPY src/clash_royale_ingestion ./src/clash_royale_ingestion
# Uma instância pequena atende com folga; o limite de custo vem de --max-instances no deploy.
CMD exec gunicorn --bind :$PORT --workers 1 --threads 4 --timeout 30 "clash_royale_ingestion.endpoint:criar_app()"
