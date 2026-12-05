FROM python:3.13-slim-bookworm@sha256:1284ed9f6807edb3fb05db99bce501971395b964ea445bc6d19d4eb5712ffeb6
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN install -d -o 10001 -g 10001 /state
COPY snapshot.py /app/snapshot.py
USER 10001:10001
ENTRYPOINT ["python", "/app/snapshot.py"]
