FROM python:3.12-slim
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers PYTHONUNBUFFERED=1 DISABLE_AUTOUPDATER=1
WORKDIR /app/autopilot
COPY autopilot/requirements.txt .
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata ca-certificates fonts-inter fonts-dejavu-core fonts-liberation nodejs npm \
 && pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium \
 && npm install -g @anthropic-ai/claude-code@2.1.358 @openai/codex@0.166.0 \
 && rm -rf /var/lib/apt/lists/* /root/.npm
COPY autopilot/ ./
COPY config.example/ /app/config.example/
# Sign-in of Claude Code and Codex lives in the volume mounted at /home/app.
RUN mkdir -p /home/app && chmod 777 /home/app
ENV HOME=/home/app
CMD ["python", "main.py"]
