FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app/*.py app/index.html ./app/
COPY data/*.json ./data/
USER 10001:10001
CMD ["sh", "-c", "exec python -m uvicorn app.demo:app --host 0.0.0.0 --port ${PORT} --workers 1 --proxy-headers --forwarded-allow-ips='*' --no-access-log"]
