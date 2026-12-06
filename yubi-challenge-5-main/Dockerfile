# Production container: pinned base image + pinned requirements => reproducible build.
FROM python:3.12.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PYTHONPATH=/app/src \
    YUBI_OUT=/app/out

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml README.md SUBMISSION.md ./
COPY src ./src
COPY tests ./tests

# Default: end-to-end run on the sample market (~15 s). Tests: docker run --rm yubi-p5 python -m pytest
CMD ["python", "-m", "yubi_pm"]
