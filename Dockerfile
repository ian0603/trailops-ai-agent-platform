FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home app \
    && mkdir -p /data \
    && chown app:app /data

COPY --chown=app:app trailops ./trailops
COPY --chown=app:app data ./data
COPY --chown=app:app evals ./evals
COPY --chown=app:app skills ./skills
COPY --chown=app:app rules ./rules
COPY --chown=app:app web ./web
COPY --chown=app:app pyproject.toml README.md ./

USER app
EXPOSE 8080 8001 8002
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\",\"8080\")}/health' if os.getenv('SERVICE','app')=='app' else f'http://127.0.0.1:{os.getenv(\"PORT\",\"8001\")}/health')"
CMD ["python", "-m", "trailops.app"]
