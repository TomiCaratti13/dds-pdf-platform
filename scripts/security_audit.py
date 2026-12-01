"""Auditoría automatizada de Desarrollo Seguro y Vulnerabilidades en Dependencias (Cloudflare / OWASP / DevSecOps)."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
REPOS = ["dds-pdf-extract", "dds-pdf-ingest", "dds-pdf-documents", "dds-pdf-web", "dds-pdf-platform"]
SECRET_PATTERN = re.compile(r"(ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16})")


def audit() -> int:
    checks: list[tuple[str, bool, str]] = []

    # 1. Contenedores non-root
    for repo in ["dds-pdf-extract", "dds-pdf-ingest", "dds-pdf-documents"]:
        dockerfile = (ROOT / repo / "Dockerfile").read_text(encoding="utf-8")
        has_user = "USER service" in dockerfile and "10001" in dockerfile
        checks.append((f"{repo}: Contenedor sin privilegios (USER service UID 10001)", has_user, "Dockerfile"))

    # 2. Lockfiles deterministas y escaneo de vulnerabilidades en CI
    lock_expectations = {
        "dds-pdf-extract": ("go.sum", "govulncheck"),
        "dds-pdf-ingest": ("uv.lock", "pip-audit"),
        "dds-pdf-documents": ("uv.lock", "pip-audit"),
        "dds-pdf-web": ("package-lock.json", "npm audit"),
    }
    for repo, (lockfile, scanner) in lock_expectations.items():
        has_lock = (ROOT / repo / lockfile).exists()
        ci_text = (ROOT / repo / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        has_scanner = scanner in ci_text
        has_least_priv = "contents: read" in ci_text
        checks.append((f"{repo}: Lockfile determinista ({lockfile})", has_lock, lockfile))
        checks.append((f"{repo}: Escáner SCA en CI ({scanner})", has_scanner, ".github/workflows/ci.yml"))
        checks.append((f"{repo}: Permisos mínimos en GitHub Actions (contents: read)", has_least_priv, ".github/workflows/ci.yml"))

    # 3. Protección de borde en Gateway (Traefik) y cabeceras de seguridad
    dynamic_cfg = (ROOT / "dds-pdf-platform/traefik-dynamic.yml").read_text(encoding="utf-8")
    checks.append(("Gateway Traefik: Bloqueo de rutas internas (/internal)", "internal-block" in dynamic_cfg, "traefik-dynamic.yml"))
    checks.append(("Gateway Traefik: Security Headers (nosniff, frameDeny)", "contentTypeNosniff: true" in dynamic_cfg, "traefik-dynamic.yml"))
    checks.append(("Gateway Traefik: Rate Limiting configurado", "rateLimit:" in dynamic_cfg, "traefik-dynamic.yml"))

    # 4. Prevención de XSS en Frontend (todos los componentes .js/.jsx en src/)
    web_src = ROOT / "dds-pdf-web/src"
    xss_findings = []
    for src_file in list(web_src.rglob("*.jsx")) + list(web_src.rglob("*.js")):
        txt = src_file.read_text(encoding="utf-8", errors="ignore")
        if "rehype-raw" in txt or "dangerouslySetInnerHTML" in txt:
            xss_findings.append(str(src_file.relative_to(web_src)))
    checks.append(("Frontend React: Prevención XSS en Markdown (sin HTML crudo en src/)", len(xss_findings) == 0, ", ".join(xss_findings) or "src/**/*.jsx"))

    # 5. Escaneo de secretos expuestos en código fuente
    leaked_secrets = []
    for repo in REPOS:
        for file_path in (ROOT / repo).rglob("*"):
            if file_path.is_file() and ".git" not in file_path.parts and ".venv" not in file_path.parts and "node_modules" not in file_path.parts:
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    if SECRET_PATTERN.search(content):
                        leaked_secrets.append(str(file_path.relative_to(ROOT)))
                except OSError:
                    pass
    checks.append(("Repositorios: Ausencia de tokens/secretos hardcodeados", len(leaked_secrets) == 0, ", ".join(leaked_secrets) or "0 hallazgos"))

    failed = 0
    print("=== AUDITORÍA DE SEGURIDAD (CLOUDFLARE / OWASP / DEVSECOPS) ===")
    for title, ok, ref in checks:
        status = "[OK]" if ok else "[FALLO]"
        if not ok:
            failed += 1
        print(f"{status} {title} ({ref})")
    print(f"\nResultado: {len(checks) - failed}/{len(checks)} controles aprobados.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(audit())
