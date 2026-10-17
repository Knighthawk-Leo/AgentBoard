# One image for the API, the sync worker and the agent runner (different commands).
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/opt/models

RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake embedding models into the image: no downloads at runtime, so on-prem / air-gapped works.
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ARG SPARSE_MODEL=Qdrant/bm25
RUN python -c "import os; from fastembed import TextEmbedding, SparseTextEmbedding; \
c=os.environ['FASTEMBED_CACHE_PATH']; \
TextEmbedding('${EMBEDDING_MODEL}', cache_dir=c); SparseTextEmbedding('${SPARSE_MODEL}', cache_dir=c); print('models baked')"

COPY agentboard ./agentboard

RUN useradd --uid 10001 --create-home app \
 && mkdir -p /data \
 && chown -R app /data /opt/models
USER app

ENV HF_HUB_OFFLINE=1
EXPOSE 8000
CMD ["uvicorn", "agentboard.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]

# Test image: same runtime plus pytest and the test suite.
FROM base AS test
USER root
COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt
COPY tests ./tests
COPY pytest.ini .
USER app
CMD ["pytest", "-q"]
