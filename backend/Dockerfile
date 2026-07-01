FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY sfrentals ./sfrentals

# APScheduler loop; run-once/migrate via `docker compose run scraper python -m sfrentals.runner once`
CMD ["python", "-m", "sfrentals.runner", "serve"]
