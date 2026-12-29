# 文档提取服务：MinerU basic 档，纯 CPU、本地处理，给沙箱里的 doc-ingest 技能用（见 README「文档提取」）。
# 直接运行 MinerU 自带的 api-server，没有改它的代码。
# Linux 上不装 torch extra：basic 档用 ONNX 模型，不需要 PyTorch 和 GPU。
#
# 许可证：MinerU 是 Apache 2.0 加附加条款——对外提供在线服务时要在界面或公开文档里标明使用了 MinerU；
# 月活超过 1 亿或月收入超过 2000 万美元要另外取得商业许可。原文在镜像的 mineru-*.dist-info/licenses/LICENSE.md
FROM python:3.13-slim-bookworm

ARG PIP_INDEX_URL=
ARG MINERU_VERSION=4.5.6
# 模型从哪里下载：modelscope 或 huggingface，约 0.4GB，构建时下载，运行时不联网
ARG MODEL_SOURCE=modelscope

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MINERU_HOME=/opt/mineru \
    MINERU_TELEMETRY_DISABLED=1 \
    MINERU_DEVICE_MODE=cpu

RUN pip install ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} "mineru==${MINERU_VERSION}"

RUN mkdir -p /opt/mineru /data \
    && printf 'model:\n  small_backend: onnx\n' > /opt/mineru/config.yaml \
    && mineru-kit models download --tier basic --small-backend onnx --source "$MODEL_SOURCE" \
    && mineru-kit models verify --tier basic --small-backend onnx \
    && rm -rf /root/.cache \
    && useradd -u 1000 -M -d /tmp mineru \
    && chown -R 1000:1000 /data /opt/mineru

# 控制内存：默认配置下处理完的内存不还给系统，连续处理几份文档就会顶到 6GB。
# - sitecustomize.py 关掉 ONNX Runtime 只增不减的内存池（最主要的原因）
# - 每次只分析 8 页（默认 64 页，页面图片全放在内存里）
# - glibc 默认给每个线程开一个内存池，限成 2 个
# 实测扫描件连续几批各 18 页：峰值 4.45GB 且逐批上涨 → 约 3GB 且不再上涨，处理完回落到 2.2GB，速度不变
COPY sitecustomize.py /tmp/sitecustomize.py
RUN install -m 644 /tmp/sitecustomize.py "$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/sitecustomize.py" \
    && python3 -c "import onnxruntime as o; assert o.InferenceSession.__init__.__name__ == 'patched'"
ENV HOME=/tmp \
    HF_HUB_OFFLINE=1 \
    MALLOC_ARENA_MAX=2 \
    MINERU_PROCESSING_WINDOW_SIZE=8

USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=4 \
    CMD python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/v1/health', timeout=4)"

# 一次只处理一个任务，其余排队：内存占用随并发叠加，一份 7 页的扫描件峰值就接近 4GB。
# 结果保留 1 小时，客户端处理完马上取走
CMD ["mineru-kit", "api-server", "--host", "0.0.0.0", "--port", "8000", "--tier", "basic", \
     "--concurrency", "1", "--upload-dir", "/data", "--retention-seconds", "3600", "--task-timeout", "1800"]
