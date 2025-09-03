# Dockerfile
FROM python:3.11-bookworm

# --- Base env ---
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    # Chromium paths used by Selenium (optional but nice to have)
    CHROME_BIN=/usr/bin/chromium \
    CHROMEDRIVER=/usr/bin/chromedriver

# --- System deps: Chromium + driver + runtime libs ---
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium chromium-driver \
    ca-certificates gnupg wget unzip \
    libasound2 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libgbm1 libgtk-3-0 libnspr4 libnss3 libu2f-udev libvulkan1 \
    libx11-6 libx11-xcb1 libxcb1 libxcomposite1 libxcursor1 \
    libxdamage1 libxfixes3 libxi6 libxrandr2 libxrender1 libxshmfence1 \
    libgdk-pixbuf-2.0-0 libpango-1.0-0 libpangocairo-1.0-0 xdg-utils \
    fonts-liberation fonts-noto-color-emoji \
  && rm -rf /var/lib/apt/lists/*

# --- Python deps ---
# Put your dependencies (incl. google-cloud-storage, pandas, tqdm, etc.) in requirements.txt
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir "selenium>=4.14"

# --- App code ---
# COPY src/ ./src/
COPY . .

# --- Non-root user ---
# (Matches many GKE PSP/PodSecurity profiles)
RUN useradd -m -u 1000 appuser \
  && mkdir -p /app/outputs /tmp/fandango \
  && chown -R appuser:appuser /app /tmp/fandango
USER appuser

# No hard-coded CMD: the Job will pass the module to run, e.g.:
# args: ["python", "-m", "src.fetch_urls_ba]()
