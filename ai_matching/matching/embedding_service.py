import tempfile
import hashlib
from pathlib import Path
from django.conf import settings
from reports.models import ReportEmbedding
from ai_matching.ai_models.model_manager import get_embedding_model

MODEL_NAME = 'gemini-embedding-2'

def report_text(report):
    return '\n'.join([
        f'Item: {report.item_name}',
        f'Item type: {report.item_type}',
        f'Description: {report.description}',
        f'Colour: {report.colour}',
        f'Brand: {report.brand}',
        f'Unique identifying marks: {report.unique_marks}',
    ])

def _save(report, modality, vector, photo=None, content=''):
    digest = hashlib.sha256(content.encode('utf-8')).hexdigest() if content else ''
    ReportEmbedding.objects.update_or_create(
        report=report, photo=photo, modality=modality, model_name=MODEL_NAME,
        defaults={'vector': vector, 'content_hash': digest}
    )

def generate_report_embeddings(report):
    model = get_embedding_model()
    text = report_text(report)
    _save(
        report,
        ReportEmbedding.Modality.TEXT,
        model.embed_text(text, report.pk),
        content=text,
    )
    generated = 1
    for photo in report.photos.all():
        if not photo.image:
            continue
        # Copy to a temporary file, so local and online storage both work.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / Path(photo.image.name).name
            with photo.image.open('rb') as source:
                path.write_bytes(source.read())
            vector = model.embed_image(str(path), report.pk)
        _save(report, ReportEmbedding.Modality.IMAGE, vector, photo=photo, content=photo.image.name)
        generated += 1
    return generated

def load_vectors(report):
    rows = report.embeddings.filter(model_name=MODEL_NAME)
    text = rows.filter(modality='text', photo__isnull=True).first()
    images = list(rows.filter(modality='image').values_list('vector', flat=True))
    return (text.vector if text else None), images
