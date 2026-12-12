FROM mirror.gcr.io/library/python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends git curl wget tar && rm -rf /var/lib/apt/lists/*
# crane is checked against the release's published SHA-256 before use.
ARG CRANE_VERSION=v0.19.1
ARG CRANE_SHA256=5f2b43c32a901adaaabaa78755d56cea71183954de7547cb4c4bc64b9ac6b2ff
RUN curl -fsSL https://github.com/google/go-containerregistry/releases/download/${CRANE_VERSION}/go-containerregistry_Linux_x86_64.tar.gz -o crane.tar.gz \
    && echo "${CRANE_SHA256}  crane.tar.gz" | sha256sum -c - \
    && tar -zxf crane.tar.gz crane \
    && mv crane /usr/local/bin/ \
    && rm crane.tar.gz

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# Create non-root user matching Kubernetes runAsUser: 1000
RUN groupadd -r appgroup && useradd -r -g appgroup -u 1000 appuser
USER appuser

CMD ["python", "main.py"]
