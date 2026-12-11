# タイピングゲームのサーバー（依存ゼロ・最小構成）。標準モジュールだけなので package.json も node_modules も不要。
FROM node:20-alpine

WORKDIR /app

# サーバーの .js は全部入れる（test.js は .dockerignore で外す）
COPY *.js ./

ENV NODE_ENV=production
ENV PORT=8080
# アカウント・記録・スコアの保存先（ホストの typing-data をここへつなぐ）
ENV TYPING_DATA_DIR=/app/data
RUN mkdir -p /app/data && chown node:node /app/data
EXPOSE 8080

# 一般ユーザで実行（root のまま動かさない）
USER node

CMD ["node", "server.js"]
