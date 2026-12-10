"""Login do Access vencido (sessão de 7 dias), em navegador real (Chromium headless) e servidor local.

O servidor imita o Access: com a sessão vencida, QUALQUER pedido ao site responde 302 para outro host (outra origem,
sem CORS) que mostra uma página de login. Prova que: a navegação chega ao login (o service worker não entrega a cópia
guardada no lugar), página de login nunca é guardada em cache, dado lido com login vencido avisa a pessoa e a fila
local não é apagada. Sem rede externa; precisa do pacote playwright com Chromium (senão o teste é pulado)."""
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
PAGINA = "index.html"
DADO = "data.json"                 # arquivo de dados lido pela página ("" se o site não lê dados)
INIT = ""                 # JS executado antes da página (sessão fictícia para a tela não mandar ao login)
LEITOR = ""             # expressão JS que lê dado pela própria tela ("" = só um fetch simples)
FILA = "og_fila_v1"                 # chave do localStorage com trabalho não enviado
LOGIN_HTML = b"<html><head><title>Cloudflare Access login</title></head><body>ENTRE COM O CODIGO</body></html>"


class Mundo:
    def __init__(self):
        self.expirado = False
        self.v2 = False
        self.pedidos_login = 0
        mundo = self

        class Login(BaseHTTPRequestHandler):
            def do_GET(self):
                mundo.pedidos_login += 1
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(LOGIN_HTML)

            def log_message(self, *a):
                pass

        self.login = ThreadingHTTPServer(("127.0.0.1", 0), Login)
        self.url_login = "http://localhost:%d/cdn-cgi/access/login" % self.login.server_port   # outra origem

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                if mundo.expirado:
                    self.send_response(302)
                    self.send_header("Location", mundo.url_login)
                    self.end_headers()
                    return
                p = urlsplit(self.path).path
                rel = p[len("/" + NOME + "/"):] if p.startswith("/" + NOME + "/") else None
                if rel is not None and rel == "":
                    rel = "index.html"
                f = (RAIZ / rel) if rel else None
                if f is None or not f.is_file() or RAIZ not in f.resolve().parents:
                    self.send_response(404)
                    self.end_headers()
                    return
                corpo = f.read_bytes()
                if mundo.v2 and f.suffix == ".html":
                    corpo = corpo.replace(b"</body>", b"<i>VERSAO-2</i></body>")
                self.send_response(200)
                self.send_header("Content-Type", (mimetypes.guess_type(f.name)[0] or "application/octet-stream") + "; charset=utf-8")
                self.send_header("Cache-Control", "public, max-age=600")        # como o GitHub Pages: guardar por 10 minutos
                self.end_headers()
                self.wfile.write(corpo)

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


@pytest.fixture
def pagina(mundo):
    with sync_api.sync_playwright() as p:
        try:
            # sem ctx.route: a interceptação do playwright DESLIGA o cache HTTP e esconderia o defeito do max-age
            nav = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost"])
        except Exception as e:  # noqa: BLE001
            pytest.skip("Chromium do playwright não está instalado: %s" % str(e)[:80])
        ctx = nav.new_context(service_workers="allow")
        if INIT:
            ctx.add_init_script(INIT)
        pg = ctx.new_page()
        pg.goto(mundo.base + PAGINA)
        pg.evaluate("navigator.serviceWorker.ready.then(() => 1)")
        pg.reload()                                                       # agora a página é controlada pelo service worker
        pg.wait_for_function("!!navigator.serviceWorker.controller", timeout=10000)
        t0 = time.time()
        while time.time() - t0 < 15:                                      # espera a cópia entrar no cache
            if pg.evaluate("caches.match(location.href, {ignoreSearch:true}).then(r => !!r)"):
                break
            time.sleep(0.3)
        yield pg
        nav.close()


def test_navegacao_com_login_vencido_chega_ao_login_e_nao_abre_a_copia_velha(mundo, pagina):
    assert pagina.evaluate("caches.match(location.href, {ignoreSearch:true}).then(r => !!r)")        # há cópia guardada
    mundo.expirado = True
    pagina.goto(mundo.base + PAGINA)
    assert pagina.url.startswith(mundo.url_login), pagina.url
    assert "ENTRE COM O CODIGO" in pagina.content()
    assert mundo.pedidos_login >= 1


def test_pagina_de_login_nunca_e_guardada_em_cache(mundo, pagina):
    mundo.expirado = True
    pagina.goto(mundo.base + PAGINA)
    mundo.expirado = False
    pagina.goto(mundo.base + PAGINA)                                       # logou de novo
    assert pagina.url.startswith(mundo.base)
    achou = pagina.evaluate("""async () => {
        for (const k of await caches.keys()) { const c = await caches.open(k);
          for (const r of await c.keys()) { const x = await c.match(r); if ((await x.clone().text()).includes('ENTRE COM O CODIGO')) return r.url; } }
        return ''; }""")
    assert achou == ""


def test_sem_internet_continua_abrindo_a_copia(mundo, pagina):
    mundo.site.shutdown()                                                  # servidor fora do ar = sem internet
    mundo.site.server_close()
    pagina.context.set_offline(True)
    try:
        pagina.goto(mundo.base + PAGINA)
    except Exception:  # noqa: BLE001
        pass
    assert pagina.url.startswith(mundo.base) and "ENTRE COM O CODIGO" not in pagina.content()


@pytest.mark.skipif(not DADO, reason="este site não lê dado por arquivo")
def test_dado_com_login_vencido_avisa_e_nao_mexe_na_fila(mundo, pagina):
    fila = json.dumps([{"acao": "x", "n": 1}, {"acao": "y", "n": 2}])
    pagina.evaluate("([k, v]) => localStorage.setItem(k, v)", [FILA, fila])
    mundo.expirado = True
    pagina.evaluate(LEITOR or "fetch('%s').then(r => r.status).catch(() => 'erro')" % DADO)
    pagina.wait_for_selector("#aviso-login-vencido", state="visible", timeout=8000)
    assert "entrar" in pagina.inner_text("#aviso-login-vencido").lower()
    assert pagina.evaluate("k => localStorage.getItem(k)", FILA) == fila   # nada apagado nem marcado como enviado


def test_pagina_nova_aparece_logo_depois_de_publicar_apesar_do_cache_http_de_10_minutos(mundo, pagina):
    mundo.v2 = True                                                        # publicou a versão 2
    pagina.evaluate("p => { const a = document.createElement('a'); a.id = 'ir-nova'; a.href = p; a.textContent = 'ir'; document.body.appendChild(a); }", PAGINA)
    with pagina.expect_navigation():
        pagina.click("#ir-nova")                                           # navegação por clique, como a pessoa faz
    assert "VERSAO-2" in pagina.content()
