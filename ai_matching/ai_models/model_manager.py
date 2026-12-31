from functools import lru_cache
from .gemini_model import GeminiEmbeddingModel

@lru_cache(maxsize=1)
def get_embedding_model():
    # Keep provider selection in one place; the matching engine depends only on the interface.
    return GeminiEmbeddingModel()
