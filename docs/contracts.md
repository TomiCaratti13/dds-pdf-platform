# Contratos v1

## Gateway (Traefik) y Service Discovery (Consul)
- **Gateway público (`:8080`):** Traefik enruta `/extract` a `extract`, `POST/PUT /documents/*` a `ingest`, `GET/DELETE /documents/*` a `documents` y `/` a `web`.
- **Bloqueo interno:** Cualquier solicitud externa a `/internal/*` es interceptada por el router `internal-block` de Traefik y devuelve `404`.
- **Service Discovery (`:8500`):** Consul registra `dds-pdf-extract`, `dds-pdf-ingest`, `dds-pdf-documents`, `dds-pdf-web` (HTTP) y `dds-pdf-mongo` (TCP `:27017`) con chequeos periódicos; su estado se expone en `/health/consul`.

## Extract (stateless)
`POST /extract`: `application/pdf`, `application/octet-stream` o `multipart/form-data` con un único campo `file`. Máximo inicial 12 MiB.
Respuesta 200:
```json
{
  "content": "## Página 1\n\nTexto",
  "page_count": 1,
  "text": "Texto",
  "has_images": false,
  "image_count": 0
}
```
- `content` es Markdown básico por página (si una página sólo contiene imágenes sin capa de texto, incluye un aviso explícito sin OCR); `text` preserva el texto plano para el CRUD de etapa 1.
- Cabeceras de resiliencia y seguridad: `X-Cache: HIT|MISS`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`.
- Códigos de error: `400` (PDF inválido/cifrado), `413` (excede límite), `415` (Content-Type inválido), `429` (Rate Limit excedido, incluye `Retry-After: 1`), `503` (Bulkhead saturado, incluye `Retry-After: 1`).

## Ingest (stateless — Orquestador SAGA)
`POST /documents/upload` y `PUT /documents/{doc_id}`: recibe un PDF en `file` (máx. 5 MiB) 100% en memoria.
- Coordina la SAGA (`extract_pdf` → `persist_document`) con compensación automática (`DELETE /documents/{id}`) si falla un paso posterior al alta.
- Aplica **Cache** por SHA-256 (`X-Extract-Cache: HIT|MISS`), **Retry** con backoff exponencial hacia `extract` (`X-Retries`), **Circuit Breaker** hacia `extract` y `documents` (`X-Circuit-State: OPEN` en fallo rápido `503`), **Rate Limit** (`429`) y **Bulkhead** (`503`).
- Timeout de dependencia `504`, dependencia caída/contrato inválido `502`, duplicado `409`.

## Documents (stateless sobre Backing Service MongoDB 7)
- `GET /documents/?q=&offset=&limit=`, `GET /documents/{doc_id}` y `DELETE /documents/{doc_id}` públicos a través de Traefik.
- `POST /internal/documents` y `PUT /internal/documents/{doc_id}` accesibles únicamente en la red interna de contenedores.
- Entrada JSON: `filename`, `text` (plano), `checksum` SHA-256 hex, `size` en bytes.
- Respuesta: agrega `id` UUID, `created_at` y `updated_at` (sin exponer el `_id` interno de MongoDB).
- Garantía de unicidad: índices únicos nativos en MongoDB sobre `id` y `checksum` → Duplicado `409`, ausente `404`, MongoDB no disponible `503` con `Retry-After: 1`.
