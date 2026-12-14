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
- **Download:** biblioteca `yt_dlp` dentro do app, em threads (1–16 simultâneas). FFmpeg converte pra MP3 192k (ou M4A sem perda extra).
- **Atualização:** o yt-dlp oficial (~3 MB) é baixado 1x por dia pra `%LOCALAPPDATA%\SpotiBaixa` e importado por cima do embutido.
- **JS do YouTube:** usa Deno/Node se tiver instalado; senão o QuickJS embutido (~2 MB).
- Rodou de novo na mesma playlist? Pula o que já existe.

## Linha de comando
```
SpotiBaixa.exe --url LINK [--pasta D:\Musicas] [--formato mp3|m4a] [--simultaneas 8] [--nome "Pasta"] --iniciar [--fechar]
SpotiBaixa.exe --lista "lista.txt" --iniciar      # uma música por linha: Artista - Música
```
Log: `%LOCALAPPDATA%\SpotiBaixa\ultimo.log`.

## Build
GitHub Actions (`.github/workflows/build.yml`): PyInstaller + Inno Setup no `windows-latest`, publica a release e o site (`docs/`) no GitHub Pages.

Uso pessoal: baixe apenas o que você tem direito de ouvir offline.
