# Arquitectura de Microservicios, ADRs y Matriz de Trazabilidad

```mermaid
flowchart LR
  UI[React + Vite / PDF Lab] --> GW[Traefik API Gateway]
  GW <-->|Service Discovery & Health| SD[(HashiCorp Consul)]
  GW -->|POST y PUT /documents/*| ING[Ingest / Orquestador SAGA]
  GW -->|GET y DELETE /documents/*| DOC[Documents / FastAPI]
  GW -->|POST /extract| EXT[Extract / Go + MuPDF x5]
  ING -->|CB + Retry + Cache| EXT
  ING -->|CB + JSON y SHA-256| DOC
  DOC --> DB[(TinyDB / Volumen Local)]
```

## 1. Refactorización del Monolito a Microservicios
- **Separación por capacidades (Decompose by Business Capability / Single Responsibility):**
  - `dds-pdf-web`: Interfaz SPA React + Vite (Biblioteca con buscador + Laboratorio Markdown con vista comparativa Texto vs. Markdown y descarga `.md`).
  - `dds-pdf-ingest`: Recepción multipart acotada en RAM, propagación de `X-Correlation-ID` y **Orquestador SAGA** sin estado.
  - `dds-pdf-extract`: Procesamiento CPU-bound en Go 1.25 + MuPDF (`go-fitz`), *stateless*, escalable horizontalmente hasta **5 réplicas** (`1.0 CPU`, `512 MiB` RAM).
  - `dds-pdf-documents`: Persistencia documental (Database per Service) sobre TinyDB + `filelock` con índice lógico de unicidad por checksum SHA-256 (`1 réplica` con volumen persistente), búsqueda (`?q=`) y paginación (`?offset=&limit=`).
- **Proxy Inverso y API Gateway (Traefik):**
  - Configurado en `traefik.yml` y `traefik-dynamic.yml`.
  - Unifica el origen (`:8080`), enruta por verbo y path (`POST/PUT /documents/*` → `ingest`, `GET/DELETE /documents/*` → `documents`, `POST /extract` → `extract`), bloquea rutas internas (`/internal/*` → `404`), inyecta cabeceras de seguridad y aplica middlewares de `rateLimit` y `retry`.
- **Service Discovery (HashiCorp Consul):**
  - Catálogo y registro de servicios (`consul/services.json` en `:8500`) con *Health Checks* HTTP activos cada 10 segundos hacia `/health` de `extract`, `ingest`, `documents` y `web`.

## 2. Patrones de Resiliencia Fundamentales
1. **SAGA con Orquestador (`SagaOrchestrator` en `ingest`):**
   - `ingest` coordina la secuencia de pasos (`extract_pdf` → `persist_document`) y registra acciones compensatorias (`compensate_persist`: `DELETE /documents/{id}`). Si un paso posterior de la transacción falla tras haber creado el registro, el orquestador ejecuta las compensaciones en orden inverso (LIFO) y reporta `X-Saga-Status`.
2. **Retry con Exponential Backoff (`retry_async` en `ingest` y middleware en Traefik):**
   - Reintenta automáticamente llamadas idempotentes a `POST /extract` ante fallos transitorios (`502`, `503`, `504` o errores de transporte/timeout), sin reintentar errores de validación del cliente (`400`, `413`).
3. **Circuit Breaker (`CircuitBreaker` en `ingest`):**
   - Máquina de estados (`CLOSED` → `OPEN` → `HALF_OPEN`) independiente para `extract` y `documents`. Tras alcanzar `CB_FAILURE_THRESHOLD` fallos consecutivos de servidor/red, abre el circuito y responde *Fail-Fast* (`503` con `X-Circuit-State: OPEN`) durante `CB_RECOVERY_TIMEOUT` segundos antes de probar una solicitud en `HALF_OPEN`.
4. **Rate Limit y Bulkhead (`TokenBucket` + Semáforo `MAX_INFLIGHT`):**
   - **Rate Limit:** Algoritmo *Token Bucket* en Traefik, `ingest` y `extract` que limita la tasa de peticiones por segundo y devuelve `429 Too Many Requests` (`Retry-After: 1`).
   - **Bulkhead / Backpressure:** Semáforo no bloqueante (`MAX_INFLIGHT`) antes de leer el cuerpo del PDF; rechaza excesos de concurrencia con `503 Service Unavailable`.
5. **Cache en Memoria (`ResultCache` en `extract` y `LRUTTLCache` en `ingest`):**
   - Caché LRU con TTL indexado por el hash **SHA-256** de los bytes del PDF (`X-Cache: HIT/MISS`). Evita re-ejecutar CGO/MuPDF y transferencias de red cuando se procesan documentos repetidos.

## 3. ¿Qué pasa si el PDF tiene imágenes?
1. **PDF mixto (texto + imágenes embebidas):** MuPDF (`doc.Text(i)`) extrae sólo la capa de texto sin decodificar ni rasterizar mapas de bits en RAM, manteniendo el consumo bajo `512 MiB`. `countPDFImages` contabiliza los objetos `/Subtype /Image` y devuelve `"has_images": true` e `"image_count": N`.
2. **PDF escaneado (sólo imágenes, sin capa de texto):** Sin OCR, `text` devuelve `""` (preservando el contrato de Etapa 1) y el Markdown (`content`) informa en cada página: `> *[Imagen embebida detectada sin capa de texto (sin OCR)]*`.
3. **Seguridad ante Image Bombs:** Al no descomprimir streams de píxeles en buffers RGBA, el servicio es inmune a bombas de descompresión de imagen.

## 4. Architecture Decision Records (ADRs)
- **ADR-01 — Descomposición en 4 servicios + Gateway:** Se separó `extract` (intensivo en CPU, stateless, escalable a 5 réplicas) de `documents` (estado local TinyDB, 1 réplica con `filelock`) e `ingest` (orquestador SAGA en memoria) para escalar el cuello de botella sin corromper el archivo JSON.
- **ADR-02 — Go + MuPDF (`go-fitz`) para extracción:** Reemplaza `pypdf` en el camino crítico por un motor C compilado que parsea en memoria (`fitz.NewFromMemory`) con `GOMAXPROCS=1` ajustado a `1.0 CPU` por contenedor.
- **ADR-03 — Admisión antes de leer el body y Cache SHA-256:** El semáforo `MAX_INFLIGHT` se adquiere antes de cargar el stream HTTP en RAM para evitar OOM bajo cargas abiertas (Vegeta 50 req/s), y el caché LRU por SHA-256 evita recalcular extracciones idénticas.
- **ADR-04 — Traefik + Consul:** Traefik centraliza el ruteo, bloqueo de `/internal/*`, Rate Limit y Security Headers, mientras Consul mantiene el catálogo de descubrimiento y monitoreo activo de salud (`/health`).

## 5. Matriz de Trazabilidad (Consigna y Tablero → Código y Pruebas)

| Requisito / Tarea del Tablero | Responsable | Implementación | Prueba / Verificación |
| :--- | :---: | :--- | :--- |
| Contratos v1, Traefik, Consul y Smoke E2E (`F1`) | Tomás | `traefik-dynamic.yml`, `consul/services.json`, `docs/contracts.md` | `tests/smoke.py` |
| Extracción Go/MuPDF, Markdown, imágenes, Cache y Rate Limit (`extract #1 y #2`) | Tomás | `internal/pdf/extract.go`, `internal/server/server.go`, `resilience.go` | `extract_test.go`, `server_test.go` |
| Orquestador SAGA, compensación, Retry, Circuit Breaker y Correlation ID (`ingest #1`) | Tomás | `app/main.py`, `app/services/resilience.py` | `dds-pdf-ingest/tests/test_api.py` (9 tests) |
| Persistencia TinyDB, concurrencia, búsqueda `?q=` y paginación (`documents #1 y #2`) | Felipe | `dds-pdf-documents/app/main.py`, `document_repo.py` | `dds-pdf-documents/tests/test_api.py` (5 tests) |
| UI React accesible, buscador, comparador Texto vs. Markdown y descarga `.md` (`web #1 y #2`) | Felipe | `dds-pdf-web/src/main.jsx`, `src/style.css` | `tests/smoke.py`, build Vite |
| Validador de dataset y entorno de benchmark (`platform #5`) | Tomás | `scripts/benchmark_runner.py`, `tests/stress/` | `benchmark_runner.py` |
| Desarrollo Seguro y vulnerabilidades en dependencias (Cloudflare Security Skill) | Ambos | `.agent/skills/cloudflare-security-audit/SKILL.md`, `ci.yml` | `scripts/security_audit.py` (20/20 OK) |
