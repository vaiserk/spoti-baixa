"""Carrega a biblioteca yt-dlp sempre na versão mais nova.

O app já vem com uma cópia do yt-dlp embutida, mas o YouTube muda toda hora.
Uma vez por dia (em segundo plano) baixamos o pacote oficial (~3 MB), extraímos
numa pasta por versão já compilada (.pyc) e, na próxima abertura, importamos
ela por cima do embutido — só se for mais nova que o embutido.
"""
from __future__ import annotations

import compileall
import importlib.machinery
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

PASTA_DADOS = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "SpotiBaixa"
VERSOES = PASTA_DADOS / "yt-dlp"            # yt-dlp/<versão>/yt_dlp/...
ATUAL = PASTA_DADOS / "yt-dlp.atual"        # versão baixada em uso
CHECAGEM = PASTA_DADOS / "yt-dlp.checado"
URL_ULTIMA = "https://github.com/yt-dlp/yt-dlp/releases/latest"

_MODULOS = ("yt_dlp", "yt_dlp_ejs")

try:
    from versao import YTDLP_EMBUTIDO       # gravado no build
except Exception:  # noqa: BLE001
    YTDLP_EMBUTIDO = ""


def _v(txt: str | None) -> tuple:
    try:
        return tuple(int(p) for p in (txt or "").split("."))
    except ValueError:
        return ()


def _baixada() -> tuple[str, Path] | None:
    try:
        v = ATUAL.read_text().strip()
    except OSError:
        return None
    p = VERSOES / v
    return (v, p) if (p / "yt_dlp" / "__init__.py").exists() else None


class _PastaPrimeiro:
    """Faz `import yt_dlp` vir da pasta baixada antes da cópia embutida."""

    def __init__(self, pasta: Path):
        self.pasta = str(pasta)

    def find_spec(self, nome, caminho=None, alvo=None):
        if nome.split(".")[0] not in _MODULOS:
            return None
        return importlib.machinery.PathFinder.find_spec(nome, caminho if caminho else [self.pasta])


def atualizar(log=print, forcar=False) -> None:
    """Pode rodar em segundo plano com o yt-dlp já importado: nunca mexe na pasta em uso."""
    import requests
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    try:
        if not forcar and CHECAGEM.exists() and time.time() - CHECAGEM.stat().st_mtime < 20 * 3600:
            return
        with requests.Session() as s:
            r = s.head(URL_ULTIMA, allow_redirects=False, timeout=(5, 10))
            loc = r.headers.get("Location", "")
            remota = loc.rstrip("/").rsplit("/", 1)[-1] if "/tag/" in loc else None
            b = _baixada()
            tenho = max(_v(b[0]) if b else (), _v(YTDLP_EMBUTIDO))
            if remota and (forcar or _v(remota) > tenho):
                log(f"Atualizando yt-dlp para {remota} (vale na próxima abertura)...")
                VERSOES.mkdir(parents=True, exist_ok=True)
                tmpzip = VERSOES / f"{remota}.zip.tmp"
                with s.get(URL_ULTIMA + "/download/yt-dlp", stream=True, timeout=(10, 30)) as g:
                    g.raise_for_status()
                    with open(tmpzip, "wb") as f:
                        shutil.copyfileobj(g.raw, f, 1 << 20)
                if tmpzip.stat().st_size < 1_000_000:
                    raise RuntimeError("download incompleto")
                tmpdir = VERSOES / f"{remota}.tmp"
                shutil.rmtree(tmpdir, ignore_errors=True)
                with zipfile.ZipFile(tmpzip) as z:
                    z.extractall(tmpdir, [n for n in z.namelist() if n.split("/")[0] in _MODULOS])
                tmpzip.unlink(missing_ok=True)
                # PyInstaller desliga a gravação de .pyc; compila uma vez aqui pra importar rápido
                compileall.compile_dir(str(tmpdir), quiet=1, workers=1)
                destino = VERSOES / remota
                shutil.rmtree(destino, ignore_errors=True)
                os.replace(tmpdir, destino)
                ATUAL.write_text(remota)
        CHECAGEM.touch()
    except Exception as e:  # noqa: BLE001  (sem internet etc.: segue com o que tem)
        log(f"Não deu pra checar atualização do yt-dlp ({e}). Usando a versão que já tenho.")


def limpar_antigas() -> None:
    """Apaga versões baixadas que não são a atual nem a carregada agora."""
    b = _baixada()
    em_uso = {b[0]} if b else set()
    m = sys.modules.get("yt_dlp")
    if m and getattr(m, "__file__", None):
        em_uso.add(Path(m.__file__).parent.parent.name)
    for p in VERSOES.glob("*") if VERSOES.exists() else []:
        if p.name not in em_uso:
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    (PASTA_DADOS / "yt-dlp.zip").unlink(missing_ok=True)       # formato antigo
    (PASTA_DADOS / "yt-dlp.versao").unlink(missing_ok=True)


def carregar(log=print):
    """Importa e devolve o módulo yt_dlp (o mais novo disponível)."""
    if "yt_dlp" in sys.modules:
        return sys.modules["yt_dlp"]
    b = _baixada()
    if b and _v(b[0]) > _v(YTDLP_EMBUTIDO):
        sys.meta_path.insert(0, _PastaPrimeiro(b[1]))
        try:
            import yt_dlp  # noqa: F401
            return sys.modules["yt_dlp"]
        except Exception as e:  # noqa: BLE001  pasta estragada: volta pro embutido
            log(f"yt-dlp baixado deu erro ({e}); usando o embutido.")
            sys.meta_path[:] = [m for m in sys.meta_path if not isinstance(m, _PastaPrimeiro)]
            for k in [k for k in sys.modules if k.split(".")[0] in _MODULOS]:
                del sys.modules[k]
            ATUAL.unlink(missing_ok=True)
    import yt_dlp  # noqa: F401
    return sys.modules["yt_dlp"]
