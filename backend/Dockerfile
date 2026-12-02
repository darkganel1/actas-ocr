
FROM node:26.13.0-trixie-slim

ENV NODE_ENV=production \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv-ocria/bin:${PATH}" \
    LITEPARSE_MODEL_DIR=/opt/liteparse/models \
    OCRIA_LIT=/opt/venv-ocria/bin/lit \
    OCRIA_PYTHON=/opt/venv-ocria/bin/python \
    OCRIA_ADAPTER=/app/ocr/ocria/adapter.py \
    OCRIA_DPI=300 \
    PDFINFO_PATH=/usr/bin/pdfinfo

# Dependencias del sistema
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-venv \
    poppler-utils \
    ca-certificates \
    libgomp1 \
    libglib2.0-0t64 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencias Node.js
COPY backend/package*.json ./backend/

RUN npm ci --omit=dev --prefix /app/backend

# Código del backend y adaptador OCRia
COPY backend/ ./backend/
COPY ocr/ocria/ ./ocr/ocria/
COPY ocr/compartido/ ./ocr/compartido/

# Entorno Python independiente para OCRia
RUN python3 -m venv /opt/venv-ocria \
    && /opt/venv-ocria/bin/python -m pip install --no-cache-dir --upgrade pip \
    && /opt/venv-ocria/bin/python -m pip install --no-cache-dir "liteparse==2.21.5" \
    && mkdir -p /opt/liteparse/models \
    && /opt/venv-ocria/bin/lit models pull ocria-nano \
    && /opt/venv-ocria/bin/lit models list \
    && chmod -R a+rX /opt/liteparse \
    && mkdir -p /app/storage/ocria /app/backend/storage/documentos \
    && chown -R node:node /app/storage /app/backend/storage

# Comprobaciones de herramientas y módulos
RUN /opt/venv-ocria/bin/lit --version \
    && PYTHONPATH=/app/ocr /opt/venv-ocria/bin/python -c "from compartido.validacion import validar_formato_v19; print('Adaptador compartido OK')"

# Entry point y secretos
COPY backend/docker-entrypoint.sh /usr/local/bin/backend-entrypoint.sh

RUN chmod 0555 /usr/local/bin/backend-entrypoint.sh

WORKDIR /app/backend

USER 1000:1000

EXPOSE 3000

ENTRYPOINT ["/usr/local/bin/backend-entrypoint.sh"]

CMD ["node", "src/server.js"]
