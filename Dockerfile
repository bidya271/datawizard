# -----------------------------------------------------------------------------
# Stage 1: Build frontend (Vite + React)
# -----------------------------------------------------------------------------
FROM node:20-alpine AS frontend
WORKDIR /build
COPY app/package.json app/package-lock.json* ./
RUN npm ci
COPY app/ ./
RUN npm run build

# -----------------------------------------------------------------------------
# Stage 2: Python API + serve frontend static
# -----------------------------------------------------------------------------
FROM python:3.12-slim
WORKDIR /app

# Install Python deps and app
COPY requirements.txt pyproject.toml ./
COPY src/ src/
COPY config/ config/
RUN pip install --no-cache-dir -r requirements.txt && pip install -e .

# Copy built frontend from stage 1
COPY --from=frontend /build/dist ./static

# Env: serve frontend from /app/static
ENV STATIC_DIR=/app/static
ENV PYTHONPATH=/app/src
EXPOSE 8000

# Run API (no reload in production)
CMD ["uvicorn", "data_plumber.api:app", "--host", "0.0.0.0", "--port", "8000"]
