# WAF 突破用の小さなサービス。ブラウザ（Chromium）が要るので、Playwright 公式イメージを使う。
# お店の本体（/Dockerfile）とは別＝お店の本体にはブラウザを入れない。ビルドの文脈はリポジトリ直下（./src）。
# 標準ライブラリだけで動くので pip install は無し＝ビルド時に pypi へ繋ぎにいかない（VPS のビルド環境は
# pypi への接続が不安定で、pip がタイムアウトするため）。イメージに入っている python と Chromium だけを使う。
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble
ENV PYTHONUNBUFFERED=1 TZ=Asia/Tokyo PORT=8099
WORKDIR /app
COPY waf_service/app.py ./app.py
CMD ["python3", "app.py"]
