"""Smoke HTTP integrado. Verifica Traefik, Consul, Cache, SAGA, imágenes embebidas, CRUD y seguridad."""
from io import BytesIO
import hashlib
import os
from time import monotonic, sleep
from uuid import uuid4

import httpx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def pdf(text: str, with_image_marker: bool = False) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    stream = DecodedStreamObject()
    stream.set_data(f'BT /F1 12 Tf 10 250 Td ({text}) Tj ET'.encode('ascii'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    raw = output.getvalue()
    if with_image_marker:
        raw += b"\n% /Type /XObject /Subtype /Image\n"
    return raw


def run():
    original = pdf('Original ' + uuid4().hex)
    replacement = pdf('Updated ' + uuid4().hex, with_image_marker=True)
    with httpx.Client(base_url=os.getenv('BASE_URL', 'http://localhost:8080'), timeout=30, trust_env=False) as client:
        deadline = monotonic() + 90
        while monotonic() < deadline:
            try:
                if all(client.get('/health/' + service).status_code == 200 for service in ['ingest', 'extract', 'documents', 'consul']):
                    break
            except httpx.TransportError:
                pass
            sleep(1)
        else:
            raise RuntimeError('Los servicios no están disponibles')

        front = client.get('/')
        assert front.status_code == 200
        assert front.headers.get('X-Content-Type-Options') == 'nosniff'
        assert client.post('/internal/documents', json={}).status_code == 404

        # Primera extracción (MISS) y segunda idéntica (HIT en caché de extract)
        extracted = client.post('/extract', content=original, headers={'Content-Type': 'application/pdf'})
        assert extracted.status_code == 200, extracted.text
        assert extracted.json()['page_count'] == 1
        assert '## Página 1' in extracted.json()['content']
        assert 'Original ' in extracted.json()['text']
        assert extracted.json().get('has_images') is False

        cached_extract = client.post('/extract', content=original, headers={'Content-Type': 'application/pdf'})
        assert cached_extract.status_code == 200
        assert cached_extract.headers.get('X-Cache') == 'HIT'

        # Extracción con imagen embebida detectada
        img_extract = client.post('/extract', content=replacement, headers={'Content-Type': 'application/pdf'})
        assert img_extract.status_code == 200
        assert img_extract.json().get('has_images') is True
        assert img_extract.json().get('image_count') == 1

        multipart = client.post('/extract', files={'file': ('a.pdf', original)})
        assert multipart.status_code == 200, multipart.text

        response = client.post('/documents/upload', files={'file': ('demo.pdf', original)})
        assert response.status_code == 201, response.text
        assert response.headers.get('X-Saga-Status') == 'COMPLETED'
        created = response.json()
        doc_id = created['id']
        try:
            assert created['checksum'] == hashlib.sha256(original).hexdigest()
            assert created['text'] == extracted.json()['text']
            assert client.get('/documents/' + doc_id).status_code == 200
            assert any(doc['id'] == doc_id for doc in client.get('/documents/').json())
            assert client.post('/documents/upload', files={'file': ('other.pdf', original)}).status_code == 409
            updated = client.put('/documents/' + doc_id, files={'file': ('new.pdf', replacement)})
            assert updated.status_code == 200, updated.text
            assert updated.json()['created_at'] == created['created_at']
            assert 'Updated ' in updated.json()['text']
            assert client.post('/documents/upload', files={'file': ('bad.pdf', b'bad')}).status_code == 400
            assert client.post('/documents/upload', files={'file': ('large.pdf', b'%PDF-' + b'x' * (5*1024*1024))}).status_code == 413
        finally:
            assert client.delete('/documents/' + doc_id).status_code == 204
        assert client.get('/documents/' + doc_id).status_code == 404
    print('Smoke integrado aprobado: Traefik, Consul, Cache, SAGA, detección de imágenes, CRUD, seguridad y rutas internas.')


if __name__ == '__main__':
    run()
