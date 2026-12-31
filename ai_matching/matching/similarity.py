import numpy as np

def cosine_similarity(vector1, vector2):
    a, b = np.asarray(vector1, dtype=float), np.asarray(vector2, dtype=float)
    if a.ndim != 1 or b.ndim != 1 or a.shape != b.shape:
        raise ValueError('Embedding vectors must be one-dimensional and have equal dimensions.')
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0:
        return 0.0
    return float(np.clip(np.dot(a, b) / denom, -1.0, 1.0))
