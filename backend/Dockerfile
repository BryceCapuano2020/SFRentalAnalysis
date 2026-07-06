FROM python:3.12-slim@sha256:423ed6ab25b1921a477529254bfeeabf5855151dc2c3141699a1bfc852199fbf
# python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt

COPY sfrentals ./sfrentals

# Drop root once deps are installed and files are in place.
RUN useradd --no-create-home --uid 1000 appuser && chown -R appuser /app
USER appuser

# APScheduler loop; run-once/migrate via `docker compose run scraper python -m sfrentals.runner once`
CMD ["python", "-m", "sfrentals.runner", "serve"]
