FROM python:3.14-slim
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN pip install --no-cache-dir uv==0.13.10 && uv sync --frozen --no-dev
ENTRYPOINT ["/app/.venv/bin/playlist"]
CMD ["fixture-preview"]
