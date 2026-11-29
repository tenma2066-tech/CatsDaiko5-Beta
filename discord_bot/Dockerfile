# PayPay ログイン用 Discord ボット。ブラウザ（WAF を通すため）が要るので、Playwright 公式の Python イメージを使う。
# お店の本体（/Dockerfile）とは別のイメージ＝お店の本体にはブラウザを入れない。
# ビルドの文脈はリポジトリの直下（docker-compose.yml の ./src）。
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble
ENV PYTHONUNBUFFERED=1 TZ=Asia/Tokyo
WORKDIR /app
# このイメージには playwright と Chromium が入っている。足すのはボットとPayPay通信に要るものだけ。
RUN pip install --no-cache-dir --break-system-packages "discord.py>=2.4,<3" "aiohttp>=3.9" "cryptography>=42.0" "requests>=2.32" "aiohttp-socks>=0.9"
COPY paypay_gateway.py paypay_pool.py github_runtime_store.py paypay_mobile_login.py ./
COPY discord_bot ./discord_bot
CMD ["python3", "-m", "discord_bot.bot"]
