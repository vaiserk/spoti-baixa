"""SpotiBaixa — cola o link do Spotify, ele acha no YouTube e baixa tudo organizado."""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from spotibaixa import motor_ytdlp
from spotibaixa.baixador import Opcoes, Trabalho
from spotibaixa.ia import BuscaIA, ErroIA, nome_provedor
from spotibaixa.spotify import ErroSpotify, eh_link_spotify, ler_link, ler_texto

try:
    from versao import VERSAO
except Exception:  # noqa: BLE001
    VERSAO = "dev"

DADOS = motor_ytdlp.PASTA_DADOS
CONFIG = DADOS / "config.json"
LOG = DADOS / "ultimo.log"

FUNDO, CARTAO, TEXTO, APAGADO, DESTAQUE = "#0f1115", "#181b22", "#e8eaed", "#8b93a1", "#14b8a6"


def pasta_musicas() -> Path:
    p = Path.home() / "Music"
    if not p.exists():
        p = Path.home() / "Músicas"
    return p / "SpotiBaixa"


def ler_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def salvar_config(c: dict):
    try:
        DADOS.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def fmt_dur(s) -> str:
    return f"{int(s) // 60}:{int(s) % 60:02d}" if s else ""


class App:
    def __init__(self, raiz: tk.Tk, args):
        self.r, self.args = raiz, args
        self.fila: queue.Queue = queue.Queue()
        self.col = None
        self.trabalho: Trabalho | None = None
        self.pronto_ytdlp = threading.Event()
        self.cfg = ler_config()
        self._texto_lido = None
        self._ia_lida = False
        self._lendo = False
        DADOS.mkdir(parents=True, exist_ok=True)
        self.logf = open(LOG, "w", encoding="utf-8")

        raiz.title(f"SpotiBaixa {VERSAO}")
        self.esc = max(1.0, float(raiz.tk.call("tk", "scaling")) / 1.333)   # 1.0 = 100%, 1.5 = 150%
        px = self.px
        raiz.geometry(f"{min(px(920), raiz.winfo_screenwidth() - 40)}x"
                      f"{min(px(730), raiz.winfo_screenheight() - 80)}")
        raiz.minsize(px(760), px(520))
        raiz.configure(bg=FUNDO)
        ico = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "icone.ico"
        if ico.exists():
            try:
                raiz.iconbitmap(str(ico))
            except Exception:  # noqa: BLE001
                pass
        self._estilo()
        self._montar()
        raiz.protocol("WM_DELETE_WINDOW", self.fechar)
        raiz.after(80, self._bombear)
        threading.Thread(target=self._preparar, daemon=True).start()

        if args.url:
            self.entrada.insert("1.0", args.url)
        elif args.lista:
            self.entrada.insert("1.0", Path(args.lista).read_text(encoding="utf-8-sig"))
            if not args.nome:
                self.nome_var.set(Path(args.lista).stem)
        if args.nome:
            self.nome_var.set(args.nome)
        if args.iniciar and (args.url or args.lista):
            raiz.after(300, self.baixar)

    # ------------------------------------------------------------ visual
    def px(self, n: int) -> int:
        return int(n * self.esc)

    def _estilo(self):
        s = ttk.Style(self.r)
        s.theme_use("clam")
        f = ("Segoe UI", 10)
        s.configure(".", background=FUNDO, foreground=TEXTO, fieldbackground=CARTAO, font=f,
                    bordercolor="#2a2f3a", lightcolor=CARTAO, darkcolor=CARTAO)
        s.configure("TLabel", background=FUNDO, foreground=TEXTO)
        s.configure("Apagado.TLabel", foreground=APAGADO)
        s.configure("Titulo.TLabel", font=("Segoe UI Semibold", 18))
        s.configure("TButton", background=CARTAO, foreground=TEXTO, padding=(12, 6), borderwidth=1)
        s.map("TButton", background=[("active", "#232733"), ("disabled", FUNDO)],
              foreground=[("disabled", "#555c69")])
        s.configure("Destaque.TButton", background=DESTAQUE, foreground="#04201c",
                    font=("Segoe UI Semibold", 11), padding=(18, 8))
        s.map("Destaque.TButton", background=[("active", "#2dd4bf"), ("disabled", "#1f3a37")])
        s.configure("TEntry", padding=5, insertcolor=TEXTO)
        s.configure("TCheckbutton", background=FUNDO, foreground=TEXTO, indicatorbackground=CARTAO,
                    indicatorforeground=DESTAQUE,
                    indicatorsize=self.px(10))
        s.map("TCheckbutton", background=[("active", FUNDO)],
              indicatorbackground=[("selected", CARTAO), ("active", "#232733")])
        s.configure("Ok.TLabel", foreground="#5eead4")
        s.configure("Erro.TLabel", foreground="#f87171")
        s.configure("TCombobox", padding=4, arrowcolor=TEXTO)
        s.map("TCombobox", fieldbackground=[("readonly", CARTAO)], foreground=[("readonly", TEXTO)])
        s.configure("TSpinbox", padding=4, arrowcolor=TEXTO)
        s.configure("Treeview", background=CARTAO, fieldbackground=CARTAO, foreground=TEXTO,
                    rowheight=self.px(26), borderwidth=0)
        s.configure("Treeview.Heading", background="#1f232c", foreground=APAGADO,
                    font=("Segoe UI Semibold", 9), relief="flat")
        s.map("Treeview", background=[("selected", "#243b39")])
        s.configure("TProgressbar", troughcolor=CARTAO, background=DESTAQUE, thickness=8,
                    bordercolor=CARTAO, lightcolor=DESTAQUE, darkcolor=DESTAQUE)
        self.r.option_add("*TCombobox*Listbox.background", CARTAO)
        self.r.option_add("*TCombobox*Listbox.foreground", TEXTO)

    def _montar(self):
        pad = dict(padx=16)
        topo = ttk.Frame(self.r)
        topo.pack(fill="x", pady=(14, 4), **pad)
        ttk.Label(topo, text="SpotiBaixa", style="Titulo.TLabel").pack(side="left")
        self.motor_lbl = ttk.Label(topo, text="preparando yt-dlp...", style="Apagado.TLabel")
        self.motor_lbl.pack(side="right")

        dica = ttk.Label(self.r, text="Cole o link do Spotify (playlist, álbum ou música) — ou uma lista, uma por "
                  "linha: \"Artista - Música\", ou, com a IA ligada, um trecho da letra ou uma descrição:",
                  style="Apagado.TLabel", wraplength=880)
        dica.pack(anchor="w", fill="x", **pad)
        dica.bind("<Configure>", lambda e: dica.configure(wraplength=max(200, e.width - 4)))
        caixa = tk.Frame(self.r, bg="#2a2f3a")
        caixa.pack(fill="x", pady=(4, 8), **pad)
        self.entrada = tk.Text(caixa, height=4, bg=CARTAO, fg=TEXTO, insertbackground=TEXTO,
                               relief="flat", font=("Segoe UI", 10), wrap="word", padx=8, pady=6,
                               undo=True)
        self.entrada.pack(fill="x", padx=1, pady=1)

        linha = ttk.Frame(self.r)
        linha.pack(fill="x", **pad)
        ttk.Button(linha, text="Colar", command=self.colar).pack(side="left")
        ttk.Button(linha, text="Abrir lista .txt", command=self.abrir_txt).pack(side="left", padx=6)
        ttk.Button(linha, text="Ver músicas", command=self.ler).pack(side="left")
        self.simul = tk.IntVar(value=int(self.args.simultaneas or self.cfg.get("simultaneas", 5)))
        ttk.Spinbox(linha, from_=1, to=16, width=4, textvariable=self.simul,
                    state="readonly").pack(side="right", padx=(6, 0))
        ttk.Label(linha, text="Simultâneas (até)").pack(side="right", padx=(14, 0))
        self.gradual = tk.BooleanVar(value=bool(self.cfg.get("gradual", True)) and not self.args.direto)
        ttk.Checkbutton(linha, text="Subir aos poucos", variable=self.gradual).pack(side="right", padx=(14, 0))
        self.formato = tk.StringVar(value=(self.args.formato or self.cfg.get("formato", "mp3")).upper())
        ttk.Combobox(linha, values=["MP3", "M4A"], width=6, textvariable=self.formato,
                     state="readonly").pack(side="right", padx=6)
        ttk.Label(linha, text="Formato").pack(side="right")

        lp = ttk.Frame(self.r)
        lp.pack(fill="x", pady=8, **pad)
        ttk.Label(lp, text="Salvar em").pack(side="left")
        self.pasta = tk.StringVar(value=self.args.pasta or self.cfg.get("pasta") or str(pasta_musicas()))
        ttk.Entry(lp, textvariable=self.pasta).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(lp, text="Escolher...", command=self.escolher_pasta).pack(side="left")
        ln = ttk.Frame(self.r)
        ln.pack(fill="x", **pad)
        ttk.Label(ln, text="Nome da pasta").pack(side="left")
        self.nome_var = tk.StringVar()
        ttk.Entry(ln, textvariable=self.nome_var).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Label(ln, text="(vem da playlist; pode mudar)", style="Apagado.TLabel").pack(side="left")

        li = ttk.Frame(self.r)
        li.pack(fill="x", pady=(8, 0), **pad)
        ttk.Label(li, text="Chave Gemini").pack(side="left")
        self.chave_ia = tk.StringVar(value=self.cfg.get("chave_ia", ""))
        self.chave_entry = ttk.Entry(li, textvariable=self.chave_ia, show="•", width=30)
        self.chave_entry.pack(side="left", padx=6)
        self.usar_ia = tk.BooleanVar(value=bool(self.cfg.get("usar_ia", True)) and not self.args.sem_ia)
        ttk.Checkbutton(li, text="Usar IA nas listas digitadas", variable=self.usar_ia,
                        command=self._salvar_ia).pack(side="left", padx=(4, 8))
        self.bt_testar = ttk.Button(li, text="Testar chave", command=self.testar_ia)
        self.bt_testar.pack(side="left")
        self.ia_lbl = ttk.Label(li, text="", style="Apagado.TLabel")
        self.ia_lbl.pack(side="left", padx=8)
        self.chave_ia.trace_add("write", lambda *_: self._mostrar_provedor())
        self.chave_entry.bind("<FocusOut>", lambda e: self._salvar_ia())
        self._mostrar_provedor()
        self.entrada.bind("<Control-Return>", lambda e: (self.baixar(), "break")[1])
        self.r.bind("<Control-Return>", lambda e: self.baixar())
        self.r.bind("<Escape>", lambda e: self.cancelar())
        self.entrada.bind("<<Paste>>", lambda e: self.r.after(50, self._colou))

        bt = ttk.Frame(self.r)
        bt.pack(side="bottom", fill="x", pady=(8, 14), **pad)
        self.bt_baixar = ttk.Button(bt, text="⬇  Baixar tudo", style="Destaque.TButton",
                                    command=self.baixar)
        self.bt_baixar.pack(side="left")
        self.bt_cancelar = ttk.Button(bt, text="Cancelar", command=self.cancelar, state="disabled")
        self.bt_cancelar.pack(side="left", padx=8)
        ttk.Button(bt, text="Abrir pasta", command=self.abrir_pasta).pack(side="left")
        self.status = ttk.Label(bt, text="", style="Apagado.TLabel")
        self.status.pack(side="right")
        baixo = ttk.Frame(self.r)
        baixo.pack(side="bottom", fill="x", **pad)
        self.barra = ttk.Progressbar(baixo, mode="determinate")
        self.barra.pack(fill="x")
        self.resumo = ttk.Label(baixo, text="", style="Apagado.TLabel")
        self.resumo.pack(anchor="w", pady=(4, 0))

        quadro = ttk.Frame(self.r)
        quadro.pack(fill="both", expand=True, pady=10, **pad)
        cols = ("n", "musica", "dur", "status")
        self.tv = ttk.Treeview(quadro, columns=cols, show="headings", selectmode="browse")
        for c, t, w, a in (("n", "#", 44, "e"), ("musica", "Música", 380, "w"),
                           ("dur", "Duração", 70, "center"), ("status", "Status", 230, "w")):
            self.tv.heading(c, text=t, anchor=a)
            self.tv.column(c, width=self.px(w), anchor=a, stretch=(c in ("musica", "status")))
        sb = ttk.Scrollbar(quadro, orient="vertical", command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")                  # antes da lista: nunca some ao estreitar
        self.tv.pack(side="left", fill="both", expand=True)
        self.tv.tag_configure("ok", foreground="#5eead4")
        self.tv.tag_configure("erro", foreground="#f87171")


    # ------------------------------------------------------------ IA
    def _mostrar_provedor(self):
        c = self.chave_ia.get().strip()
        if not c:
            self.ia_lbl.configure(text="(grátis: aistudio.google.com)", style="Apagado.TLabel")
        elif nome_provedor(c):
            self.ia_lbl.configure(text=f"✔ {nome_provedor(c)}", style="Apagado.TLabel")
        else:
            self.ia_lbl.configure(text="chave não reconhecida", style="Erro.TLabel")

    def _salvar_ia(self):
        self.cfg["chave_ia"] = self.chave_ia.get().strip()
        if not self.args.sem_ia:            # --sem-ia vale só pra esta execução, não grava
            self.cfg["usar_ia"] = bool(self.usar_ia.get())
        salvar_config(self.cfg)

    def _ia_ativa(self) -> bool:
        return bool(self.usar_ia.get() and self.chave_ia.get().strip())

    def testar_ia(self):
        self._salvar_ia()
        chave = self.chave_ia.get().strip()
        if not chave:
            messagebox.showinfo("SpotiBaixa", "Cola a chave do Gemini primeiro.\n\n"
                                "Pega de graça em https://aistudio.google.com/apikey")
            return
        self.bt_testar.configure(state="disabled")
        self.ia_lbl.configure(text="testando...", style="Apagado.TLabel")

        def tarefa():
            try:
                r = BuscaIA(chave, DADOS, self.log, self.cfg.get("modelo_ia")).testar()
                self.fila.put(("teste_ia", True, f"✔ funcionando: {r}"))
            except Exception as e:  # noqa: BLE001
                self.fila.put(("teste_ia", False, str(e)))
        threading.Thread(target=tarefa, daemon=True).start()

    def _ev_teste_ia(self, ok, msg):
        self.bt_testar.configure(state="normal")
        self.ia_lbl.configure(text="✔ funcionando" if ok else "✖ não funcionou",
                              style="Ok.TLabel" if ok else "Erro.TLabel")
        self.log(("IA ok: " if ok else "IA com erro: ") + msg)
        if not ok:
            messagebox.showerror("SpotiBaixa", msg)

    def _aplicar_ia(self, col):
        """Troca cada linha digitada pelo 'Artista - Título' que a IA identificou."""
        ia = BuscaIA(self.chave_ia.get(), DADOS, self.log, self.cfg.get("modelo_ia"))
        res = ia.resolver([f.nome for f in col.faixas])
        mudou = 0
        for f, r in zip(col.faixas, res):
            f.original = f.nome
            if r:
                art, tit = r
                f.artistas, f.titulo = ([art] if art else []), tit
                mudou += f.nome != f.original
        self.log(f"IA: {sum(1 for r in res if r)} de {len(res)} identificadas ({mudou} corrigidas).")

    # ------------------------------------------------------------ fila entre threads
    def _bombear(self):
        fim = time.monotonic() + 0.03            # no máximo ~30 ms por volta: a janela nunca congela
        faixas = {}                               # status de linha: só o último de cada uma importa
        try:
            while time.monotonic() < fim:
                tipo, *dados = self.fila.get_nowait()
                if tipo == "faixa":
                    faixas[dados[0]] = dados[1]
                    continue
                self._despachar("faixas", faixas)
                faixas = {}
                self._despachar(tipo, *dados)
        except queue.Empty:
            pass
        finally:
            self._despachar("faixas", faixas)
            self.r.after(50, self._bombear)

    def _ev_faixas(self, pend):
        for i, st in pend.items():
            self._ev_faixa(i, st)

    def _despachar(self, tipo, *dados):
        try:
            getattr(self, "_ev_" + tipo)(*dados)
        except Exception as e:  # noqa: BLE001  (um erro aqui não pode matar o loop da janela)
            self.logf.write(f"ERRO na interface ({tipo}): {e!r}\n")

    def log(self, msg: str):
        self.logf.write(time.strftime("%H:%M:%S ") + msg + "\n")
        self.logf.flush()
        self.fila.put(("status", msg))

    def _ev_status(self, msg):
        self.status.configure(text=msg if len(msg) <= 70 else msg[:69] + "…")

    def _ev_motor(self, txt):
        self.motor_lbl.configure(text=txt)

    # ------------------------------------------------------------ yt-dlp
    def _preparar(self):
        try:
            m = motor_ytdlp.carregar(self.log)
            self.fila.put(("motor", f"yt-dlp {m.version.__version__}"))
            self.log("Pronto.")
        except Exception as e:  # noqa: BLE001
            self.fila.put(("motor", "yt-dlp com problema"))
            self.log(f"Erro carregando yt-dlp: {e}")
        self.pronto_ytdlp.set()

        def so_arquivo(msg):          # não sobrescreve o status da janela
            try:
                self.logf.write(time.strftime("%H:%M:%S ") + msg + "\n")
                self.logf.flush()
            except Exception:  # noqa: BLE001
                pass
        motor_ytdlp.atualizar(so_arquivo)       # versão nova vale na próxima abertura
        motor_ytdlp.limpar_antigas()

    # ------------------------------------------------------------ ações
    def colar(self):
        try:
            t = self.r.clipboard_get()
        except tk.TclError:
            return
        self.entrada.delete("1.0", "end")
        self.entrada.insert("1.0", t.strip())
        self.col = None
        self.nome_var.set("")
        self._colou()

    def _colou(self):
        """Colou um link do Spotify? Já lê sozinho (é rápido e não gasta IA)."""
        t = self._texto()
        if eh_link_spotify(t) and t != self._texto_lido and not self._lendo:
            self.col = None
            self.ler()

    def abrir_txt(self):
        p = filedialog.askopenfilename(filetypes=[("Lista de músicas", "*.txt"), ("Todos", "*.*")])
        if p:
            self.entrada.delete("1.0", "end")
            self.entrada.insert("1.0", Path(p).read_text(encoding="utf-8-sig", errors="replace"))
            self.nome_var.set(Path(p).stem)
            self.col = None

    def escolher_pasta(self):
        p = filedialog.askdirectory(initialdir=self.pasta.get() or str(Path.home()))
        if p:
            self.pasta.set(p)

    def abrir_pasta(self):
        alvo = Path(self.trabalho.pasta) if self.trabalho else Path(self.pasta.get())
        alvo.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(alvo)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(alvo)])

    def _texto(self) -> str:
        return self.entrada.get("1.0", "end").strip()

    def ler(self, depois=None):
        texto = self._texto()
        if not texto:
            messagebox.showinfo("SpotiBaixa", "Cola o link do Spotify ou uma lista de músicas primeiro.")
            return
        if self.bt_cancelar.instate(["!disabled"]):      # baixando: não troca a lista no meio
            return
        ia, nome = self._ia_ativa(), self.nome_var.get().strip() or "Minha lista"
        self.bt_baixar.configure(state="disabled")
        self._lendo = True
        self.log("Lendo a lista...")
        if ia and not eh_link_spotify(texto):
            self._pensando(texto)

        def tarefa():
            try:
                if eh_link_spotify(texto):
                    links = [p for p in texto.split() if eh_link_spotify(p)]
                    if len(links) == 1:
                        cols = [ler_link(links[0], self.log)]
                    else:                        # vários links: lê ao mesmo tempo, mantém a ordem
                        from concurrent.futures import ThreadPoolExecutor
                        with ThreadPoolExecutor(max_workers=min(4, len(links))) as ex:
                            cols = list(ex.map(lambda u: ler_link(u, self.log), links))
                    col = cols[0]
                    for c2 in cols[1:]:          # junta tudo numa pasta
                        for f in c2.faixas:
                            f.numero = len(col.faixas) + 1
                            f.album = f.album or c2.nome
                            col.faixas.append(f)
                else:
                    col = ler_texto(texto, nome)
                    if not col.faixas:
                        raise ErroSpotify("Não achei nenhuma música no texto.")
                    if ia:
                        try:
                            self._aplicar_ia(col)
                        except ErroIA as e:
                            self.log(f"IA com erro, seguindo sem ela: {e}")
                            self.fila.put(("aviso", f"A IA não funcionou, vou buscar do jeito que "
                                                    f"você digitou.\n\n{e}"))
                self.fila.put(("lido", col, depois, texto, ia))
            except Exception as e:  # noqa: BLE001
                self.fila.put(("erro_leitura", str(e)))
        threading.Thread(target=tarefa, daemon=True).start()

    def _pensando(self, texto):
        """Mostra as linhas digitadas na hora, com 'IA pensando...' e um contador de segundos."""
        self.tv.delete(*self.tv.get_children())
        for i, f in enumerate(ler_texto(texto).faixas):
            self.tv.insert("", "end", iid=str(i), values=(f.numero, f.nome, "", "IA pensando..."))
        t0 = time.monotonic()

        def tic():
            if self._lendo:
                self.resumo.configure(text=f"IA pensando... {int(time.monotonic() - t0)}s")
                self.r.after(500, tic)
        tic()

    def _ev_erro_leitura(self, msg):
        self._lendo = False
        self.bt_baixar.configure(state="normal")
        self.log(f"Erro: {msg}")
        if not self.args.fechar:
            messagebox.showerror("SpotiBaixa", msg)
        else:
            self.fechar()

    def _ev_aviso(self, msg):
        if not self.args.fechar:
            messagebox.showwarning("SpotiBaixa", msg)

    def _ev_lido(self, col, depois, texto=None, ia=False):
        self._lendo = False
        self.col = col
        self._texto_lido = texto
        self._ia_lida = ia
        if not self.nome_var.get().strip() or col.tipo != "lista":
            if not (self.args.nome and self.nome_var.get().strip()):
                self.nome_var.set(col.nome)
        self.tv.delete(*self.tv.get_children())
        for i, f in enumerate(col.faixas):
            orig = getattr(f, "original", None)
            st = f"Na fila  ·  IA, era: {orig}" if orig and orig != f.nome else "Na fila"
            self.tv.insert("", "end", iid=str(i), values=(f.numero, f.nome, fmt_dur(f.duracao), st))
        self.barra.configure(maximum=max(1, len(col.faixas)), value=0)
        self.resumo.configure(text=f"{len(col.faixas)} músicas em \"{col.nome}\"")
        self.log(f"{len(col.faixas)} músicas encontradas." + (f" {col.aviso}" if col.aviso else ""))
        if col.aviso and not self.args.fechar:
            messagebox.showwarning("SpotiBaixa", col.aviso)
        self.bt_baixar.configure(state="normal")
        if depois:
            depois()

    def baixar(self):
        if self.trabalho and not self.trabalho.cancelado.is_set() and self.bt_cancelar.instate(["!disabled"]):
            return
        if self.col and (self._texto() != self._texto_lido
                         or (self.col.tipo == "lista" and self._ia_ativa() != self._ia_lida)):
            self.col = None
        if not self.col:
            self.ler(depois=self.baixar)
            return
        self.col.nome = self.nome_var.get().strip() or self.col.nome
        self.cfg.update(pasta=self.pasta.get(), formato=self.formato.get().lower(),
                        simultaneas=int(self.simul.get()))
        if not self.args.direto:            # --direto vale só pra esta execução
            self.cfg["gradual"] = bool(self.gradual.get())
        self._salvar_ia()
        op = Opcoes(pasta_base=Path(self.pasta.get()), formato=self.formato.get().lower(),
                    simultaneas=int(self.simul.get()), gradual=bool(self.gradual.get()))
        for i in self.tv.get_children():
            self.tv.set(i, "status", "Na fila")
            self.tv.item(i, tags=())
        self.feitas = 0
        self.barra.configure(value=0)
        self.bt_baixar.configure(state="disabled")
        self.bt_cancelar.configure(state="normal")
        self.trabalho = Trabalho(
            self.col, op,
            ao_status=lambda i, s: self.fila.put(("faixa", i, s)),
            ao_log=self.log,
            ao_fim=lambda r: self.fila.put(("fim", r)))

        def comecar():
            if not self.pronto_ytdlp.is_set():
                self.log("Esperando o yt-dlp ficar pronto...")
                self.pronto_ytdlp.wait()
            ritmo = (f"começando com 1 e subindo até {op.simultaneas}" if op.gradual and op.simultaneas > 1
                     else f"{op.simultaneas} de cada vez")
            self.log(f"Baixando {len(self.col.faixas)} músicas, {ritmo}...")
            self.trabalho.iniciar()
        threading.Thread(target=comecar, daemon=True).start()

    def _ev_faixa(self, i, s):
        iid = str(i)
        if not self.tv.exists(iid):
            return
        self.tv.set(iid, "status", s)
        final = s.startswith(("✔", "✖", "Cancelado"))
        if s.startswith("✔"):
            self.tv.item(iid, tags=("ok",))
        elif s.startswith("✖"):
            self.tv.item(iid, tags=("erro",))
        if final:
            self.feitas += 1
            self.barra.configure(value=self.feitas)
            faixas = self.trabalho.col.faixas
            self.logf.write(f"{time.strftime('%H:%M:%S')} [{self.feitas}/{len(faixas)}] {s} | {faixas[i].nome}\n")
            self.logf.flush()
            self.resumo.configure(text=f"{self.feitas} de {len(faixas)} processadas")
        elif s.startswith("Baixando") or s.startswith("Procurando"):
            pass

    def _ev_fim(self, r):
        self.bt_baixar.configure(state="normal")
        self.bt_cancelar.configure(state="disabled")
        txt = (f"{'Cancelado' if r['cancelado'] else 'Terminou'}: {r['ok']} baixadas, "
               f"{r['existia']} já tinha, {r['falhou']} falharam — {r['segundos'] // 60}min {r['segundos'] % 60}s")
        self.resumo.configure(text=txt)
        self.log(txt)
        self.logf.write("FIM " + json.dumps(r, ensure_ascii=False) + "\n")
        self.logf.flush()
        if self.args.fechar:
            self.fechar()
            return
        if r.get("verificacao"):
            messagebox.showwarning("SpotiBaixa", txt + "\n\nO YouTube pediu verificação anti-robô, então parei. "
                                   "O que já baixou está salvo. Tente de novo mais tarde: "
                                   "ele pula o que já tem e continua do resto.")
        elif r["falhou"]:
            messagebox.showwarning("SpotiBaixa", txt + "\n\nA lista das que falharam ficou em "
                                   "_nao_baixadas.txt dentro da pasta. Clique em Baixar de novo "
                                   "pra tentar só elas.")

    def cancelar(self):
        if self.trabalho:
            self.trabalho.cancelar()
            self.log("Cancelando... (termina as que já estão no meio)")
            self.bt_cancelar.configure(state="disabled")

    def fechar(self):
        if self.trabalho:
            self.trabalho.cancelar()
        try:
            self.logf.close()
        except Exception:  # noqa: BLE001
            pass
        self.r.destroy()


def checar(saida: str):
    """Autoteste sem janela (usado no build): confere peças e caminhos."""
    from spotibaixa import baixador
    r = {"versao": VERSAO}
    try:
        motor_ytdlp.atualizar(lambda m: r.setdefault("log", []).append(m), forcar=True)
        m = motor_ytdlp.carregar()
        r["yt_dlp"] = m.version.__version__
        r["yt_dlp_origem"] = getattr(m, "__file__", "?")
        import yt_dlp_ejs  # noqa: F401
        r["ejs"] = True
        r["js_runtimes"] = baixador._js_runtimes()
        ff = baixador._exe("ffmpeg")
        r["ffmpeg"] = subprocess.run([str(ff), "-version"], capture_output=True, text=True,
                                     timeout=60).stdout.splitlines()[0] if ff.exists() else "FALTANDO"
        import mutagen
        r["mutagen"] = mutagen.version_string
        with m.YoutubeDL({"quiet": True, "extract_flat": "in_playlist", "skip_download": True}) as y:
            ents = y.extract_info("ytsearch3:Tim Maia - Azul da Cor do Mar", download=False)["entries"]
        r["busca"] = [(e.get("title"), e.get("duration")) for e in ents]
    except Exception as e:  # noqa: BLE001
        r["erro"] = f"{type(e).__name__}: {e}"
    try:
        from spotibaixa.ia import ler_json, provedor
        r["ia_json"] = ler_json('```json\n{"musicas":[{"i":0,"artista":"Tim Maia","titulo":"Azul da Cor do Mar"}]}\n```')
        r["ia_provedor"] = provedor("AIzaTESTE")
    except Exception as e:  # noqa: BLE001
        r["ia_erro"] = f"{type(e).__name__}: {e}"
    # download de verdade (pode falhar no servidor do GitHub se o YouTube bloquear)
    try:
        import tempfile
        from spotibaixa.spotify import ler_texto
        for fmt in ("mp3", "m4a"):
            col = ler_texto("Tim Maia - Azul da Cor do Mar", "Teste")
            col.faixas[0].duracao = 199
            st = []
            t = Trabalho(col, Opcoes(pasta_base=Path(tempfile.mkdtemp()), formato=fmt, simultaneas=1),
                         ao_status=lambda i, s: st.append(s), ao_log=lambda m: None,
                         ao_fim=lambda res: r.__setitem__(f"download_{fmt}", res))
            t._rodar()
            arqs = [(p.name, p.stat().st_size) for p in t.pasta.iterdir()]
            r[f"download_{fmt}_arquivos"] = arqs
            r[f"download_{fmt}_status"] = st[-3:]
    except Exception as e:  # noqa: BLE001
        r["download_erro"] = f"{type(e).__name__}: {e}"
    Path(saida).write_text(json.dumps(r, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="SpotiBaixa")
    ap.add_argument("--url", help="link do Spotify")
    ap.add_argument("--lista", help="arquivo .txt com 'Artista - Música' por linha")
    ap.add_argument("--nome", help="nome da pasta")
    ap.add_argument("--pasta", help="pasta base onde salvar")
    ap.add_argument("--formato", choices=["mp3", "m4a"])
    ap.add_argument("--simultaneas", type=int, help="máximo ao mesmo tempo")
    ap.add_argument("--direto", action="store_true", help="já começa no máximo, sem subir aos poucos")
    ap.add_argument("--iniciar", action="store_true", help="começa a baixar sozinho")
    ap.add_argument("--fechar", action="store_true", help="fecha quando terminar")
    ap.add_argument("--sem-ia", action="store_true", help="não usa a IA nas listas digitadas")
    ap.add_argument("--checar", metavar="ARQUIVO", help="autoteste: grava o resultado em ARQUIVO e sai")
    args = ap.parse_args()
    if args.checar:
        checar(args.checar)
        return
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
    raiz = tk.Tk()
    App(raiz, args)
    raiz.mainloop()


if __name__ == "__main__":
    main()
