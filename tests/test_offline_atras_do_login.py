"""Mapa de Obras atrás do login (decisão do Gustavo, 11/12/2026): continua abrindo SEM INTERNET e a fila nunca perde
gravação, com o crachá do Access válido ou vencido. Navegador real (Chromium headless) e servidor local que imita o
Access: "ok", "302" (vencido: manda para o login em outra origem), "401" ou "403" (recusa). Sem rede externa; o Apps
Script é simulado por rota. Precisa do pacote playwright com Chromium (senão é pulado)."""
import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

RAIZ = Path(__file__).resolve().parent.parent
NOME = "OBRAS-GERAL"
SETOR = "terrabela.html"
FILA = "og_fila_v1"
LOGIN_HTML = b"<html><head><title>Cloudflare Access login</title></head><body>ENTRE COM O CODIGO</body></html>"
SESSAO = "localStorage.setItem('morais_sessao', JSON.stringify({token:'tk-teste', login:'eng.teste', nome:'Eng Teste', tipo:'GERAL'}));"
ITEM = {"id": "1_abc", "payload": {"action": "medSalvar", "setor": "X", "ref": "Y"}, "rotulo": "Medição", "t": 1, "u": "eng.teste"}


class Mundo:
    def __init__(self):
        self.modo = "ok"          # ok | 302 | 401 | 403
        mundo = self

        class Login(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(LOGIN_HTML)

            def log_message(self, *a):
                pass

        self.login = ThreadingHTTPServer(("127.0.0.1", 0), Login)
        self.url_login = "http://localhost:%d/cdn-cgi/access/login" % self.login.server_port

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                if mundo.modo == "302":
                    self.send_response(302)
                    self.send_header("Location", mundo.url_login)
                    self.end_headers()
                    return
                if mundo.modo in ("401", "403"):
                    self.send_response(int(mundo.modo))
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(LOGIN_HTML)
                    return
                p = urlsplit(self.path).path
                pre = "/" + NOME + "/"
                rel = p[len(pre):] if p.startswith(pre) else None
                if rel == "":
                    rel = "index.html"
                f = (RAIZ / rel) if rel else None
                if f is None or not f.is_file() or RAIZ not in f.resolve().parents:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", (mimetypes.guess_type(f.name)[0] or "application/octet-stream") + "; charset=utf-8")
                self.end_headers()
                self.wfile.write(f.read_bytes())

            def log_message(self, *a):
                pass

        self.site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.base = "http://127.0.0.1:%d/%s/" % (self.site.server_port, NOME)
        for s in (self.login, self.site):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    def fim(self):
        self.login.shutdown()
        self.site.shutdown()


@pytest.fixture
def mundo():
    m = Mundo()
    yield m
    m.fim()


def _no_cache(pg, url):
    return pg.evaluate("u => caches.match(u, {ignoreSearch:true}).then(r => r ? r.clone().text() : '')", url)


@pytest.fixture
def ctx(mundo):
    with sync_api.sync_playwright() as p:
        try:
            nav = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost"])
        except Exception as e:  # noqa: BLE001
            pytest.skip("Chromium do playwright não está instalado: %s" % str(e)[:80])
        c = nav.new_context(service_workers="allow")
        c.add_init_script(SESSAO)
        c.route("https://script.google.com/**", lambda r: r.fulfill(status=200, content_type="application/json",
                                                                     body=json.dumps({"ok": False, "erro": "sem rede no teste"})))
        pg = c.new_page()
        # 1º acesso COM login: índice e uma página de setor, até o service worker guardar tudo
        pg.goto(mundo.base + "index.html")
        pg.evaluate("navigator.serviceWorker.ready.then(() => 1)")
        pg.reload()
        pg.wait_for_function("!!navigator.serviceWorker.controller", timeout=10000)
        pg.goto(mundo.base + SETOR)
        t0 = time.time()
        while time.time() - t0 < 20:
            if _no_cache(pg, mundo.base + SETOR) and _no_cache(pg, mundo.base + "data.json"):
                break
            time.sleep(0.3)
        assert _no_cache(pg, mundo.base + "data.json"), "data.json não foi guardado no 1º acesso"
        yield c, pg
        nav.close()


def _abrir_sem_internet(mundo, pg, arq):
    pg.context.set_offline(True)
    try:
        pg.goto(mundo.base + arq)
    except Exception:  # noqa: BLE001
        pass
    return pg.content()


@pytest.mark.parametrize("cracha", ["valido", "vencido"])
def test_modo_aviao_abre_indice_setor_e_dados(mundo, ctx, cracha):
    _, pg = ctx
    if cracha == "vencido":
        mundo.modo = "302"
    for arq in ("index.html", SETOR):
        html = _abrir_sem_internet(mundo, pg, arq)
        assert "ENTRE COM O CODIGO" not in html, arq
        assert "Mapa de Obras" in pg.title(), (arq, pg.title())
    dados = pg.evaluate("fetch('data.json').then(r => r.json()).then(j => Array.isArray(j.documentos) ? j.documentos.length : -1)")
    assert dados > 0


@pytest.mark.parametrize("cracha", ["valido", "vencido"])
def test_modo_aviao_fila_guardada_nao_some(mundo, ctx, cracha):
    _, pg = ctx
    if cracha == "vencido":
        mundo.modo = "302"
    pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [FILA, json.dumps([ITEM])])
    _abrir_sem_internet(mundo, pg, SETOR)
    pg.wait_for_function("document.getElementById('fila') && document.getElementById('fila').style.display !== 'none'", timeout=8000)
    assert json.loads(pg.evaluate("k => localStorage.getItem(k)", FILA))[0]["id"] == ITEM["id"]


@pytest.mark.parametrize("modo", ["302", "401", "403"])
def test_com_internet_e_cracha_recusado_dado_usa_a_copia_e_avisa(mundo, ctx, modo):
    _, pg = ctx
    pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [FILA, json.dumps([ITEM])])
    mundo.modo = modo
    n = pg.evaluate("fetch('data.json?t=' + Date.now(), {cache:'no-store'}).then(r => r.json()).then(j => j.documentos.length).catch(() => -1)")
    assert n > 0                                                            # a cópia guardada, não a página de login
    pg.wait_for_selector("#aviso-login-vencido", state="visible", timeout=8000)
    assert json.loads(pg.evaluate("k => localStorage.getItem(k)", FILA))[0]["id"] == ITEM["id"]


@pytest.mark.parametrize("modo", ["302", "401", "403"])
def test_resposta_recusada_nunca_entra_no_cache(mundo, ctx, modo):
    _, pg = ctx
    mundo.modo = modo
    pg.evaluate("""u => navigator.serviceWorker.ready.then(reg => reg.active.postMessage({cachear: u}))""",
                [mundo.base + SETOR, mundo.base + "data.json"])
    time.sleep(1.5)
    for u in (mundo.base + SETOR, mundo.base + "data.json"):
        txt = _no_cache(pg, u)
        assert txt and "ENTRE COM O CODIGO" not in txt, u


@pytest.mark.parametrize("status", [401, 403])
def test_envio_recusado_pelo_acesso_fica_na_fila_como_login_vencido(mundo, ctx, status):
    c, pg = ctx
    c.unroute("https://script.google.com/**")
    c.route("https://script.google.com/**", lambda r: r.fulfill(status=status, content_type="text/html", body="<html>login</html>"))
    pg.evaluate("([k, v]) => localStorage.setItem(k, v)", [FILA, json.dumps([ITEM])])
    pg.goto(mundo.base + SETOR)                                             # ao abrir, a fila tenta subir
    pg.wait_for_function("(document.getElementById('fila')||{}).textContent && document.getElementById('fila').textContent.includes('entre no portal de novo')", timeout=10000)
    assert json.loads(pg.evaluate("k => localStorage.getItem(k)", FILA))[0]["id"] == ITEM["id"]
