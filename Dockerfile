FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --system --uid 10001 --create-home appuser \
    && mkdir -p /app/instance \
    && chown -R appuser:appuser /app

COPY requirements-selfhost.txt ./
RUN python -m pip install --no-cache-dir --require-hashes -r requirements-selfhost.txt

COPY app ./app
COPY public ./public
COPY scripts ./scripts
COPY supabase ./supabase
COPY main.py ./main.py

USER 10001:10001
EXPOSE 5222
VOLUME ["/app/instance"]
CMD ["python", "main.py"]