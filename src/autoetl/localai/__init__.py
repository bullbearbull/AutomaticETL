"""이 컴퓨터의 AI. 자료를 인터넷으로 보내지 않는 모델에만 묻는다."""

from autoetl.localai.cloud import has_cloud_name, runs_elsewhere
from autoetl.localai.servers import (
    CloudModelError,
    LocalAiError,
    Model,
    Server,
    connect,
    running_servers,
)

__all__ = [
    "CloudModelError",
    "LocalAiError",
    "Model",
    "Server",
    "connect",
    "has_cloud_name",
    "running_servers",
    "runs_elsewhere",
]
