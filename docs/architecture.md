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
  DOC --> DB[(MongoDB 7 / Volumen mongo_data)]
```

## 1. Refactorización del Monolito a Microservicios
- **Separación por capacidades (Decompose by Business Capability / Single Responsibility):**
  - `dds-pdf-web`: Interfaz SPA React + Vite (Biblioteca con buscador + Laboratorio Markdown con vista comparativa Texto vs. Markdown y descarga `.md`).
  - `dds-pdf-ingest`: Recepción multipart acotada en RAM, propagación de `X-Correlation-ID` y **Orquestador SAGA** sin estado.
  - `dds-pdf-extract`: Procesamiento CPU-bound en Go 1.25 + MuPDF (`go-fitz`), *stateless*, escalable horizontalmente hasta **5 réplicas** (`1.0 CPU`, `512 MiB` RAM).
  - `dds-pdf-documents`: Microservicio *stateless* de persistencia documental (Database per Service) conectado vía `pymongo` a **MongoDB 7** (`mongo:7` como *Backing Service*, Factor IV de 12-Factor) con índices únicos nativos en `id` y `checksum` SHA-256, búsqueda `$regex` (`?q=`) y paginación en motor (`?offset=&limit=`).
- **Proxy Inverso y API Gateway (Traefik):**
  - Configurado en `traefik.yml` (`watch: true` Hot Reload) y `traefik-dynamic.yml`.
  - Unifica el origen (`:8080`), enruta por verbo y path (`POST/PUT /documents/*` → `ingest`, `GET/DELETE /documents/*` → `documents`, `POST /extract` → `extract`), bloquea rutas internas (`/internal/*` → `404`), ejecuta `healthCheck` cada 10 s, inyecta cabeceras de seguridad y aplica middlewares de `rateLimit` y `retry`.
- **Service Discovery (HashiCorp Consul):**
  - Catálogo y registro de servicios (`consul/services.json` en `:8500`) con *Health Checks* activos cada 10 segundos hacia `/health` de `extract`, `ingest`, `documents`, `web` y chequeo TCP hacia `mongo:27017`.

## 2. Patrones de Resiliencia Fundamentales
1. **SAGA con Orquestador (`SagaOrchestrator` en `ingest`):**
   - `ingest` coordina la secuencia de pasos (`extract_pdf` → `persist_document`) y registra acciones compensatorias (`compensate_persist`: `DELETE /documents/{id}`). Si un paso posterior de la transacción falla tras haber creado el registro en MongoDB, el orquestador ejecuta las compensaciones en orden inverso (LIFO) y reporta `X-Saga-Status`.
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
- **ADR-01 — Descomposición en 4 servicios + Gateway + MongoDB Backing Service:** Se separó `extract` (intensivo en CPU, stateless, escalable a 5 réplicas) de `documents` (API JSON sobre MongoDB 7, Database per Service) e `ingest` (orquestador SAGA en memoria) para escalar cada capa de forma independiente.
- **ADR-02 — Migración de TinyDB (Etapa 1) a MongoDB 7 (Etapa 2):** En Etapa 1 TinyDB + `filelock` cumplía KISS/YAGNI para un monolito local, pero limitaba `documents` a 1 réplica y cargaba el JSON completo a RAM. En Etapa 2 se migró `DocumentRepository` a **MongoDB 7 (`pymongo`)** con índices únicos nativos en `id` y `checksum`, búsqueda `$regex` y paginación en motor, convirtiendo `documents` en *stateless* (Factor IV y VI) sin alterar un solo endpoint ni el código de `ingest`, `extract` o `web`.
- **ADR-03 — Go + MuPDF (`go-fitz`) para extracción:** Reemplaza `pypdf` en el camino crítico por un motor C compilado que parsea en memoria (`fitz.NewFromMemory`) con `GOMAXPROCS=1` ajustado a `1.0 CPU` por contenedor.
- **ADR-04 — Admisión antes de leer el body y Cache SHA-256:** El semáforo `MAX_INFLIGHT` se adquiere antes de cargar el stream HTTP en RAM para evitar OOM bajo cargas abiertas (Vegeta 50 req/s), y el caché LRU por SHA-256 evita recalcular extracciones idénticas.
- **ADR-05 — Traefik + Consul:** Traefik centraliza el ruteo, bloqueo de `/internal/*`, Rate Limit, Health Checks y Security Headers, mientras Consul mantiene el catálogo de descubrimiento y monitoreo activo de salud de todos los servicios y de MongoDB.

## 5. Matriz de Trazabilidad (Consigna y Tablero → Código y Pruebas)

| Requisito / Tarea del Tablero | Responsable | Implementación | Prueba / Verificación |
| :--- | :---: | :--- | :--- |
| Contratos v1, Traefik, Consul, MongoDB y Smoke E2E (`F1`) | Tomás | `traefik-dynamic.yml`, `consul/services.json`, `docker-compose.yml`, `docs/contracts.md` | `tests/smoke.py` |
| Extracción Go/MuPDF, Markdown, imágenes, Cache y Rate Limit (`extract #1 y #2`) | Tomás | `internal/pdf/extract.go`, `internal/server/server.go`, `resilience.go` | `extract_test.go`, `server_test.go` |
| Orquestador SAGA, compensación, Retry, Circuit Breaker y Correlation ID (`ingest #1`) | Tomás | `app/main.py`, `app/services/resilience.py` | `dds-pdf-ingest/tests/test_api.py` (9 tests) |
| Persistencia MongoDB, índice único SHA-256, búsqueda `?q=` y paginación (`documents #1 y #2`) | Felipe / Tomás | `dds-pdf-documents/app/main.py`, `document_repo.py` (`pymongo`) | `dds-pdf-documents/tests/test_api.py` (5 tests) |
| UI React accesible, buscador, comparador Texto vs. Markdown y descarga `.md` (`web #1 y #2`) | Felipe / Tomás | `dds-pdf-web/src/App.jsx`, `src/components/*` | `tests/smoke.py`, build Vite |
| Validador de dataset y entorno de benchmark (`platform #5`) | Tomás | `scripts/benchmark_runner.py`, `tests/stress/` | `benchmark_runner.py` |
| Desarrollo Seguro y vulnerabilidades en dependencias (Cloudflare Security Skill) | Ambos | `.agent/skills/cloudflare-security-audit/SKILL.md`, `ci.yml` | `scripts/security_audit.py` (20/20 OK) |
