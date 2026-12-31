import mimetypes
import os
from pathlib import Path
from django.utils import timezone
from google import genai
from google.genai import types
from .base_model import BaseEmbeddingModel
from reports.models import GeminiEmbeddingCall

class GeminiEmbeddingModel(BaseEmbeddingModel):
    def __init__(self):
        api_key = os.getenv('GEMINI_API_KEY')
        if not api_key:
            raise RuntimeError('GEMINI_API_KEY is not configured. Add it to the project .env file.')
        self.client = genai.Client(api_key=api_key)
        self.model_name = os.getenv('GEMINI_EMBEDDING_MODEL', 'gemini-embedding-2')

    def _values(self, contents, report_id, modality):
        called_at = timezone.now()
        try:
            response = self.client.models.embed_content(
                model=self.model_name,
                contents=contents,
            )
            if not response.embeddings or not response.embeddings[0].values:
                raise RuntimeError('Gemini returned an empty embedding.')
            values = list(response.embeddings[0].values)
        except Exception:
            GeminiEmbeddingCall.objects.create(
                report_id=report_id,
                modality=modality,
                succeeded=False,
                called_at=called_at,
            )
            raise

        GeminiEmbeddingCall.objects.create(
            report_id=report_id,
            modality=modality,
            succeeded=True,
            called_at=called_at,
        )
        return values

    def embed_text(self, text: str, report_id: int) -> list[float]:
        if not text or not text.strip():
            raise ValueError('Text cannot be empty.')
        return self._values(
            text.strip(),
            report_id,
            GeminiEmbeddingCall.Modality.TEXT,
        )

    def embed_image(self, image_path: str, report_id: int) -> list[float]:
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f'Image not found: {path}')
        mime, _ = mimetypes.guess_type(str(path))
        if not mime or not mime.startswith('image/'):
            raise ValueError('Unsupported image type.')
        part = types.Part.from_bytes(data=path.read_bytes(), mime_type=mime)
        return self._values(
            part,
            report_id,
            GeminiEmbeddingCall.Modality.IMAGE,
        )
