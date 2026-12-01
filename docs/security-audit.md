# Desarrollo Seguro y Auditoría de Vulnerabilidades (Cloudflare / OWASP)

Este documento resume las prácticas de **Desarrollo Seguro** y gestión de **Vulnerabilidades en Dependencias** implementadas en **PDF Lab**, auditables automáticamente con `scripts/security_audit.py` y la skill `.agent/skills/cloudflare-security-audit/SKILL.md`.

## 1. Principios y Buenas Prácticas de Desarrollo Seguro

| Principio | Implementación en PDF Lab | Archivos de referencia |
| :--- | :--- | :--- |
| **Defensa en Profundidad y Zero Trust en Gateway** | Traefik bloquea `/internal/*` hacia el exterior (`404`), oculta la topología interna y expone un único puerto público (`:8080`). | `traefik-dynamic.yml` |
| **Mínimo Privilegio en Contenedores** | Los contenedores de `extract`, `ingest` y `documents` compilan dependencias y luego ejecutan el proceso bajo el usuario sin privilegios `USER service` (UID `10001`). | `Dockerfile` en cada servicio |
| **Mínimo Privilegio en CI/CD** | Todos los workflows de GitHub Actions restringen el token con `permissions: contents: read`. | `.github/workflows/ci.yml` |
| **Prevención de DoS por Memoria / Disco** | Recepción multipart acotada en streaming (`BytesIO` / `http.MaxBytesReader` + `io.LimitReader`), sin archivos temporales en disco (`SpooledTemporaryFile` evitado), `MaxHeaderBytes: 8192`, Rate Limit (`429`) y semáforo Bulkhead (`503`). | `upload_service.py`, `server.go` |
| **Seguridad ante PDFs con Imágenes (Image Bombs)** | `extract` extrae sólo la capa de texto (`doc.Text`) y cuenta etiquetas `/Subtype /Image` sin decodificar ni rasterizar mapas de bits en RAM. | `internal/pdf/extract.go` |
| **Prevención de XSS y MIME Sniffing** | Cabeceras `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` en Gateway y servicios; `react-markdown` escapa HTML crudo por defecto. | `traefik-dynamic.yml`, `src/main.jsx` |
| **Gestión Segura de Configuración (12-Factor)** | Cero secretos hardcodeados en el código fuente; validación estricta de tipos y rangos con `pydantic-settings` y variables de entorno. | `app/core/config.py`, `main.go` |

## 2. Gestión de Vulnerabilidades en Dependencias (SCA)

1. **Fijación determinista (Pinning & Lockfiles):**
   - **Go (`dds-pdf-extract`):** `go.mod` y `go.sum` verificados criptográficamente durante `go mod download`.
   - **Python (`dds-pdf-ingest`, `dds-pdf-documents`, `dds-pdf-platform`):** `uv.lock` instalado con `uv sync --locked --no-dev`.
   - **Frontend (`dds-pdf-web`):** `package-lock.json` instalado con `npm ci`.
2. **Escaneo Automatizado en Integración Continua (`.github/workflows/ci.yml`):**
   - **Go:** `go run golang.org/x/vuln/cmd/govulncheck@latest ./...` analiza el grafo de llamadas real frente a la base de vulnerabilidades de Go.
   - **Python:** `uvx pip-audit` contrasta los paquetes de `uv.lock` contra PyPA Advisory Database / OSV.
   - **Node.js:** `npm audit --omit=dev --audit-level=high` verifica las dependencias de producción del bundle React.
3. **Verificación Local:**
   - Ejecutar `python scripts/security_audit.py` valida en segundos los 20 controles de seguridad estáticos y de configuración en los 5 repositorios.
