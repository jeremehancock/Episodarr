FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CACHE_DIR=/data
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY episodarr ./episodarr
RUN pip install --no-cache-dir . && useradd --uid 1000 --create-home episodarr && mkdir /data && chown episodarr /data

USER episodarr
VOLUME /data
EXPOSE 8790

HEALTHCHECK --interval=60s --timeout=10s --start-period=20s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/' % os.environ.get('PORT','8790'), timeout=5)"

# One worker so the caches are shared; threads cover Plex's parallel requests.
CMD ["sh", "-c", "python -m episodarr check && exec gunicorn --bind 0.0.0.0:${PORT:-8790} --workers 1 --threads 8 --timeout 85 'episodarr.app:application'"]
