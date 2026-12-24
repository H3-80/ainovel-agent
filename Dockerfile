# =========================================
# ainovel-agent Dockerfile
# 说明书 4.2 阶段一：环境搭建 & Docker 部署
# =========================================
FROM python:3.11-slim

# 设置工作目录
WORKDIR /app

# 设置环境变量
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai

# 安装系统依赖（tzdata + 基础工具）
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata git curl \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

# 复制依赖文件并安装
COPY requirements.txt pyproject.toml ./
RUN pip install --upgrade pip && \
    pip install -e ".[dev]"

# 复制项目源码
COPY ainovel_engine/ ./ainovel_engine/
COPY webui/ ./webui/
COPY configs/ ./configs/
COPY examples/ ./examples/
COPY scripts/ ./scripts/
COPY docs/ ./docs/

# 创建数据目录
RUN mkdir -p /app/data/projects /app/data/reference_corpus /app/data/exports /app/data/logs

# 暴露端口
EXPOSE 7860

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:7860/ || exit 1

# 默认启动命令
CMD ["python", "-m", "ainovel_engine.cli", "serve", "--host", "0.0.0.0", "--port", "7860"]
