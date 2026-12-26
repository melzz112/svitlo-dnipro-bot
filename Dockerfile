# Код бота поверх базового образу (Dockerfile.base: Python, Chromium, залежності) — збирається без мережі.
# Перший раз локально: docker build -f Dockerfile.base -t svitlo-dnipro-bot-base:latest .
ARG BASE=svitlo-dnipro-bot-base:latest
FROM ${BASE}
WORKDIR /app
COPY *.py .
COPY svitlobot_channels.json houses_geo.csv.gz ./
COPY scripts/ scripts/
COPY games/ games/
CMD ["python", "bot.py"]
