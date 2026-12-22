# 后端和采集执行进程共用这个镜像。没有装浏览器：不能采豆包网页，报表不出 PDF（以后怎么加见 docs/28）
FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp HF_HOME=/app/models GEO_NO_ASSIST=1

ARG PIP_INDEX_URL=https://pypi.org/simple
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY requirements.txt .
# 先装只用 CPU 的 torch：默认版本带显卡组件，镜像会大好几 GB。它依赖的包由第二步一起装，那个源快得多
RUN pip install --no-cache-dir --no-deps --index-url "$TORCH_INDEX_URL" torch \
 && pip install --no-cache-dir --index-url "$PIP_INDEX_URL" -r requirements.txt

# 运行时不自己联网下载模型，要下载时由人运行 docs/28 第 2 节的命令
ENV HF_HUB_OFFLINE=1
COPY . .
# 容器不用 root 运行，代码要让所有人可读
RUN chmod -R a+rX /app

# 不记访问日志：报表、截图链接的参数里带登录令牌
CMD ["python", "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8010", \
     "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*"]
