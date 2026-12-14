"""Diagnóstico: o que o embed traz e se o token anônimo pagina playlists > 100."""
import json
import sys

sys.path.insert(0, ".")
from spotibaixa.spotify import _sessao, _next_data, _achar  # noqa: E402

pid = sys.argv[1] if len(sys.argv) > 1 else "37i9dQZF1DX4UtSsGT1Sbe"
s = _sessao()
d = _next_data(s.get(f"https://open.spotify.com/embed/playlist/{pid}", timeout=25).text)
ent = _achar(d, "entity")
print("chaves entity:", sorted(ent.keys()))
print("trackList:", len(ent.get("trackList") or []))
print("chaves 1o item:", sorted((ent.get("trackList") or [{}])[0].keys()))
sess = _achar(d, "session") or {}
print("session:", {k: (v if k != "accessToken" else (v or "")[:12] + "...") for k, v in sess.items()})
tok = _achar(d, "accessToken")
for nome, url in [
    ("v1 playlist", f"https://api.spotify.com/v1/playlists/{pid}?fields=name,tracks(total)"),
    ("v1 tracks", f"https://api.spotify.com/v1/playlists/{pid}/tracks?offset=100&limit=5&fields=items(track(name)),total"),
]:
    r = s.get(url, headers={"Authorization": f"Bearer {tok}"}, timeout=20)
    print(nome, r.status_code, r.text[:300])
# procura qualquer número que pareça total
achados = {}
def varre(o, cam=""):
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, int) and any(x in k.lower() for x in ("total", "count", "length")):
                achados[cam + "/" + k] = v
            varre(v, cam + "/" + k)
    elif isinstance(o, list):
        for i, v in enumerate(o[:3]):
            varre(v, cam + f"[{i}]")
varre(d)
print("totais:", json.dumps(achados, indent=1)[:1500])
