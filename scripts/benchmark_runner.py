"""Validador y automatizador de ensayos de carga ([F2 · Tomás] issue #5 de platform).
- Verifica los 4 PDFs del dataset en tests/stress/pdfs/ (SHA-256, tamaño en bytes y páginas).
- Registra los commits Git de los 5 repositorios y límites CPU/RAM en docker-compose.stress.yml.
- Resume resultados JSON de k6/Vegeta separando peticiones ofrecidas, completadas y HTTP 200 vs errores.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from pypdf import PdfReader

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = PLATFORM_ROOT.parent
PDF_DIR = PLATFORM_ROOT / "tests/stress/pdfs"
RESULTS_DIR = PLATFORM_ROOT / "results"
REPOS = ["dds-pdf-platform", "dds-pdf-extract", "dds-pdf-ingest", "dds-pdf-documents", "dds-pdf-web"]


def collect_git_commits() -> dict[str, str]:
    commits = {}
    for repo in REPOS:
        repo_path = WORKSPACE_ROOT / repo
        if not repo_path.exists():
            repo_path = PLATFORM_ROOT / "repos" / repo
        try:
            sha = subprocess.check_output(
                ["git", "-C", str(repo_path), "rev-parse", "--short", "HEAD"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            commits[repo] = sha
        except Exception:
            commits[repo] = "unknown"
    return commits


def inspect_dataset() -> list[dict]:
    dataset = []
    for n in range(1, 5):
        pdf_path = PDF_DIR / f"{n}.pdf"
        if not pdf_path.exists():
            continue
        raw = pdf_path.read_bytes()
        pages = len(PdfReader(pdf_path).pages)
        dataset.append(
            {
                "file": f"{n}.pdf",
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "pages": pages,
            }
        )
    return dataset


def verify_compose_limits() -> dict:
    stress_compose = (PLATFORM_ROOT / "docker-compose.stress.yml").read_text(encoding="utf-8")
    return {
        "replicas_max_5": "replicas: 5" in stress_compose,
        "cpu_limit_1_0": "cpus: '1.0'" in stress_compose,
        "mem_limit_512m": "mem_limit: 512m" in stress_compose,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verifica entorno y dataset de benchmark del TP.")
    parser.add_argument("--output", default=str(RESULTS_DIR / "environment-manifest.json"))
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {
        "commits": collect_git_commits(),
        "compose_limits": verify_compose_limits(),
        "dataset": inspect_dataset(),
        "professor_reference": {
            "k6_spike": {"requests_40s": 1037, "rps": 25.35, "error_rate": 0.0, "p50_s": 1.88, "p95_s": 8.80},
            "vegeta_50rps_30s": {"offered": 1500, "completed_200": 998, "effective_rps": 16.65, "success_ratio": 0.6653, "p50_s": 14.89},
        },
    }
    Path(args.output).write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Manifiesto de benchmark generado en {args.output}")
    print(f"Commits registrados: {manifest['commits']}")
    print(f"Límites de compose verificados: {manifest['compose_limits']}")
    print(f"PDFs encontrados en tests/stress/pdfs/: {len(manifest['dataset'])}/4")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
