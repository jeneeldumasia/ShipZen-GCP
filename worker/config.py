import os


class Config:
    REDIS_HOST = os.getenv(
        "REDIS_HOST", "redis-master.shipzen-system.svc.cluster.local")
    REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_PASSWORD = os.getenv("REDIS_PASSWORD")

    # Raise on missing DATABASE_URL rather than silently falling back
    # to hardcoded postgres:postgres, which will never connect in-cluster.
    DATABASE_URL: str = os.environ.get("DATABASE_URL", "")
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL environment variable is not set")

    STREAM_NAME = os.getenv("STREAM_NAME", "deploy_stream")
    CONSUMER_GROUP = os.getenv("CONSUMER_GROUP", "worker_group")
    # Unique per pod: the deployment sets HOSTNAME from metadata.name.
    CONSUMER_NAME = os.getenv("HOSTNAME", "worker-1")

    # A failed message is not retried from the queue: it goes to the DLQ and the
    # deployment is marked Failed, so the user sees the error and redeploys.
    # (Known build failures get one automatic retry with a fix, failure_rules.py.)
    # Messages a crashed worker left pending are reclaimed after this long.
    PENDING_MESSAGE_TIMEOUT_MS = int(
        os.getenv("PENDING_MESSAGE_TIMEOUT_MS", "3900000"))  # 65 minutes


config = Config()
