"""Carrega a biblioteca yt-dlp sempre na versão mais nova.

O app já vem com uma cópia do yt-dlp embutida, mas o YouTube muda toda hora.
Então, uma vez por dia, baixamos o pacote oficial (~3 MB, arquivo "yt-dlp"
das releases) pra pasta de dados e importamos ele por cima do embutido.
"""
from __future__ import annotations

import importlib.machinery
import os
import shutil
import sys
import time
from pathlib import Path

import requests

PASTA_DADOS = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "SpotiBaixa"
ZIP = PASTA_DADOS / "yt-dlp.zip"
VERSAO_TXT = PASTA_DADOS / "yt-dlp.versao"
CHECAGEM = PASTA_DADOS / "yt-dlp.checado"

_MODULOS = ("yt_dlp", "yt_dlp_ejs")


class _ZipPrimeiro:
    """Faz `import yt_dlp` vir do zip atualizado antes da cópia embutida."""

    def __init__(self, zip_path: Path):
        self.zip = str(zip_path)

    def find_spec(self, nome, caminho=None, alvo=None):
        if nome.split(".")[0] not in _MODULOS:
            return None
        return importlib.machinery.PathFinder.find_spec(nome, caminho if caminho else [self.zip])


def _versao_remota() -> str | None:
    r = requests.head("https://github.com/yt-dlp/yt-dlp/releases/latest",
                      allow_redirects=False, timeout=15)
    loc = r.headers.get("Location", "")
    return loc.rstrip("/").rsplit("/", 1)[-1] if "/tag/" in loc else None


def atualizar(log=print, forcar=False) -> None:
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    try:
        if not forcar and ZIP.exists() and CHECAGEM.exists() and \
                time.time() - CHECAGEM.stat().st_mtime < 20 * 3600:
            return
        remota = _versao_remota()
        local = VERSAO_TXT.read_text().strip() if VERSAO_TXT.exists() and ZIP.exists() else None
        if remota and remota != local:
            log(f"Atualizando yt-dlp para {remota}...")
            tmp = ZIP.with_suffix(".tmp")
            with requests.get("https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp",
                              stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    shutil.copyfileobj(r.raw, f)
            if tmp.stat().st_size < 1_000_000:
                raise RuntimeError("download incompleto")
            os.replace(tmp, ZIP)
            VERSAO_TXT.write_text(remota)
        CHECAGEM.touch()
    except Exception as e:  # noqa: BLE001  (sem internet etc.: segue com o que tem)
        log(f"Não deu pra checar atualização do yt-dlp ({e}). Usando a versão que já tenho.")


def carregar(log=print):
    """Importa e devolve o módulo yt_dlp (o mais novo disponível)."""
    if "yt_dlp" in sys.modules:
        return sys.modules["yt_dlp"]
    if ZIP.exists():
        sys.meta_path.insert(0, _ZipPrimeiro(ZIP))
        try:
            import yt_dlp  # noqa: F401
            return sys.modules["yt_dlp"]
        except Exception as e:  # noqa: BLE001  zip corrompido: volta pro embutido
            log(f"yt-dlp baixado deu erro ({e}); usando o embutido.")
            sys.meta_path[:] = [m for m in sys.meta_path if not isinstance(m, _ZipPrimeiro)]
            for k in [k for k in sys.modules if k.split(".")[0] in _MODULOS]:
                del sys.modules[k]
            ZIP.unlink(missing_ok=True)
    import yt_dlp  # noqa: F401
    return sys.modules["yt_dlp"]
