"""Busca com IA: transforma um trecho de letra, descrição ou nome mal escrito em "Artista - Título".

O provedor sai do começo da chave:
  AIza...    -> Google Gemini   (chave grátis em https://aistudio.google.com/apikey)
  sk-ant-... -> Anthropic Claude
  sk-or-...  -> OpenRouter
  sk-...     -> OpenAI

Manda todas as linhas numa chamada só (em lotes de 40) e guarda as respostas em cache,
então a mesma linha nunca é paga duas vezes.
"""
from __future__ import annotations

import json
import re
import threading
import unicodedata
from pathlib import Path

import requests

TIMEOUT = 90
LOTE = 40

MODELOS = {
    "gemini": ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-2.5-flash"],
    "claude": ["claude-haiku-5-5", "claude-haiku-4-5", "claude-sonnet-4-5"],
    "openai": ["gpt-5.6-luna", "gpt-5-nano", "gpt-4o-mini"],
    "openrouter": ["google/gemini-flash-latest", "openai/gpt-5-nano"],
}
NOMES = {"gemini": "Gemini", "claude": "Claude", "openai": "OpenAI", "openrouter": "OpenRouter"}

INSTRUCAO = """Você identifica músicas. Cada entrada foi digitada por um usuário brasileiro e pode ser:
- "Artista - Título" (talvez com erro de digitação);
- só o título, ou só um pedaço dele;
- um trecho da letra (pode estar com palavras erradas);
- uma descrição ("aquela do Tim Maia que fala do mar", "música de abertura de tal novela").

Para cada entrada, diga qual é a gravação mais provável: o artista principal e o título OFICIAL
exatamente como aparecem no Spotify/YouTube (com acentos e grafia corretos). Não invente: se não
souber com razoável segurança, use null em artista e titulo. Se a entrada pedir uma versão
específica (ao vivo, acústico, remix, cover de alguém), mantenha isso no título.

Responda SOMENTE com JSON neste formato, um item por entrada, na mesma ordem e com o mesmo "i":
{"musicas": [{"i": 0, "artista": "Tim Maia", "titulo": "Azul da Cor do Mar", "certeza": "alta"}]}
"certeza" é "alta", "media" ou "baixa"."""


class ErroIA(Exception):
    pass


def provedor(chave: str) -> str | None:
    c = (chave or "").strip()
    if c.startswith("AIza"):
        return "gemini"
    if c.startswith("sk-ant-"):
        return "claude"
    if c.startswith("sk-or-"):
        return "openrouter"
    if c.startswith("sk-"):
        return "openai"
    return None


def nome_provedor(chave: str) -> str:
    p = provedor(chave)
    return NOMES.get(p, "") if p else ""


def _chave_cache(txt: str) -> str:
    s = unicodedata.normalize("NFKD", txt.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# ----------------------------------------------------------------- chamadas HTTP
def _erro_http(r: requests.Response, prov: str) -> ErroIA:
    try:
        corpo = r.json()
        msg = (corpo.get("error") or {}).get("message") if isinstance(corpo.get("error"), dict) \
            else corpo.get("error") or corpo.get("message")
    except Exception:  # noqa: BLE001
        msg = r.text[:200]
    if r.status_code in (401, 403):
        return ErroIA(f"Chave do {NOMES[prov]} recusada (inválida ou sem permissão).")
    if r.status_code == 429:
        return ErroIA(f"Limite de uso do {NOMES[prov]} atingido. Tenta de novo em alguns minutos.")
    if r.status_code == 402:
        return ErroIA(f"Conta do {NOMES[prov]} sem crédito.")
    return ErroIA(f"{NOMES[prov]} respondeu erro {r.status_code}: {msg}")


def _modelo_inexistente(r: requests.Response) -> bool:
    if r.status_code == 404:
        return True
    t = r.text.lower()
    return r.status_code == 400 and "model" in t and ("not found" in t or "does not exist" in t
                                                      or "not supported" in t or "invalid model" in t)


def _chamar(prov: str, chave: str, modelo: str, texto: str) -> requests.Response:
    if prov == "gemini":
        return requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
            headers={"x-goog-api-key": chave, "Content-Type": "application/json"},
            json={"systemInstruction": {"parts": [{"text": INSTRUCAO}]},
                  "contents": [{"role": "user", "parts": [{"text": texto}]}],
                  "generationConfig": {"responseMimeType": "application/json"}},
            timeout=TIMEOUT)
    if prov == "claude":
        return requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": chave, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": modelo, "max_tokens": 4096, "system": INSTRUCAO,
                  "messages": [{"role": "user", "content": texto}]},
            timeout=TIMEOUT)
    url = ("https://openrouter.ai/api/v1/chat/completions" if prov == "openrouter"
           else "https://api.openai.com/v1/chat/completions")
    return requests.post(
        url, headers={"Authorization": f"Bearer {chave}", "Content-Type": "application/json"},
        json={"model": modelo, "response_format": {"type": "json_object"},
              "messages": [{"role": "system", "content": INSTRUCAO},
                           {"role": "user", "content": texto}]},
        timeout=TIMEOUT)


def _texto_resposta(prov: str, corpo: dict) -> str:
    try:
        if prov == "gemini":
            partes = corpo["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in partes if not p.get("thought"))
        if prov == "claude":
            return "".join(b.get("text", "") for b in corpo["content"] if b.get("type") == "text")
        return corpo["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as e:
        raise ErroIA(f"Resposta inesperada do {NOMES[prov]}.") from e


def ler_json(txt: str) -> list[dict]:
    """Aceita o JSON puro ou com cerca ```json ... ``` ou texto em volta."""
    txt = txt.strip()
    m = re.search(r"\{.*\}|\[.*\]", txt, re.S)
    if not m:
        raise ErroIA("A IA não devolveu JSON.")
    dado = json.loads(m.group(0))
    if isinstance(dado, dict):
        dado = dado.get("musicas") or dado.get("músicas") or dado.get("items") or []
    return [d for d in dado if isinstance(d, dict)]


class BuscaIA:
    def __init__(self, chave: str, pasta_dados: Path, log=lambda m: None, modelo: str | None = None):
        self.chave = (chave or "").strip()
        self.prov = provedor(self.chave)
        if not self.prov:
            raise ErroIA("Não reconheci essa chave. Use uma do Gemini (AIza...), "
                         "Claude (sk-ant-...), OpenAI (sk-...) ou OpenRouter (sk-or-...).")
        self.modelos = ([modelo] if modelo else []) + MODELOS[self.prov]
        self.log = log
        self.arq_cache = pasta_dados / "ia_cache.json"
        self._trava = threading.Lock()
        try:
            self.cache = json.loads(self.arq_cache.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self.cache = {}

    def _salvar_cache(self):
        try:
            self.arq_cache.parent.mkdir(parents=True, exist_ok=True)
            self.arq_cache.write_text(json.dumps(self.cache, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _perguntar(self, entradas: list[str]) -> list[dict]:
        texto = "Entradas:\n" + json.dumps([{"i": i, "entrada": e} for i, e in enumerate(entradas)],
                                           ensure_ascii=False)
        ultimo = None
        for modelo in self.modelos:
            try:
                r = _chamar(self.prov, self.chave, modelo, texto)
            except requests.RequestException as e:
                raise ErroIA(f"Sem conexão com o {NOMES[self.prov]}: {e}") from e
            if r.ok:
                if self.modelos[0] != modelo:          # da próxima vez já começa pelo que funcionou
                    self.modelos.remove(modelo)
                    self.modelos.insert(0, modelo)
                self.log(f"IA: {NOMES[self.prov]} ({modelo}) respondeu {len(entradas)} linha(s).")
                return ler_json(_texto_resposta(self.prov, r.json()))
            if _modelo_inexistente(r):
                ultimo = _erro_http(r, self.prov)
                continue                                  # tenta o próximo modelo da lista
            raise _erro_http(r, self.prov)
        raise ultimo or ErroIA("Nenhum modelo disponível.")

    def resolver(self, entradas: list[str]) -> list[tuple[str, str] | None]:
        """Para cada entrada devolve (artista, titulo) ou None se a IA não souber."""
        res: list[tuple[str, str] | None] = [None] * len(entradas)
        faltam = []
        for i, e in enumerate(entradas):
            k = _chave_cache(e)
            if k in self.cache:
                v = self.cache[k]
                res[i] = tuple(v) if v else None
            else:
                faltam.append(i)
        if faltam:
            self.log(f"IA: identificando {len(faltam)} linha(s) com o {NOMES[self.prov]}...")
        for ini in range(0, len(faltam), LOTE):
            idx = faltam[ini:ini + LOTE]
            itens = self._perguntar([entradas[i] for i in idx])
            for it in itens:
                try:
                    j = int(it.get("i"))
                except (TypeError, ValueError):
                    continue
                if not 0 <= j < len(idx):
                    continue
                art, tit = (it.get("artista") or "").strip(), (it.get("titulo") or "").strip()
                ok = bool(tit) and str(it.get("certeza", "")).lower() != "baixa"
                valor = [art, tit] if ok else None
                res[idx[j]] = tuple(valor) if valor else None
                with self._trava:
                    self.cache[_chave_cache(entradas[idx[j]])] = valor
            self._salvar_cache()
        return res

    def testar(self) -> str:
        r = self._perguntar(["aquela do tim maia que fala do azul do mar"])
        if r and r[0].get("titulo"):
            return f"{r[0].get('artista')} - {r[0].get('titulo')}"
        return "respondeu, mas sem música"
