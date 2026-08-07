FROM python:3.12-slim

# Целевая машина — тонкий клиент HP T630. Никаких сборок колёс в рантайме:
# все зависимости в requirements.txt имеют готовые wheel под linux.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot ./bot

# Не root: контейнер стоит рядом с Home Assistant, лишних прав ему не нужно.
RUN useradd --create-home --uid 1000 antflight \
 && mkdir -p /data \
 && chown -R antflight:antflight /app /data
USER antflight

VOLUME ["/data"]

CMD ["python", "-m", "bot.main"]
