FROM node:22-alpine AS node-builder
WORKDIR /app
COPY vocexcel-ui/ .
RUN npm ci && npm run build

FROM python:3.15-slim AS python-builder
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /uvx /bin/
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --group web --no-install-project
COPY . .
COPY --from=node-builder /app/dist /app/vocexcel/web/static
RUN uv sync --locked --no-dev --group web --no-editable

FROM python:3.15-slim
COPY --from=python-builder /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    VOCEXCEL_WEB_STATIC_DIR=/opt/venv/lib/python3.15/site-packages/vocexcel/web/static
USER 1000
CMD ["uvicorn", "vocexcel.web.app:create_app", "--host=0.0.0.0", "--port=8000", "--proxy-headers"]
