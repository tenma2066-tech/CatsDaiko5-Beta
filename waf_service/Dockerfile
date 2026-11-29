# WAF 突破用の小さなサービス。ブラウザ（Chromium）が要るので、Playwright 公式イメージを使う。
# お店の本体（/Dockerfile）とは別＝お店の本体にはブラウザを入れない。ビルドの文脈はリポジトリ直下（./src）。
#
# 注意：このイメージは「ブラウザ本体（/ms-playwright）」だけを持ち、playwright の pip パッケージは
# 含まない（公式 Dockerfile がビルド時に venv ごと消しているため、import playwright は失敗する）。
# なので playwright の pip パッケージだけを入れる。ブラウザは再取得しない
# （イメージが PLAYWRIGHT_BROWSERS_PATH=/ms-playwright を設定済みなので、入れた playwright はそれを使う）。
# バージョンは必ずイメージ（v1.49.1-noble）と一致させる＝ブラウザの版と合わせるため。
# VPS のビルド環境は pypi への接続が不安定なので、再試行とタイムアウトを多めに取る。
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble
ENV PYTHONUNBUFFERED=1 TZ=Asia/Tokyo PORT=8099
WORKDIR /app
RUN pip install --no-cache-dir --break-system-packages --retries 10 --timeout 120 "playwright==1.49.1"
COPY waf_service/app.py ./app.py
CMD ["python3", "app.py"]
