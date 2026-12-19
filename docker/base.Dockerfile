#
# OneTap 基础镜像：系统依赖、Docker CLI 与 Python 依赖。
# GitLab CI 的 base-image 任务构建并推送 linux/amd64 与 linux/arm64。
# 需要手工构建时，在仓库根目录执行：
#   docker buildx build -f docker/base.Dockerfile \
#     --platform linux/amd64,linux/arm64 \
#     -t harbor.cacty.top/library/onetap-base:latest --push .
#
# 系统包或 backend/requirements.txt 变化后通过版本标签流水线重建。

# 上游镜像统一取 Harbor 的 baseimg 镜像，不访问 docker.io
ARG PY_BASE_IMAGE=harbor.cacty.top/baseimg/python:3.12-slim
ARG DOCKER_CLI_IMAGE=harbor.cacty.top/baseimg/docker:27-cli

# Docker CLI 与 Compose 插件：应用通过挂载的 docker.sock 管理宿主机容器
FROM ${DOCKER_CLI_IMAGE} AS docker-cli

FROM ${PY_BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# 默认使用国内镜像源；海外环境可通过 --build-arg 覆盖
ARG DEBIAN_MIRROR=https://mirrors.aliyun.com
RUN sed -i "s|http://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends nginx tzdata \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/default

WORKDIR /app
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins

ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
COPY backend/requirements.txt ./
RUN pip install --index-url "${PIP_INDEX_URL}" -r requirements.txt
