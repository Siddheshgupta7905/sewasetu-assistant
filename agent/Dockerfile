FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/sevasetu-agent
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY service.py evaluate_mcp.py .
RUN useradd --create-home --uid 10001 agentuser && mkdir -p /srv/sevasetu-agent/data /srv/sevasetu-agent/reports && chown -R agentuser:agentuser /srv/sevasetu-agent
USER agentuser
EXPOSE 8080
CMD ["uvicorn", "service:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
