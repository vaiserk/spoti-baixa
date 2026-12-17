# SpotiBaixa

Cola o link de uma playlist, álbum ou música do Spotify → o app acha cada faixa no YouTube (yt-dlp), baixa várias ao mesmo tempo e salva organizado:

```
Música\SpotiBaixa\Nome da Playlist\
  01 - Artista - Música.mp3   (com capa, artista, álbum e nº da faixa)
  Nome da Playlist.m3u8
  _nao_baixadas.txt           (só se alguma falhar)
```

**Baixar:** https://vaiserk.github.io/spoti-baixa — ou direto: [SpotiBaixa-Setup.exe](https://github.com/vaiserk/spoti-baixa/releases/latest/download/SpotiBaixa-Setup.exe)

## Como funciona
- **Spotify:** lê a página pública de embed (sem conta, sem chave de API). Limite: 100 músicas por link de playlist.
- **Busca:** `ytsearch8` no YouTube e escolhe pela pontuação de título + artista + duração (evita ao vivo, cover, remix, slowed...).
- **Download:** biblioteca `yt_dlp` dentro do app, em threads (1–16 simultâneas). Sobe aos poucos: começa com 1 e vai a 2, 3, 4... até o máximo escolhido; freia se o YouTube limitar (429) e para se ele pedir verificação anti-robô. A conversão tem fila própria, com o dobro do limite de downloads. FFmpeg converte pra MP3 192k (ou M4A sem perda extra).
- **Atualização:** o yt-dlp oficial (~3 MB) é baixado 1x por dia pra `%LOCALAPPDATA%\SpotiBaixa` e importado por cima do embutido.
- **JS do YouTube:** usa Deno/Node se tiver instalado; senão o QuickJS embutido (~2 MB).
- Rodou de novo na mesma playlist? Pula o que já existe.
- **Velocidade:** baixa primeiro pelo cliente `visionos` do YouTube (sem o desafio JS, que no QuickJS custava vários segundos de CPU por música) e só cai no modo padrão se precisar; um `YoutubeDL` reaproveitado por thread; capa baixada em paralelo (1x por álbum); LAME `-q 5` e FFmpeg compilado com `-O3`.
- **Atalhos:** Ctrl+Enter baixa; colar um link do Spotify já lê a lista sozinho.
- **Busca com IA (opcional):** cola uma chave do Gemini (grátis em https://aistudio.google.com/apikey) no campo *Chave Gemini*. Aí dá pra digitar um trecho da letra, uma descrição ("aquela do Tim Maia que fala do mar") ou o nome com erro: a IA devolve "Artista - Título" antes de buscar no YouTube. Só vale pras listas digitadas (link do Spotify já vem certo). As respostas ficam em cache em `%LOCALAPPDATA%\SpotiBaixa\ia_cache.json`. Também aceita chave do Claude (`sk-ant-`), OpenAI (`sk-`) e OpenRouter (`sk-or-`).

## Linha de comando
```
SpotiBaixa.exe --url LINK [--pasta D:\Musicas] [--formato mp3|m4a] [--simultaneas 8] [--nome "Pasta"] --iniciar [--fechar]
SpotiBaixa.exe --lista "lista.txt" --iniciar      # uma música por linha: Artista - Música (ou trecho/descrição, com a IA)
SpotiBaixa.exe --lista "lista.txt" --sem-ia --iniciar   # ignora a IA mesmo com chave salva
```
Log: `%LOCALAPPDATA%\SpotiBaixa\ultimo.log`.

## Build
GitHub Actions (`.github/workflows/build.yml`): PyInstaller + Inno Setup no `windows-latest`, publica a release e o site (`docs/`) no GitHub Pages.

Uso pessoal: baixe apenas o que você tem direito de ouvir offline.
