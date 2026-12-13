FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY covenantguard ./covenantguard
COPY data ./data
RUN pip install --no-cache-dir ".[slack]"
ENV CG_DATA_DIR=/app/data
EXPOSE 8000
CMD ["uvicorn", "covenantguard.api:app", "--host", "0.0.0.0", "--port", "8000"]
