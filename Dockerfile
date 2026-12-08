FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py ./
COPY templates ./templates
COPY static ./static
ENV GIFT_DATA_DIR=/data PYTHONUNBUFFERED=1
RUN mkdir /data && useradd -u 10001 -m gift && chown -R gift:gift /data /app
USER gift
VOLUME ["/data"]
EXPOSE 8000
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","8000","--no-access-log"]
