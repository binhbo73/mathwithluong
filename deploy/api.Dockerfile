FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY apps/api/requirements.txt /tmp/requirements.txt
# LibreOffice (không giao diện) dựng bản PDF giống hệt tệp Word/PowerPoint/Excel để xem và để AI đọc công thức MathType.
# Phông Liberation/DejaVu/Noto thay cho Times New Roman, Arial… và có đủ dấu tiếng Việt.
RUN apt-get update     && apt-get install -y --no-install-recommends libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui        fonts-liberation fonts-dejavu-core fonts-noto-core fonts-crosextra-carlito fonts-crosextra-caladea     && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && useradd --create-home --uid 10001 pilot \
    && mkdir -p /data/submissions \
    && chown pilot:pilot /data/submissions
COPY apps/api apps/api
COPY workers workers
COPY tools tools
ENV DOCUMENT_RENDER_CACHE=/data/render-cache
USER pilot
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
