# Python 3.12を明示的に指定
FROM python:3.12-slim

# 作業ディレクトリ設定
WORKDIR /app

# 必要なシステムパッケージをインストール（C++コンパイラとcurlを含む）
RUN apt-get update && apt-get install -y \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# requirements.txtをコピーして依存関係をインストール
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# アプリケーションコードとデータファイルをコピー
COPY . .

# Copy the CSV file for image data (4,665 images)
# Note: You need to copy this file from the chatbot directory
COPY fukui_photos_final_title_url.csv ./fukui_photos_final_title_url.csv

# Create necessary directories
RUN mkdir -p /app/logs

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV STREAMLIT_SERVER_PORT=8080
ENV STREAMLIT_SERVER_ADDRESS=0.0.0.0
ENV STREAMLIT_SERVER_ENABLE_CORS=true
ENV STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

# ポート設定
ENV PORT=8080
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8080/_stcore/health || exit 1

# Streamlitアプリケーション実行
CMD ["streamlit", "run", "src/eval_main.py", \
     "--server.port", "8080", \
     "--server.address", "0.0.0.0", \
     "--server.enableCORS", "true", \
     "--server.enableXsrfProtection", "true"]