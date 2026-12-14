"""Leitura de links do Spotify sem precisar de conta nem chave de API.

Usa a página de "embed" pública (a mesma do player que aparece em sites),
que traz o nome da playlist/álbum e a lista de faixas em JSON.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

LINK_RE = re.compile(
    r"(?:open\.spotify\.com/(?:intl-[a-z-]+/)?(?:embed/)?|spotify:)"
    r"(playlist|album|track|artist)[/:]([A-Za-z0-9]{22})")


@dataclass
class Faixa:
    titulo: str
    artistas: list[str]
    duracao: float | None = None        # segundos
    spotify_id: str | None = None
    album: str | None = None
    capa: str | None = None
    numero: int = 0                      # posição na lista

    @property
    def artista(self) -> str:
        return ", ".join(self.artistas) if self.artistas else ""

    @property
    def artista_curto(self) -> str:
        """Até 2 artistas (funk com 10 participações não cabe no nome do arquivo)."""
        if len(self.artistas) <= 2:
            return self.artista
        return f"{self.artistas[0]}, {self.artistas[1]} e outros"

    @property
    def nome(self) -> str:
        return f"{self.artista_curto} - {self.titulo}" if self.artista else self.titulo


@dataclass
class Colecao:
    nome: str
    tipo: str                            # playlist | album | track | artist | lista
    faixas: list[Faixa] = field(default_factory=list)
    capa: str | None = None
    aviso: str = ""


class ErroSpotify(Exception):
    pass


def eh_link_spotify(texto: str) -> bool:
    return bool(LINK_RE.search(texto or ""))


def _sessao() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
    return s


def _next_data(html: str) -> dict:
    m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise ErroSpotify("A página do Spotify não trouxe os dados (formato mudou?).")
    return json.loads(m.group(1))


def _achar(obj, chave):
    """Procura a primeira ocorrência de uma chave em um JSON aninhado."""
    pilha = [obj]
    while pilha:
        atual = pilha.pop()
        if isinstance(atual, dict):
            if chave in atual:
                return atual[chave]
            pilha.extend(atual.values())
        elif isinstance(atual, list):
            pilha.extend(atual)
    return None


def _imagem(ent: dict) -> str | None:
    for caminho in (("coverArt", "sources"), ("visualIdentity", "image"), ("images",)):
        cur = ent
        for p in caminho:
            cur = cur.get(p) if isinstance(cur, dict) else None
        if isinstance(cur, list) and cur:
            maior = max(cur, key=lambda i: (i.get("maxWidth") or i.get("width") or 0))
            return maior.get("url")
    return None


def _artistas(item: dict) -> list[str]:
    arts = item.get("artists")
    if isinstance(arts, list) and arts:
        nomes = [a.get("name") or (a.get("profile") or {}).get("name") for a in arts if isinstance(a, dict)]
        nomes = [n for n in nomes if n]
        if nomes:
            return nomes
    sub = item.get("subtitle") or ""
    return [p.strip() for p in sub.replace(" ", " ").split(",") if p.strip()]


def _dur(item: dict) -> float | None:
    d = item.get("duration")
    if isinstance(d, dict):
        d = d.get("totalMilliseconds")
    try:
        return float(d) / 1000.0 if d else None
    except (TypeError, ValueError):
        return None


def _id_da_uri(uri: str | None) -> str | None:
    if uri and uri.startswith("spotify:track:"):
        return uri.rsplit(":", 1)[-1]
    return None


def _mais_faixas_api(s: requests.Session, token: str, pid: str, inicio: int, total: int,
                     log=print) -> list[Faixa]:
    """Playlists grandes: o embed só mostra parte; tenta buscar o resto com o token anônimo."""
    extra: list[Faixa] = []
    offset = inicio
    while offset < total:
        r = s.get(f"https://api.spotify.com/v1/playlists/{pid}/tracks",
                  params={"offset": offset, "limit": 100,
                          "fields": "items(track(id,name,duration_ms,artists(name),album(name,images))),next"},
                  headers={"Authorization": f"Bearer {token}"}, timeout=20)
        if r.status_code != 200:
            log(f"Spotify não liberou o resto da lista (HTTP {r.status_code}).")
            break
        dados = r.json()
        itens = dados.get("items") or []
        if not itens:
            break
        for it in itens:
            t = (it or {}).get("track") or {}
            if not t.get("name"):
                continue
            imgs = (t.get("album") or {}).get("images") or []
            extra.append(Faixa(
                titulo=t["name"],
                artistas=[a["name"] for a in t.get("artists") or [] if a.get("name")],
                duracao=(t.get("duration_ms") or 0) / 1000 or None,
                spotify_id=t.get("id"),
                album=(t.get("album") or {}).get("name"),
                capa=imgs[0]["url"] if imgs else None))
        offset += len(itens)
        if not dados.get("next"):
            break
    return extra


def ler_link(link: str, log=print) -> Colecao:
    m = LINK_RE.search(link or "")
    if not m:
        raise ErroSpotify("Isso não parece um link do Spotify.")
    tipo, sid = m.group(1), m.group(2)
    s = _sessao()
    r = s.get(f"https://open.spotify.com/embed/{tipo}/{sid}", timeout=25)
    if r.status_code == 404:
        raise ErroSpotify("Spotify diz que esse link não existe (ou a playlist é privada).")
    r.raise_for_status()
    dados = _next_data(r.text)
    ent = _achar(dados, "entity")
    if not isinstance(ent, dict):
        raise ErroSpotify("Não achei a lista de músicas nessa página do Spotify.")

    nome = ent.get("name") or ent.get("title") or "Spotify"
    capa = _imagem(ent)
    col = Colecao(nome=nome, tipo=tipo, capa=capa)

    if tipo == "track":
        col.faixas.append(Faixa(titulo=nome, artistas=_artistas(ent), duracao=_dur(ent),
                                spotify_id=sid, capa=capa, numero=1))
        col.nome = "Músicas avulsas"
        return col

    album_nome = nome if tipo == "album" else None
    for i, it in enumerate(ent.get("trackList") or [], 1):
        if not isinstance(it, dict) or not it.get("title"):
            continue
        col.faixas.append(Faixa(
            titulo=it["title"], artistas=_artistas(it), duracao=_dur(it),
            spotify_id=_id_da_uri(it.get("uri")), album=album_nome,
            capa=capa if tipo == "album" else None, numero=i))

    # Playlist maior que o que o embed mostra?
    total = None
    for chave in ("totalCount", "total", "trackCount"):
        v = _achar(ent, chave)
        if isinstance(v, int):
            total = v
            break
    if tipo == "playlist" and total and total > len(col.faixas):
        token = _achar(dados, "accessToken")
        if token:
            log(f"Playlist tem {total} músicas; buscando as que faltam...")
            try:
                extra = _mais_faixas_api(s, token, sid, len(col.faixas), total, log)
            except Exception as e:  # noqa: BLE001
                log(f"Não deu pra buscar o resto: {e}")
                extra = []
            for f in extra:
                f.numero = len(col.faixas) + 1
                col.faixas.append(f)
        if total > len(col.faixas):
            col.aviso = (f"O Spotify só liberou {len(col.faixas)} de {total} músicas dessa playlist. "
                         f"Dica: divida em playlists menores ou cole a lista em texto.")
    if not col.faixas:
        raise ErroSpotify("A lista veio vazia (playlist privada ou gerada só pra você?).")
    return col


def capa_da_faixa(spotify_id: str | None) -> str | None:
    """Capa do álbum via oEmbed (leve, sem token)."""
    if not spotify_id:
        return None
    try:
        r = requests.get("https://open.spotify.com/oembed",
                         params={"url": f"https://open.spotify.com/track/{spotify_id}"},
                         headers={"User-Agent": UA}, timeout=15)
        if r.ok:
            url = r.json().get("thumbnail_url")
            # oEmbed devolve 300px; o mesmo id em 640px usa outro prefixo
            return url.replace("ab67616d00001e02", "ab67616d0000b273") if url else None
    except Exception:  # noqa: BLE001
        pass
    return None


def ler_texto(texto: str, nome: str = "Minha lista") -> Colecao:
    """Lista colada em texto: uma música por linha ("Artista - Música" ou só o nome)."""
    col = Colecao(nome=nome, tipo="lista")
    n = 0
    for linha in texto.splitlines():
        linha = re.sub(r"^\s*(\d+[.)\-]\s*|[-•*]\s+)", "", linha).strip()
        if not linha or eh_link_spotify(linha) or linha.startswith("#"):
            continue
        n += 1
        if " - " in linha:
            art, tit = linha.split(" - ", 1)
            col.faixas.append(Faixa(titulo=tit.strip(), artistas=[art.strip()], numero=n))
        else:
            col.faixas.append(Faixa(titulo=linha, artistas=[], numero=n))
    return col


if __name__ == "__main__":  # teste rápido: python -m spotibaixa.spotify LINK
    import sys
    for url in sys.argv[1:]:
        c = ler_link(url)
        print(f"== {c.nome} [{c.tipo}] {len(c.faixas)} faixas {c.aviso}")
        for f in c.faixas[:5] + c.faixas[-2:]:
            print(f"  {f.numero:>3}. {f.nome}  ({f.duracao}s)  id={f.spotify_id}")
        print("  capa:", c.capa)
        if c.faixas:
            print("  oembed capa 1a:", capa_da_faixa(c.faixas[0].spotify_id))
