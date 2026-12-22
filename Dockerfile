FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY static static
COPY tools tools
RUN useradd -u 1000 -m app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data
EXPOSE 8000
# Exactly one process: background jobs run in the same process as the API.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
