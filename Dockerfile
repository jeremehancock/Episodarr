FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CACHE_DIR=/data PUID=1000 PGID=1000
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY episodarr ./episodarr
COPY docker-start.sh /usr/local/bin/episodarr-start
RUN pip install --no-cache-dir . && mkdir /data && chmod 755 /usr/local/bin/episodarr-start

# Starts as root only to make /data belong to PUID:PGID; episodarr-start then runs everything as that
# user. `docker exec ... python -m episodarr ...` switches to that user by itself (episodarr/__main__.py).
VOLUME /data
EXPOSE 8790

HEALTHCHECK --interval=60s --timeout=10s --start-period=20s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/' % os.environ.get('PORT','8790'), timeout=5)"

ENTRYPOINT ["episodarr-start"]
# One worker so the caches are shared; threads cover Plex's parallel requests.
CMD ["sh", "-c", "python -m episodarr check && exec gunicorn --bind 0.0.0.0:${PORT:-8790} --workers 1 --threads 8 --timeout 85 'episodarr.app:application'"]
