FROM node:26.13.0-trixie-slim

ENV NODE_ENV=production \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    OCR_PYTHON=python \
    OCR_SCRIPT=../ocr/lector_inteligente_v19.py \
    TESSERACT_CMD=/usr/bin/tesseract \
    ACTAS_OCR_LANG=spa+eng \
    PDFINFO_PATH=/usr/bin/pdfinfo

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-venv \
    tesseract-ocr \
    tesseract-ocr-spa \
    tesseract-ocr-eng \
    poppler-utils \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/package*.json ./backend/

RUN npm ci --omit=dev --prefix /app/backend

COPY backend/ ./backend/
COPY ocr/lector_inteligente_v19.py ./ocr/
COPY ocr/requirements-linux.txt ./ocr/

RUN python3 -m venv /opt/venv \
    && python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r /app/ocr/requirements-linux.txt \
    && mkdir -p /app/backend/storage/documentos \
    && chown -R node:node /app/backend/storage

COPY backend/docker-entrypoint.sh /usr/local/bin/backend-entrypoint.sh
RUN chmod 0555 /usr/local/bin/backend-entrypoint.sh

WORKDIR /app/backend

USER 1000:1000

EXPOSE 3000

ENTRYPOINT ["/usr/local/bin/backend-entrypoint.sh"]
CMD ["node", "src/server.js"]
