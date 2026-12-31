from abc import ABC, abstractmethod

class BaseEmbeddingModel(ABC):
    @abstractmethod
    def embed_text(self, text: str, report_id: int) -> list[float]: ...
    @abstractmethod
    def embed_image(self, image_path: str, report_id: int) -> list[float]: ...
