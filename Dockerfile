FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

# Tesseract reads scanned PDF pages (OCR). Add language packs as needed, e.g. tesseract-ocr-chi-sim.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY deployment/database ./deployment/database
COPY integrations ./integrations
COPY accelerators ./accelerators
COPY samples/formats ./samples/formats

RUN useradd --create-home ut && chown -R ut /app
USER ut

EXPOSE 8000
# API + UI. Run the MQ worker from the same image with: python -m app.worker
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]
