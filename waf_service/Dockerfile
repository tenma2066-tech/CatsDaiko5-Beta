# WAF 突破用の小さなサービス。ブラウザ（Chromium）が要るので、Playwright 公式イメージを使う。
# お店の本体（/Dockerfile）とは別＝お店の本体にはブラウザを入れない。ビルドの文脈はリポジトリ直下（./src）。
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble
ENV PYTHONUNBUFFERED=1 TZ=Asia/Tokyo
WORKDIR /app
RUN pip install --no-cache-dir --break-system-packages "Flask>=3.0" "gunicorn>=22.0"
COPY waf_service/app.py ./app.py
# 1リクエストにつき1つブラウザを立てる。同時は少数でよいので、スレッド4・タイムアウト長め。
CMD ["sh", "-c", "exec gunicorn app:app --workers 1 --threads 4 --timeout 90 --bind 0.0.0.0:8099"]
