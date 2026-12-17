"""Motor: acha cada música no YouTube, baixa em paralelo e organiza a pasta."""
from __future__ import annotations

import os
import re
import shutil
import sys
import threading
import time
import unicodedata
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import requests

from . import motor_ytdlp
from .spotify import Colecao, Faixa, capa_da_faixa, sessao, UA

# ----------------------------------------------------------------- caminhos
if getattr(sys, "frozen", False):
    BASE = Path(sys.executable).parent
else:
    BASE = Path(__file__).resolve().parent.parent
BIN = BASE / "bin"


def _exe(nome: str) -> Path:
    return BIN / (nome + (".exe" if os.name == "nt" else ""))


def _js_runtimes() -> dict:
    rt = {"deno": {}, "node": {}}
    qjs = _exe("qjs")
    if qjs.exists():
        rt["quickjs"] = {"path": str(qjs)}
    return rt


def _ffmpeg() -> str | None:
    if _exe("ffmpeg").exists():
        return str(BIN)
    return None  # sem o embutido: o yt-dlp procura no PATH


# 1ª tentativa: cliente "visionos" não exige o desafio JS do player (no QuickJS custa
# muitos segundos de CPU por vídeo) e pula manifestos HLS/DASH que não usamos.
_ARGS_RAPIDO = {"youtube": {"player_client": ["visionos"], "skip": ["hls", "dash", "translated_subs"]}}
# busca direto na API, sem baixar a home do YouTube (~0,5-1 MB) a cada pesquisa
_ARGS_BUSCA = {"youtubetab": {"skip": ["webpage"]}}


# ----------------------------------------------------------------- texto
_INVALIDO = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def nome_arquivo(txt: str, limite: int = 120) -> str:
    txt = _INVALIDO.sub("", txt).replace("\t", " ")
    txt = re.sub(r"\s+", " ", txt).strip().rstrip(". ")
    if txt.upper() in {"CON", "PRN", "AUX", "NUL"} or not txt:
        txt = f"_{txt}"
    return txt[:limite].rstrip(". ")


def _norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " " + re.sub(r"[^a-z0-9]+", " ", s).strip() + " "


_RUINS = ["live", "ao vivo", "en vivo", "cover", "karaoke", "remix", "8d", "slowed", "sped up",
          "speed up", "reverb", "nightcore", "instrumental", "acustico", "acoustic", "reaction",
          "react", "tutorial", "como tocar", "playback", "1 hour", "1 hora", "loop", "bass boosted",
          "letra e cifra", "mashup", "versao", "piano"]


def _titulo_base(t: str) -> str:
    # tira "(feat. X)", "- Remastered 2011", "- Ao Vivo" só pra comparar palavras
    t = re.sub(r"\((feat|ft|with)[^)]*\)", " ", t, flags=re.I)
    t = re.sub(r"\s-\s.*(remaster|version|vers[aã]o|mono|stereo|edit).*$", " ", t, flags=re.I)
    return t


def pontuar(f: Faixa, ent: dict) -> float:
    titulo = _norm(ent.get("title"))
    canal = _norm(ent.get("channel") or ent.get("uploader"))
    alvo = _norm(f.titulo)
    palavras = [w for w in _norm(_titulo_base(f.titulo)).split() if len(w) > 1 or w.isdigit()]
    p = 0.0
    if palavras:
        p += 40 * sum(f" {w} " in titulo for w in palavras) / len(palavras)
    arts = [_norm(a).strip() for a in f.artistas if a]
    if arts:
        if any(f" {a} " in titulo or f" {a} " in canal for a in arts):
            p += 25
        elif any(w in titulo or w in canal for a in arts for w in a.split() if len(w) > 3):
            p += 10
    if canal.strip().endswith("topic"):
        p += 15
    if any(x in titulo for x in (" official audio ", " audio oficial ", " audio ")):
        p += 6
    if " official video " in titulo or " clipe oficial " in titulo:
        p -= 3
    for r in _RUINS:
        if f" {r} " in titulo and f" {r} " not in alvo:
            p -= 30
    d = ent.get("duration")
    if f.duracao and d:
        dif = abs(float(d) - f.duracao)
        p += 25 if dif <= 3 else 15 if dif <= 8 else 5 if dif <= 15 else -10 if dif <= 30 else -45
    elif d and float(d) > 900:
        p -= 30
    return p


def _erro_amigavel(e: Exception) -> str:
    m = str(e)
    m = re.sub(r"\x1b\[[0-9;]*m", "", m).replace("ERROR: ", "")
    if "Sign in to confirm" in m or "not a bot" in m:
        return "YouTube pediu verificação anti-robô (parei; tente mais tarde)"
    if "429" in m:
        return "YouTube limitou (muitos pedidos). Tente com menos simultâneas"
    if "ffmpeg" in m.lower() and "not found" in m.lower():
        return "FFmpeg não encontrado"
    if "Video unavailable" in m:
        return "Vídeo indisponível"
    return m.strip().splitlines()[-1][:160] if m.strip() else type(e).__name__


def _eh_verificacao(e: Exception) -> bool:
    m = str(e)
    return "not a bot" in m or "Sign in to confirm you" in m and "bot" in m


def _eh_limite(e: Exception) -> bool:
    return "429" in str(e)


class Cancelado(Exception):
    pass


class Parado(Exception):
    """O YouTube pediu verificação: nenhuma música nova começa."""


class Rampa:
    """Subida gradual: começa com 1 download e sobe 1, 2, 3, 4... até o máximo.

    Sobe um nível depois de uma rodada inteira sem erro (2 músicas no nível 2, 3 no
    nível 3...). Se o YouTube avisar que são muitos pedidos (429), cai pela metade e
    descansa antes de continuar. Se pedir verificação, parar() encerra a fila.
    """

    def __init__(self, maximo: int, gradual: bool = True, ao_mudar=None, descanso: float = 30):
        self.maximo = max(1, maximo)
        self.nivel = 1 if gradual else self.maximo
        self.ao_mudar = ao_mudar or (lambda nivel, motivo: None)
        self.descanso = descanso
        self._cond = threading.Condition()
        self._ativas = self._seguidas = 0
        self._livre_em = 0.0
        self.parada = False

    def entrar(self, cancelado: threading.Event) -> None:
        with self._cond:
            while True:
                if cancelado.is_set():
                    raise Cancelado()
                if self.parada:
                    raise Parado()
                falta = self._livre_em - time.monotonic()
                if self._ativas < self.nivel and falta <= 0:
                    self._ativas += 1
                    return
                self._cond.wait(min(0.5, falta) if falta > 0 else 0.5)

    def sair(self, deu_certo: bool) -> None:
        subiu = 0
        with self._cond:
            self._ativas -= 1
            if deu_certo and not self.parada:
                self._seguidas += 1
                if self._seguidas >= self.nivel and self.nivel < self.maximo:
                    self.nivel += 1
                    self._seguidas = 0
                    subiu = self.nivel
            elif not deu_certo:
                self._seguidas = 0
            self._cond.notify_all()
        if subiu:
            self.ao_mudar(subiu, "subiu")

    def frear(self) -> None:
        with self._cond:
            agora = time.monotonic()
            if agora < self._livre_em:      # várias músicas levaram o mesmo aviso: freia uma vez só
                return
            self.nivel = max(1, self.nivel // 2)
            self._seguidas = 0
            self._livre_em = agora + self.descanso
            nivel = self.nivel
        self.ao_mudar(nivel, "freou")

    def parar(self) -> None:
        with self._cond:
            ja = self.parada
            self.parada = True
            self._cond.notify_all()
        if not ja:
            self.ao_mudar(0, "parou")


class _LogMudo:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


# ----------------------------------------------------------------- tags
def _baixar_capa(url: str | None) -> bytes | None:
    if not url:
        return None
    try:
        r = sessao().get(url, timeout=(5, 15))
        if r.ok and len(r.content) > 1000:
            return r.content
    except Exception:  # noqa: BLE001
        pass
    return None


def marcar(arquivo: Path, f: Faixa, album: str, capa: bytes | None, total: int) -> None:
    try:
        if arquivo.suffix.lower() == ".mp3":
            from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TPE2, TRCK, ID3NoHeaderError
            try:
                tags = ID3(arquivo)
                tags.delete()
            except ID3NoHeaderError:
                pass
            tags = ID3()
            tags.add(TIT2(encoding=3, text=f.titulo))
            if f.artista:
                tags.add(TPE1(encoding=3, text=f.artista))
                tags.add(TPE2(encoding=3, text=f.artistas[0]))
            tags.add(TALB(encoding=3, text=album))
            if f.numero:
                tags.add(TRCK(encoding=3, text=f"{f.numero}/{total}"))
            if capa:
                tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Capa", data=capa))
            tags.save(arquivo, v2_version=3)
        elif arquivo.suffix.lower() in (".m4a", ".mp4"):
            from mutagen.mp4 import MP4, MP4Cover
            m = MP4(arquivo)
            m.clear()
            m["\xa9nam"] = [f.titulo]
            if f.artista:
                m["\xa9ART"] = [f.artista]
                m["aART"] = [f.artistas[0]]
            m["\xa9alb"] = [album]
            if f.numero:
                m["trkn"] = [(f.numero, total)]
            if capa:
                m["covr"] = [MP4Cover(capa, imageformat=MP4Cover.FORMAT_JPEG)]
            m.save()
    except Exception:  # noqa: BLE001  tag é bônus, não derruba o download
        pass


# ----------------------------------------------------------------- trabalho
@dataclass
class Opcoes:
    pasta_base: Path
    formato: str = "mp3"          # mp3 | m4a
    simultaneas: int = 5          # máximo ao mesmo tempo
    gradual: bool = True          # começa em 1 e vai subindo até o máximo
    numerar: bool = True
    qualidade_mp3: str = "192"


class Trabalho:
    """Baixa uma coleção inteira. Callbacks são chamados de outras threads."""

    def __init__(self, col: Colecao, op: Opcoes, ao_status=None, ao_log=None, ao_fim=None):
        self.col, self.op = col, op
        self.ao_status = ao_status or (lambda i, s: None)
        self.ao_log = ao_log or print
        self.ao_fim = ao_fim or (lambda r: None)
        self.cancelado = threading.Event()
        self.pasta = op.pasta_base / nome_arquivo(col.nome, 80)
        self.resultado: dict[int, str] = {}      # idx -> "ok" | "existia" | "falhou"
        self.arquivos: dict[int, Path] = {}
        self.falhas: list[str] = []
        self._trava = threading.Lock()
        self.rampa = Rampa(max(1, min(int(op.simultaneas), 16)), op.gradual, self._mudou_nivel)
        # conversão tem fila própria, com o dobro do limite de downloads: assim que o áudio
        # chega, a vaga de download fica livre pra próxima música
        self._conversoes = threading.BoundedSemaphore(2 * self.rampa.maximo)
        self._local = threading.local()      # YoutubeDL reaproveitado por thread
        self._ydls: list = []
        self._capas: dict[str, Future] = {}  # url -> bytes (baixa cada capa 1 vez)
        self._pool_capa = ThreadPoolExecutor(max_workers=4)

    # nomes
    def caminho_final(self, f: Faixa) -> Path:
        larg = 3 if len(self.col.faixas) >= 100 else 2
        base = f.nome
        if self.op.numerar and f.numero and len(self.col.faixas) > 1:
            base = f"{f.numero:0{larg}d} - {base}"
        return self.pasta / (nome_arquivo(base) + "." + self.op.formato)

    def _mudou_nivel(self, nivel: int, motivo: str):
        if motivo == "subiu":
            self.ao_log(f"Tudo certo: subindo para {nivel} ao mesmo tempo")
        elif motivo == "freou":
            self.ao_log(f"YouTube pediu calma: descansando {self.rampa.descanso:.0f}s e "
                        f"voltando com {nivel} ao mesmo tempo")
        else:
            self.ao_log("YouTube pediu verificação anti-robô: parei de baixar")

    def iniciar(self) -> threading.Thread:
        t = threading.Thread(target=self._rodar, daemon=True)
        t.start()
        return t

    def cancelar(self):
        self.cancelado.set()

    def _rodar(self):
        ini = time.time()
        try:
            yt_dlp = motor_ytdlp.carregar(self.ao_log)
            self.pasta.mkdir(parents=True, exist_ok=True)
            self.ao_log(f"Pasta: {self.pasta}")
            n = 3 * self.rampa.maximo      # até N baixando + 2N convertendo
            try:
                with ThreadPoolExecutor(max_workers=n) as pool:
                    list(pool.map(lambda i: self._uma(yt_dlp, i), range(len(self.col.faixas))))
            finally:
                self._pool_capa.shutdown(wait=False, cancel_futures=True)
                for y in self._ydls:
                    try:
                        y.close()
                    except Exception:  # noqa: BLE001
                        pass
            self._finalizar_pasta()
        except Exception as e:  # noqa: BLE001
            self.ao_log(f"Erro geral: {_erro_amigavel(e)}")
        ok = sum(1 for v in self.resultado.values() if v == "ok")
        ja = sum(1 for v in self.resultado.values() if v == "existia")
        resumo = {"ok": ok, "existia": ja, "falhou": len(self.falhas), "total": len(self.col.faixas),
                  "pasta": str(self.pasta), "segundos": int(time.time() - ini),
                  "cancelado": self.cancelado.is_set(), "verificacao": self.rampa.parada}
        self.ao_fim(resumo)

    def _uma(self, yt_dlp, idx: int):
        f = self.col.faixas[idx]
        if self.cancelado.is_set():
            self.ao_status(idx, "Cancelado")
            return
        destino = self.caminho_final(f)
        if destino.exists() and destino.stat().st_size > 10_000:
            self.resultado[idx] = "existia"
            self.arquivos[idx] = destino
            self.ao_status(idx, "✔ Já tinha")
            return
        try:
            self._pegar_vaga()
        except Cancelado:
            self.ao_status(idx, "Cancelado")
            return
        except Parado:
            self._falhou(idx, f, "Nem tentei: o YouTube pediu verificação anti-robô antes")
            return
        try:
            self._tentar(yt_dlp, idx, f, destino)
        finally:
            self._soltar_vaga(False)
            self._soltar_conversao()

    # ---- vagas: cada thread segura OU uma de download OU uma de conversão
    def _pegar_vaga(self):
        self._soltar_conversao()
        if not getattr(self._local, "vaga", False):
            self.rampa.entrar(self.cancelado)
            self._local.vaga = True

    def _soltar_vaga(self, certo: bool):
        if getattr(self._local, "vaga", False):
            self._local.vaga = False
            self.rampa.sair(certo)

    def _soltar_conversao(self):
        if getattr(self._local, "convertendo", False):
            self._local.convertendo = False
            self._conversoes.release()

    def _passar_pra_conversao(self):
        """O áudio terminou de chegar: libera o download e entra na fila de conversão."""
        self._soltar_vaga(True)
        while not getattr(self._local, "convertendo", False):
            if self.cancelado.is_set():
                raise Cancelado()
            self._local.convertendo = self._conversoes.acquire(timeout=0.5)

    def _falhou(self, idx: int, f: Faixa, msg: str):
        self.resultado[idx] = "falhou"
        with self._trava:
            self.falhas.append(f"{f.nome}  →  {msg}")
        self.ao_status(idx, f"✖ {msg}")

    def _tentar(self, yt_dlp, idx: int, f: Faixa, destino: Path) -> None:
        capa = self._pool_capa.submit(self._capa_da, f)  # em paralelo com busca+download
        t0 = time.time()
        try:
            self.ao_status(idx, "Procurando...")
            candidatos = self._buscar(yt_dlp, f)
            if not candidatos:
                raise RuntimeError("Não achei no YouTube")
            ultimo_erro = None
            for tentativa, ent in enumerate(candidatos[:3]):
                if self.cancelado.is_set():
                    raise Cancelado()
                if self.rampa.parada and ultimo_erro:
                    break
                try:
                    self._baixar(yt_dlp, idx, f, ent, destino, capa)
                    self.resultado[idx] = "ok"
                    self.arquivos[idx] = destino
                    self.ao_status(idx, f"✔ Pronto  ·  {time.time() - t0:.0f}s")
                    return
                except (Cancelado, Parado):
                    raise
                except Exception as e:  # noqa: BLE001
                    ultimo_erro = e
                    if _eh_verificacao(e):
                        raise                       # não insiste: para a fila inteira
                    if _eh_limite(e):
                        self.rampa.frear()
                        self.ao_status(idx, "YouTube pediu calma, esperando...")
                        if self.cancelado.wait(self.rampa.descanso):
                            raise Cancelado()
                    if tentativa + 1 < min(3, len(candidatos)):
                        self.ao_status(idx, f"Tentando outra versão ({tentativa + 2}/3)...")
            raise ultimo_erro or RuntimeError("falhou")
        except Cancelado:
            self.ao_status(idx, "Cancelado")
        except Parado:
            self._falhou(idx, f, "Nem tentei de novo: o YouTube pediu verificação anti-robô antes")
        except Exception as e:  # noqa: BLE001
            if _eh_verificacao(e):
                self.rampa.parar()
            self._falhou(idx, f, _erro_amigavel(e))

    # ---- YoutubeDL reaproveitado: 1 por thread e por tipo (mantém conexões
    #      keep-alive, player JS em memória e detecção de runtime/ffmpeg)
    def _ydl(self, yt_dlp, tipo: str):
        y = getattr(self._local, tipo, None)
        if y is None:
            y = yt_dlp.YoutubeDL(self._opts(tipo))
            setattr(self._local, tipo, y)
            with self._trava:
                self._ydls.append(y)
        return y

    def _tmp(self) -> Path:
        t = getattr(self._local, "tmp", None)
        if t is None:
            t = self._local.tmp = self.pasta / ".baixando" / uuid.uuid4().hex[:8]
        return t

    def _opts(self, tipo: str) -> dict:
        base = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _LogMudo(),
                "cachedir": str(motor_ytdlp.PASTA_DADOS / "cache")}
        if tipo.startswith("busca"):
            o = {**base, "skip_download": True, "extract_flat": "in_playlist"}
            if tipo == "busca":
                o["extractor_args"] = _ARGS_BUSCA
            return o
        mp3 = self.op.formato == "mp3"
        pp = {"key": "FFmpegExtractAudio", "preferredcodec": self.op.formato}
        if mp3:
            pp["preferredquality"] = self.op.qualidade_mp3
        o = {**base,
             # modo rápido: só áudio puro; se o cliente não tiver, cai no modo padrão
             "format": "bestaudio" if mp3 else "bestaudio[ext=m4a]/bestaudio",
             "outtmpl": str(self._tmp() / "%(id)s.%(ext)s"),
             "noplaylist": True,
             "retries": 5, "fragment_retries": 5, "extractor_retries": 3,
             "progress_hooks": [self._gancho],
             "postprocessors": [pp],
             "js_runtimes": _js_runtimes(),
             "windowsfilenames": True}
        if mp3:  # LAME -q 5: ~30-40% mais rápido que o padrão (-q 3), mesma taxa 192k
            o["postprocessor_args"] = {"extractaudio": ["-compression_level", "5"]}
        if tipo == "rapido":
            o["extractor_args"] = _ARGS_RAPIDO
        else:
            o["format"] += "/best"
        ff = _ffmpeg()
        if ff:
            o["ffmpeg_location"] = ff
        return o

    def _gancho(self, d):
        if self.cancelado.is_set():
            raise Cancelado()
        idx = getattr(self._local, "idx", None)
        if idx is None:
            return
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate")
            if tot:
                self.ao_status(idx, f"Baixando {int(d.get('downloaded_bytes', 0) * 100 / tot)}%")
        elif d.get("status") == "finished":
            self.ao_status(idx, "Na fila pra converter...")
            self._passar_pra_conversao()
            self.ao_status(idx, "Convertendo..." if self.op.formato == "mp3" else "Finalizando...")

    # ---- capa: começa junto com a busca; mesma URL (álbum) baixa uma vez só
    def _capa_da(self, f: Faixa) -> bytes | None:
        url = f.capa or capa_da_faixa(f.spotify_id) or self.col.capa
        if not url:
            return None
        with self._trava:
            fut = self._capas.get(url)
            dono = fut is None
            if dono:
                fut = self._capas[url] = Future()
        if dono:
            try:
                fut.set_result(_baixar_capa(url))
            except BaseException:  # noqa: BLE001  nunca deixa as outras faixas esperando
                fut.set_result(None)
        return fut.result(timeout=60)

    def _buscar(self, yt_dlp, f: Faixa) -> list[dict]:
        consulta = f"{f.artistas[0]} - {f.titulo}" if f.artistas else f.titulo
        info = None
        for tentativa in range(3):
            # 1ª: API direta; se falhar/vazio, repete do jeito completo (com a home)
            tipo = "busca" if tentativa == 0 else "busca_completa"
            try:
                info = self._ydl(yt_dlp, tipo).extract_info(f"ytsearch8:{consulta}", download=False)
                if (info or {}).get("entries"):
                    break
            except Exception as e:  # noqa: BLE001
                if tentativa == 2 or _eh_verificacao(e):
                    raise
                if _eh_limite(e):
                    self.rampa.frear()
                    if self.cancelado.wait(self.rampa.descanso):
                        raise Cancelado()
                if self.cancelado.wait(1 + 2 * tentativa):
                    raise Cancelado()
        ents = [e for e in (info or {}).get("entries") or [] if e and e.get("id")]
        ents.sort(key=lambda e: pontuar(f, e), reverse=True)
        return ents

    def _baixar(self, yt_dlp, idx: int, f: Faixa, ent: dict, destino: Path, capa_fut=None):
        tmp = self._tmp()
        self._local.idx = idx
        url = ent.get("url") or f"https://www.youtube.com/watch?v={ent['id']}"
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={ent['id']}"
        try:
            for tipo in ("rapido", "padrao"):
                shutil.rmtree(tmp, ignore_errors=True)
                tmp.mkdir(parents=True, exist_ok=True)
                self._pegar_vaga()          # já tem, a não ser que a conversão anterior tenha falhado
                self.ao_status(idx, "Baixando...")
                try:
                    self._ydl(yt_dlp, tipo).download([url])
                    break
                except Exception as e:  # noqa: BLE001
                    m = str(e)
                    if tipo == "padrao" or self.cancelado.is_set() or "429" in m or "not a bot" in m:
                        raise
                    # cliente rápido não serviu (kids/formato faltando): tenta o padrão (com JS)
            saidas = [p for p in tmp.iterdir() if p.suffix.lower() == "." + self.op.formato]
            if not saidas:
                raise RuntimeError("Conversão não gerou o arquivo")
            arq = saidas[0]
            self.ao_status(idx, "Colocando capa e nomes...")
            try:
                capa = capa_fut.result(timeout=30) if capa_fut else None
            except Exception:  # noqa: BLE001
                capa = None
            album = f.album or self.col.nome
            marcar(arq, f, album, capa, len(self.col.faixas))
            destino.parent.mkdir(parents=True, exist_ok=True)
            os.replace(arq, destino)
        finally:
            self._local.idx = None
            shutil.rmtree(tmp, ignore_errors=True)

    def _finalizar_pasta(self):
        shutil.rmtree(self.pasta / ".baixando", ignore_errors=True)
        ordem = [self.arquivos[i] for i in sorted(self.arquivos)]
        if len(ordem) > 1:
            m3u = self.pasta / (nome_arquivo(self.col.nome, 80) + ".m3u8")
            m3u.write_text("#EXTM3U\n" + "\n".join(p.name for p in ordem) + "\n", encoding="utf-8")
        falhas_txt = self.pasta / "_nao_baixadas.txt"
        if self.falhas:
            falhas_txt.write_text("Músicas que não deu pra baixar:\n\n" + "\n".join(self.falhas) + "\n",
                                  encoding="utf-8")
        elif falhas_txt.exists():
            falhas_txt.unlink()
